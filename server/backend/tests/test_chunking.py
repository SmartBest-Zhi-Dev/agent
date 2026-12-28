import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from qdrant_client import QdrantClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import knowledge
from app.chunking import ChunkConfig, RetrievalConfig, plan
from app.db import Base
from app.models import Chunk, Document, KnowledgeBase, ModelConfig


class ChunkTests(unittest.TestCase):
    def test_questions(self):
        text = "# 无障碍中心\n\n" + "\n\n".join(f"## 问题{i}？\n\n答案{i}\n\n- 价格{i}" for i in range(10))
        result = plan([(None, text)], ChunkConfig())
        self.assertEqual(result["strategy"], "qa")
        self.assertEqual(len(result["chunks"]), 10)
        for i, item in enumerate(result["chunks"]):
            self.assertEqual(item["question"], f"问题{i}？")
            self.assertEqual(item["text"], f"# 无障碍中心\n\n## 问题{i}？\n\n答案{i}\n\n- 价格{i}")

    def test_long_answer(self):
        text = "Q: 价格？\nA: " + "这是详细的说明。" * 100
        items = plan([(2, text)], ChunkConfig(strategy="qa", chunk_size=120, chunk_overlap=10))["chunks"]
        self.assertGreater(len(items), 1)
        for item in items:
            self.assertEqual(item["page"], 2)
            self.assertIn("价格？", item["text"])
            self.assertLessEqual(len(item["text"]), 120)

    def test_code_and_table(self):
        code = "~~~sh\n# not a heading\n\n## still code\n~~~"
        items = plan([(None, "# 标题\n" + code)], ChunkConfig())["chunks"]
        self.assertEqual(len(items), 1)
        self.assertIn(code, items[0]["text"])
        header = "| 项目 | 单价 |\n| --- | --- |"
        items = plan([(1, header + "\n| 甲 | 10 |" * 30)],
                     ChunkConfig(strategy="paragraph", chunk_size=100, chunk_overlap=0))["chunks"]
        self.assertGreater(len(items), 1)
        self.assertTrue(all(item["text"].startswith(header) for item in items))

    def test_separator_and_invalid_options(self):
        items = plan([(1, "甲||乙")], ChunkConfig(strategy="separator", separator="||"))["chunks"]
        self.assertEqual([c["text"] for c in items], ["甲", "乙"])
        with self.assertRaises(ValueError):
            ChunkConfig(chunk_size=100, chunk_overlap=99)


class IndexTests(unittest.TestCase):
    def test_failure_keeps_legacy_index_and_retry_replaces_it(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        client = QdrantClient(":memory:")
        self.addCleanup(client.close)
        with TemporaryDirectory() as folder, Session(engine) as db, patch.object(
            knowledge.settings, "data_dir", Path(folder)
        ), patch.object(knowledge, "embeddings") as embed:
            uploads = Path(folder) / "uploads"
            uploads.mkdir()
            file = uploads / "file"
            file.write_text("原始内容", encoding="utf-8")
            db.add(ModelConfig(id=1, name="test", model="m", kind="embedding", base_url="local"))
            db.add(KnowledgeBase(id=1, name="test", embedding_id=1))
            doc = Document(id=1, name="doc.md", path="file", digest="hash", kb_id=1)
            db.add(doc)
            db.commit()
            embed.return_value.embed_documents.side_effect = lambda texts: [[1., 0.] for _ in texts]
            knowledge.build_index(client, db, doc)
            old = db.scalar(select(Chunk.id))
            doc.index_version, doc.applied_config = None, None
            doc.status = "processing"
            db.commit()
            file.write_text("\n".join(f"## 章节{i}\n正文{i}" for i in range(34)), encoding="utf-8")
            embed.return_value.embed_documents.side_effect = [[[1., 0.]] * 32, RuntimeError("offline")]
            with self.assertRaises(RuntimeError):
                knowledge.build_index(client, db, doc)
            self.assertEqual(db.scalar(select(Chunk.id)), old)
            self.assertEqual(client.count("knowledge_1").count, 1)
            hits = knowledge.document_hits(client, db, 1, [1., 0.], RetrievalConfig())
            self.assertEqual(hits[0]["excerpt"], "原始内容")
            embed.return_value.embed_documents.side_effect = lambda texts: [[1., 0.] for _ in texts]
            knowledge.build_index(client, db, doc)
            self.assertIsNone(db.get(Chunk, old))
            self.assertEqual(client.count("knowledge_1").count, 34)
            self.assertEqual(doc.status, "ready")
            self.assertEqual(len(knowledge.document_hits(client, db, 1, [1., 0.], RetrievalConfig(limit=2))), 2)
