import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.ingest.schemas import PageDraft, WritePlan
from stoa.models import Claim, Edge, Node, Source


_WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")


def slugify(name: str) -> str:
    s = name.strip().lower()
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    s = re.sub(r"[\s-]+", "-", s)
    return s.strip("-")


def extract_wikilink_slugs(body: str) -> list[str]:
    """Return the unique target slugs referenced by [[wikilinks]] in a page body,
    in first-seen order. Used to materialize the PageLink graph for backlink/orphan analysis."""
    seen: list[str] = []
    for raw in _WIKILINK_RE.findall(body):
        slug = slugify(raw)
        if slug and slug not in seen:
            seen.append(slug)
    return seen


def render_pages(plan: WritePlan) -> list[PageDraft]:
    """Stage 7: turn a write plan into markdown entity pages with claims + wikilinks."""
    pages: list[PageDraft] = []
    claims_by_entity: dict[str, list[str]] = {}
    for c in plan.claims:
        claims_by_entity.setdefault(c.entity_name, []).append(c.text)
    edges_by_source: dict[str, list[tuple[str, str]]] = {}
    for e in plan.edges:
        edges_by_source.setdefault(e.source_name, []).append((e.relation, e.target_name))

    for node in plan.nodes:
        lines = [f"# {node.name}", ""]
        if node.summary:
            lines += [node.summary, ""]
        rels = edges_by_source.get(node.name, [])
        if rels:
            lines.append("## Relationships")
            for relation, target in rels:
                lines.append(f"- {relation} [[{slugify(target)}]]")
            lines.append("")
        claims = claims_by_entity.get(node.name, [])
        if claims:
            lines.append("## Claims")
            for text in claims:
                lines.append(f"- {text}")
            lines.append("")
        pages.append(PageDraft(path=f"entities/{slugify(node.name)}.md",
                               kind="entity", body="\n".join(lines).strip() + "\n"))
    return pages


def render_entity_page_from_db(session: Session, node: Node) -> str:
    """Render an entity page from the node's FULL accumulated state in the graph:
    all currently-active claims + all outgoing relationships. This is what makes the
    wiki compound — re-ingesting a source refreshes the page with everything known."""
    lines = [f"# {node.name}", ""]
    if node.summary:
        lines += [node.summary, ""]

    edges = session.execute(
        select(Edge).where(Edge.src_node_id == node.id)
    ).scalars().all()
    if edges:
        # resolve target names
        target_ids = [e.dst_node_id for e in edges]
        targets = {n.id: n.name for n in session.execute(
            select(Node).where(Node.id.in_(target_ids))
        ).scalars()}
        lines.append("## Relationships")
        # Sort for deterministic output so identical re-ingests don't churn the page body/embedding.
        rendered = sorted(
            (f"- {e.relation} [[{slugify(targets.get(e.dst_node_id, '?'))}]]" for e in edges)
        )
        lines += rendered
        lines.append("")

    claims = session.execute(
        select(Claim).where(Claim.node_id == node.id).where(Claim.status == "active")
        .order_by(Claim.text)
    ).scalars().all()
    if claims:
        lines.append("## Claims")
        for c in claims:
            lines.append(f"- {c.text}")
        lines.append("")

    lines += _render_history(session, node)

    return "\n".join(lines).strip() + "\n"


def _fmt_date(dt) -> str:
    """Render a timestamp as YYYY-MM-DD, or 'unknown' if absent."""
    return dt.date().isoformat() if dt is not None else "unknown"


def _render_history(session: Session, node: Node) -> list[str]:
    """Render a chronological ## History of how this entity's facts evolved: when each claim
    (and outgoing relation) was added and from which source, plus when superseded claims were
    retired. Deterministic: events sort by (timestamp, text) so re-renders don't churn."""
    claims = session.execute(
        select(Claim).where(Claim.node_id == node.id)
    ).scalars().all()
    edges = session.execute(
        select(Edge).where(Edge.src_node_id == node.id)
    ).scalars().all()
    if not claims and not edges:
        return []

    # Resolve source titles once (claims + edges may reference different sources).
    source_ids = {c.source_id for c in claims if c.source_id} | {e.source_id for e in edges if e.source_id}
    titles: dict = {}
    if source_ids:
        titles = {s.id: s.title for s in session.execute(
            select(Source).where(Source.id.in_(source_ids))
        ).scalars()}

    def src_label(source_id) -> str:
        return titles.get(source_id, "unknown source") if source_id else "unknown source"

    # Each event: (sort_ts, sort_text, rendered_line). sort_text breaks timestamp ties.
    events: list[tuple] = []
    for c in claims:
        events.append((c.created_at, c.text,
                       f"- {_fmt_date(c.created_at)} — added claim \"{c.text}\" "
                       f"(from {src_label(c.source_id)})"))
        if c.status == "superseded":
            events.append((c.superseded_at, c.text,
                           f"- {_fmt_date(c.superseded_at)} — superseded claim \"{c.text}\""))
    for e in edges:
        events.append((e.created_at, e.relation,
                       f"- {_fmt_date(e.created_at)} — added relation \"{e.relation}\" "
                       f"(from {src_label(e.source_id)})"))

    # Sort by (timestamp, text). datetime.min (tz-aware) backstops any NULL timestamp so
    # sorting never raises on mixed None/aware values.
    from datetime import datetime, timezone as _tz
    _floor = datetime.min.replace(tzinfo=_tz.utc)
    events.sort(key=lambda ev: (ev[0] or _floor, ev[1]))

    return ["## History", *[line for _, _, line in events], ""]
