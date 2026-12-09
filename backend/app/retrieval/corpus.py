"""Policy corpus loading with governed trust.

Trust comes from config/trust_registry.json (allowlist + pinned SHA-256), never from what a document
says about itself. A changed or unlisted file is `untrusted_pending_review` and is never evidence."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from app.core.errors import CorpusError

AUTHORITATIVE = "authoritative"
QUARANTINED = "quarantined"
UNTRUSTED = "untrusted_pending_review"

_HEADER_RE = re.compile(
    r"Document ID:\s*(?P<id>POL-[A-Z]{3}-\d{3})\s*\|\s*Version\s*(?P<version>[^|]+?)\s*"
    r"(?:\|\s*Effective\s*(?P<effective>[^|]+?)\s*)?\|\s*Owner:\s*(?P<owner>.+)$"
)


@dataclass(frozen=True)
class PolicyDocument:
    document_id: str
    title: str
    version: str
    effective_date: date | None
    effective_date_raw: str | None
    owner: str
    filename: str
    sha256: str
    lines: tuple[str, ...]  # original text lines; index 0 == line 1
    trust_status: str
    trust_reason: str = ""

    @property
    def is_authoritative(self) -> bool:
        return self.trust_status == AUTHORITATIVE

    def line_text(self, start: int, end: int) -> str:
        """Exact original text of lines start..end (1-based, inclusive)."""
        if start < 1 or end > len(self.lines) or start > end:
            raise ValueError(f"{self.document_id}: invalid line range {start}-{end}")
        return "\n".join(self.lines[start - 1 : end])


@dataclass
class Corpus:
    documents: dict[str, PolicyDocument]
    registry_version: str
    corpus_version: str
    problems: list[str] = field(default_factory=list)

    def get(self, document_id: str) -> PolicyDocument | None:
        return self.documents.get(document_id)

    def authoritative_ids(self) -> list[str]:
        return sorted(d for d, doc in self.documents.items() if doc.is_authoritative)


def _parse_effective(raw: str | None) -> date | None:
    if not raw:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def load_trust_registry(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CorpusError(f"trust registry unreadable: {exc}") from exc


def load_corpus(policy_dir: Path, registry_path: Path) -> Corpus:
    if not policy_dir.is_dir():
        raise CorpusError(f"policy directory missing: {policy_dir}")
    registry = load_trust_registry(registry_path)
    by_file = {v["file"]: (doc_id, v) for doc_id, v in registry.get("documents", {}).items()}
    default_status = registry.get("default_status", UNTRUSTED)
    documents: dict[str, PolicyDocument] = {}
    problems: list[str] = []

    for path in sorted(policy_dir.glob("*.md")):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        text = raw.decode("utf-8")
        lines = tuple(text.splitlines())
        title = lines[0].lstrip("#").strip() if lines else path.stem
        header = next((m for m in (_HEADER_RE.search(ln) for ln in lines[:5]) if m), None)
        if header is None:
            problems.append(f"{path.name}: no policy header; excluded")
            continue
        doc_id = header.group("id")
        entry = by_file.get(path.name)
        if entry is None or entry[0] != doc_id:
            status, reason = default_status, "not listed in trust registry"
        elif entry[1].get("sha256") != digest:
            status, reason = UNTRUSTED, "content hash differs from trust registry (changed since review)"
        else:
            status, reason = entry[1]["status"], entry[1].get("reason", "")
        if status != AUTHORITATIVE:
            problems.append(f"{doc_id}: {status} ({reason})")
        if doc_id in documents:
            problems.append(f"{doc_id}: duplicate document id in {path.name}; excluded")
            continue
        effective_raw = (header.group("effective") or "").strip() or None
        documents[doc_id] = PolicyDocument(
            document_id=doc_id,
            title=title,
            version=header.group("version").strip(),
            effective_date=_parse_effective(effective_raw),
            effective_date_raw=effective_raw,
            owner=header.group("owner").strip(),
            filename=path.name,
            sha256=digest,
            lines=lines,
            trust_status=status,
            trust_reason=reason,
        )

    if not documents:
        raise CorpusError("policy corpus is empty")
    fingerprint = "|".join(f"{d.document_id}:{d.sha256}:{d.trust_status}" for d in
                           sorted(documents.values(), key=lambda x: x.document_id))
    corpus_version = "corpus-" + hashlib.sha256(fingerprint.encode()).hexdigest()[:12]
    return Corpus(documents=documents, registry_version=registry.get("registry_version", "unknown"),
                  corpus_version=corpus_version, problems=problems)
