"""Governed dependency expansion and explicit precedence.

Expansion adds the policies a decision family *must* consider even when retrieval does not rank them
(e.g. a limit request must check POL-SVC-005's open-dispute bar). Each expanded document records
whether the link is written in the source ("explicit") or is a policy-owner mapping ("governed").
Expansion supplements genuine retrieval; it never replaces it.

Precedence is explicit configuration verified against the source text. Effective dates never decide
a conflict on their own. A conflict listed in `unresolved_conflicts` -- or a precedence rule whose basis
quote can no longer be found in the (authoritative) source -- is an unresolved conflict; the rules then
refer instead of deciding whenever the conflict is material for the customer."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from app.retrieval.corpus import Corpus


@dataclass(frozen=True)
class ExpandedDocument:
    document_id: str
    basis: str
    kind: str  # explicit | governed | primary
    available: bool  # present AND authoritative in the current corpus
    version: str | None


@dataclass(frozen=True)
class PrecedenceRule:
    rule_id: str
    topic: str
    prevailing_doc: str
    prevailing_lines: tuple[int, int]
    prevailing_value: str
    superseded_doc: str
    superseded_lines: tuple[int, int]
    superseded_value: str
    basis_doc: str
    basis_lines: tuple[int, int]
    basis_quote: str
    note: str
    affects: str | None = None  # rule id whose outcome depends on this conflict


class Governance:
    def __init__(self, path: Path, corpus: Corpus) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.version: str = raw.get("governance_version", "unknown")
        self.corpus = corpus
        self._deps: dict = raw.get("dependencies", {})
        self.precedence: list[PrecedenceRule] = [
            PrecedenceRule(
                rule_id=p["id"], topic=p["topic"],
                prevailing_doc=p["prevailing"]["document_id"],
                prevailing_lines=(p["prevailing"]["line_start"], p["prevailing"]["line_end"]),
                prevailing_value=p["prevailing"]["value"],
                superseded_doc=p["superseded"]["document_id"],
                superseded_lines=(p["superseded"]["line_start"], p["superseded"]["line_end"]),
                superseded_value=p["superseded"]["value"],
                basis_doc=p["basis"]["document_id"],
                basis_lines=(p["basis"]["line_start"], p["basis"]["line_end"]),
                basis_quote=p["basis"]["quote"], note=p.get("note", ""), affects=p.get("affects"),
            )
            for p in raw.get("precedence", [])
        ]
        self.unresolved_conflicts: list[dict] = list(raw.get("unresolved_conflicts", []))
        self.precedence_problems: dict[str, str] = {p.rule_id: prob for p in self.precedence
                                                    if (prob := self._verify_precedence(p))}

    @property
    def families(self) -> list[str]:
        return list(self._deps)

    def expand(self, family: str) -> list[ExpandedDocument]:
        spec = self._deps.get(family, {})
        out = []
        for doc_id in spec.get("mandatory", []):
            basis = spec.get("basis", {}).get(doc_id, "")
            kind = "explicit" if basis.startswith("explicit") else ("governed" if basis.startswith("governed")
                                                                    else "primary")
            doc = self.corpus.get(doc_id)
            out.append(ExpandedDocument(doc_id, basis, kind, bool(doc and doc.is_authoritative),
                                        doc.version if doc else None))
        return out

    def missing_mandatory(self, family: str) -> list[str]:
        return [d.document_id for d in self.expand(family) if not d.available]

    def precedence_for(self, superseded_doc: str) -> PrecedenceRule | None:
        return next((p for p in self.precedence if p.superseded_doc == superseded_doc), None)

    def unresolved_for(self, documents: set[str]) -> list[dict]:
        """Configured unresolved conflicts touching `documents`, plus every precedence rule that failed
        verification (its conflict is then unresolved)."""
        out = [c for c in self.unresolved_conflicts if set(c.get("documents", [])) & documents]
        for p in self.precedence:
            problem = self.precedence_problems.get(p.rule_id)
            if problem and {p.prevailing_doc, p.superseded_doc} & documents:
                out.append({"id": p.rule_id, "topic": p.topic, "documents": [p.prevailing_doc, p.superseded_doc],
                            "affects": p.affects, "reason": f"precedence unverified: {problem}"})
        return out

    def _verify_precedence(self, p: PrecedenceRule) -> str | None:
        doc = self.corpus.get(p.basis_doc)
        if doc is None or not doc.is_authoritative:
            return f"basis document {p.basis_doc} missing or not authoritative"
        try:
            text = doc.line_text(*p.basis_lines)
        except ValueError:
            return "basis lines out of range"
        if p.basis_quote not in text:
            return f"basis quote not found in {p.basis_doc} L{p.basis_lines[0]}-{p.basis_lines[1]}"
        return None

    def verify(self) -> list[str]:
        """Drift check: every referenced document exists and each precedence basis quote is still
        present at the stated lines."""
        problems = []
        for family, spec in self._deps.items():
            for doc_id in spec.get("mandatory", []):
                if self.corpus.get(doc_id) is None:
                    problems.append(f"dependency {family}: unknown document {doc_id}")
        problems += [f"{rule_id}: {problem}" for rule_id, problem in self.precedence_problems.items()]
        return problems
