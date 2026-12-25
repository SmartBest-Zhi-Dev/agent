import json
import sys
from typing import TypedDict

import openai
from langgraph.graph import END, START, StateGraph
if __package__:
    from .server.backend.app.chat.intent import ROUTES, Intent, classify_question
else:
    from server.backend.app.chat.intent import ROUTES, Intent, classify_question

# 填写本地 Ollama 的 OpenAI 兼容接口配置和问题。
API_BASE_URL = "http://localhost:11434/v1"
MODEL_NAME = "qwen3.5:0.8b"
API_KEY = ""
USER_QUESTION = "服务有哪些"
CONVERSATION_HISTORY: list[dict[str, str]] = []
# 示例：[{"role": "user", "content": "无障碍测试是什么？"},
#       {"role": "assistant", "content": "这是一项无障碍服务。"}]


class RoutingState(TypedDict, total=False):
    intent: Intent


def classify(_: RoutingState) -> RoutingState:
    return {"intent": classify_question(
        USER_QUESTION, CONVERSATION_HISTORY,
        model_name=MODEL_NAME, base_url=API_BASE_URL, api_key=API_KEY,
    )}


def build_graph():
    builder = StateGraph(RoutingState)
    builder.add_node("classify", classify)
    for node in ("knowledge", "chat", "clarify", "boundaryReply"):
        builder.add_node(node, lambda state: {})
        builder.add_edge(node, END)
    builder.add_edge(START, "classify")
    builder.add_conditional_edges("classify", lambda state: state["intent"], ROUTES)
    return builder.compile()


def main() -> None:
    result = build_graph().invoke({})
    print(json.dumps({"intent": result["intent"]}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (openai.OpenAIError, ValueError) as exc:
        print(f"意图识别失败：{exc}", file=sys.stderr)
        sys.exit(1)
