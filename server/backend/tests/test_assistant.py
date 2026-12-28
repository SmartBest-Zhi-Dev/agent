import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from app.assistant import Assistant, load_assistant
from app.chat import graph, intent


class AssistantTests(unittest.TestCase):
    def test_only_known_plain_intents_allowed(self):
        for label in ["knowledge", "greeting", "unknown"]:
            with patch.object(intent, "ChatOpenAI") as model:
                with self.assertRaises(ValidationError) as error:
                    intent.IntentResult.model_validate_json(label)
                model.return_value.with_structured_output.return_value.invoke.side_effect = error.exception
                args = dict(model_name="test", base_url="http://localhost", scope="test")
                if label == "unknown":
                    with self.assertRaises(ValidationError):
                        intent.classify_question("test", [], **args)
                else:
                    self.assertEqual(intent.classify_question("test", [], **args), label)

    def run_route(self, label, question="如何申请测试？", history=None):
        config = Assistant(business_scope="无障碍测试", persona_prompt="简洁回答", rag_prompt="注明依据")
        model = SimpleNamespace(model="test", base_url="http://localhost", key_env=None)
        with patch.object(graph, "classify_question", return_value=label) as classify:
            result = graph.build_graph(None, model, None).invoke({
                "assistant": config, "libraries": {1: "first", 2: "second"},
                "question": question, "history": history or [],
            })
            self.assertEqual(classify.call_args.kwargs["scope"], "无障碍测试")
            return result

    def test_fixed_routes_skip_faq_and_generation(self):
        config = Assistant()
        with patch.object(graph, "match_faq") as faq, patch.object(graph, "chat_model") as model:
            for label, question, expected in [
                ("out_of_scope", "美国的首都是哪里？", config.out_of_scope_reply),
                ("greeting", "你好", config.welcome),
                ("social", "谢谢", config.social_reply),
                ("identity", "你是谁", config.identity_reply),
                ("clarify", "那个呢", config.clarify_reply),
            ]:
                self.assertIn(expected, self.run_route(label, question)["answer"])
            faq.assert_not_called()
            model.assert_not_called()

    def test_exact_faq_in_second_library(self):
        match = SimpleNamespace(answer="answer", question="question", faq_id=2, method="exact", score=None)
        with patch.object(graph, "match_faq", side_effect=[None, match]):
            result = self.run_route("knowledge")
            self.assertEqual(result["answer"], "answer")
            self.assertEqual(result["citations"][0]["library"], "second")

    def test_rewrite_and_evidence(self):
        hit = dict(document="测试指南", heading_path=["申请"], page=2, score=0.9, excerpt="提交申请")
        with patch.object(graph, "match_faq", return_value=None), patch.object(
            graph, "chat_model"
        ) as model, patch.object(graph, "search", side_effect=[[hit], []]) as search:
            model.return_value.invoke.return_value.text = "测试如何申请"
            model.return_value.stream.return_value = [SimpleNamespace(text="提交申请 [1]")]
            result = self.run_route("knowledge", "如何申请", [{"role": "user", "content": "测试"}])
            self.assertEqual(search.call_args.args[-1], "测试如何申请")
            messages = model.return_value.stream.call_args.args[0]
            self.assertIn("简洁回答", messages[0]["content"])
            self.assertIn("注明依据", messages[0]["content"])
            self.assertIn("[1] first · 测试指南 · 申请 · 第 2 页", messages[-1]["content"])
            self.assertEqual(result["answer"], "提交申请 [1]")

    def test_no_evidence(self):
        with patch.object(graph, "match_faq", return_value=None), patch.object(
            graph, "chat_model"
        ) as model, patch.object(graph, "search", return_value=[]):
            self.assertEqual(self.run_route("knowledge")["answer"], Assistant().no_knowledge_reply)
            model.return_value.stream.assert_not_called()

    def test_legacy_custom_prompt(self):
        db = SimpleNamespace(get=lambda *_: SimpleNamespace(config={"prompt": "保留原有配置"}),
                             scalars=lambda _: [])
        self.assertEqual(load_assistant(db).persona_prompt, "保留原有配置")

    def test_dynamic_scope_preserves_rules(self):
        with patch.object(intent, "ChatOpenAI") as model:
            classifier = model.return_value.with_structured_output.return_value
            classifier.invoke.return_value = intent.IntentResult(intent="knowledge")
            intent.classify_question("测试", [], model_name="test", base_url="http://localhost", scope="定制范围")
            prompt = classifier.invoke.call_args.args[0][0]["content"]
            self.assertIn("定制范围", prompt)
            self.assertIn("out_of_scope", prompt)
            self.assertIn("示例", prompt)
