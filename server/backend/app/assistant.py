from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from .models import AssistantSettings, KnowledgeBase, ModelConfig


class Assistant(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = "工坊助手小智"
    avatar: str = Field("", max_length=200000, pattern=r"^(?:data:image/(?:jpeg|png|webp);base64,[a-zA-Z0-9+/]+=*)?$")
    welcome: str = Field("我可以介绍极客云工坊、主理人向阳和商务合作服务。", max_length=500)
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)] = (
        "你是极客云工坊的 AI 助手，负责介绍工坊、主理人向阳、技术服务和商务合作。"
        "用简洁、友好的中文回答。涉及价格、联系方式等事实时以知识库为准，资料不足时请明确说明。"
    )
    suggestions: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = Field(
        default_factory=lambda: ["介绍一下极客云工坊", "有哪些服务项目？", "如何联系向阳？"], max_length=8)
    kb_ids: list[int] = Field(default_factory=list, max_length=30)
    model_id: int | None = None
    intent_model_id: int | None = None
    show_sources: bool = True
    show_intent: bool = False


def load_assistant(db):
    row = db.get(AssistantSettings, 1)
    ids = list(db.scalars(select(KnowledgeBase.id).order_by(KnowledgeBase.id)))
    if not row:
        return Assistant(kb_ids=ids if len(ids) == 1 else [])
    config = Assistant(**row.config)
    config.kb_ids = [i for i in config.kb_ids if i in ids]
    return config


def save_assistant(db, config):
    config.kb_ids = list(dict.fromkeys(config.kb_ids))
    for kb_id in sorted(config.kb_ids):
        if not db.get(KnowledgeBase, kb_id, with_for_update=True):
            raise HTTPException(422, "关联的知识库不存在，请刷新后重新选择")
    for model_id, kind in [(config.model_id, "chat"), (config.intent_model_id, "intent")]:
        if model_id is not None:
            model = db.get(ModelConfig, model_id)
            if not model or model.kind != kind:
                raise HTTPException(422, "模型用途不匹配，请重新选择")
    db.merge(AssistantSettings(id=1, config=config.model_dump()))
    db.commit()
    return config
