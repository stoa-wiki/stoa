from stoa.cli import build_parser


def test_ask_accepts_multiple_brains_and_fileback():
    p = build_parser()
    ns = p.parse_args(["ask", "B1", "what happened?", "--also-brain", "B2",
                       "--also-brain", "B3", "--file-back", "--title", "Summary"])
    assert ns.command == "ask"
    assert ns.brain_id == "B1"
    assert ns.question == "what happened?"
    assert ns.also_brain == ["B2", "B3"]
    assert ns.file_back is True
    assert ns.title == "Summary"


def test_ask_minimal_args():
    p = build_parser()
    ns = p.parse_args(["ask", "B1", "hello?"])
    assert ns.also_brain == [] and ns.file_back is False


# --- CLI multi-brain citation attribution (mirrors frontend Citations.tsx) --------------

def _cite(n, title, brain_id="", brain_name="", ref="chunk:x"):
    from stoa.retrieval.schemas import Citation
    return Citation(n=n, source_title=title, brain_id=brain_id, brain_name=brain_name, ref=ref)


def test_citations_span_multiple_brains_true_only_for_two_distinct_ids():
    from stoa.cli import _citations_span_multiple_brains
    two = [_cite(1, "a", brain_id="b1", brain_name="Work"),
           _cite(2, "b", brain_id="b2", brain_name="Personal")]
    same = [_cite(1, "a", brain_id="b1"), _cite(2, "b", brain_id="b1")]
    legacy = [_cite(1, "a"), _cite(2, "b")]                    # no brain_id (backward compat)
    assert _citations_span_multiple_brains(two) is True
    assert _citations_span_multiple_brains(same) is False
    assert _citations_span_multiple_brains(legacy) is False


def test_format_citation_line_appends_brain_only_when_multi_brain():
    from stoa.cli import _format_citation_line
    c = _cite(1, "notes.txt", brain_id="b1", brain_name="Work")
    # single-brain / legacy: no brain suffix
    assert _format_citation_line(c, multi_brain=False) == "  [1] notes.txt"
    # multi-brain: brain name appended
    assert _format_citation_line(c, multi_brain=True) == "  [1] notes.txt (Work)"
    # multi-brain but empty name → falls back to the id, never a dangling separator
    c2 = _cite(2, "spec.md", brain_id="b2", brain_name="")
    assert _format_citation_line(c2, multi_brain=True) == "  [2] spec.md (b2)"
    # falls back to ref when source_title empty (existing behavior preserved)
    c3 = _cite(3, "", brain_id="", brain_name="", ref="chunk:z")
    assert _format_citation_line(c3, multi_brain=False) == "  [3] chunk:z"
