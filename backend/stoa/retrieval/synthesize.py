from stoa.retrieval.schemas import ContextBlock

_ANSWER_PROMPT = """You answer questions using ONLY the provided context from a personal knowledge base.
Cite the sources you use with bracketed numbers like [1], [2] that match the numbered sources below.
If the context does not contain enough information, say so plainly — do not invent facts.
When a fact shows a time interval, prefer the current value and contrast it with any previous one — e.g. "X is currently Y; previously Z (2018–2022)".

Question: {question}

--- CONTEXT ---
{context}
--- END CONTEXT ---

Answer (with [n] citations):"""


def build_answer_prompt(question: str, context: ContextBlock) -> str:
    return _ANSWER_PROMPT.format(question=question, context=context.text or "(no relevant context found)")
