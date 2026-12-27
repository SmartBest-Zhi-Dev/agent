import json
import re
from tempfile import TemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from .config import settings
from .models import Document, FAQ


def export_library(db, kb):
    uploads = (settings.data_dir / "uploads").resolve()
    archive = TemporaryFile()
    try:
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
            documents = []
            for doc in db.scalars(select(Document).where(Document.kb_id == kb.id).order_by(Document.id)):
                source = (uploads / doc.path).resolve()
                if source.parent != uploads or not source.is_file():
                    raise HTTPException(409, f"缺少文档原件「{doc.name}」，无法完整导出")
                name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", doc.name).rstrip(". ")
                entry = f"documents/{doc.id}-{name}"
                bundle.write(source, entry)
                documents.append({"name": doc.name, "file": entry, "sha256": doc.digest,
                                  "chunk_config": doc.chunk_config, "applied_config": doc.applied_config})

            faqs = [
                dict(question=f.question, aliases=f.aliases, answer=f.answer, enabled=f.enabled)
                for f in db.scalars(select(FAQ).where(FAQ.kb_id == kb.id).order_by(FAQ.id))
            ]
            data = dict(name=kb.name, description=kb.description, documents=documents, faqs=faqs,
                        chunk_config=kb.chunk_config, retrieval_config=kb.retrieval_config)
            bundle.writestr("knowledge.json", json.dumps(data, ensure_ascii=False, indent=2))
            lines = []
            for i, faq in enumerate(faqs, 1):
                status = "启用" if faq["enabled"] else "停用"
                lines.append(f"{i}. [{status}] {faq['question']}")
                if faq["aliases"]:
                    lines.append("相似问法：" + "、".join(faq["aliases"]))
                lines.extend(["答案：" + faq["answer"], ""])
            bundle.writestr("FAQ.txt", "\n".join(lines))
        size = archive.tell()
        archive.seek(0)
    except Exception:
        archive.close()
        raise

    def chunks():
        with archive:
            while block := archive.read(256 * 1024):
                yield block

    return StreamingResponse(chunks(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="knowledge-{kb.id}.zip"',
        "Content-Length": str(size),
        "Cache-Control": "no-store",
    })
