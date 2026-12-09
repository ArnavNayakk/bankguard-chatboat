"""Versioned policy parameters with policy-code drift detection.

config/rules_v1.json pins every number the rules use to (document version, line range, exact quote,
value token). verify_drift() re-checks all of them against the CURRENT corpus at startup:
- the document must exist and be authoritative,
- its version must equal the pinned version,
- the quote must occur in the pinned lines,
- the value token must occur in the quote.
A parameter that fails is DRIFTED; `get()` raises ParameterDrifted, and rules treat that as UNKNOWN
(never as a default value). The SVC-006 queue set is also compared with the queues named in the text."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from app.retrieval.corpus import Corpus


class ParameterDrifted(KeyError):
    pass


@dataclass(frozen=True)
class Param:
    key: str
    value: Decimal
    document_id: str
    version: str
    section: str
    line_start: int
    line_end: int
    quote: str
    value_token: str
    status: str = "ok"  # ok | drifted
    problem: str = ""


@dataclass(frozen=True)
class ReasonCodeDef:
    code: str
    text: str
    quote: str


class PolicyParams:
    def __init__(self, rules_file: Path, corpus: Corpus) -> None:
        raw = json.loads(rules_file.read_text(encoding="utf-8"))
        self.rules_version: str = raw["rules_version"]
        self.corpus = corpus
        self._params: dict[str, Param] = {}
        self.problems: list[str] = []
        for key, p in raw["parameters"].items():
            problem = self._check(p["document_id"], p["version"], p["line_start"], p["line_end"], p["quote"],
                                  p["value_token"])
            if problem:
                self.problems.append(f"{key}: {problem}")
            self._params[key] = Param(key=key, value=Decimal(str(p["value"])), document_id=p["document_id"],
                                      version=p["version"], section=p.get("section", ""),
                                      line_start=p["line_start"], line_end=p["line_end"], quote=p["quote"],
                                      value_token=p["value_token"], status="drifted" if problem else "ok",
                                      problem=problem)
        rc = raw["reason_codes"]
        self.reason_doc = rc["document_id"]
        self.reason_lines = (rc["line_start"], rc["line_end"])
        self.reason_codes = {code: ReasonCodeDef(code, d["text"], d["quote"]) for code, d in rc["codes"].items()}
        self.internal_reason_mapping: dict[str, str | None] = rc["internal_reason_mapping"]
        for code, d in self.reason_codes.items():
            problem = self._check(rc["document_id"], rc["version"], rc["line_start"], rc["line_end"], d.quote,
                                  code)
            if problem:
                self.problems.append(f"reason code {code}: {problem}")
        routing = raw["routing"]
        for name, q in routing["queues"].items():
            problem = self._check(routing["document_id"], routing["version"], q["line_start"], q["line_end"],
                                  q["quote"], name)
            if problem:
                self.problems.append(f"queue {name}: {problem}")
        svc = corpus.get(routing["document_id"])
        if svc is not None:
            named = set(re.findall(r"->\s*([A-Z_]+)", "\n".join(svc.lines))) | set(
                re.findall(r"routed to ([A-Z_]+)", "\n".join(svc.lines)))
            if named != set(routing["queues"]):
                self.problems.append(f"queue set drift: policy names {sorted(named)}, config has "
                                     f"{sorted(routing['queues'])}")

    def _check(self, doc_id: str, version: str, start: int, end: int, quote: str, token: str) -> str:
        doc = self.corpus.get(doc_id)
        if doc is None:
            return f"{doc_id} missing from corpus"
        if not doc.is_authoritative:
            return f"{doc_id} is {doc.trust_status}"
        if doc.version != version:
            return f"{doc_id} version {doc.version} != pinned {version}"
        try:
            text = doc.line_text(start, end)
        except ValueError:
            return f"lines {start}-{end} out of range"
        if quote not in text:
            return f"quote not found at L{start}-{end}"
        if token not in quote:
            return f"value token {token!r} not in quote"
        return ""

    @property
    def ok(self) -> bool:
        return not self.problems

    def get(self, key: str) -> Param:
        p = self._params[key]
        if p.status != "ok":
            raise ParameterDrifted(f"{key}: {p.problem}")
        return p

    def value(self, key: str) -> Decimal:
        return self.get(key).value

    def all(self) -> list[Param]:
        return list(self._params.values())

    def code_for(self, internal_reason: str) -> str | None:
        return self.internal_reason_mapping.get(internal_reason)
