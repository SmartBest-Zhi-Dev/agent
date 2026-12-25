import logging
import unicodedata
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints, model_validator
from qdrant_client import QdrantClient, models as qm
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import database, engine
from .knowledge import embeddings, vector_lock
from .models import FAQ, KnowledgeBase, ModelConfig

router = APIRouter(prefix="/knowledge-bases/{kb_id}/faqs", tags=["FAQ"])
log = logging.getLogger(__name__)
Db = Annotated[Session, Depends(database)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Answer = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]
FAQ_SCORE_THRESHOLD = 0.85


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(text.split()).rstrip("?!。.! ").strip()


class FAQInput(BaseModel):
    question: Question
    aliases: list[Question] = Field(default_factory=list, max_length=10)
    answer: Answer
    enabled: bool = True

    @model_validator(mode="after")
    def validate_questions(self):
        phrases = [normalize(text) for text in [self.question, *self.aliases]]
        if not all(phrases) or len(phrases) != len(set(phrases)):
            raise ValueError("标准问题与相似问法须有效且互不重复")
        return self


class FAQStatus(BaseModel):
    enabled: bool


class FAQProbe(BaseModel):
    question: Question


class FAQView(BaseModel, from_attributes=True):
    id: int
    question: str
    aliases: list[str]
    answer: str
    enabled: bool


class FAQMatch(BaseModel):
    faq_id: int
    question: str
    answer: str
    method: Literal["exact", "semantic"]
    score: float | None = None


def collection_name(kb_id: int) -> str:
    return f"knowledge_{kb_id}_faq"


def knowledge_base(db: Session, kb_id: int, *, lock=False) -> KnowledgeBase:
    query = select(KnowledgeBase).where(KnowledgeBase.id == kb_id)
    kb = db.scalar(query.with_for_update() if lock else query)
    if kb is None:
        raise HTTPException(404, "知识库不存在")
    return kb


def find_faq(db: Session, kb_id: int, faq_id: int) -> FAQ:
    faq = db.scalar(select(FAQ).where(FAQ.id == faq_id, FAQ.kb_id == kb_id))
    if faq is None:
        raise HTTPException(404, "FAQ 不存在")
    return faq


def remove_vectors(client: QdrantClient, kb_id: int, revision: str) -> None:
    target = collection_name(kb_id)
    try:
        with vector_lock:
            if client.collection_exists(target):
                client.delete(target, qm.FilterSelector(filter=qm.Filter(must=[
                    qm.FieldCondition(key="revision", match=qm.MatchValue(value=revision)),
                ])))
    except Exception:
        log.warning("FAQ %s 向量清理失败", revision, exc_info=True)


def write_faq(client: QdrantClient, db: Session, kb: KnowledgeBase, values: FAQInput, faq: FAQ | None = None) -> FAQ:
    phrases = [values.question, *values.aliases]
    if values.enabled:
        normalized = set(map(normalize, phrases))
        existing = db.scalars(select(FAQ).where(FAQ.kb_id == kb.id, FAQ.enabled.is_(True)))
        for entry in existing:
            if faq is not None and entry.id == faq.id:
                continue
            if normalized.intersection(map(normalize, [entry.question, *entry.aliases])):
                raise HTTPException(409, f"问题或相似问法已被启用的 FAQ「{entry.question}」使用")

    previous = faq.revision if faq is not None else None
    revision = str(uuid4())
    if faq is None:
        faq = FAQ(kb_id=kb.id)
        db.add(faq)
    for key, value in values.model_dump().items():
        setattr(faq, key, value)
    faq.revision = revision
    db.flush()
    if faq.enabled:
        try:
            model = db.get(ModelConfig, kb.embedding_id)
            vectors = embeddings(model).embed_documents(phrases)
            points = [
                qm.PointStruct(
                    id=str(uuid5(UUID(revision), str(i))), vector=vector,
                    payload={"faq_id": faq.id, "revision": revision},
                )
                for i, vector in enumerate(vectors)
            ]
            if len(points) != len(phrases):
                raise ValueError("FAQ 向量数量与问法数量不一致")
            target = collection_name(kb.id)
            with vector_lock:
                if not client.collection_exists(target):
                    client.create_collection(target, vectors_config=qm.VectorParams(
                        size=len(points[0].vector), distance=qm.Distance.COSINE,
                    ))
                client.upsert(target, points)
        except Exception as exc:
            db.rollback()
            remove_vectors(client, kb.id, revision)
            log.warning("FAQ 向量写入失败 (%s)", type(exc).__name__)
            raise HTTPException(502, "FAQ 向量写入失败，请检查 Embedding 模型和 Qdrant") from exc
    try:
        db.commit()
    except Exception:
        db.rollback()
        remove_vectors(client, kb.id, revision)
        raise
    if previous:
        remove_vectors(client, kb.id, previous)
    return faq


def match_faq(client: QdrantClient, kb_id: int, question: str, *, exact_only=False) -> FAQMatch | None:
    with Session(engine) as db:
        active = list(db.scalars(select(FAQ).where(FAQ.kb_id == kb_id, FAQ.enabled.is_(True))))
        if not active:
            return None
        normalized = normalize(question)
        for faq in active:
            if normalized in map(normalize, [faq.question, *faq.aliases]):
                return FAQMatch(faq_id=faq.id, question=faq.question, answer=faq.answer, method="exact")
        if exact_only:
            return None
        target = collection_name(kb_id)
        kb = db.get(KnowledgeBase, kb_id)
        model = db.get(ModelConfig, kb.embedding_id)
        query = embeddings(model).embed_query(question)
        with vector_lock:
            if not client.collection_exists(target):
                return None
            hits = client.query_points(
                target, query=query, limit=1, score_threshold=FAQ_SCORE_THRESHOLD, with_payload=True,
                query_filter=qm.Filter(must=[
                    qm.FieldCondition(key="revision", match=qm.MatchAny(any=[faq.revision for faq in active])),
                ]),
            ).points
    if not hits:
        return None
    hit = hits[0]
    # Confirm the matched revision is still enabled after the remote embedding call.
    with Session(engine) as db:
        current = db.get(FAQ, hit.payload["faq_id"])
        if not current or not current.enabled or current.kb_id != kb_id or current.revision != hit.payload["revision"]:
            return None
        return FAQMatch(faq_id=current.id, question=current.question,
                        answer=current.answer, method="semantic", score=hit.score)


@router.get("", response_model=list[FAQView])
def list_faqs(kb_id: int, db: Db):
    knowledge_base(db, kb_id)
    return list(db.scalars(select(FAQ).where(FAQ.kb_id == kb_id).order_by(FAQ.id.desc())))


@router.post("", response_model=FAQView, status_code=201)
def create_faq(kb_id: int, values: FAQInput, request: Request, db: Db):
    kb = knowledge_base(db, kb_id, lock=True)
    return write_faq(request.app.state.qdrant, db, kb, values)


@router.put("/{faq_id}", response_model=FAQView)
def update_faq(kb_id: int, faq_id: int, values: FAQInput, request: Request, db: Db):
    kb = knowledge_base(db, kb_id, lock=True)
    return write_faq(request.app.state.qdrant, db, kb, values, find_faq(db, kb_id, faq_id))


@router.patch("/{faq_id}/status", response_model=FAQView)
def toggle_faq(kb_id: int, faq_id: int, status: FAQStatus, request: Request, db: Db):
    kb = knowledge_base(db, kb_id, lock=True)
    faq = find_faq(db, kb_id, faq_id)
    if faq.enabled == status.enabled:
        return faq
    values = FAQInput(question=faq.question, aliases=faq.aliases, answer=faq.answer, enabled=status.enabled)
    return write_faq(request.app.state.qdrant, db, kb, values, faq)


@router.delete("/{faq_id}")
def delete_faq(kb_id: int, faq_id: int, request: Request, db: Db):
    knowledge_base(db, kb_id, lock=True)
    faq = find_faq(db, kb_id, faq_id)
    revision = faq.revision
    db.delete(faq)
    db.commit()
    remove_vectors(request.app.state.qdrant, kb_id, revision)
    return {"ok": True}


@router.post("/test", response_model=FAQMatch | None)
def test_faq(kb_id: int, probe: FAQProbe, request: Request, db: Db):
    knowledge_base(db, kb_id)
    try:
        return match_faq(request.app.state.qdrant, kb_id, probe.question)
    except Exception as exc:
        log.warning("FAQ 检索失败 (%s)", type(exc).__name__)
        raise HTTPException(502, "FAQ 检索失败，请检查 Embedding 模型和 Qdrant") from exc
