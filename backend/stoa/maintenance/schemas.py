from __future__ import annotations

from collections import Counter

from pydantic import BaseModel, Field

# kinds: contradiction | orphan_page | dangling_link | duplicate_node | stale_claim
#        | empty_entity   (report-only: a Node with no claims + no edges — a hollow name)
#        | duplicate_type | duplicate_relation   (F3 — the optional vocabulary-consolidation surface)
FindingKind = str


class Finding(BaseModel):
    kind: FindingKind
    target_id: str                 # primary entity id the finding is about (uuid as str)
    detail: str = ""
    related_id: str | None = None  # e.g. the survivor node, or the superseding claim
    # Plain-language PREVIEW context (E7) — clean human strings the UI renders a before→after from,
    # WITHOUT re-parsing `detail` or leaking jargon like "(vector-similar)". `subject` is the thing
    # the finding is about (the dup node's name, the newer claim's text, the page/link path); for the
    # actionable kinds `related_label` is the other side of the change (the survivor node's name, the
    # older claim being superseded). Both default "" so every existing Finding stays valid + additive.
    subject: str = ""
    related_label: str = ""


class LintReport(BaseModel):
    findings: list[Finding] = Field(default_factory=list)

    def count_by_kind(self) -> dict[str, int]:
        return dict(Counter(f.kind for f in self.findings))


class Resolution(BaseModel):
    finding: Finding
    action: str                    # supersede_claim | delete_page | merge_node | none
    applied: bool = False
    note: str = ""


class PruneResult(BaseModel):
    applied: list[Resolution] = Field(default_factory=list)
    skipped: list[Resolution] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    deleted_page_paths: list[str] = Field(default_factory=list)

    @property
    def deleted_slugs(self) -> list[str]:
        """Entity slugs for the deleted pages (e.g. 'entities/ghost.md' -> 'ghost'),
        for bundle write-through deleted_slugs."""
        return [p.split("/")[-1].removesuffix(".md") for p in self.deleted_page_paths]

    def summary(self) -> dict[str, int]:
        return {"applied": len(self.applied), "skipped": len(self.skipped)}

    def outcomes(self) -> list[dict]:
        """Per-item result (E7): one entry per resolution so the UI shows WHAT happened to each
        finding + WHY, not a bare "applied N, skipped M". `reason` is the human-legible verdict:
          * "applied"         — approved + the mutation actually changed the graph.
          * "report-only"     — an informational kind (action "none"); it can never be applied.
          * "not approved"    — the human's go/no-go said no (skipped by choice).
          * "no change needed"— approved, but the mutation no-op'd at apply time (already resolved).
        Each carries the finding's kind/target_id + subject (for a plain-language line in the UI).
        The `note` set on each Resolution by run_prune is the source of truth for the reason."""
        out: list[dict] = []
        for res in self.applied:
            out.append(self._outcome(res, applied=True, reason=res.note or "applied"))
        for res in self.skipped:
            out.append(self._outcome(res, applied=False, reason=res.note or "not approved"))
        return out

    @staticmethod
    def _outcome(res: "Resolution", *, applied: bool, reason: str) -> dict:
        f = res.finding
        return {"kind": f.kind, "target_id": f.target_id, "applied": applied,
                "reason": reason, "subject": f.subject, "related_label": f.related_label}
