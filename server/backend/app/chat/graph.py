import logging
from typing import TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from ..faq import match_faq
from ..knowledge import search
from ..model_configs import chat_model, credential
from ..assistant import Assistant
from .intent import Intent, classify_question
from .prompts import REWRITE, evidence_text, rag_system


log = logging.getLogger(__name__)


class State(TypedDict, total=False):
    question: str
    history: list[dict[str, str]]
    libraries: dict[int, str]
    assistant: Assistant
    intent: Intent
    answer: str
    citations: list


def build_graph(qdrant, intent_model, answer_model):
    def classify(state):
        intent = classify_question(
            state["question"], state["history"], model_name=intent_model.model,
            base_url=intent_model.base_url, api_key=credential(intent_model),
            scope=state["assistant"].business_scope,
        )
        get_stream_writer()({"event": "intent", "intent": intent})
        return {"intent": intent}

    def retrieve(state):
        if not state["libraries"]:
            return reply("当前助手尚未关联知识库，请在助手设置中选择知识库。")
        query = state["question"]
        for key, name in state["libraries"].items():
            match = match_faq(qdrant, key, query, exact_only=True)
            if match:
                return faq_reply(match, name)
        if state["history"]:
            rewritten = chat_model(answer_model).invoke([
                {"role": "system", "content": REWRITE},
                *state["history"], {"role": "user", "content": query},
            ]).text
            query = rewritten.strip() or query
        matches = []
        for key, name in state["libraries"].items():
            try:
                match = match_faq(qdrant, key, query)
                if match:
                    matches.append((match, name))
            except Exception as exc:
                log.warning("FAQ lookup failed (%s)", type(exc).__name__)
        if matches:
            return faq_reply(*max(matches, key=lambda pair: 1 if pair[0].method == "exact" else pair[0].score))
        citations = []
        for key, name in state["libraries"].items():
            for hit in search(qdrant, key, query):
                citations.append({**hit, "library": name})
        citations.sort(key=lambda hit: hit["score"], reverse=True)
        if len(state["libraries"]) > 1:
            citations = citations[:8]
        if not citations:
            return reply(state["assistant"].no_knowledge_reply)
        return {"citations": citations}

    def generate(state):
        citations = state["citations"]
        evidence = evidence_text(citations)
        model = chat_model(answer_model)
        answer = ""
        writer = get_stream_writer()
        for part in model.stream([
            {"role": "system", "content": rag_system(state["assistant"])},
            *state["history"],
            {"role": "user", "content": f"参考资料：\n{evidence}\n\n当前问题：{state['question']}"},
        ]):
            if part.text:
                answer += part.text
                writer({"event": "token", "text": part.text})
        return {"answer": answer, "citations": citations}

    def faq_reply(match, name):
        get_stream_writer()({"event": "token", "text": match.answer})
        return {"answer": match.answer, "citations": [{
            "source_type": "faq", "library": name, "faq_id": match.faq_id, "document": match.question,
            "excerpt": match.answer, "method": match.method, "score": match.score,
        }]}

    def reply(text):
        get_stream_writer()({"event": "token", "text": text})
        return {"answer": text, "citations": []}

    def fixed_reply(state):
        assistant = state["assistant"]
        responses = {
            "greeting": assistant.welcome.strip() or f"你好，我是{assistant.name}。",
            "identity": f"我是{assistant.name}。{assistant.identity_reply}",
            "social": assistant.social_reply,
            "clarify": assistant.clarify_reply,
            "out_of_scope": assistant.out_of_scope_reply,
        }
        return reply(responses[state["intent"]])

    graph = StateGraph(State)
    graph.add_node("classify", classify)
    graph.add_node("retrieve", retrieve)
    graph.add_node("generate", generate)
    graph.add_node("fixed_reply", fixed_reply)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges(
        "classify", lambda state: "retrieve" if state["intent"] == "knowledge" else "fixed_reply",
        ["retrieve", "fixed_reply"],
    )
    graph.add_conditional_edges(
        "retrieve", lambda state: END if state.get("answer") else "generate", [END, "generate"],
    )
    graph.add_edge("generate", END)
    graph.add_edge("fixed_reply", END)
    return graph.compile()
