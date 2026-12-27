"""Pure, shared chunk planning for previews and the indexing worker."""
import re
from typing import Literal

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import BaseModel, Field, model_validator


class ChunkConfig(BaseModel):
    strategy: Literal["auto", "qa", "heading", "paragraph", "recursive", "separator"] = "auto"
    chunk_size: int = Field(800, ge=100, le=4000)
    chunk_overlap: int = Field(100, ge=0, le=1000)
    keep_parent_heading: bool = True
    separator: str = Field("---", max_length=80)

    @model_validator(mode="after")
    def check(self):
        if self.chunk_overlap > self.chunk_size // 2:
            raise ValueError("重叠长度不能超过切片长度的一半")
        if self.strategy == "separator" and not self.separator.strip():
            raise ValueError("请指定分隔符")
        return self


class RetrievalConfig(BaseModel):
    limit: int = Field(5, ge=1, le=20)
    threshold: float = Field(0.25, ge=0, le=1)


def sections(text, recognize_questions=True):
    path, body = [], []
    fence = None
    for line in text.splitlines():
        marker = re.match(r"^ {0,3}(\x60{3,}|~{3,})", line)
        if fence:
            if marker and marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = None
        elif marker:
            fence = marker[1]
        else:
            heading = re.match(r"^ {0,3}(#{1,6})\s+(.+)", line)
            question = re.match(r"^\s*(?:[Qq]|问)\s*[:：]\s*(.+)", line)
            if heading or (recognize_questions and question):
                if body or path:
                    yield path, "\n".join(body).strip()
                level, title = (len(heading[1]), heading[2]) if heading else (2, line.strip())
                path = [h for h in path if h[0] < level] + [(level, title.strip())]
                body = []
                continue
        body.append(line)
    yield path, "\n".join(body).strip()


def is_question(title):
    return bool(re.search(r"[?？]|^(?:[Qq]|问)\s*[:：]|^(?:如何|为什么|怎么|什么|是否)", title))


def detect(parsed):
    groups = {}
    for _, parts in parsed:
        for path, body in parts:
            if path and body:
                level, title = path[-1]
                groups.setdefault(level, []).append(is_question(title))
    if any(len(flags) >= 3 and sum(flags) >= .7 * len(flags) for flags in groups.values()):
        return "qa"
    if groups:
        return "heading"
    return "paragraph" if any("\n\n" in parts[0][1] for _, parts in parsed) else "recursive"


def text_blocks(text):
    """Keep blank lines inside fenced code; split paragraphs only outside fences."""
    lines, fence = [], None
    for line in text.splitlines():
        marker = re.match(r"^ {0,3}(\x60{3,}|~{3,})", line)
        if fence:
            if marker and marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = None
        elif marker:
            fence = marker[1]
        elif not line.strip():
            if lines:
                yield "\n".join(lines)
                lines = []
            continue
        lines.append(line)
    if lines:
        yield "\n".join(lines)


def pack(blocks, size):
    current = ""
    for block in blocks:
        if current and len(current) + 2 + len(block) > size:
            yield current
            current = ""
        current = current + "\n\n" + block if current else block
    if current:
        yield current


def split_body(body, size, overlap):
    if len(body) <= size:
        yield body
        return
    for block in pack(text_blocks(body), size):
        rows = block.splitlines()
        if (len(block) > size and len(rows) > 2 and "|" in rows[0]
                and re.fullmatch(r"[\s:|\-]+", rows[1]) and "---" in rows[1]):
            header = "\n".join(rows[:2]) + "\n"
            if len(header) < size // 2:
                for row_group in recursive_split("\n".join(rows[2:]), size - len(header), 0):
                    yield header + row_group
                continue
        yield from recursive_split(block, size, overlap)


def recursive_split(body, size, overlap):
    if len(body) <= size:
        return [body]
    return RecursiveCharacterTextSplitter(
        chunk_size=size, chunk_overlap=min(overlap, size // 2),
        separators=["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""],
        keep_separator="end",
    ).split_text(body)


def plan(pages, config):
    parsed = [(page, list(sections(text, config.strategy != "heading"))) for page, text in pages]
    strategy = detect(parsed) if config.strategy == "auto" else config.strategy
    chunks = []
    for (page, text), (_, parts) in zip(pages, parsed, strict=True):
        if strategy == "separator":
            parts = [([], item.strip()) for item in text.split(config.separator)]
        elif strategy == "paragraph":
            parts = [([], item) for item in pack(text_blocks(text), config.chunk_size)]
        elif strategy == "recursive":
            parts = [([], text.strip())]
        for index, (path, body) in enumerate(parts):
            if not body:
                if not path or (index + 1 < len(parts) and parts[index + 1][0][:len(path)] == path):
                    continue
            titles = [title for _, title in path]
            question = titles[-1] if titles and strategy == "qa" and is_question(titles[-1]) else None
            prefix = "\n\n".join("#" * level + " " + title
                                 for level, title in (path if config.keep_parent_heading else path[-1:]))
            if len(prefix) + 2 > config.chunk_size * .7 and len(path) > 1:
                prefix = "#" * path[-1][0] + " " + titles[-1]
            if len(prefix) + 2 > config.chunk_size * .7:
                body = (prefix + "\n\n" + body).strip()
                prefix = ""
            budget = config.chunk_size - len(prefix) - 2 if prefix else config.chunk_size
            split = recursive_split if strategy == "recursive" else split_body
            for piece in split(body, budget, config.chunk_overlap):
                if len(chunks) >= 50000:
                    raise ValueError("切片过多，请增大切片长度或拆分文件")
                chunks.append(dict(position=len(chunks), page=page, heading_path=titles,
                                   question=question, text=(prefix + "\n\n" + piece).strip()))
    if not chunks:
        raise ValueError("文件没有可提取的文本")
    return {"strategy": strategy, "chunks": chunks}
