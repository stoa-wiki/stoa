from stoa.ingest.schemas import ChunkText
from stoa.tokens import count_tokens


def _is_md_heading(text: str) -> bool:
    """True if `text` begins with a valid ATX markdown heading marker (1-6 '#' then space/tab)."""
    if not text.startswith("#"):
        return False
    hashes = len(text) - len(text.lstrip("#"))
    return 1 <= hashes <= 6 and text[hashes:hashes + 1] in (" ", "\t")


def section_breadcrumb_for(lines: list[str], target_line: int) -> str:
    """The markdown heading trail in effect at `lines[target_line]`: the most-recent heading at
    each depth seen strictly before target_line, shallowest first, joined by ' ▸ '. A heading line
    itself yields the trail above it (its own text isn't a crumb until the body under it)."""
    trail: dict[int, str] = {}
    for i in range(target_line):
        line = lines[i]
        if _is_md_heading(line):
            hashes = len(line) - len(line.lstrip("#"))
            title = line[hashes:].strip()
            # a new heading at depth d clears any deeper headings
            for d in [k for k in trail if k > hashes]:
                del trail[d]
            trail[hashes] = title
    return " ▸ ".join(trail[d] for d in sorted(trail))


def chunk_markdown(markdown: str, *, target_tokens: int = 512, overlap_tokens: int = 64,
                   model_id: str | None = None) -> list[ChunkText]:
    """Token-aware, paragraph-greedy chunker for embedding/retrieval units.

    - Greedy: accumulate whole paragraphs until adding the next would exceed `target_tokens`
      (counted via stoa.tokens for the brain's embedder), then flush. A paragraph is never split
      in the common case (coherent units embed/retrieve better; stoa's extractor rejoins the whole
      doc, so chunk boundaries never touch the graph — overlap is free).
    - Overlap: when starting a new chunk, carry the trailing paragraph(s) of the just-flushed chunk
      (up to ~overlap_tokens, whole paragraphs only) so a fact straddling a boundary survives in a
      retrieval unit. A single-paragraph chunk carries that whole paragraph forward (it IS the
      trailing content); a multi-unit chunk never carries its entirety (the most-recent units only).
    - Hard-split fallback: a single paragraph that alone exceeds `target_tokens` is split into
      <= target_tokens pieces (with overlap) so no chunk can blow the embedder's cap. Token-accurate
      via litellm encode/decode; falls back to a proportional char split if encode/decode is
      unavailable for the model.
    - Section: each chunk's `section` field records the markdown heading breadcrumb (e.g.
      "Meeting ▸ Model access") in effect at the first line of that chunk's leading unit.
      Deterministic — no LLM needed; an offline rebuild reproduces identical breadcrumbs.
    """
    lines = markdown.split("\n")
    paragraphs = [p.strip() for p in markdown.split("\n\n") if p.strip()]
    if not paragraphs:
        return []

    def _line_of(paragraph: str) -> int:
        head = paragraph.split("\n", 1)[0]
        for idx, ln in enumerate(lines):
            if ln.strip() == head:
                return idx
        return 0

    # Expand any single paragraph that alone exceeds target into hard-split sub-paragraphs, so the
    # greedy loop below only ever sees units that individually fit. Track the source line for each unit.
    units: list[str] = []
    unit_lines: list[int] = []
    for para in paragraphs:
        start = _line_of(para)
        if count_tokens(para, model_id) > target_tokens:
            for piece in _hard_split(para, target_tokens, overlap_tokens, model_id):
                units.append(piece)
                unit_lines.append(start)
        else:
            units.append(para)
            unit_lines.append(start)

    chunks: list[ChunkText] = []
    buf: list[str] = []          # paragraphs (units) in the current chunk
    buf_first_line: int | None = None

    def _flush():
        if buf:
            # Compute the breadcrumb from the line of the first unit in the buffer.
            # If that line is itself a heading, advance past leading heading units to get the
            # trail that covers the chunk's body content (the heading defines the section for
            # what follows it, not for itself).
            first_line = buf_first_line or 0
            crumb_line = first_line
            for unit in buf:
                unit_head = unit.split("\n", 1)[0].strip()
                if _is_md_heading(unit_head):
                    # This unit IS a heading — advance past it to include it in the trail
                    crumb_line = _line_of(unit) + 1
                    continue
                break
            crumb = section_breadcrumb_for(lines, crumb_line)
            chunks.append(ChunkText(text="\n\n".join(buf), ordinal=len(chunks), section=crumb))

    for unit, uline in zip(units, unit_lines):
        candidate = buf + [unit]
        if buf and count_tokens("\n\n".join(candidate), model_id) > target_tokens:
            _flush()
            # seed the next chunk with trailing-unit overlap from the just-flushed chunk
            buf = _overlap_tail(buf, overlap_tokens, model_id)
            buf.append(unit)
            buf_first_line = uline
        else:
            if not buf:
                buf_first_line = uline
            buf = candidate
    _flush()
    return chunks


def _overlap_tail(units: list[str], overlap_tokens: int, model_id: str | None) -> list[str]:
    """The trailing whole units of `units` whose combined size is <= overlap_tokens (most-recent
    first, then restored to document order). So a fact straddling a boundary survives in the next
    retrieval unit. Empty when overlap_tokens<=0 or there are no units.

    Termination/bounding note: the CALLER's `for unit in units` loop is a bounded iteration over a
    fixed list and always advances by one unit, so carrying overlap forward can never loop. We only
    avoid carrying an ENTIRE MULTI-unit chunk forward (which would stop chunks from shrinking); a
    single-unit chunk's lone paragraph IS the legitimate overlap and is carried as-is."""
    if overlap_tokens <= 0 or not units:
        return []
    tail: list[str] = []
    total = 0
    for u in reversed(units):
        t = count_tokens(u, model_id)
        # Bound the overlap by overlap_tokens: never force-carry an over-budget unit. A near-
        # target hard-split unit (or any unit larger than the overlap budget) must NOT be carried
        # forward, or the next chunk would pack ~target + that unit and blow the embedder cap. A
        # small trailing paragraph that fits the budget IS carried (a fact at the boundary survives).
        if total + t > overlap_tokens:
            break
        tail.append(u)
        total += t
        if total >= overlap_tokens:
            break
    tail.reverse()
    # don't carry an entire MULTI-unit chunk forward; a single-unit chunk carries its one paragraph.
    if len(units) > 1 and len(tail) == len(units):
        tail = tail[1:]
    return tail


def _hard_split(paragraph: str, target_tokens: int, overlap_tokens: int,
                model_id: str | None) -> list[str]:
    """Split one over-target paragraph into <= target_tokens pieces with overlap. Token-accurate
    via litellm encode/decode; proportional char split as the fail-open fallback."""
    step = max(1, target_tokens - max(0, overlap_tokens))
    try:
        import litellm
        ids = litellm.encode(model=model_id, text=paragraph) if model_id else None
        if ids:
            pieces = []
            i = 0
            while i < len(ids):
                window = ids[i:i + target_tokens]
                pieces.append(litellm.decode(model=model_id, tokens=window))
                i += step
            return [p.strip() for p in pieces if p.strip()]
    except Exception:   # noqa: BLE001 — fail open to a char split
        pass
    # char fallback: ~4 chars/token
    target_chars = target_tokens * 4
    step_chars = max(1, step * 4)
    pieces = [paragraph[i:i + target_chars] for i in range(0, len(paragraph), step_chars)]
    return [p.strip() for p in pieces if p.strip()]
