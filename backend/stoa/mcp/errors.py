from __future__ import annotations


class MCPToolError(Exception):
    """An agent-actionable tool error. Its message is returned to the model as the tool result
    text (never a stack trace) — always say what went wrong AND what to do next."""
