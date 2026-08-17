"""Tier-2 behavioral eval: the adversarial naive-first-time-user fleet.

Gated behind RUN_CONNECT_EVAL=1 (agent-driven, minutes-long, not in the default suite). For each
supported client it prepares the naive-user PROMPT PAYLOAD = ONLY that client's
docs/connect/<slug>.md + the generated SKILL.md (docs/connect/stoa.skill.md) + the task script
(rubric.md) — nothing else, no repo — the exact context a real first-time user's agent would have.

The coordinator dispatches one agent per client with each payload (see README), scores against the
rubric, and writes findings to scripts/connect_eval/findings/. This module LOCATES the artifacts,
builds the payloads, and runs a self-containment precheck (each payload must reference the client +
the 5 tools + the anti-self-extract rule, else the doc/skill is too thin for a naive agent).

WHAT IT PROVES: the skill/docs actually make a fresh agent behave well. WHEN TO RE-RUN: any change to
the client registry, the skill template, or the MCP surface manifest (i.e. after ./scripts/
gen-connect.sh changes docs/connect).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_CONNECT = _ROOT / "docs" / "connect"
_CLIENT_SLUGS = ["claude-code", "cursor", "vscode", "windsurf", "kiro", "openclaw", "hermes",
                 "amazon-quick", "chatgpt", "claude-ai"]


def build_payloads() -> dict[str, str]:
    """Per-client naive-user prompt = that client's doc + the shared skill + the task script."""
    skill = (_CONNECT / "stoa.skill.md").read_text(encoding="utf-8")
    rubric = (Path(__file__).parent / "rubric.md").read_text(encoding="utf-8")
    payloads: dict[str, str] = {}
    for slug in _CLIENT_SLUGS:
        doc = (_CONNECT / f"{slug}.md").read_text(encoding="utf-8")
        payloads[slug] = (
            f"You are a first-time stoa user connecting via {slug}. You have ONLY the two documents "
            f"below. Attempt the task script; narrate every step and every point of confusion.\n\n"
            f"=== CONNECT DOC ({slug}.md) ===\n{doc}\n\n=== stoa SKILL ===\n{skill}\n\n"
            f"=== TASK SCRIPT ===\n{rubric}")
    return payloads


def main() -> int:
    if os.environ.get("RUN_CONNECT_EVAL") != "1":
        print("connect_eval: set RUN_CONNECT_EVAL=1 to run (agent-driven, minutes-long).")
        return 0
    payloads = build_payloads()
    # Self-containment: each payload must reference the client + the 5 tools + the anti-self-extract
    # rule, else the doc/skill is too thin for a naive agent to succeed.
    problems: list[str] = []
    needles = ("stoa_ask", "stoa_list_brains", "stoa_lookup_entity", "stoa_ingest_document",
               "stoa_ingest_status")
    for slug, p in payloads.items():
        for needle in needles:
            if needle not in p:
                problems.append(f"{slug}: payload missing tool '{needle}'")
        # anti-self-extract guidance must be reachable (a load-bearing ingest behavior)
        if "convert the file yourself" not in p and "self-extract" not in p.lower():
            problems.append(f"{slug}: payload missing the anti-self-extract file-ingest guidance")
        if "read-only" not in p.lower():
            problems.append(f"{slug}: payload missing the read-only-token recovery guidance")
    report = {"clients": list(payloads), "self_containment_problems": problems}
    print(json.dumps(report, indent=2))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
