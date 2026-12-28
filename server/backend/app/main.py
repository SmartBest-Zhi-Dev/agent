import hashlib
import hmac
import anyio
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Cookie, Depends, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl, StringConstraints
from qdrant_client import QdrantClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session
from starlette.concurrency import iterate_in_threadpool

from .assistant import Assistant, load_assistant, save_assistant
from .chat.graph import build_graph
from .chat.intent import classify_question
from .config import ROOT, settings
from .db import database, engine
from .faq import collection_name as faq_collection
from .faq import router as faq_router
from .kb_tools import Options, parse_options, read_upload, router as kb_router
from .kb_export import export_library
from .knowledge import collection, delete_document, embeddings, index_pending, vector_lock
from .model_configs import chat_model, credential
from .models import Chunk, Conversation, Document, FAQ, KnowledgeBase, LoginSession, Message, ModelConfig, Run

log = logging.getLogger(__name__)
Db = Annotated[Session, Depends(database)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    with Session(engine) as db:
        db.execute(update(Document).where(Document.status == "processing").values(status="pending"))
        db.execute(update(Run).where(Run.status == "running").values(status="interrupted"))
        if not db.scalar(select(ModelConfig.id).where(ModelConfig.kind == "intent").limit(1)):
            db.add(ModelConfig(name="本地 Ollama 意图识别", kind="intent",
                               base_url=settings.ollama_url, model=settings.ollama_model))
        db.commit()
    (settings.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
    client = QdrantClient(path=str(settings.data_dir / "qdrant"), force_disable_check_same_thread=True)
    app.state.qdrant = client
    stop = Event()
    worker = Thread(target=index_pending, args=(client, stop), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()
        client.close()


app = FastAPI(title="知识库对话管理端", lifespan=lifespan)
public = APIRouter(prefix="/api/v1")


class Credentials(BaseModel):
    username: str
    password: str


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def authenticated(db: Db, admin_session: Annotated[str | None, Cookie()] = None):
    session = db.get(LoginSession, digest(admin_session)) if admin_session else None
    if not session or session.expires <= time.time():
        raise HTTPException(401, "请先登录")
    return session


@public.post("/auth/login")
def login(data: Credentials, db: Db, response: Response):
    if data.username != "admin" or not hmac.compare_digest(data.password.encode(), settings.admin_password.encode()):
        raise HTTPException(401, "用户名或密码错误")
    token = secrets.token_urlsafe(32)
    lifetime = 8 * 60 * 60
    db.add(LoginSession(token=digest(token), expires=int(time.time()) + lifetime))
    db.commit()
    response.set_cookie("admin_session", token, httponly=True, samesite="strict", max_age=lifetime)
    return {"username": "admin"}


api = APIRouter(prefix="/api/v1", dependencies=[Depends(authenticated)])


@api.get("/auth/me")
def me():
    return {"username": "admin"}


@api.post("/auth/logout")
def logout(db: Db, response: Response, session: Annotated[LoginSession, Depends(authenticated)]):
    db.delete(session)
    db.commit()
    response.delete_cookie("admin_session")
    return {"ok": True}


def find(db, model, identity):
    record = db.get(model, identity)
    if record is None:
        raise HTTPException(404, "记录不存在")
    return record


class ModelInput(BaseModel):
    name: Name
    base_url: HttpUrl
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    kind: Literal["chat", "intent", "embedding"]
    key_env: str = Field(default="", pattern=r"^([A-Za-z_][A-Za-z0-9_]*)?$", max_length=100)


def model_for(db, model_id, kind):
    model = find(db, ModelConfig, model_id) if model_id else db.scalar(
        select(ModelConfig).where(ModelConfig.kind == kind).order_by(ModelConfig.id).limit(1)
    )
    if not model or model.kind != kind:
        raise HTTPException(422, f"请选择有效的 {kind} 模型")
    return model


@api.get("/models")
def list_models(db: Db):
    return list(db.scalars(select(ModelConfig).order_by(ModelConfig.id)))


@api.post("/models", status_code=201)
def add_model(data: ModelInput, db: Db):
    model = ModelConfig(**data.model_dump(exclude={"base_url"}), base_url=str(data.base_url).rstrip("/"))
    db.add(model)
    db.commit()
    return model


@api.post("/models/{model_id}/test")
def test_model(model_id: int, db: Db):
    model = find(db, ModelConfig, model_id)
    try:
        if model.kind == "embedding":
            return {"dimensions": len(embeddings(model).embed_query("测试"))}
        if model.kind == "intent":
            return {"intent": classify_question("你好", model_name=model.model,
                                                base_url=model.base_url, api_key=credential(model))}
        return {"reply": chat_model(model).invoke("请回复：连接成功").text}
    except Exception as exc:
        log.warning("Model test failed (%s)", type(exc).__name__)
        raise HTTPException(502, "模型调用失败，请检查接口、模型和凭据") from exc


class KnowledgeDetails(BaseModel):
    name: Name
    description: str = ""


class KnowledgeInput(KnowledgeDetails):
    embedding_id: int


@api.patch("/models/{model_id}")
def edit_model(model_id: int, data: ModelInput, db: Db):
    model = find(db, ModelConfig, model_id)
    base_url = str(data.base_url).rstrip("/")
    in_use = db.scalar(select(KnowledgeBase.id).where(KnowledgeBase.embedding_id == model_id).limit(1))
    old_settings = (model.base_url, model.model, model.kind, model.key_env)
    new_settings = (base_url, data.model, data.kind, data.key_env)
    if in_use and old_settings != new_settings:
        raise HTTPException(409, "知识库正在使用此向量模型，仅可修改显示名称")
    for key, value in data.model_dump(exclude={"base_url"}).items():
        setattr(model, key, value)
    model.base_url = base_url
    db.commit()
    return model


@api.get("/knowledge-bases")
def list_knowledge(db: Db):
    document_count = select(func.count(Document.id)).where(Document.kb_id == KnowledgeBase.id).scalar_subquery()
    faq_count = select(func.count(FAQ.id)).where(FAQ.kb_id == KnowledgeBase.id).scalar_subquery()
    rows = db.execute(select(
        KnowledgeBase.id, KnowledgeBase.name, KnowledgeBase.description, KnowledgeBase.embedding_id,
        KnowledgeBase.chunk_config, KnowledgeBase.retrieval_config,
        document_count.label("document_count"), faq_count.label("faq_count"),
    ).order_by(KnowledgeBase.id))
    return [dict(row) for row in rows.mappings()]


@api.post("/knowledge-bases", status_code=201)
def add_knowledge(data: KnowledgeInput, db: Db):
    model_for(db, data.embedding_id, "embedding")
    kb = KnowledgeBase(**data.model_dump())
    db.add(kb)
    db.commit()
    return kb


@api.patch("/knowledge-bases/{kb_id}")
def edit_knowledge(kb_id: int, data: KnowledgeDetails, db: Db):
    lock_library(db, kb_id)
    kb = find(db, KnowledgeBase, kb_id)
    kb.name, kb.description = data.name, data.description
    db.commit()
    return kb


@api.delete("/knowledge-bases/{kb_id}")
def remove_knowledge(kb_id: int, request: Request, db: Db):
    lock_library(db, kb_id)
    docs = list(db.scalars(select(Document).where(Document.kb_id == kb_id).with_for_update()))
    if any(doc.status == "processing" for doc in docs):
        raise HTTPException(409, "知识库有文档正在建立索引，请稍后再删除")
    active = db.scalar(select(Run.id).join(Conversation, Run.conversation_id == Conversation.id).where(
        Conversation.kb_id == kb_id, Run.status == "running",
    ).limit(1))
    if active or any(kb_id in (ids or []) for ids in db.scalars(select(Run.kb_ids).where(Run.status == "running"))):
        raise HTTPException(409, "有对话正在使用该知识库，请稍后再删除")
    paths = [settings.data_dir / "uploads" / doc.path for doc in docs]
    db.execute(update(Conversation).where(Conversation.kb_id == kb_id).values(kb_id=None))
    db.execute(delete(Document).where(Document.kb_id == kb_id))
    db.execute(delete(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    client = request.app.state.qdrant
    with vector_lock:
        db.commit()
        for name in (collection(kb_id), faq_collection(kb_id)):
            try:
                if client.collection_exists(name):
                    client.delete_collection(name)
            except Exception:
                log.exception("Failed to remove Qdrant collection %s", name)
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.exception("Failed to remove document file %s", path.name)
    return {"ok": True}


@api.get("/knowledge-bases/{kb_id}/export")
def download_library(kb_id: int, db: Db):
    return export_library(db, find(db, KnowledgeBase, kb_id))


@api.get("/knowledge-bases/{kb_id}/documents")
def list_documents(kb_id: int, db: Db):
    find(db, KnowledgeBase, kb_id)
    count = select(func.count(Chunk.id)).where(Chunk.document_id == Document.id).scalar_subquery()
    rows = db.execute(select(Document, count).where(Document.kb_id == kb_id).order_by(Document.id.desc()))
    return [dict(id=d.id, name=d.name, status=d.status, error=d.error, chunk_count=n,
                 chunk_config=d.chunk_config, applied_config=d.applied_config) for d, n in rows]


TEXT_SUFFIXES = {".txt", ".md"}


class TextDocumentInput(Options):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    content: Annotated[str, StringConstraints(min_length=1, max_length=200_000)]


def lock_library(db: Session, kb_id: int):
    if not db.scalar(select(KnowledgeBase.id).where(KnowledgeBase.id == kb_id).with_for_update()):
        raise HTTPException(404, "知识库不存在")


def text_payload(data: TextDocumentInput) -> tuple[str, bytes]:
    if not data.content.strip():
        raise HTTPException(422, "文档正文不能为空")
    name = data.name
    if "/" in name or chr(92) in name or any(ord(char) < 32 for char in name):
        raise HTTPException(422, "请输入有效的文档名称")
    suffix = Path(name).suffix.lower()
    if suffix not in TEXT_SUFFIXES:
        name += ".md"
    if len(name) > 255:
        raise HTTPException(422, "文档名称过长")
    return name, data.content.encode("utf-8")


def check_editable(doc: Document):
    if Path(doc.name).suffix.lower() not in TEXT_SUFFIXES:
        raise HTTPException(422, "仅 TXT 和 Markdown 支持在线编辑")


def save_document(db: Session, kb_id: int, name: str, content: bytes, *, doc=None, reuse=False, config=None):
    fingerprint = hashlib.sha256(content).hexdigest()
    existing = db.scalar(select(Document).where(Document.kb_id == kb_id, Document.digest == fingerprint))
    if existing and (doc is None or existing.id != doc.id):
        if reuse:
            return existing
        raise HTTPException(409, f"知识库中已有相同正文的文档「{existing.name}」")
    if doc is not None and doc.digest == fingerprint and doc.chunk_config == config:
        doc.name = name
        db.commit()
        return doc
    folder = settings.data_dir / "uploads"
    path = folder / str(uuid4())
    path.write_bytes(content)
    old_path = folder / doc.path if doc is not None else None
    try:
        if doc is None:
            doc = Document(kb_id=kb_id, name=name, digest=fingerprint, path=path.name)
            db.add(doc)
        else:
            if not doc.applied_config and doc.status == "ready":
                doc.applied_config = {"detected": "recursive", "digest": doc.digest}
            doc.name, doc.digest, doc.path = name, fingerprint, path.name
            doc.status, doc.error = "pending", None
        doc.chunk_config, doc.reembed = config, False
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if old_path is not None:
        try:
            old_path.unlink(missing_ok=True)
        except OSError:
            log.warning("Failed to remove superseded document file: %s", old_path.name)
    return doc


@api.post("/knowledge-bases/{kb_id}/documents/text", status_code=202)
def create_text_document(kb_id: int, data: TextDocumentInput, db: Db):
    name, content = text_payload(data)
    lock_library(db, kb_id)
    return save_document(db, kb_id, name, content, config=data.model_dump()["chunk_config"])


@api.get("/documents/{doc_id}/content")
def read_text_document(doc_id: int, db: Db):
    doc = find(db, Document, doc_id)
    check_editable(doc)
    try:
        content = (settings.data_dir / "uploads" / doc.path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise HTTPException(422, "原文件缺失或不是 UTF-8 文本") from exc
    return {"name": doc.name, "content": content}


@api.put("/documents/{doc_id}/content", status_code=202)
def edit_text_document(doc_id: int, data: TextDocumentInput, db: Db):
    name, content = text_payload(data)
    kb_id = db.scalar(select(Document.kb_id).where(Document.id == doc_id))
    if kb_id is None:
        raise HTTPException(404, "文档不存在")
    lock_library(db, kb_id)
    doc = db.scalar(select(Document).where(Document.id == doc_id).with_for_update())
    if doc is None:
        raise HTTPException(404, "文档不存在")
    check_editable(doc)
    if doc.status == "processing":
        raise HTTPException(409, "请等待当前索引处理完成再编辑")
    config = data.model_dump()["chunk_config"] if "chunk_config" in data.model_fields_set else doc.chunk_config
    return save_document(db, kb_id, name, content, doc=doc, config=config)


@api.post("/knowledge-bases/{kb_id}/documents", status_code=202)
def upload(kb_id: int, file: UploadFile, db: Db, config: str | None = Form(None)):
    lock_library(db, kb_id)
    name, content = read_upload(file)
    return save_document(db, kb_id, name, content, reuse=True, config=parse_options(config))


@api.get("/documents/{doc_id}/chunks")
def chunks(doc_id: int, db: Db):
    find(db, Document, doc_id)
    return list(db.scalars(select(Chunk).where(Chunk.document_id == doc_id).order_by(Chunk.position)))


@api.post("/documents/{doc_id}/retry", status_code=202)
def retry(doc_id: int, db: Db):
    doc = find(db, Document, doc_id)
    if doc.status != "failed":
        raise HTTPException(409, "仅失败任务可以重试")
    doc.status = "pending"
    doc.error = None
    db.commit()
    return doc


@api.delete("/documents/{doc_id}")
def remove_doc(doc_id: int, request: Request, db: Db):
    doc = db.scalar(select(Document).where(Document.id == doc_id).with_for_update())
    if doc is None:
        raise HTTPException(404, "文档不存在")
    if doc.status == "processing":
        raise HTTPException(409, "请等待文档处理完成")
    delete_document(db, request.app.state.qdrant, doc)
    return {"ok": True}


@api.get("/assistant")
def get_assistant(db: Db):
    return load_assistant(db)


@api.put("/assistant")
def put_assistant(config: Assistant, db: Db):
    return save_assistant(db, config)


class ConversationInput(BaseModel):
    kb_id: int | None = None


@api.get("/conversations")
def conversations(db: Db):
    return list(db.scalars(select(Conversation).order_by(Conversation.id.desc())))


@api.post("/conversations", status_code=201)
def create_conversation(data: ConversationInput, db: Db):
    if data.kb_id is not None:
        lock_library(db, data.kb_id)
    conversation = Conversation(kb_id=data.kb_id)
    db.add(conversation)
    db.commit()
    return conversation


@api.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: int, db: Db):
    # Serialize with run_chat before checking for in-flight replies.
    conversation = db.get(Conversation, conversation_id, with_for_update=True)
    if conversation is None:
        raise HTTPException(404, "会话不存在")
    if db.scalar(select(Run.id).where(Run.conversation_id == conversation_id, Run.status == "running")):
        raise HTTPException(409, "会话正在生成回答，请等待完成后再删除")
    db.delete(conversation)  # Messages and runs cascade through their foreign keys.
    db.commit()
    return Response(status_code=204)


@api.get("/conversations/{conversation_id}/messages")
def messages(conversation_id: int, db: Db):
    find(db, Conversation, conversation_id)
    return list(db.scalars(select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id)))


class ChatInput(BaseModel):
    question: str = Field(default="", max_length=6000)
    request_key: str = Field(min_length=1, max_length=80)
    model_id: int | None = None
    intent_model_id: int | None = None
    retry_message_id: int | None = None


def event(name, data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def run_stream(client, run_id, conversation_id, intent_model, answer_model, state):
    status = "interrupted"
    intent = None
    answer = {}
    try:
        started = time.monotonic()
        yield event("models", {"chat": answer_model.model, "intent": intent_model.model,
                               "libraries": list(state["libraries"].values())})
        for mode, update_data in build_graph(client, intent_model, answer_model).stream(
            state, stream_mode=["custom", "updates"],
        ):
            if mode == "custom":
                if update_data["event"] == "intent":
                    intent = update_data["intent"]
                yield event(update_data["event"], update_data)
            else:
                for values in update_data.values():
                    if values and "answer" in values:
                        answer = values
        if not answer.get("answer"):
            raise ValueError("模型没有返回回答")
        with Session(engine) as db:
            db.add(Message(conversation_id=conversation_id, role="assistant",
                           content=answer["answer"], citations=answer["citations"]))
            run = db.get(Run, run_id)
            run.status, run.intent = "done", intent
            db.commit()
        status = "done"
        yield event("citations", answer["citations"])
        yield event("done", {"run_id": run_id, "elapsed_ms": round((time.monotonic() - started) * 1000)})
    except Exception as exc:
        status = "failed"
        log.warning("Chat run %s failed (%s)", run_id, type(exc).__name__)
        yield event("error", {"message": "对话失败，请检查模型配置和服务连接后重试"})
    finally:
        if status != "done":
            with Session(engine) as db:
                run = db.get(Run, run_id)
                run.status, run.intent = status, intent
                db.commit()


async def close_stream_on_disconnect(iterator):
    try:
        async for frame in iterate_in_threadpool(iterator):
            yield frame
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(iterator.close)


@api.post("/conversations/{conversation_id}/runs")
def run_chat(conversation_id: int, data: ChatInput, request: Request, db: Db):
    kb_id = db.scalar(select(Conversation.kb_id).where(Conversation.id == conversation_id))
    assistant = load_assistant(db)
    kb_ids = [kb_id] if kb_id is not None else assistant.kb_ids
    for key in sorted(kb_ids):
        lock_library(db, key)
    conversation = db.scalar(select(Conversation).where(Conversation.id == conversation_id).with_for_update())
    if not conversation:
        raise HTTPException(404, "会话不存在")
    existing = db.scalar(select(Run).where(Run.conversation_id == conversation_id, Run.request_key == data.request_key))
    if existing:
        return {"run_id": existing.id, "status": existing.status}
    if db.scalar(select(Run.id).where(Run.conversation_id == conversation_id, Run.status == "running")):
        raise HTTPException(409, "该会话已有进行中的回答")
    intent_model = model_for(db, data.intent_model_id or assistant.intent_model_id, "intent")
    answer_id = data.model_id or assistant.model_id
    answer_model = model_for(db, answer_id, "chat") if answer_id or db.scalar(
        select(ModelConfig.id).where(ModelConfig.kind == "chat").limit(1)
    ) else intent_model
    if data.retry_message_id is not None:
        msg = find(db, Message, data.retry_message_id)
        latest_id = db.scalar(select(Message.id).where(Message.conversation_id == conversation_id)
                              .order_by(Message.id.desc()).limit(1))
        if msg.conversation_id != conversation_id or msg.role != "user" or msg.id != latest_id:
            raise HTTPException(422, "只能重试当前会话最后一条未回答的消息")
    else:
        question = data.question.strip()
        if not question:
            raise HTTPException(422, "用户问题不能为空")
        msg = Message(conversation_id=conversation_id, role="user", content=question)
        db.add(msg)
        db.flush()
        if conversation.title == "新对话":
            conversation.title = question[:100]
    history = list(db.scalars(select(Message).where(
        Message.conversation_id == conversation_id, Message.id < msg.id
    ).order_by(Message.id.desc()).limit(4)))
    state = {"question": msg.content, "libraries": {key: db.get(KnowledgeBase, key).name for key in kb_ids},
             "assistant": assistant,
             "history": [{"role": item.role, "content": item.content} for item in reversed(history)]}
    run = Run(conversation_id=conversation_id, kb_ids=kb_ids, message_id=msg.id, request_key=data.request_key)
    db.add(run)
    db.commit()
    return StreamingResponse(
        close_stream_on_disconnect(
            run_stream(request.app.state.qdrant, run.id, conversation_id, intent_model, answer_model, state)
        ),
        media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


app.include_router(public)
api.include_router(faq_router)
api.include_router(kb_router)
app.include_router(api)


frontend_dist = ROOT / "frontend" / "dist"
if (frontend_dist / "index.html").is_file() and (frontend_dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="frontend_assets")

    @app.get("/", include_in_schema=False)
    def frontend():
        return FileResponse(frontend_dist / "index.html", headers={"Cache-Control": "no-cache"})
