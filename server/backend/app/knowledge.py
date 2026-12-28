import logging
from io import BytesIO
from pathlib import Path
from threading import RLock
from uuid import uuid4

from docx import Document as WordDocument
from langchain_openai import OpenAIEmbeddings
from pypdf import PdfReader
from qdrant_client import QdrantClient, models as qm
from sqlalchemy import select, delete
from sqlalchemy.orm import Session

from .chunking import ChunkConfig, RetrievalConfig, plan
from .config import settings
from .db import engine
from .model_configs import credential, model_http_client
from .models import Chunk, Document, KnowledgeBase, ModelConfig

logger = logging.getLogger(__name__)
vector_lock = RLock()


def embeddings(model: ModelConfig):
    return OpenAIEmbeddings(
        model=model.model, base_url=model.base_url, api_key=credential(model),
        http_client=model_http_client(model.base_url),
        check_embedding_ctx_length=False, request_timeout=60, max_retries=0,
    )


def pages(path: Path | BytesIO, name: str):
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        return [(i, page.extract_text()) for i, page in enumerate(PdfReader(str(path) if isinstance(path, Path) else path).pages, 1)]
    if suffix == ".docx":
        from docx.table import Table
        lines = []
        for block in WordDocument(path).iter_inner_content():
            if isinstance(block, Table):
                lines.append("\n".join(" | ".join(cell.text for cell in row.cells) for row in block.rows))
            else:
                style = block.style.name if block.style else ""
                level = style.removeprefix("Heading ")
                prefix = "#" * int(level) + " " if level in {"1", "2", "3", "4", "5", "6"} else ""
                lines.append(prefix + block.text)
        return [(None, "\n\n".join(lines))]
    return [(None, (path.read_bytes() if isinstance(path, Path) else path.getvalue()).decode("utf-8-sig"))]


def collection(kb_id: int):
    return f"knowledge_{kb_id}"


def clear_document_vectors(client: QdrantClient, kb_id: int, doc_id: int):
    target = collection(kb_id)
    points = qm.FilterSelector(filter=qm.Filter(must=[
        qm.FieldCondition(key="document_id", match=qm.MatchValue(value=doc_id)),
    ]))
    with vector_lock:
        if client.collection_exists(target):
            client.delete(target, points)


def index_pending(client: QdrantClient, stop):
    while not stop.is_set():
        with Session(engine) as db:
            doc = db.scalar(select(Document).where(Document.status == "pending")
                            .order_by(Document.id).limit(1).with_for_update(skip_locked=True))
            if doc is None:
                stop.wait(0.5)
                continue
            doc.status = "processing"
            db.commit()
            try:
                build_index(client, db, doc)
            except Exception as exc:
                db.rollback()
                logger.warning("Document %s indexing failed (%s)", doc.id, type(exc).__name__)
                doc.status = "failed"
                doc.error = str(exc) if type(exc) is ValueError else "解析或向量化失败，请检查文件和模型配置"
                db.commit()


def document_plan(doc, config):
    return plan(pages(settings.data_dir / "uploads" / doc.path, doc.name), config)


def build_index(client, db, doc):
    kb = db.get(KnowledgeBase, doc.kb_id)
    model = embeddings(db.get(ModelConfig, kb.embedding_id))
    old = list(db.scalars(select(Chunk).where(Chunk.document_id == doc.id).order_by(Chunk.position)))
    if doc.reembed:
        items = [dict(position=c.position, page=c.page, text=c.text, heading_path=c.heading_path,
                      question=c.question) for c in old]
        if not items:
            raise ValueError("没有可重新索引的切片")
    else:
        config = ChunkConfig(**(doc.chunk_config or kb.chunk_config or {}))
        result = document_plan(doc, config)
        items = result["chunks"]
        doc.applied_config = {**config.model_dump(), "detected": result["strategy"], "digest": doc.digest}

    target = collection(kb.id)
    version = str(uuid4())
    new = [Chunk(id=str(uuid4()), document_id=doc.id, **item) for item in items]
    try:
        for offset in range(0, len(new), 32):
            batch = new[offset:offset + 32]
            vectors = model.embed_documents([c.text for c in batch])
            points = [qm.PointStruct(id=c.id, vector=v, payload={"document_id": doc.id, "version": version})
                      for c, v in zip(batch, vectors, strict=True)]
            with vector_lock:
                if not client.collection_exists(target):
                    client.create_collection(target, vectors_config=qm.VectorParams(
                        size=len(vectors[0]), distance=qm.Distance.COSINE,
                    ))
                client.upsert(target, points, wait=True)
        # Only committed SQL chunk IDs may be retrieved, including legacy IDs.
        obsolete = [c.id for c in old]
        db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
        db.add_all(new)
        doc.index_version, doc.status, doc.error, doc.reembed = version, "ready", None, False
        with vector_lock:
            db.commit()
    except Exception:
        db.rollback()
        discard_points(client, target, [c.id for c in new])
        raise
    discard_points(client, target, obsolete)


def discard_points(client, target, ids):
    if ids:
        try:
            with vector_lock:
                if client.collection_exists(target):
                    client.delete(target, qm.PointIdsList(points=ids))
        except Exception:
            logger.exception("Failed to remove inactive points from %s", target)


def document_hits(client, db, kb_id, vector, options):
    target = collection(kb_id)
    with vector_lock:
        ids = list(db.scalars(select(Chunk.id).join(Document).where(Document.kb_id == kb_id)))
        if not ids or not client.collection_exists(target):
            return []
        hits = client.query_points(
            target, query=vector, limit=options.limit, score_threshold=options.threshold,
            query_filter=qm.Filter(must=[qm.HasIdCondition(has_id=ids)]),
        ).points
        results = []
        for hit in hits:
            chunk = db.get(Chunk, hit.id)
            if chunk:
                doc = db.get(Document, chunk.document_id)
                results.append({"document": doc.name, "page": chunk.page, "position": chunk.position,
                                "heading_path": chunk.heading_path or [], "index_version": doc.index_version,
                                "excerpt": chunk.text, "score": hit.score, "source_type": "document"})
        return results


def search(client, kb_id: int, query: str):
    with Session(engine) as db:
        kb = db.get(KnowledgeBase, kb_id)
        if not db.scalar(select(Chunk.id).join(Document).where(Document.kb_id == kb_id).limit(1)):
            return []
        vector = embeddings(db.get(ModelConfig, kb.embedding_id)).embed_query(query)
        options = RetrievalConfig(**(kb.retrieval_config or {}))
        db.rollback()  # Refresh the SQL snapshot after the remote call.
        return document_hits(client, db, kb_id, vector, options)


def delete_document(db, client, doc):
    path = settings.data_dir / "uploads" / doc.path
    db.delete(doc)
    db.commit()
    try:
        clear_document_vectors(client, doc.kb_id, doc.id)
    except Exception:
        logger.exception("Could not remove stale Qdrant points for document %s", doc.id)
    path.unlink(missing_ok=True)
