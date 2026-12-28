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
                        intent.classify_question("test", **args)
                else:
                    self.assertEqual(intent.classify_question("test", **args), label)

    def run_route(self, label, question="如何申请测试？", history=None):
        config = Assistant(business_scope="无障碍测试", persona_prompt="简洁回答", rag_prompt="注明依据")
        model = SimpleNamespace(model="test", base_url="http://localhost", key_env=None)
        labels = label if isinstance(label, list) else [label]
        with patch.object(graph, "classify_question", side_effect=labels) as classify:
            result = graph.build_graph(None, model, model).invoke({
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
                ("greeting", "早安呀", config.welcome),
                ("social", "太感谢你了", config.social_reply),
                ("identity", "你是谁", config.identity_reply),
                ("clarify", "那个呢", config.clarify_reply),
            ]:
                self.assertIn(expected, self.run_route(label, question)["answer"])
            faq.assert_not_called()
            model.assert_not_called()

    def test_courtesy_messages_bypass_model_even_after_knowledge(self):
        config = Assistant(social_reply="感谢交流", welcome="欢迎")
        workflow = graph.build_graph(None, None, None)
        with patch.object(graph, "classify_question") as classifier, patch.object(graph, "match_faq") as faq:
            for question, label, expected in [
                ("谢谢", "social", "感谢交流"), ("谢谢您！🙏", "social", "感谢交流"),
                ("好的，谢谢。", "social", "感谢交流"), ("再见", "social", "感谢交流"),
                ("你好！", "greeting", "欢迎"),
            ]:
                with self.subTest(question=question):
                    result = workflow.invoke({
                        "question": question, "assistant": config, "libraries": {1: "服务"},
                        "history": [{"role": "assistant", "content": "测试服务需要三天"}],
                    })
                    self.assertEqual(result["intent"], label)
                    self.assertEqual(result["answer"], expected)
            classifier.assert_not_called()
            faq.assert_not_called()

    def test_courtesy_prefix_does_not_swallow_requests(self):
        with patch.object(graph, "match_faq", return_value=None), patch.object(
            graph, "search", return_value=[]
        ) as search:
            question = "谢谢，怎么申请无障碍测试？"
            self.run_route("knowledge", question)
            self.assertEqual(search.call_args.args[-1], question)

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
            result = self.run_route(["context_dependent", "knowledge"], "如何申请", [{"role": "user", "content": "测试"}])
            self.assertEqual(search.call_args.args[-1], "测试如何申请")
            messages = model.return_value.stream.call_args.args[0]
            self.assertEqual(len(messages), 2)
            self.assertIn("测试如何申请", messages[-1]["content"])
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
            intent.classify_question("测试", model_name="test", base_url="http://localhost", scope="定制范围")
            prompt = classifier.invoke.call_args.args[0][0]["content"]
            self.assertIn("定制范围", prompt)
            self.assertIn("out_of_scope", prompt)
            self.assertIn("示例", prompt)

    def test_topic_switch_isolated_from_previous_turn(self):
        model = SimpleNamespace(model="test", base_url="http://localhost", key_env=None)
        history = [{"role": "user", "content": "有哪些服务？"}, {"role": "assistant", "content": "测试服务"}]
        with patch.object(intent, "ChatOpenAI") as llm, patch.object(graph, "match_faq") as faq, patch.object(
            graph, "chat_model"
        ) as answer:
            classifier = llm.return_value.with_structured_output.return_value
            classifier.invoke.return_value = intent.IntentResult(intent="out_of_scope")
            events = list(graph.build_graph(None, model, model).stream({
                "question": "美国的首都是哪里？", "assistant": Assistant(), "history": history,
                "libraries": {1: "测试"},
            }, stream_mode="custom"))
            messages = classifier.invoke.call_args.args[0]
            self.assertEqual(len(messages), 2)
            self.assertEqual(messages[-1]["content"], "美国的首都是哪里？")
            self.assertEqual([e["node"] for e in events if e["event"] == "step"], ["classify", "fixed_reply"])
            self.assertEqual([e["text"] for e in events if e["event"] == "token"], [Assistant().out_of_scope_reply])
            faq.assert_not_called()
            answer.assert_not_called()

    def test_no_history_or_ambiguous_followup(self):
        with patch.object(graph, "chat_model") as model, patch.object(graph, "match_faq") as faq:
            result = self.run_route("context_dependent", "需要多久？")
            self.assertEqual(result["intent"], "clarify")
            model.assert_not_called()
            model.return_value.invoke.return_value.text = "CLARIFY"
            result = self.run_route("context_dependent", "需要多久？", [{"role": "user", "content": "有几种服务"}])
            self.assertEqual(result["intent"], "clarify")
            faq.assert_not_called()

    def test_reclassified_question_cannot_loop_or_bypass_scope(self):
        history = [{"role": "user", "content": str(i)} for i in range(8)]
        for label, final in [("out_of_scope", "out_of_scope"), ("context_dependent", "clarify")]:
            with patch.object(graph, "chat_model") as model, patch.object(graph, "search") as search:
                model.return_value.invoke.return_value.text = "美国的首都是哪里？"
                result = self.run_route(["context_dependent", label], "首都呢？", history)
                self.assertEqual(result["intent"], final)
                model.return_value.invoke.assert_called_once()
                self.assertEqual(model.return_value.invoke.call_args.args[0][1:-1], history[-4:])
                search.assert_not_called()

    def test_independent_question_skips_rewrite(self):
        with patch.object(graph, "chat_model") as model, patch.object(graph, "match_faq", return_value=None), \
                patch.object(graph, "search", return_value=[]) as search:
            self.run_route("knowledge", "什么是 WCAG？", [{"role": "user", "content": "申请服务"}])
            model.assert_not_called()
            self.assertEqual(search.call_args.args[-1], "什么是 WCAG？")

    def test_stream_followup_semantic_faq_stops_before_documents(self):
        model = SimpleNamespace(model="test", base_url="http://localhost", key_env=None)
        match = SimpleNamespace(answer="三天", question="测试周期", faq_id=2, method="semantic", score=0.95)
        with patch.object(graph, "classify_question", side_effect=["context_dependent", "knowledge"]), \
                patch.object(graph, "chat_model") as llm, patch.object(graph, "search") as search, \
                patch.object(graph, "match_faq", side_effect=[None, match]) as faq:
            llm.return_value.invoke.return_value.text = "无障碍测试需要多久？"
            events = list(graph.build_graph(None, model, model).stream({
                "question": "需要多久？", "assistant": Assistant(), "libraries": {1: "服务"},
                "history": [{"role": "user", "content": "如何申请无障碍测试？"}],
            }, stream_mode=["custom", "updates"]))
            custom = [data for mode, data in events if mode == "custom"]
            self.assertEqual([e["node"] for e in custom if e["event"] == "step"],
                             ["classify", "resolve_context", "reclassify", "exact_faq", "semantic_faq"])
            self.assertEqual([e["intent"] for e in custom if e["event"] == "intent"], ["knowledge"])
            self.assertEqual(faq.call_args.args[-1], "无障碍测试需要多久？")
            self.assertEqual([e["text"] for e in custom if e["event"] == "token"], ["三天"])
            search.assert_not_called()

    def test_team_lead_is_a_knowledge_question(self):
        with patch.object(graph, "classify_question") as classifier, patch.object(
            graph, "match_faq", return_value=None
        ), patch.object(graph, "search", return_value=[]) as search:
            workflow = graph.build_graph(None, None, None)
            for question in ["老板是谁", "你们的老板是谁？", "请问，无障碍中心的负责人是哪位？", "谁是你们领导"]:
                result = workflow.invoke({"question": question, "assistant": Assistant(),
                                          "libraries": {1: "中心"}, "history": []})
                self.assertEqual(result["intent"], "knowledge")
                self.assertEqual(search.call_args.args[-1], "无障碍中心的负责人是谁？")
                self.assertEqual(result["answer"], Assistant().no_knowledge_reply)
            classifier.assert_not_called()

    def test_lead_rule_does_not_override_other_subjects(self):
        for question in ["你是谁", "我的老板是谁", "其他公司的老板是谁", "测试服务负责人是谁", "老板是谁，怎么联系？"]:
            self.assertIsNone(intent.centre_lead_query(question))
