"""Architecture boundaries that the design relies on, enforced statically."""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def _sources(sub: str = "") -> dict[Path, str]:
    root = APP / sub if sub else APP
    return {p: p.read_text(encoding="utf-8") for p in root.rglob("*.py")}


def _code_references_accounts(src: str) -> bool:
    """True if non-docstring code contains an 'accounts.json' literal or reads `.accounts_file`."""
    tree = ast.parse(src)
    docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                  if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
                  and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) and "accounts.json" in node.value
                and id(node) not in docstrings):
            return True
        if isinstance(node, ast.Attribute) and node.attr == "accounts_file":
            return True
    return False


def test_only_account_repository_reads_accounts_file():
    # config.py defines the path; container.py passes it to AccountRepository (the only reader).
    allowed = {"accounts.py", "config.py", "container.py"}
    offenders = [p.name for p, src in _sources().items()
                 if p.name not in allowed and _code_references_accounts(src)]
    assert offenders == [], offenders


def test_agent_layer_never_imports_account_repository():
    for path, src in _sources("agent").items():
        assert "repositories.accounts" not in src, path
        assert "AccountRepository" not in src, path


def test_runtime_never_reads_evaluation_data():
    """Evaluation questions / expected answers must not leak into runtime prompts, indexes or logic."""
    pattern = re.compile(r"eval_seed|eval_extended|expected_behaviour")
    for path, src in _sources().items():
        if "evaluation" in path.parts:
            continue
        assert not pattern.search(src), f"runtime module references evaluation data: {path}"
