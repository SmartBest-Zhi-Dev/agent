from typing import Literal

from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict

Intent = Literal["knowledge", "chat", "clarify", "out_of_scope"]

SYSTEM_PROMPT = """你是数字包容助手的意图分类器。根据用户最新一条消息和相关对话上下文，
选择一个意图。只输出符合结构化 schema 的对象。

业务范围：无障碍中心介绍，无障碍服务介绍，WCAG 2.2 条款介绍。

意图定义：
- chat：问候、感谢、询问助手是谁或能做什么。
- knowledge：询问无障碍中心团队信息，无障碍服务信息，无障碍条款信息。
- clarify：请求可能属于业务范围，但根据上下文仍无法判断用户想了解什么。
- out_of_scope：用户的请求明确超出业务范围。

判断规则：
1. 一条消息既有问候又有具体请求时，按具体请求分类。
2. 历史仅用于理解最新消息的指代或省略，不要将历史中的请求作为当前请求。
3. 无相关上下文时，模糊的“退款那个帮我看一下”属于 clarify；
   明确与无障碍服务无关的退款请求属于 out_of_scope。

示例：
“你好” → {"intent":"chat"}
“你是谁” → {"intent":"chat"}
“你能做什么” → {"intent":"chat"}
“你好，无障碍测试周期是多久” → {"intent":"knowledge"}
“进度那个帮我看一下”（无相关上下文） → {"intent":"clarify"}
“帮我规划一趟日本旅行” → {"intent":"out_of_scope"}"""

class IntentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Intent



def classify_question(question: str, history: list[dict[str, str]], *,
                      model_name: str, base_url: str, api_key: str = "") -> Intent:
    if not question.strip():
        raise ValueError("用户问题不能为空")
    model = ChatOpenAI(
        model=model_name, base_url=base_url, api_key=api_key or "ollama",
        temperature=0, reasoning_effort="none", timeout=120, max_retries=0,
    )
    classifier = model.with_structured_output(IntentResult, method="json_schema", strict=True)
    try:
        result = classifier.invoke([
            {"role": "system", "content": SYSTEM_PROMPT},
            *history,
            {"role": "user", "content": question},
        ])
    except IndexError as exc:
        raise ValueError("模型响应缺少分类结果") from exc
    if not isinstance(result, IntentResult):
        raise ValueError("模型返回的意图不符合 schema")
    return result.intent


ROUTES = {
    "knowledge": "knowledge",
    "chat": "chat",
    "clarify": "clarify",
    "out_of_scope": "boundaryReply",
}
