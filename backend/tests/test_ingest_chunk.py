from stoa.ingest.chunk import chunk_markdown


def _toks(s, model=None):
    from stoa.tokens import count_tokens
    return count_tokens(s, model)


def test_chunks_are_ordered_and_nonempty():
    text = "\n\n".join(f"Paragraph number {i} with some words." for i in range(10))
    chunks = chunk_markdown(text, target_tokens=20, overlap_tokens=0)
    assert len(chunks) >= 2
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert all(c.text.strip() for c in chunks)


def test_short_text_is_single_chunk():
    chunks = chunk_markdown("just a little text", target_tokens=250, overlap_tokens=0)
    assert len(chunks) == 1
    assert chunks[0].ordinal == 0


def test_oversized_single_paragraph_is_hard_split():
    # NEW behavior (was test_oversized_single_paragraph_stays_one_chunk): a single paragraph far
    # over target is now hard-split into >1 chunk, each bounded by target — so it can't blow the
    # embedder cap. (Old char-era behavior kept it as one oversized chunk.)
    big = "word " * 1000  # one paragraph, no blank lines, far over target
    chunks = chunk_markdown(big, target_tokens=100, overlap_tokens=20)
    assert len(chunks) > 1
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    for c in chunks:
        assert _toks(c.text) <= 100 + 20 + 5   # bounded by target (+overlap, small slack)


def test_empty_input_returns_no_chunks():
    assert chunk_markdown("") == []
    assert chunk_markdown("\n\n   \n\n") == []


def test_greedy_packs_by_tokens_and_flushes():
    paras = "\n\n".join(f"Paragraph number {i} with some filler words here." for i in range(6))
    out = chunk_markdown(paras, target_tokens=30, overlap_tokens=0)
    assert len(out) >= 3
    assert [c.ordinal for c in out] == list(range(len(out)))


def test_paragraph_is_never_split_in_common_case():
    md = "Alpha alpha alpha.\n\nBeta beta beta.\n\nGamma gamma gamma."
    out = chunk_markdown(md, target_tokens=8, overlap_tokens=0)
    joined = "\n\n".join(c.text for c in out)
    for p in ("Alpha alpha alpha.", "Beta beta beta.", "Gamma gamma gamma."):
        assert p in joined


def test_overlap_carries_trailing_paragraph_into_next_chunk():
    p1 = "First paragraph alpha alpha alpha alpha."
    p2 = "Second paragraph beta beta beta beta."
    md = f"{p1}\n\n{p2}"
    out = chunk_markdown(md, target_tokens=12, overlap_tokens=12)
    assert len(out) == 2
    assert p1 in out[0].text
    assert p1 in out[1].text and p2 in out[1].text   # p1 carried as overlap into chunk 2


def test_greedy_chunks_are_bounded_by_target_plus_overlap():
    # target is a SOFT threshold: a flushed chunk = carried overlap + one full unit, so the ceiling
    # is ~target+overlap. Assert it holds for the greedy path (the common case) — this is the
    # "no chunk blows the embedder cap" invariant, and it must not silently regress.
    md = "\n\n".join(f"Paragraph {i} with a handful of filler words to size it." for i in range(12))
    target, overlap = 30, 10
    out = chunk_markdown(md, target_tokens=target, overlap_tokens=overlap)
    assert len(out) >= 3
    for c in out:
        assert _toks(c.text) <= target + overlap + 5   # soft-threshold ceiling (+small slack)


def test_overlap_does_not_carry_entire_multi_unit_chunk():
    # A multi-unit chunk must NOT carry its entirety forward (else chunks never shrink → no
    # progress). Verify: no chunk re-contains every paragraph that its predecessor contained.
    paras = [f"Para {i} here words alpha." for i in range(6)]
    md = "\n\n".join(paras)
    out = chunk_markdown(md, target_tokens=14, overlap_tokens=8)
    assert len(out) >= 2
    assert [c.ordinal for c in out] == list(range(len(out)))

    def _contained(chunk_text):
        return frozenset(p for p in paras if p in chunk_text)

    for earlier, later in zip(out, out[1:]):
        e, l = _contained(earlier.text), _contained(later.text)
        # at least one multi-unit earlier chunk should exist; for any earlier chunk with >1 para,
        # the later chunk must not contain ALL of the earlier's paragraphs (that would be no progress)
        if len(e) > 1:
            assert not e.issubset(l), f"chunk re-contained all of predecessor's paras: {sorted(e)} ⊆ {sorted(l)}"


def test_hard_split_a_single_oversized_paragraph():
    big = "word " * 400
    out = chunk_markdown(big, target_tokens=50, overlap_tokens=10)
    assert len(out) >= 2
    for c in out:
        assert _toks(c.text) <= 50 + 10 + 5
    assert [c.ordinal for c in out] == list(range(len(out)))


def test_deterministic_same_input_same_output():
    md = "Para one here.\n\nPara two here.\n\nPara three here."
    a = chunk_markdown(md, target_tokens=10, overlap_tokens=4)
    b = chunk_markdown(md, target_tokens=10, overlap_tokens=4)
    assert [c.text for c in a] == [c.text for c in b]
