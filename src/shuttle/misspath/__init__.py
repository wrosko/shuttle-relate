"""The miss path: a one-time LLM writer with agreement approval. Plugs into the pipeline's
`Generator` seam (`AskSettings.writer`)."""

from shuttle.misspath.settings import WriterSettings
from shuttle.misspath.writer import write, writer

__all__ = ["WriterSettings", "write", "writer"]
