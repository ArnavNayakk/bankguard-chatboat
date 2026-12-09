"""Read-only policy library views for the admin Policy Explorer: trust status, chunks, pinned rule
parameters, governed dependencies, precedence and conflicts. Quarantined / untrusted documents are listed
(so reviewers can see them) but clearly labelled as never usable as evidence."""

from __future__ import annotations

from typing import Any

from app.core.errors import NotFound
from app.policies.params import PolicyParams
from app.retrieval.chunker import Chunk
from app.retrieval.corpus import Corpus
from app.retrieval.governance import Governance

EVIDENCE_NOTE = {True: "authoritative: may be cited as evidence",
                 False: "NOT authoritative: never retrieved for answers and never citable as evidence"}


class PolicyService:
    def __init__(self, corpus: Corpus, governance: Governance, params: PolicyParams, chunks: list[Chunk]) -> None:
        self.corpus = corpus
        self.governance = governance
        self.params = params
        self.chunks = chunks

    def _families(self, doc_id: str) -> list[dict[str, str]]:
        out = []
        for family in self.governance.families:
            for dep in self.governance.expand(family):
                if dep.document_id == doc_id:
                    out.append({"family": family, "kind": dep.kind, "basis": dep.basis})
        return out

    def _precedence(self, doc_id: str) -> list[dict[str, Any]]:
        return [{"id": p.rule_id, "topic": p.topic, "prevailing": p.prevailing_doc,
                 "prevailing_value": p.prevailing_value, "superseded": p.superseded_doc,
                 "superseded_value": p.superseded_value, "affects": p.affects,
                 "verified": p.rule_id not in self.governance.precedence_problems,
                 "problem": self.governance.precedence_problems.get(p.rule_id)}
                for p in self.governance.precedence if doc_id in (p.prevailing_doc, p.superseded_doc)]

    def list(self) -> dict[str, Any]:
        docs = []
        for doc_id, d in sorted(self.corpus.documents.items()):
            docs.append({
                "document_id": doc_id, "title": d.title, "version": d.version,
                "effective_date": d.effective_date.isoformat() if d.effective_date else d.effective_date_raw,
                "owner": d.owner, "trust_status": d.trust_status, "trust_reason": d.trust_reason,
                "authoritative": d.is_authoritative, "evidence_note": EVIDENCE_NOTE[d.is_authoritative],
                "lines": len(d.lines), "chunks": sum(c.document_id == doc_id for c in self.chunks),
                "pinned_parameters": sum(p.document_id == doc_id for p in self.params.all()),
                "dependency_families": [f["family"] for f in self._families(doc_id)],
                "has_precedence_rule": bool(self._precedence(doc_id)),
            })
        return {"registry_version": self.corpus.registry_version, "corpus_version": self.corpus.corpus_version,
                "governance_version": self.governance.version, "problems": self.corpus.problems, "documents": docs}

    def detail(self, doc_id: str) -> dict[str, Any]:
        d = self.corpus.get(doc_id)
        if d is None:
            raise NotFound("policy not found")
        return {
            "document_id": doc_id, "title": d.title, "version": d.version,
            "effective_date": d.effective_date.isoformat() if d.effective_date else d.effective_date_raw,
            "owner": d.owner, "filename": d.filename, "trust_status": d.trust_status, "trust_reason": d.trust_reason,
            "authoritative": d.is_authoritative, "evidence_note": EVIDENCE_NOTE[d.is_authoritative],
            "lines": [{"n": i, "text": t} for i, t in enumerate(d.lines, start=1)],
            "chunks": [{"chunk_id": c.chunk_id, "section": c.section, "line_start": c.line_start,
                        "line_end": c.line_end} for c in self.chunks if c.document_id == doc_id],
            "parameters": [{"key": p.key, "value": str(p.value), "lines": [p.line_start, p.line_end],
                            "quote": p.quote, "status": p.status, "problem": p.problem or None}
                           for p in self.params.all() if p.document_id == doc_id],
            "dependencies": self._families(doc_id),
            "precedence": self._precedence(doc_id),
            "unresolved_conflicts": self.governance.unresolved_for({doc_id}),
        }

    def governance_view(self) -> dict[str, Any]:
        return {
            "governance_version": self.governance.version,
            "families": {f: [{"document_id": d.document_id, "kind": d.kind, "basis": d.basis,
                              "available": d.available} for d in self.governance.expand(f)]
                         for f in self.governance.families},
            "precedence": [r for p in self.governance.precedence for r in self._precedence(p.superseded_doc)
                           if r["id"] == p.rule_id],
            "unresolved_conflicts": self.governance.unresolved_for(set(self.corpus.documents)),
            "problems": self.governance.verify(),
        }
