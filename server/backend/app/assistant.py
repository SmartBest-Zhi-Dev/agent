from hashlib import sha256
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from .models import AssistantSettings, KnowledgeBase, ModelConfig


DEFAULT_SCOPE = "无障碍中心团队与联系方式、无障碍服务申请和交付、数字包容、无障碍设计开发与测试、WCAG 和无障碍合规条款。"
Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]
Reply = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class Assistant(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = "数字包容小助手"
    avatar: str = Field("", max_length=200000, pattern=r"^(?:data:image/(?:jpeg|png|webp);base64,[a-zA-Z0-9+/]+=*)?$")
    welcome: str = Field("你好！我是数字包容小助手，可以帮你了解无障碍中心、服务和合规要求。", max_length=500)
    business_scope: Prompt = DEFAULT_SCOPE
    persona_prompt: Prompt = "用简洁、友好、包容的中文回答。先给结论，再解释必要的专业术语。"
    rag_prompt: Prompt = "区分条款要求与建议。说明适用条件和例外，仅在资料明确时提供标准版本、编号和等级。"
    identity_reply: Reply = "我可以介绍无障碍中心、协助查询无障碍服务并解读无障碍合规要求。"
    social_reply: Reply = "感谢交流，欢迎随时咨询无障碍相关问题。"
    out_of_scope_reply: Reply = "这个问题超出了我的服务范围。你可以咨询无障碍中心、无障碍服务和合规要求。"
    clarify_reply: Reply = "你想了解无障碍中心、申请服务，还是查询具体的无障碍要求？"
    no_knowledge_reply: Reply = "当前知识库没有找到足以回答这个问题的资料。"
    suggestions: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = Field(
        default_factory=lambda: ["无障碍中心是做什么的？", "如何申请无障碍测试？", "什么是 WCAG？"], max_length=8)
    kb_ids: list[int] = Field(default_factory=list, max_length=30)
    model_id: int | None = None
    intent_model_id: int | None = None
    show_sources: bool = True
    show_intent: bool = False


# Match only the shipped legacy defaults, never substrings in custom user text.
_LEGACY_DEFAULTS = {
    "b345de2a7a244c3f98b91ae74ff72d450092870c951e8d5aba257477b57be218",
    "b6cab30585c5dda8a534b9c87e2f82cafe57c125cadb58faee3ac46413241fa0",
    "57b615f5d179521d3dcfd7dbd7b051eb27f34d255f2a2062132cfb6f0070a549",
    "e2243aaf502b53ab4ed333f3927cbfa1f8eb61db4a1e97d6ffe23375f5dc0cba",
    "cd5440fb1ae8dece90c1fffb6d935aa7b5e9e4bb67c09a3bc1aafc4552365709",
    "07ca24e0bfd9dd0208d7fee521125f502192ce26fa9b3d091b740977d637101f",
}


def _legacy_default(text: str) -> bool:
    return sha256(text.encode()).hexdigest() in _LEGACY_DEFAULTS


def load_assistant(db):
    row = db.get(AssistantSettings, 1)
    ids = list(db.scalars(select(KnowledgeBase.id).order_by(KnowledgeBase.id)))
    if not row:
        return Assistant(kb_ids=ids if len(ids) == 1 else [])
    data = dict(row.config)
    # Older JSON settings shared one prompt. Drop obsolete branding, keep custom fields.
    if "prompt" in data:
        for key in ("name", "welcome", "prompt"):
            if _legacy_default(data.get(key, "")):
                data.pop(key)
        if data.get("suggestions"):
            custom = [q for q in data["suggestions"] if not _legacy_default(q)]
            data["suggestions"] = custom or Assistant().suggestions
        if "prompt" in data:
            data.setdefault("persona_prompt", data.pop("prompt"))
    config = Assistant(**data)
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
