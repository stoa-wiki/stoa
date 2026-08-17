"""Render a strictly OKF-v0.2-conformant bundle from a brain's DB state. Pure functions + a
DB assembler + an in-memory zip. Distinct from bundle/okf.py (the Obsidian-native wiki projection):
this module emits relative standard-markdown links + v0.2 provenance frontmatter for OKF-tool interop.

OKF v0.2 §11 conformance: every non-reserved .md has YAML frontmatter with a non-empty `type`;
index.md/log.md follow §8/§9. Links are relative markdown links (the form OKF tooling actually parses)."""
from __future__ import annotations

import io
import re
import uuid
import zipfile
from datetime import datetime

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.bundle import layout
from stoa.ingest.pages import slugify
from stoa.models import Claim, Edge, Event, Node, Page, Source

_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
# Bundle-root filenames the §8/§9 generators own; a non-entity page resolving to one of these is
# relocated under pages/ so it can never shadow the generated index.md/log.md.
_RESERVED = frozenset({"index.md", "log.md"})


def _fm_block(fm: dict) -> str:
    text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{text}\n---"


def render_okf_concept_page(*, node_type: str, node_id: str, title: str, description: str,
                            generated_at: str | None,
                            relationships: list[tuple[str, str, str]],
                            claims: list[tuple[str, str | None]],
                            sources: list[tuple[str, str, str]]) -> str:
    """One conformant OKF concept page.
    relationships: (relation, target_title, target_slug), pre-sorted, deterministic.
    claims: (text, source_key | None).
    sources: (key, title, resource) for every cited source — frontmatter `sources` + footnote defs."""
    fm: dict = {"type": node_type or "entity", "title": title, "id": node_id}
    if description:
        fm["description"] = description
    if sources:
        fm["sources"] = [{"id": k, "title": t, "resource": r} for k, t, r in sources]
    generated: dict = {"by": "stoa"}
    if generated_at:
        generated["at"] = generated_at
    fm["generated"] = generated

    lines = [_fm_block(fm), "", f"# {title}", ""]
    if description:
        lines += [description, ""]
    if relationships:
        lines.append("## Relationships")
        for relation, target_title, target_slug in relationships:
            lines.append(f"- {relation} [{target_title}](./{target_slug}.md)")
        lines.append("")
    if claims:
        lines.append("## Claims")
        for text, src_key in claims:
            lines.append(f"- {text}[^{src_key}]" if src_key else f"- {text}")
        lines.append("")
    # Footnote DEFS only for keys that actually appear as claim markers (frontmatter `sources` keeps
    # the full claims+edges provenance union; a source cited only by an edge has no [^key] marker to
    # define). Emit the trailing blank line only when at least one def was written.
    marked = {k for _t, k in claims if k}
    defs = [f"[^{k}]: {t}" for k, t, _r in sources if k in marked]
    if defs:
        lines += [*defs, ""]
    return "\n".join(lines).strip() + "\n"


def render_okf_answer_page(*, kind: str, path: str, body: str,
                           generated_at: str | None) -> tuple[str, str]:
    """Wrap a non-entity page body (e.g. an 'answer') with conformant OKF frontmatter. Returns
    (markdown, title). Body is preserved verbatim (links in freeform bodies are left as-is —
    OKF tolerates broken/absent links)."""
    m = _H1_RE.search(body)
    if m:
        title = m.group(1).strip()
    else:
        stem = path.rsplit("/", 1)[-1]
        if stem.endswith(".md"):
            stem = stem[:-3]
        title = stem.replace("-", " ").replace("_", " ").strip().title() or "Untitled"
    fm: dict = {"type": (kind or "note").capitalize(), "title": title, "generated": {"by": "stoa"}}
    if generated_at:
        fm["generated"]["at"] = generated_at
    return f"{_fm_block(fm)}\n\n{body.strip()}\n", title


def render_okf_index(entries: list[tuple[str, str, str, str]]) -> str:
    """OKF §8 directory listing. entries: (group_heading, title, relative_path, description).
    Sections group concept links under `#` headings; NO frontmatter."""
    groups: dict[str, list[tuple[str, str, str]]] = {}
    order: list[str] = []
    for heading, title, path, desc in entries:
        if heading not in groups:
            groups[heading] = []
            order.append(heading)
        groups[heading].append((title, path, desc))
    lines: list[str] = []
    for heading in order:
        lines += [f"# {heading}", ""]
        for title, path, desc in sorted(groups[heading]):
            lines.append(f"* [{title}]({path}) - {desc}" if desc else f"* [{title}]({path})")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_okf_log(events: list[tuple[str, str, str]]) -> str:
    """OKF §9 update history. events: (YYYY-MM-DD, kind, summary), NEWEST FIRST (caller pre-sorts).
    Groups consecutive same-date events under one `## YYYY-MM-DD` ISO heading."""
    lines = ["# History", ""]
    current: str | None = None
    for date, kind, summary in events:
        if date != current:
            if current is not None:
                lines.append("")   # blank line between successive date sections
            lines += [f"## {date}", ""]
            current = date
        lines.append(f"- [{kind}] {summary}")
    return "\n".join(lines).strip() + "\n"


def _source_key(source_id: uuid.UUID) -> str:
    return f"s-{source_id.hex[:8]}"


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _safe_bundle_key(path: str) -> str:
    """Deterministic, escape-proof bundle key for a non-entity page. Any absolute, traversal,
    backslash, or reserved (index.md/log.md, case-insensitive) form is relocated under pages/<basename>;
    a clean relative path is kept (with a .md suffix ensured).

    Page.path is attacker-influenceable via the bundle import round-trip (the importer sets it
    verbatim), so the OKF export must make the key safe AT THE SOURCE — the returned dict can never
    escape the bundle root or shadow a generated reserved file, and the SAME key feeds both the bundle
    dict and the index link (no dangling link, no silent drop). The zip wrapper's gate stays as
    belt-and-suspenders."""
    original = path or ""
    norm = original.replace("\\", "/")
    parts = norm.split("/")
    basename = next((p for p in reversed(parts) if p not in ("", ".", "..")), "page")
    if not basename.endswith(".md"):
        basename += ".md"
    unsafe = (norm.startswith("/") or ".." in parts or "\\" in original
              or basename.casefold() in _RESERVED)
    if unsafe:
        # §3.1: index.md/log.md are reserved at ANY level, never a concept doc — so when relocating
        # a page literally named that, rename the basename too (index.md -> index-page.md), otherwise
        # pages/index.md would still be a reserved name carrying frontmatter (non-conformant).
        safe_base = basename
        if basename.casefold() in _RESERVED:
            safe_base = f"{basename[:-3]}-page.md"
        return f"pages/{safe_base}"
    # Clean relative path: drop empty/`.` segments so distinct DB paths that extract to the same
    # file (e.g. `./foo.md` and `foo.md`) collapse to ONE key here — the loop then de-collides them.
    clean = "/".join(p for p in parts if p not in ("", "."))
    return clean if clean.endswith(".md") else f"{clean}.md"


def build_okf_bundle(session: Session, brain_id: uuid.UUID) -> dict[str, bytes]:
    """Assemble a conformant OKF v0.2 bundle in memory: {bundle-relative POSIX path: UTF-8 bytes}.
    Pure DB read — never touches storage or the on-disk wiki. All queries are brain-scoped."""
    nodes = list(session.execute(
        select(Node).where(Node.brain_id == brain_id).order_by(Node.name, Node.id)).scalars())
    node_by_id = {n.id: n for n in nodes}
    edges = list(session.execute(select(Edge).where(Edge.brain_id == brain_id)).scalars())
    claims = list(session.execute(select(Claim).where(Claim.brain_id == brain_id)).scalars())
    sources = list(session.execute(select(Source).where(Source.brain_id == brain_id)).scalars())
    source_by_id = {s.id: s for s in sources}
    pages = list(session.execute(
        select(Page).where(Page.brain_id == brain_id).order_by(Page.path)).scalars())
    # newest-first, timestamped events only (a non-ISO 'unknown' heading would break §9)
    events = list(session.execute(
        select(Event).where(Event.brain_id == brain_id, Event.ts.isnot(None))
        .order_by(Event.ts.desc(), Event.id.desc())).scalars())

    edges_by_src: dict[uuid.UUID, list[Edge]] = {}
    for e in edges:
        edges_by_src.setdefault(e.src_node_id, []).append(e)
    active_by_node: dict[uuid.UUID, list[Claim]] = {}
    for c in claims:
        if c.status == "active":
            active_by_node.setdefault(c.node_id, []).append(c)

    bundle: dict[str, bytes] = {}
    index_entries: list[tuple[str, str, str, str]] = []

    for node in nodes:
        slug = slugify(node.name)
        # Sort the node's edges ONCE and reuse for both the relationships render and the source-citation
        # union, so footnote/frontmatter `sources` order is deterministic.
        sorted_edges = sorted(edges_by_src.get(node.id, []),
                              key=lambda e: (e.relation, str(e.dst_node_id)))
        rels = []
        for e in sorted_edges:
            tgt = node_by_id.get(e.dst_node_id)
            if tgt is None:   # dangling edge (target not in this export) — skip, never emit [?](./.md)
                continue
            rels.append((e.relation, tgt.name, slugify(tgt.name)))
        node_claims = sorted(active_by_node.get(node.id, []), key=lambda c: c.text)
        cited: list[uuid.UUID] = []
        for c in node_claims:
            if c.source_id and c.source_id not in cited:
                cited.append(c.source_id)
        for e in sorted_edges:
            if e.source_id and e.source_id not in cited:
                cited.append(e.source_id)
        src_entries = [(_source_key(sid), source_by_id[sid].title, source_by_id[sid].title)
                       for sid in cited if sid in source_by_id]
        claim_tuples = [(c.text, _source_key(c.source_id) if c.source_id else None)
                        for c in node_claims]
        ts = [c.created_at for c in node_claims if c.created_at] + \
             [e.created_at for e in sorted_edges if e.created_at]
        page = render_okf_concept_page(
            node_type=node.type, node_id=str(node.id), title=node.name,
            description=node.summary or "", generated_at=_iso(max(ts)) if ts else None,
            relationships=rels, claims=claim_tuples, sources=src_entries)
        path = f"entities/{slug}.md"
        bundle[path] = page.encode("utf-8")
        index_entries.append(("Entities", node.name, path, node.summary or ""))

    # Seed with the generated reserved files so no page can ever clobber them; de-collide any two
    # pages that resolve to the same safe key. The set is CASE-FOLDED so case-variant keys (which
    # collide on case-insensitive filesystems on extraction) are treated as colliding too.
    used_cf: set[str] = {"index.md", "log.md"}   # already lowercase == casefold
    for p in pages:
        if p.kind in layout.DERIVED_PAGE_KINDS:  # "entity" — rendered from the graph above
            continue
        okf_path = _safe_bundle_key(p.path)
        if okf_path.casefold() in used_cf:   # two distinct pages must never clobber each other
            okf_path = f"{okf_path[:-3]}-{p.id.hex[:8]}.md"
        used_cf.add(okf_path.casefold())
        md, title = render_okf_answer_page(kind=p.kind, path=okf_path, body=p.body or "",
                                           generated_at=_iso(p.updated_at))
        bundle[okf_path] = md.encode("utf-8")
        index_entries.append((p.kind.capitalize() + "s", title, okf_path, ""))

    bundle["index.md"] = render_okf_index(index_entries).encode("utf-8")
    bundle["log.md"] = render_okf_log(
        [(e.ts.date().isoformat(), e.kind, e.summary) for e in events]).encode("utf-8")
    return bundle


def export_okf_zip_bytes(session: Session, brain_id: uuid.UUID) -> bytes:
    """Build the conformant OKF bundle and return it as an in-memory zip (entries at bundle root).
    Path-safety gate mirrors export_zip_bytes — reject absolute / `..` / backslash entries even
    though we generate the keys ourselves. In-memory (BytesIO); acceptable for self-host bundle sizes."""
    bundle = build_okf_bundle(session, brain_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(bundle):
            norm = path.replace("\\", "/")
            if not path or "\\" in path or norm.startswith("/") or ".." in norm.split("/"):
                continue
            zf.writestr(path, bundle[path])
    return buf.getvalue()
