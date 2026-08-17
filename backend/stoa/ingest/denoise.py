from stoa.providers.llm import LLMProvider

_DENOISE_PROMPT = """You are cleaning a document before it is added to a knowledge base.
The user describes this source as: {context_note}

Remove boilerplate that is not part of the substantive content: repeated page
headers/footers, page numbers, email signatures, reply-chain quoting, navigation
chrome, and similar noise. Preserve ALL substantive content verbatim where possible.
Return ONLY the cleaned markdown, with no commentary.

--- DOCUMENT ---
{markdown}
--- END DOCUMENT ---"""


def denoise_markdown(llm: LLMProvider, markdown: str, context_note: str) -> str:
    """Stage 3 (optional): LLM rewrite that strips boilerplate. Returns cleaned markdown."""
    prompt = _DENOISE_PROMPT.format(context_note=context_note or "(no description)", markdown=markdown)
    return llm.complete(prompt).strip()
