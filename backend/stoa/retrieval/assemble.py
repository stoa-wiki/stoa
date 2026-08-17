from stoa.retrieval.schemas import Citation, ContextBlock, GraphContextNode, SeedHit
from stoa.tokens import count_tokens


def assemble_context(seeds: list[SeedHit], graph_nodes: list[GraphContextNode],
                     *, budget_tokens: int = 8000, model_id: str | None = None,
                     brain_names: dict[str, str] | None = None) -> ContextBlock:
    """Stage 4: build a numbered, citation-tagged context block within a TOKEN budget.

    Seeds become numbered citations [1], [2], ...; graph nodes are appended as a structured
    'Knowledge graph' section. Deduplicates identical seed text. Stops adding once the budget would
    be exceeded. Sized in tokens (via stoa.tokens, model-aware for the chat model) — the previous
    char budget silently truncated ~2 of the 8 seeds.

    Each citation also carries its seed's brain_id (stable key) and, when `brain_names` maps that
    id, the brain's display name — so a multi-brain answer attributes each citation unambiguously.
    Neither field is written into the assembled text; they cannot affect ranking or the answer."""
    lines: list[str] = []
    citations: list[Citation] = []
    used = 0
    seen_text: set[str] = set()

    if seeds:
        header = "Sources:"
        lines.append(header)
        used += count_tokens(header, model_id)
        for hit in seeds:
            norm = hit.text.strip()
            if norm in seen_text:
                continue
            n = len(citations) + 1
            entry = f"[{n}] {norm} ({hit.source_title or hit.kind})"
            cost = count_tokens(entry, model_id)   # count once, reuse for check + accumulate
            if used + cost > budget_tokens:
                break
            seen_text.add(norm)
            lines.append(entry)
            citations.append(Citation(n=n, source_title=hit.source_title,
                                       brain_id=hit.brain_id,
                                       brain_name=(brain_names or {}).get(hit.brain_id, ""),
                                       ref=f"{hit.kind}:{hit.ref_id}"))
            used += cost

    if graph_nodes:
        header = "\nKnowledge graph:"
        header_cost = count_tokens(header, model_id)
        if used + header_cost <= budget_tokens:
            lines.append(header)
            used += header_cost
            for gn in graph_nodes:
                parts = [f"- {gn.name}"]
                if gn.type:
                    parts.append(f"({gn.type})")
                if gn.summary:
                    parts.append(f": {gn.summary}")
                entry = " ".join(parts)
                for rel in gn.relations:
                    entry += f"\n    rel: {rel}"
                for claim in gn.claims:
                    entry += f"\n    claim: {claim}"
                cost = count_tokens(entry, model_id)
                if used + cost > budget_tokens:
                    break
                lines.append(entry)
                used += cost

    return ContextBlock(text="\n".join(lines), citations=citations)
