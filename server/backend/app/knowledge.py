import logging
from pathlib import Path
from threading import RLock
from uuid import NAMESPACE_URL, uuid5

from docx import Document as WordDocument
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from qdrant_client import QdrantClient, models as qm
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import engine
from .model_configs import credential
from .models import Chunk, Document, KnowledgeBase, ModelConfig

logger = logging.getLogger(__name__)
vector_lock = RLock()
splitter = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=120)


def embeddings(model: ModelConfig):
    return OpenAIEmbeddings(
        model=model.model, base_url=model.base_url, api_key=credential(model),
        check_embedding_ctx_length=False, request_timeout=60, max_retries=0,
    )


def pages(path: Path, name: str):
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        return [(i, page.extract_text()) for i, page in enumerate(PdfReader(path).pages, 1)]
    if suffix == ".docx":
        return [(None, "\n".join(p.text for p in WordDocument(path).paragraphs))]
    return [(None, path.read_text(encoding="utf-8-sig"))]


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
                kb = db.get(KnowledgeBase, doc.kb_id)
                model = embeddings(db.get(ModelConfig, kb.embedding_id))
                items = [
                    (page, chunk)
                    for page, text in pages(settings.data_dir / "uploads" / doc.path, doc.name)
                    for chunk in splitter.split_text(text)
                ]
                if not items:
                    raise ValueError("文件没有可提取的文本")
                target = collection(kb.id)
                clear_document_vectors(client, kb.id, doc.id)
                for offset in range(0, len(items), 32):
                    batch = items[offset:offset + 32]
                    vectors = model.embed_documents([text for _, text in batch])
                    points = []
                    for i, ((page, content), vector) in enumerate(zip(batch, vectors, strict=True), offset):
                        chunk_id = str(uuid5(NAMESPACE_URL, f"{doc.id}/{doc.digest}/{i}"))
                        db.add(Chunk(id=chunk_id, document_id=doc.id, position=i, page=page, text=content))
                        points.append(qm.PointStruct(id=chunk_id, vector=vector, payload={"document_id": doc.id}))
                    with vector_lock:
                        if not client.collection_exists(target):
                            client.create_collection(target, vectors_config=qm.VectorParams(
                                size=len(vectors[0]), distance=qm.Distance.COSINE,
                            ))
                        client.upsert(target, points)
                doc.status = "ready"
                db.commit()
            except Exception as exc:
                logger.warning("Document %s indexing failed (%s)", doc.id, type(exc).__name__)
                db.rollback()
                doc.status = "failed"
                doc.error = str(exc) if type(exc) is ValueError else "解析或向量化失败，请检查文件和模型配置"
                db.commit()


def search(client, kb_id: int, query: str):
    with Session(engine) as db:
        kb = db.get(KnowledgeBase, kb_id)
        ready_ids = list(db.scalars(select(Document.id).where(Document.kb_id == kb_id, Document.status == "ready")))
        if not ready_ids:
            return []
        vector = embeddings(db.get(ModelConfig, kb.embedding_id)).embed_query(query)
        with vector_lock:
            if not client.collection_exists(collection(kb_id)):
                return []
            hits = client.query_points(
                collection(kb_id), query=vector, limit=5,
                score_threshold=0.25,
                query_filter=qm.Filter(must=[qm.FieldCondition(
                    key="document_id", match=qm.MatchAny(any=ready_ids),
                )]),
            ).points
        results = []
        for hit in hits:
            chunk = db.get(Chunk, hit.id)
            doc = db.get(Document, chunk.document_id) if chunk else None
            if doc and doc.status == "ready":
                results.append({"document": doc.name, "page": chunk.page, "excerpt": chunk.text, "score": hit.score})
        return results


def delete_document(db, client, doc):
    path = settings.data_dir / "uploads" / doc.path
    db.delete(doc)
    db.commit()
    try:
        clear_document_vectors(client, doc.kb_id, doc.id)
    except Exception:
        logger.exception("Could not remove stale Qdrant points for document %s", doc.id)
    path.unlink(missing_ok=True)
