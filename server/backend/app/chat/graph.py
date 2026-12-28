import logging
from typing import TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from ..assistant import Assistant
from ..faq import match_faq
from ..knowledge import search
from ..model_configs import chat_model, credential
from .intent import Intent, centre_lead_query, classify_question, courtesy_intent
from .prompts import REWRITE, evidence_text, rag_system
from .tracing import model_config, traced

log = logging.getLogger(__name__)


class State(TypedDict, total=False):
    question: str
    history: list[dict[str, str]]
    libraries: dict[int, str]
    assistant: Assistant
    initial_intent: Intent
    intent: Intent
    resolved_question: str
    answer: str
    citations: list


def reply(text, citations=None):
    get_stream_writer()({"event": "token", "text": text})
    return {"answer": text, "citations": citations or []}


def faq_reply(match, name):
    return reply(match.answer, [{
        "source_type": "faq", "library": name, "faq_id": match.faq_id, "document": match.question,
        "excerpt": match.answer, "method": match.method, "score": match.score,
    }])


def fixed_reply(state, step):
    assistant = state["assistant"]
    responses = {
        "greeting": assistant.welcome.strip() or f"你好，我是{assistant.name}。",
        "identity": f"我是{assistant.name}。{assistant.identity_reply}",
        "social": assistant.social_reply,
        "clarify": assistant.clarify_reply,
        "out_of_scope": assistant.out_of_scope_reply,
    }
    step["intent"] = state["intent"]
    return reply(responses[state["intent"]])


def final_route(state):
    return "exact_faq" if state["intent"] == "knowledge" else "fixed_reply"


def first_route(state):
    if state["intent"] == "context_dependent":
        return "resolve_context"
    return final_route(state)


def final_intent(intent):
    get_stream_writer()({"event": "intent", "intent": intent})
    return {"intent": intent}


def build_graph(qdrant, intent_model, answer_model):
    def predict(question, state, step):
        intent = classify_question(
            question, model_name=intent_model.model, base_url=intent_model.base_url,
            api_key=credential(intent_model), scope=state["assistant"].business_scope, config=model_config(step, intent_model),
        )
        step["intent"] = intent
        return intent

    def classify(state, step):
        question = state["question"]
        step["question"] = question
        resolved = centre_lead_query(question)
        if resolved:
            step.update(intent="knowledge", status="courtesy")
            return {**final_intent("knowledge"), "initial_intent": "knowledge", "resolved_question": resolved}
        intent = courtesy_intent(question)
        if intent:
            step.update(intent=intent, status="courtesy")
        else:
            intent = predict(question, state, step)
        if intent == "context_dependent" and state["history"]:
            return {"initial_intent": intent, "intent": intent}
        result = final_intent("clarify" if intent == "context_dependent" else intent)
        return {**result, "initial_intent": intent, "resolved_question": question}

    def resolve_context(state, step):
        history = state["history"][-4:]
        query = chat_model(answer_model).invoke([
            {"role": "system", "content": REWRITE}, *history,
            {"role": "user", "content": state["question"]},
        ], config=model_config(step, answer_model, len(history))).text.strip()
        if not query or query.upper().strip("。.!") == "CLARIFY" or query == state["question"]:
            step["intent"] = "clarify"
            return final_intent("clarify")
        step["question"] = query
        return {"resolved_question": query}

    def reclassify(state, step):
        intent = predict(state["resolved_question"], state, step)
        # Never loop back to rewriting a second time.
        return final_intent("clarify" if intent == "context_dependent" else intent)

    def exact_faq(state, step):
        if not state["libraries"]:
            step["status"] = "no_library"
            return reply("当前助手尚未关联知识库，请在助手设置中选择知识库。")
        queries = [state["resolved_question"]]
        if state["initial_intent"] == "knowledge" and state["question"] != queries[0]:
            queries.insert(0, state["question"])
        for query in queries:
            for key, name in state["libraries"].items():
                match = match_faq(qdrant, key, query, exact_only=True)
                if match:
                    step.update(status="hit", library=name, question=query)
                    return faq_reply(match, name)
        step["status"] = "miss"
        return {}

    def semantic_faq(state, step):
        matches = []
        for key, name in state["libraries"].items():
            try:
                match = match_faq(qdrant, key, state["resolved_question"])
                if match:
                    matches.append((match, name))
            except Exception as exc:
                step["errors"] = step.get("errors", 0) + 1
                log.warning("FAQ lookup failed (%s)", type(exc).__name__)
        if not matches:
            step["status"] = "miss"
            return {}
        match, name = max(matches, key=lambda pair: (pair[0].method == "exact", pair[0].score or 0))
        step.update(status="hit", library=name)
        return faq_reply(match, name)

    def retrieve(state, step):
        citations = []
        step.update(question=state["resolved_question"], library_count=len(state["libraries"]))
        for key, name in state["libraries"].items():
            for hit in search(qdrant, key, state["resolved_question"]):
                citations.append({**hit, "library": name})
        citations.sort(key=lambda hit: hit["score"], reverse=True)
        step["hits"] = len(citations)
        if len(state["libraries"]) > 1:
            citations = citations[:8]
        step["retained"] = len(citations)
        if not citations:
            return reply(state["assistant"].no_knowledge_reply)
        return {"citations": citations}

    def generate(state, step):
        citations = state["citations"]
        evidence = evidence_text(citations)
        answer = ""
        writer = get_stream_writer()
        for part in chat_model(answer_model).stream([
            {"role": "system", "content": rag_system(state["assistant"])},
            {"role": "user", "content": f"参考资料：\n{evidence}\n\n当前问题：{state['resolved_question']}"},
        ], config=model_config(step, answer_model)):
            if part.text:
                answer += part.text
                writer({"event": "token", "text": part.text})
        return {"answer": answer, "citations": citations}

    graph = StateGraph(State)
    for node in (classify, resolve_context, reclassify, fixed_reply, exact_faq, semantic_faq, retrieve, generate):
        graph.add_node(node.__name__, traced(node))
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", first_route, ["resolve_context", "exact_faq", "fixed_reply"])
    graph.add_conditional_edges(
        "resolve_context", lambda s: "reclassify" if s.get("resolved_question") else "fixed_reply",
        ["reclassify", "fixed_reply"],
    )
    graph.add_conditional_edges("reclassify", final_route, ["exact_faq", "fixed_reply"])
    for source, target in (("exact_faq", "semantic_faq"), ("semantic_faq", "retrieve"), ("retrieve", "generate")):
        graph.add_conditional_edges(source, lambda s: "done" if "answer" in s else "next",
                                    {"done": END, "next": target})
    graph.add_edge("generate", END)
    graph.add_edge("fixed_reply", END)
    return graph.compile()
