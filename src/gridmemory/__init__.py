"""Local-first memory substrate for AI agents."""

from .model import Link, Memory, RememberResult, SearchHit
from .store import GridMemory

__all__ = [
    "GridMemory",
    "Link",
    "Memory",
    "RememberResult",
    "SearchHit",
]

__version__ = "0.1.0"
