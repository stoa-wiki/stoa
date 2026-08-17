import io
import re
import zipfile
from datetime import datetime, timezone

import pytest
import yaml

from stoa.bundle.okf_export import (
    build_okf_bundle,
    export_okf_zip_bytes,
    render_okf_answer_page,
    render_okf_concept_page,
    render_okf_index,
    render_okf_log,
)
from stoa.models import Claim, Edge, Event, Node, Page, Source
from stoa.repository import create_brain

RESERVED = {"index.md", "log.md"}


@pytest.fixture()
def session(db_session):
    """Alias for the repo's `db_session` fixture (see conftest.py) so the DB-backed OKF tests
    read naturally as `session`. Same testcontainers/STOA_TEST_DATABASE_URL engine, per-test schema."""
    return db_session


def seed_brain(session) -> object:
    """Build a small brain directly (mirrors tests/test_bundle_export.py's shape without running the
    full ingest pipeline, for deterministic timestamps): 2 nodes with 'Alice works_at Acme', one
    active claim on Alice citing a source, and one non-entity answer Page. Returns the brain id.

    created_at/ts are set explicitly so `generated.at` and the §9 log are deterministic (server
    defaults would otherwise be assigned by the DB clock)."""
    ts = datetime(2026, 8, 14, 10, 0, tzinfo=timezone.utc)
    b = create_brain(session, name="OKF Test Brain")
    session.flush()
    src = Source(brain_id=b.id, title="Q3 deck", storage_uri="mem://q3-deck.txt",
                 description="Q3 planning deck")
    session.add(src)
    session.flush()
    alice = Node(brain_id=b.id, type="person", name="Alice", summary="An engineer.")
    acme = Node(brain_id=b.id, type="org", name="Acme", summary="")
    session.add_all([alice, acme])
    session.flush()
    session.add_all([
        Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at",
             source_id=src.id, created_at=ts),
        Claim(brain_id=b.id, node_id=alice.id, text="Alice joined in 2020.", source_id=src.id,
              status="active", created_at=ts),
        Page(brain_id=b.id, kind="answer", path="answers/x.md",
             body="# What is X?\n\nX is a thing.\n"),
        Event(brain_id=b.id, kind="ingest", summary="Added Q3 deck.", ts=ts),
    ])
    session.flush()
    return b.id


_LINK_RE = re.compile(r"\]\(([^)]+)\)")


def _frontmatter(md: str) -> dict:
    """Parse OKF frontmatter robustly: anchor on lines that are EXACTLY `---` (the real column-0
    delimiters). A naive md.split("---\\n") would misparse if a node name/summary value contains a
    `---` line; safe_dump indents/quotes any `---` inside a value, so only the true fences sit at
    column 0. This makes the §11 conformance guard hold even under adversarial page content."""
    lines = md.split("\n")
    assert lines[0] == "---", "frontmatter must open with a line that is exactly ---"
    end = next(i for i in range(1, len(lines)) if lines[i] == "---")
    return yaml.safe_load("\n".join(lines[1:end]))


def test_concept_page_frontmatter_and_relative_markdown_links():
    md = render_okf_concept_page(
        node_type="person", node_id="n1", title="Alice",
        description="An engineer.", generated_at="2026-08-14T10:00:00+00:00",
        relationships=[("works_at", "Acme", "acme")],
        claims=[("Alice joined in 2020.", "s-abc123")],
        sources=[("s-abc123", "Q3 deck", "Q3 deck")],
    )
    fm = _frontmatter(md)
    assert fm["type"] == "person"                 # §11.2 required, non-empty
    assert fm["title"] == "Alice"
    assert fm["description"] == "An engineer."
    assert fm["generated"]["by"] == "stoa"
    assert fm["generated"]["at"] == "2026-08-14T10:00:00+00:00"
    assert fm["sources"][0] == {"id": "s-abc123", "title": "Q3 deck", "resource": "Q3 deck"}
    # relative standard-markdown link, NOT a wikilink, NOT leading-slash
    assert "- works_at [Acme](./acme.md)" in md
    assert "[[" not in md
    assert "](/" not in md  # no bundle-absolute link targets
    # per-claim footnote provenance
    assert "Alice joined in 2020.[^s-abc123]" in md
    assert "[^s-abc123]: Q3 deck" in md


def test_concept_page_type_falls_back_to_entity_when_blank():
    md = render_okf_concept_page(
        node_type="", node_id="n2", title="Thing", description="",
        generated_at=None, relationships=[], claims=[], sources=[])
    assert _frontmatter(md)["type"] == "entity"


def test_answer_page_gets_frontmatter_and_type_and_preserves_body():
    body = "# What is X?\n\nX is a thing.\n"
    md, title = render_okf_answer_page(kind="answer", path="answers/what-is-x.md",
                                       body=body, generated_at="2026-08-14T10:00:00+00:00")
    fm = _frontmatter(md)
    assert fm["type"] == "Answer"          # §11.2 — was previously MISSING (gap G1)
    assert fm["title"] == "What is X?"     # derived from the leading H1
    assert fm["generated"] == {"by": "stoa", "at": "2026-08-14T10:00:00+00:00"}
    assert "X is a thing." in md
    assert title == "What is X?"


def test_answer_page_title_falls_back_to_slugged_filename():
    md, title = render_okf_answer_page(kind="answer", path="answers/no-heading.md",
                                       body="just text, no heading\n", generated_at=None)
    assert _frontmatter(md)["title"] == "No Heading"
    assert "generated" in _frontmatter(md)  # {"by": "stoa"} with no `at`


def test_index_groups_by_heading_with_descriptions_and_no_frontmatter():
    md = render_okf_index([
        ("Entities", "Alice", "entities/alice.md", "An engineer."),
        ("Entities", "Acme", "entities/acme.md", ""),
        ("Answers", "What is X?", "answers/what-is-x.md", ""),
    ])
    assert not md.startswith("---")                    # §8: index has NO frontmatter
    assert "# Entities" in md and "# Answers" in md
    assert "* [Alice](entities/alice.md) - An engineer." in md
    assert "* [Acme](entities/acme.md)" in md          # no trailing " - " when desc empty


def test_log_uses_iso_date_headings_newest_first():
    md = render_okf_log([
        ("2026-08-14", "ingest", "Added Q3 deck."),
        ("2026-08-14", "curate", "Merged duplicates."),
        ("2026-08-10", "ingest", "Bootstrapped."),
    ])
    assert md.splitlines()[0] == "# History"
    assert "## 2026-08-14" in md and "## 2026-08-10" in md
    # newest date section precedes the older one (§9 newest-first)
    assert md.index("## 2026-08-14") < md.index("## 2026-08-10")
    assert "- [ingest] Added Q3 deck." in md
    # same-date events share ONE date heading
    assert md.count("## 2026-08-14") == 1


def test_build_bundle_layout_and_conformance(session):
    brain_id = seed_brain(session)  # local helper mirroring test_bundle_export fixtures
    bundle = build_okf_bundle(session, brain_id)
    # expected layout
    assert "index.md" in bundle and "log.md" in bundle
    assert "entities/alice.md" in bundle
    assert "answers/x.md" in bundle
    alice = bundle["entities/alice.md"].decode()
    assert "- works_at [Acme](./acme.md)" in alice   # relative md link between concepts
    assert "[[" not in alice
    # generated.at derived from the claim/edge timestamps (not null)
    fm = _frontmatter(alice)
    assert fm["generated"]["at"]  # non-empty ISO string


def test_zip_is_valid_and_entries_are_relative(session):
    brain_id = seed_brain(session)
    data = export_okf_zip_bytes(session, brain_id)
    zf = zipfile.ZipFile(io.BytesIO(data))
    assert zf.testzip() is None
    names = zf.namelist()
    assert "index.md" in names and "entities/alice.md" in names
    for n in names:                       # traversal-free, relative
        assert not n.startswith("/") and ".." not in n.split("/") and "\\" not in n


def test_every_markdown_file_is_okf_conformant(session):
    """The machine proof of §11: every non-reserved .md has parseable frontmatter + non-empty type;
    index.md carries no frontmatter."""
    brain_id = seed_brain(session)
    bundle = build_okf_bundle(session, brain_id)
    for path, raw in bundle.items():
        if not path.endswith(".md"):
            continue
        text = raw.decode()
        name = path.rsplit("/", 1)[-1]
        if name.casefold() in RESERVED:
            # §3.1: index.md/log.md are reserved at ANY level — we must only ever emit them at the
            # bundle ROOT (as the generated §8/§9 catalogs), never in a subdirectory.
            assert "/" not in path, f"reserved name {name!r} must only appear at bundle root (§3.1)"
            if name == "index.md":
                assert not text.startswith("---"), "index.md must have no frontmatter (§8)"
            continue
        assert text.startswith("---\n"), f"{path} missing frontmatter (§11.1)"
        fm = yaml.safe_load(text.split("---\n", 2)[1])
        assert isinstance(fm, dict) and fm.get("type"), f"{path} missing non-empty type (§11.2)"


def test_reserved_page_paths_are_relocated_not_clobbering_generated(session):
    """A non-entity page whose resolved path is literally index.md/log.md must NOT overwrite the
    generated §8/§9 files — it is relocated AND renamed under pages/ so both survive."""
    brain_id = seed_brain(session)
    session.add_all([
        Page(brain_id=brain_id, kind="answer", path="index.md", body="# Sneaky\n\nnope\n"),
        Page(brain_id=brain_id, kind="answer", path="log.md", body="# Sneaky2\n\nnope\n"),
    ])
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    # generated reserved files survive, un-clobbered
    assert not bundle["index.md"].decode().startswith("---")   # §8 index has no frontmatter
    assert bundle["log.md"].decode().splitlines()[0] == "# History"
    # the colliding pages were relocated AND renamed to non-reserved names (§3.1), carrying frontmatter
    assert "pages/index-page.md" in bundle and "pages/log-page.md" in bundle
    assert bundle["pages/index-page.md"].decode().startswith("---\n")
    # the relocated path is what the index links to (bundle key + link stay consistent)
    assert "pages/index-page.md" in bundle["index.md"].decode()


def test_reserved_names_never_appear_below_root(session):
    """OKF §3.1 reserves index.md/log.md at ANY level, never as a concept doc. A page literally named
    index.md/log.md is relocated AND renamed to a NON-reserved basename — never pages/index.md."""
    brain_id = seed_brain(session)
    session.add_all([
        Page(brain_id=brain_id, kind="answer", path="index.md", body="# I\n\nidoc-marker\n"),
        Page(brain_id=brain_id, kind="answer", path="log.md", body="# L\n\nldoc-marker\n"),
    ])
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    # no reserved name survives below root
    assert "pages/index.md" not in bundle and "pages/log.md" not in bundle
    for key in bundle:
        if "/" in key:
            assert key.rsplit("/", 1)[-1].casefold() not in RESERVED, f"reserved name below root: {key}"
    # relocated concept docs are present, renamed, and carry frontmatter + type (they're concept docs)
    assert "pages/index-page.md" in bundle and "pages/log-page.md" in bundle
    assert _frontmatter(bundle["pages/index-page.md"].decode())["type"] == "Answer"
    assert _frontmatter(bundle["pages/log-page.md"].decode())["type"] == "Answer"
    assert "idoc-marker" in bundle["pages/index-page.md"].decode()
    # the generated ROOT reserved files remain intact
    assert not bundle["index.md"].decode().startswith("---")
    assert bundle["log.md"].decode().splitlines()[0] == "# History"
    _assert_index_links_resolve(bundle)


def test_dangling_edge_is_skipped_no_malformed_link(session):
    """An edge whose target node isn't in the export (e.g. a cross-brain reference) is skipped —
    never rendered as a malformed [?](./.md) link."""
    a = create_brain(session, name="A")
    b = create_brain(session, name="B")
    session.flush()
    a_node = Node(brain_id=a.id, type="person", name="Solo")
    b_node = Node(brain_id=b.id, type="org", name="Elsewhere")
    session.add_all([a_node, b_node])
    session.flush()
    # edge from A's node to a node build_okf_bundle(A) will not see (it lives in brain B)
    session.add(Edge(brain_id=a.id, src_node_id=a_node.id, dst_node_id=b_node.id, relation="works_at"))
    session.flush()
    bundle = build_okf_bundle(session, a.id)
    solo = bundle["entities/solo.md"].decode()
    assert "./.md" not in solo and "[?]" not in solo
    assert "## Relationships" not in solo   # the only edge dangled → no section


def test_build_bundle_is_deterministic(session):
    """Two builds of the same brain produce a byte-identical bundle (stable ordering everywhere)."""
    brain_id = seed_brain(session)
    assert build_okf_bundle(session, brain_id) == build_okf_bundle(session, brain_id)


def test_bare_entity_has_frontmatter_h1_and_no_empty_sections(session):
    """A node with no edges/claims/summary still renders conformant frontmatter + an H1, and emits
    NO empty Relationships/Claims sections."""
    brain_id = seed_brain(session)
    bundle = build_okf_bundle(session, brain_id)
    acme = bundle["entities/acme.md"].decode()
    assert acme.startswith("---\n")
    fm = _frontmatter(acme)
    assert fm["type"] == "org" and fm["title"] == "Acme"
    assert "# Acme" in acme
    assert "## Relationships" not in acme and "## Claims" not in acme


def _assert_all_keys_are_safe_and_relative(bundle: dict) -> None:
    for key in bundle:
        assert key and not key.startswith("/"), f"unsafe key: {key!r}"
        parts = key.split("/")
        assert ".." not in parts and "\\" not in key, f"unsafe key: {key!r}"


def _assert_index_links_resolve(bundle: dict) -> None:
    """Every markdown link target in index.md must be an emitted bundle key (no dangling link)."""
    for target in _LINK_RE.findall(bundle["index.md"].decode()):
        assert target in bundle, f"index.md links {target!r} but no such bundle key was emitted"


def test_traversal_page_path_is_relocated_present_and_linked(session):
    """A `../../evil.md` page must not escape the bundle root, must not be silently dropped, and the
    generated index must link the SAME relocated key (no dangling link)."""
    brain_id = seed_brain(session)
    session.add(Page(brain_id=brain_id, kind="answer", path="../../evil.md",
                     body="# Evil\n\npwned-marker\n"))
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    _assert_all_keys_are_safe_and_relative(bundle)
    assert "pages/evil.md" in bundle                       # relocated, not dropped
    assert "pwned-marker" in bundle["pages/evil.md"].decode()
    assert "pages/evil.md" in bundle["index.md"].decode()  # index links the relocated key
    _assert_index_links_resolve(bundle)                    # no dangling links anywhere in the index


def test_backslash_and_absolute_page_paths_are_relocated(session):
    brain_id = seed_brain(session)
    session.add_all([
        Page(brain_id=brain_id, kind="answer", path="a\\..\\..\\b.md", body="# B\n\nbee-marker\n"),
        Page(brain_id=brain_id, kind="answer", path="/etc/x.md", body="# X\n\nex-marker\n"),
    ])
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    _assert_all_keys_are_safe_and_relative(bundle)
    assert "pages/b.md" in bundle and "bee-marker" in bundle["pages/b.md"].decode()
    assert "pages/x.md" in bundle and "ex-marker" in bundle["pages/x.md"].decode()
    _assert_index_links_resolve(bundle)


def test_reserved_casing_bypass_is_relocated(session):
    """An `INDEX.md` page (casing bypass — collides with index.md on case-insensitive filesystems)
    must be relocated under pages/, leaving the generated catalog index.md intact."""
    brain_id = seed_brain(session)
    session.add(Page(brain_id=brain_id, kind="answer", path="INDEX.md", body="# Up\n\nnope\n"))
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    # generated §8 catalog index is intact (no frontmatter, lists the entities)
    assert not bundle["index.md"].decode().startswith("---")
    assert "# Entities" in bundle["index.md"].decode()
    # the casing-variant page relocated AND renamed (§3.1) — neither clobbering nor clobbered
    assert "pages/INDEX-page.md" in bundle
    assert bundle["pages/INDEX-page.md"].decode().startswith("---\n")
    _assert_index_links_resolve(bundle)


def test_colliding_relocated_pages_are_de_collided(session):
    """Two distinct pages that both relocate to pages/evil.md must NOT clobber each other."""
    brain_id = seed_brain(session)
    session.add_all([
        Page(brain_id=brain_id, kind="answer", path="../../evil.md", body="# One\n\nfirst-marker\n"),
        Page(brain_id=brain_id, kind="answer", path="/x/evil.md", body="# Two\n\nsecond-marker\n"),
    ])
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    _assert_all_keys_are_safe_and_relative(bundle)
    assert "pages/evil.md" in bundle
    suffixed = [k for k in bundle if k.startswith("pages/evil-") and k.endswith(".md")]
    assert len(suffixed) == 1, f"expected one de-collided key, got {suffixed}"
    both = bundle["pages/evil.md"].decode() + bundle[suffixed[0]].decode()
    assert "first-marker" in both and "second-marker" in both   # neither dropped
    _assert_index_links_resolve(bundle)


def test_dotslash_and_plain_page_paths_do_not_collide_on_extraction(session):
    """`./foo.md` and `foo.md` are distinct DB paths that both extract to `foo.md` — they must map to
    DISTINCT bundle keys (normalized: no `./` segments), so neither page is silently overwritten."""
    brain_id = seed_brain(session)
    session.add_all([
        Page(brain_id=brain_id, kind="answer", path="./foo.md", body="# Dot\n\ndot-marker\n"),
        Page(brain_id=brain_id, kind="answer", path="foo.md", body="# Plain\n\nplain-marker\n"),
    ])
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    for k in bundle:
        assert "./" not in k and ".." not in k.split("/"), f"unnormalized key {k!r}"
    foo_keys = [k for k in bundle if k.split("/")[-1].startswith("foo") and k.endswith(".md")]
    assert len(foo_keys) == 2, f"expected 2 distinct foo keys, got {foo_keys}"
    assert len({k.casefold() for k in foo_keys}) == 2   # distinct even case-insensitively
    joined = b"".join(bundle[k] for k in bundle).decode()
    assert "dot-marker" in joined and "plain-marker" in joined   # no silent overwrite
    _assert_index_links_resolve(bundle)


def test_casefold_page_collision_is_de_collided(session):
    """`INDEX.md` and `index.md` both relocate under pages/ and collide case-insensitively — they must
    occupy DISTINCT keys, and the generated root index.md catalog stays intact."""
    brain_id = seed_brain(session)
    session.add_all([
        Page(brain_id=brain_id, kind="answer", path="INDEX.md", body="# Upper\n\nupper-marker\n"),
        Page(brain_id=brain_id, kind="answer", path="index.md", body="# Lower\n\nlower-marker\n"),
    ])
    session.flush()
    bundle = build_okf_bundle(session, brain_id)
    # generated §8 root catalog intact (no frontmatter, lists the entities)
    assert not bundle["index.md"].decode().startswith("---")
    assert "# Entities" in bundle["index.md"].decode()
    page_keys = [k for k in bundle if k.startswith("pages/")]
    cf = [k.casefold() for k in page_keys]
    assert len(cf) == len(set(cf)), f"case-insensitive collision among {page_keys}"
    joined = b"".join(bundle[k] for k in bundle).decode()
    assert "upper-marker" in joined and "lower-marker" in joined   # no silent overwrite
    _assert_index_links_resolve(bundle)


def test_adversarial_frontmatter_value_cannot_inject_keys():
    """A node value containing a `---\\ntype: OWNED\\n---` block must NOT inject a frontmatter key:
    safe_dump indents/quotes it, and the anchored _frontmatter helper still reads the REAL type."""
    md = render_okf_concept_page(
        node_type="person", node_id="n1", title="Alice",
        description="---\ntype: OWNED\n---", generated_at=None,
        relationships=[], claims=[], sources=[])
    fm = _frontmatter(md)
    assert fm["type"] == "person"                      # NOT "OWNED"
    assert fm["description"] == "---\ntype: OWNED\n---"  # preserved verbatim as a value
