from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, ValidationError
from qdrant_client import models as qm
from sqlalchemy import select
from sqlalchemy.orm import Session

from .chunking import ChunkConfig, RetrievalConfig, plan
from .config import settings
from .db import database
from .faq import collection_name, normalize
from .knowledge import document_hits, embeddings, pages, vector_lock
from .models import Document, FAQ, KnowledgeBase, ModelConfig

router = APIRouter()
Db = Annotated[Session, Depends(database)]


class Options(BaseModel):
    chunk_config: ChunkConfig | None = None


class Settings(BaseModel):
    chunk_config: ChunkConfig
    retrieval_config: RetrievalConfig


class Query(RetrievalConfig):
    query: str = Field(min_length=1, max_length=1000)
    scope: Literal["all", "document", "faq"] = "all"


def library(db, kb_id):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise HTTPException(404, "知识库不存在")
    return kb


@router.put("/knowledge-bases/{kb_id}/settings")
def configure(kb_id: int, data: Settings, db: Db):
    kb = library(db, kb_id)
    kb.chunk_config = data.chunk_config.model_dump()
    kb.retrieval_config = data.retrieval_config.model_dump()
    db.commit()
    return kb


def read_upload(file):
    name = Path(file.filename or "").name
    if len(name) > 255 or Path(name).suffix.lower() not in {".txt", ".md", ".pdf", ".docx"}:
        raise HTTPException(422, "请选择 TXT、Markdown、PDF 或 DOCX 文件")
    content = file.file.read(20 * 1024 * 1024 + 1)
    if not content or len(content) > 20 * 1024 * 1024:
        raise HTTPException(422, "文件大小须在 1 B 到 20 MiB 之间")
    return name, content


def parse_options(value):
    try:
        return ChunkConfig.model_validate_json(value).model_dump() if value else None
    except ValidationError as exc:
        raise HTTPException(422, "请检查分块参数和重叠长度") from exc


@router.post("/knowledge-bases/{kb_id}/preview")
def preview(kb_id: int, db: Db, file: UploadFile | None = None, doc_id: int | None = Form(None),
            config: str | None = Form(None)):
    kb = library(db, kb_id)
    options = ChunkConfig(**(parse_options(config) or kb.chunk_config or {}))
    if doc_id is not None:
        doc = db.get(Document, doc_id)
        if not doc or doc.kb_id != kb.id:
            raise HTTPException(404, "文档不存在")
        source, name = settings.data_dir / "uploads" / doc.path, doc.name
    elif file:
        name, data = read_upload(file)
        source = BytesIO(data)
    else:
        raise HTTPException(422, "请选择文档")
    try:
        raw = pages(source, name)
        result = plan(raw, options)
    except Exception as exc:
        raise HTTPException(422, "无法解析文档，请检查格式、文本编码和内容") from exc
    return {**result, "original": "\n\n".join(text for _, text in raw)}


@router.post("/documents/{doc_id}/rebuild", status_code=202)
def rebuild(doc_id: int, data: Options, db: Db, reembed: bool = False):
    doc = db.get(Document, doc_id, with_for_update=True)
    if not doc:
        raise HTTPException(404, "文档不存在")
    if doc.status in ("pending", "processing"):
        raise HTTPException(409, "请等待当前索引任务完成")
    if reembed:
        if not (doc.status == "ready" or (doc.applied_config or {}).get("digest") == doc.digest):
            raise HTTPException(409, "正文已更改或没有可用切片，请重新分块")
    else:
        doc.chunk_config = data.model_dump()["chunk_config"]
    doc.reembed, doc.status, doc.error = reembed, "pending", None
    db.commit()
    return doc


def faq_hits(client, db, kb_id, vector, data):
    entries = list(db.scalars(select(FAQ).where(FAQ.kb_id == kb_id, FAQ.enabled.is_(True))))
    active = {entry.revision: entry for entry in entries}
    scores = {}
    target = collection_name(kb_id)
    with vector_lock:
        if active and client.collection_exists(target):
            hits = client.query_points(target, query=vector, limit=data.limit * 11,
                score_threshold=data.threshold, query_filter=qm.Filter(must=[
                    qm.FieldCondition(key="revision", match=qm.MatchAny(any=list(active))),
                ])).points
            for hit in hits:
                scores.setdefault(hit.payload["revision"], hit.score)
    exact = set()
    for revision, item in active.items():
        if normalize(data.query) in map(normalize, [item.question, *item.aliases]):
            exact.add(revision)
            scores[revision] = 1.0
    return [dict(document=active[key].question, excerpt=active[key].answer,
                 score=score, exact=key in exact, source_type="faq") for key, score in scores.items()]


@router.post("/knowledge-bases/{kb_id}/retrieval")
def retrieve(kb_id: int, data: Query, request: Request, db: Db):
    kb = library(db, kb_id)
    client = request.app.state.qdrant
    if not data.query.strip():
        raise HTTPException(422, "请输入测试问题")
    try:
        vector = embeddings(db.get(ModelConfig, kb.embedding_id)).embed_query(data.query.strip())
        db.rollback()
        hits = []
        if data.scope != "faq":
            hits.extend(document_hits(client, db, kb_id, vector, data))
        if data.scope != "document":
            hits.extend(faq_hits(client, db, kb_id, vector, data))
        return sorted(hits, key=lambda item: item["score"], reverse=True)[:data.limit]
    except Exception as exc:
        raise HTTPException(502, "检索失败，请检查向量模型和索引") from exc
