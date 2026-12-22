"""Per-call publication evidence, isolated across concurrent MCP worker threads."""
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class Execution:
    published: bool = False
    context: dict = field(default_factory=dict)


current_execution = ContextVar("citavi_read_execution", default=None)


def record(context, *, published):
    execution = current_execution.get()
    if execution is not None:
        execution.context = dict(context)
        execution.published = execution.published or published
