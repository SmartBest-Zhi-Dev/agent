import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from app.chat import graph, intent


class AssistantTests(unittest.TestCase):
    def test_only_known_plain_intents_allowed(self):
        for label in ["knowledge", "chat", "unknown"]:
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

    def test_exact_faq_in_second_library(self):
        match = SimpleNamespace(answer="answer", question="question", faq_id=2, method="exact", score=None)
        with patch.object(graph, "match_faq", side_effect=[None, match]), patch.object(graph, "classify_question") as classify:
            result = graph.build_graph(None, None, None).invoke({
                "libraries": {1: "first", 2: "second"}, "question": "question", "history": [],
            })
            classify.assert_not_called()
            self.assertEqual(result["answer"], "answer")
            self.assertEqual(result["citations"][0]["library"], "second")
