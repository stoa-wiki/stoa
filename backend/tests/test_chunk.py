from stoa.ingest.chunk import chunk_markdown, section_breadcrumb_for


def test_section_breadcrumb_for_tracks_heading_trail():
    # Headings before the unit's first line form the breadcrumb, most-shallow first.
    md_lines = ["# Top", "", "## Sub", "", "para under sub"]
    assert section_breadcrumb_for(md_lines, target_line=4) == "Top ▸ Sub"
    assert section_breadcrumb_for(md_lines, target_line=0) == ""  # heading line itself → no crumb yet


def test_chunk_markdown_attaches_section(monkeypatch):
    # force a single chunk so we just assert the crumb.
    md = "# Title\n\n## Section A\n\nAlpha paragraph.\n\n## Section B\n\nBeta paragraph."
    chunks = chunk_markdown(md, target_tokens=10_000, overlap_tokens=0, model_id=None)
    assert chunks, "expected at least one chunk"
    # the first chunk starts under Title/Section A
    assert "Title" in chunks[0].section


def test_chunk_markdown_section_reflects_heading_per_chunk():
    # Two sections with bodies large enough that each lands in its own chunk at a small target.
    para_a = "Alpha " * 80   # ~long paragraph under Section A
    para_b = "Beta " * 80    # ~long paragraph under Section B
    md = f"# Doc\n\n## Section A\n\n{para_a.strip()}\n\n## Section B\n\n{para_b.strip()}"
    chunks = chunk_markdown(md, target_tokens=60, overlap_tokens=0, model_id=None)
    assert len(chunks) >= 2, f"expected a split, got {len(chunks)} chunk(s)"
    # the chunk containing the Alpha body is under Section A; the Beta body under Section B
    alpha_chunk = next(c for c in chunks if "Alpha" in c.text)
    beta_chunk = next(c for c in chunks if "Beta" in c.text)
    assert "Section A" in alpha_chunk.section
    assert "Section B" in beta_chunk.section
    assert "Doc" in alpha_chunk.section and "Doc" in beta_chunk.section
