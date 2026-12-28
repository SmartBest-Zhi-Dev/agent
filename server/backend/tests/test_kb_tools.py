import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import knowledge
from app.db import Base, database
from app.main import app, authenticated
from app.models import Document, FAQ, KnowledgeBase, ModelConfig


class KnowledgeApiTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(knowledge.settings, "data_dir", Path(folder)))
        (Path(folder) / "uploads").mkdir()
        self.vectors = QdrantClient(":memory:")
        self.addCleanup(self.vectors.close)
        self.enterContext(patch.object(app.state, "qdrant", self.vectors, create=True))
        self.db = self.enterContext(Session(engine, expire_on_commit=False))
        self.db.add(ModelConfig(id=1, name="local", model="test", kind="embedding", base_url="local"))
        self.db.add_all([KnowledgeBase(id=i, name=str(i), embedding_id=1) for i in (1, 2)])
        self.db.commit()

        def session():
            with Session(engine, expire_on_commit=False) as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {database: session, authenticated: lambda: True}))
        self.http = TestClient(app)
        self.addCleanup(self.http.close)
        self.url = "/api/v1/knowledge-bases/1"

    def test_assistant_settings_round_trip(self):
        url = "/api/v1/assistant"
        settings = self.http.get(url).json()
        self.assertEqual(settings["name"], "数字包容小助手")
        settings.update(business_scope="测试服务", persona_prompt="简明", rag_prompt="引用条款",
                        out_of_scope_reply="暂不支持", kb_ids=[1, 2])
        self.assertEqual(self.http.put(url, json=settings).status_code, 200)
        self.assertEqual(self.http.get(url).json(), settings)
        settings["business_scope"] = " "
        self.assertEqual(self.http.put(url, json=settings).status_code, 422)

    def test_preview_rebuild_and_retrieval(self):
        config = {"chunk_config": {"strategy": "separator", "separator": "||"},
                  "retrieval_config": {"limit": 2, "threshold": 0.4}}
        self.assertEqual(self.http.put(self.url + "/settings", json=config).status_code, 200)
        preview = self.http.post(self.url + "/preview", files={"file": ("test.md", b"aa||bb")}).json()
        self.assertEqual([c["text"] for c in preview["chunks"]], ["aa", "bb"])
        self.assertEqual(self.http.get(self.url + "/documents").json(), [])
        response = self.http.post(self.url + "/documents/text", json={"name": "test", "content": "aa||bb"})
        self.assertEqual(response.status_code, 202)
        doc = self.db.get(Document, response.json()["id"])
        self.assertEqual(self.http.post("/api/v1/knowledge-bases/2/preview",
                                       data={"doc_id": doc.id}).status_code, 404)
        with patch.object(knowledge, "embeddings") as embed:
            embed.return_value.embed_documents.return_value = [[1., 0.], [0., 1.]]
            knowledge.build_index(self.vectors, self.db, doc)
        self.assertEqual(self.http.get(self.url + "/documents").json()[0]["chunk_count"], 2)
        self.db.add(FAQ(kb_id=1, revision="abc", question="who", answer="answer", aliases=["alias"], enabled=True))
        self.db.commit()
        with patch("app.kb_tools.embeddings") as embed:
            embed.return_value.embed_query.return_value = [1., 0.]
            for scope, expected in [("document", ["aa"]), ("faq", ["answer"]), ("all", ["aa", "answer"])]:
                hits = self.http.post(self.url + "/retrieval", json={"query": "alias", "scope": scope}).json()
                self.assertCountEqual([h["excerpt"] for h in hits], expected)
        path = f"/api/v1/documents/{doc.id}/rebuild"
        self.assertEqual(self.http.post(path + "?reembed=true", json={}).status_code, 202)
        self.assertEqual(self.http.post(path, json={}).status_code, 409)
        self.db.refresh(doc)
        self.assertTrue(doc.reembed)
        with patch.object(knowledge, "embeddings") as embed:
            embed.return_value.embed_documents.return_value = [[1., 0.], [0., 1.]]
            knowledge.build_index(self.vectors, self.db, doc)
            embed.return_value.embed_documents.assert_called_once_with(["aa", "bb"])

    def test_assistant_settings(self):
        url = "/api/v1/assistant"
        config = self.http.get(url).json()
        self.assertEqual(config["kb_ids"], [])
        self.assertEqual(self.http.put(url, json={**config, "model_id": 1}).status_code, 422)
        self.assertEqual(self.http.put(url, json={**config, "kb_ids": [999]}).status_code, 422)
        config.update(name="小智", kb_ids=[2, 1], suggestions=["你是谁？"], show_intent=True)
        self.assertEqual(self.http.put(url, json=config).status_code, 200)
        self.assertEqual(self.http.get(url).json(), config)
        config.update(kb_ids=[])
        self.http.put(url, json=config).raise_for_status()
        self.assertEqual(self.http.get(url).json()["kb_ids"], [])
