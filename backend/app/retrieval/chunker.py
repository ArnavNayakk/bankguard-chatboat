"""Section-aware Markdown chunking with exact source line spans.

Rules (CHUNKER_VERSION):
- Lines 1-2 (title + 'Document ID' header) are metadata, not chunk content.
- A '## ' heading starts a new chunk; documents without headings become one chunk.
- Tables and bullet lists are never split; a section is only split at blank lines if it exceeds
  MAX_LINES (no current document does).
- line_start/line_end are 1-based line numbers in the original file, so citations can be checked
  against the source byte-for-byte."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from app.retrieval.corpus import PolicyDocument

CHUNKER_VERSION = "md-sections-v1"
MAX_LINES = 40
_HEADING = re.compile(r"^##\s+(.*)$")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    title: str
    version: str
    effective_date: str | None
    owner: str
    section: str
    filename: str
    line_start: int
    line_end: int
    content: str  # exact source lines line_start..line_end
    content_hash: str
    trust_status: str

    @property
    def index_text(self) -> str:
        """Text used for BM25/embeddings: document title + section give retrieval context."""
        prefix = f"{self.title}. {self.section}." if self.section else f"{self.title}."
        return f"{prefix}\n{self.content}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "body"


def _trim(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    while lines and not lines[0][1].strip():
        lines = lines[1:]
    while lines and not lines[-1][1].strip():
        lines = lines[:-1]
    return lines


def _split_long(block: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
    if len(block) <= MAX_LINES:
        return [block]
    parts, current = [], []
    for item in block:
        current.append(item)
        if not item[1].strip() and len(current) >= MAX_LINES // 2:
            parts.append(_trim(current))
            current = []
    if current:
        parts.append(_trim(current))
    return [p for p in parts if p]


def chunk_document(doc: PolicyDocument) -> list[Chunk]:
    numbered = list(enumerate(doc.lines, start=1))[2:]  # skip title + header
    sections: list[tuple[str, list[tuple[int, str]]]] = []
    current_title, current = "", []
    for ln, text in numbered:
        m = _HEADING.match(text)
        if m:
            if _trim(current):
                sections.append((current_title, _trim(current)))
            current_title, current = m.group(1).strip(), [(ln, text)]
        else:
            current.append((ln, text))
    if _trim(current):
        sections.append((current_title, _trim(current)))

    chunks: list[Chunk] = []
    for section_title, block in sections:
        for part in _split_long(block):
            start, end = part[0][0], part[-1][0]
            content = doc.line_text(start, end)
            chunks.append(Chunk(
                chunk_id=f"{doc.document_id}::{_slug(section_title)}::L{start}-{end}",
                document_id=doc.document_id,
                title=doc.title,
                version=doc.version,
                effective_date=doc.effective_date.isoformat() if doc.effective_date else None,
                owner=doc.owner,
                section=section_title,
                filename=doc.filename,
                line_start=start,
                line_end=end,
                content=content,
                content_hash=hashlib.sha256(content.encode()).hexdigest(),
                trust_status=doc.trust_status,
            ))
    return chunks
