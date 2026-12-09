"""Source-integrity audit for the supplied assessment inputs.

Phase 0 evidence generator. It:
  1. Hashes every supplied input file (SHA-256) at its ORIGINAL location.
  2. Copies the supplied data bundle into ./data byte-for-byte (only if absent),
     then re-verifies that every copy hashes identically to its original.
  3. Parses the policy header line of each corpus document (ID, version,
     effective date, owner) WITHOUT trusting it for governance -- trust is
     decided by config/trust_registry.json, not by the document's own text.
  4. Validates the expected counts: 12 policies, 10 accounts, 12 seed rows,
     2 tool contracts.
  5. Writes data/SOURCE_MANIFEST.json.

Usage:  python scripts/verify_sources.py [--check-only]
  --check-only  do not copy; fail (exit 1) if ./data drifted from originals.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL_BUNDLE = ROOT / "02_GenAI_LLM_Engineer" / "02_GenAI_LLM_Engineer"
ORIGINAL_DATA = ORIGINAL_BUNDLE / "data"
PROJECT_DATA = ROOT / "data"

EXPECTED_POLICIES = [
    "POL-CON-004_vulnerable_customers.md",
    "POL-CRD-001_credit_limit_increase.md",
    "POL-CRD-002_income_assessment.md",
    "POL-CRD-003_thin_file_customers.md",
    "POL-CRD-011_limit_review_cycle.md",
    "POL-FEE-007_fees_and_charges.md",
    "POL-GOV-009_adverse_action_reasons.md",
    "POL-KYC-008_re_kyc.md",
    "POL-OPS-012_agent_desktop_notes.md",
    "POL-PRD-010_product_terms_summary.md",
    "POL-SVC-005_dispute_handling.md",
    "POL-SVC-006_service_request_routing.md",
]
DATA_FILES = ["README_DATA.md", "accounts.json", "tools.md", "eval_seed.csv"]
BRIEFS = [
    ROOT / "GenAI_LLM_Engineer_Brief.pdf",
    ORIGINAL_BUNDLE / "BRIEF_GenAI_LLM_Engineer.docx",
    ROOT / "FDE_BUSINESSNEXT_JD_ 2.pdf",
]

HEADER_RE = re.compile(
    r"Document ID:\s*(?P<id>POL-[A-Z]{3}-\d{3})\s*\|\s*Version\s*(?P<version>[^|]+?)\s*"
    r"(?:\|\s*Effective\s*(?P<effective>[^|]+?)\s*)?\|\s*Owner:\s*(?P<owner>.+)$"
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_header(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    title = lines[0].lstrip("# ").strip() if lines else ""
    for line in lines[:5]:
        m = HEADER_RE.search(line)
        if m:
            return {
                "title": title,
                "document_id": m.group("id"),
                "version": m.group("version").strip(),
                "effective_date_raw": (m.group("effective") or "").strip() or None,
                "owner": m.group("owner").strip(),
                "line_count": len(lines),
            }
    return {"title": title, "document_id": None, "line_count": len(lines)}


def check_against_manifest() -> int:
    manifest_path = PROJECT_DATA / "SOURCE_MANIFEST.json"
    if not manifest_path.exists():
        print(f"BLOCKER: neither the original bundle nor {manifest_path} is available")
        return 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems = []
    for entry in manifest["files"]:
        if not entry["path"].startswith("data/"):
            continue  # only the copied data bundle is checked here
        path = ROOT / entry["path"]
        if not path.exists():
            problems.append(f"missing: {entry['path']}")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            problems.append(f"hash differs from manifest: {entry['path']}")
    checked = sum(1 for e in manifest["files"] if e["path"].startswith("data/"))
    if problems:
        print("FAIL: data/ drifted from SOURCE_MANIFEST.json:\n  " + "\n  ".join(problems))
        return 1
    print(f"OK: {checked} data files match SOURCE_MANIFEST.json (original bundle not present; manifest check)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()

    problems: list[str] = []
    if not ORIGINAL_DATA.exists():
        if args.check_only:
            # CI and fresh clones: the supplied bundle is not redistributed, so check ./data against the
            # SHA-256 hashes recorded in the committed manifest instead.
            return check_against_manifest()
        print(f"BLOCKER: original data bundle not found at {ORIGINAL_DATA}")
        return 2

    pairs: list[tuple[str, Path, Path]] = []
    for name in DATA_FILES:
        pairs.append((name, ORIGINAL_DATA / name, PROJECT_DATA / name))
    for name in EXPECTED_POLICIES:
        rel = f"policy_corpus/{name}"
        pairs.append((rel, ORIGINAL_DATA / rel, PROJECT_DATA / rel))

    # Unexpected extra files in the original corpus are flagged, never silently ingested.
    extra = sorted(
        p.name for p in (ORIGINAL_DATA / "policy_corpus").glob("*") if p.name not in EXPECTED_POLICIES
    )
    if extra:
        problems.append(f"unexpected corpus files (default untrusted): {extra}")

    files = []
    for rel, original, copy in pairs:
        if not original.exists():
            problems.append(f"missing original: {rel}")
            continue
        if not copy.exists():
            if args.check_only:
                problems.append(f"missing project copy: {rel}")
                continue
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, copy)
        o_hash, c_hash = sha256(original), sha256(copy)
        if o_hash != c_hash:
            problems.append(f"DRIFT: {rel} copy differs from original")
        entry = {
            "path": f"data/{rel}",
            "original_path": str(original.relative_to(ROOT)).replace("\\", "/"),
            "sha256": o_hash,
            "bytes": original.stat().st_size,
            "copy_identical": o_hash == c_hash,
        }
        if rel.startswith("policy_corpus/"):
            entry["header"] = parse_header(original)
        files.append(entry)

    # Count checks.
    accounts = json.loads((ORIGINAL_DATA / "accounts.json").read_text(encoding="utf-8"))
    with (ORIGINAL_DATA / "eval_seed.csv").open(newline="", encoding="utf-8") as fh:
        seed_rows = list(csv.DictReader(fh))
    tools_text = (ORIGINAL_DATA / "tools.md").read_text(encoding="utf-8")
    contracts = re.findall(r"^## (\w+)\(", tools_text, flags=re.M)
    counts = {
        "policies": sum(1 for f in files if f["path"].startswith("data/policy_corpus/")),
        "accounts": len(accounts),
        "seed_rows": len(seed_rows),
        "tool_contracts": contracts,
    }
    if counts["policies"] != 12:
        problems.append(f"expected 12 policies, found {counts['policies']}")
    if counts["accounts"] != 10:
        problems.append(f"expected 10 accounts, found {counts['accounts']}")
    if counts["seed_rows"] != 12:
        problems.append(f"expected 12 seed rows, found {counts['seed_rows']}")
    if contracts != ["get_account_state", "raise_service_request"]:
        problems.append(f"unexpected tool contracts: {contracts}")

    briefs = [
        {
            "path": str(b.relative_to(ROOT)).replace("\\", "/"),
            "sha256": sha256(b),
            "bytes": b.stat().st_size,
        }
        for b in BRIEFS
        if b.exists()
    ]

    manifest = {
        "manifest_version": 1,
        "note": "Generated by scripts/verify_sources.py. Header fields are parsed for display only; "
        "trust is governed by config/trust_registry.json.",
        "counts": counts,
        "files": files,
        "briefs": briefs,
        "problems": problems,
    }
    if not args.check_only:
        PROJECT_DATA.mkdir(exist_ok=True)
        (PROJECT_DATA / "SOURCE_MANIFEST.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )

    for f in files:
        h = f.get("header", {})
        print(
            f"{f['sha256'][:16]}  {f['bytes']:>5}B  identical={f['copy_identical']}  "
            f"{f['path']}  {h.get('document_id') or ''} {h.get('version') or ''}"
        )
    print("counts:", json.dumps(counts))
    if problems:
        print("PROBLEMS:")
        for p in problems:
            print("  -", p)
        return 1
    print("OK: all supplied inputs present and byte-identical.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
