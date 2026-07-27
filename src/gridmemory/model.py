"""Public data types returned by GridMemory."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Memory:
    id: str
    namespace: str
    kind: str
    content: str
    source: str
    source_ref: str | None
    importance: float
    confidence: float
    created_at: str
    updated_at: str
    valid_from: str | None
    valid_to: str | None
    expires_at: str | None
    metadata: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    deleted_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["tags"] = list(self.tags)
        return value


@dataclass(frozen=True)
class Link:
    from_id: str
    to_id: str
    relation: str
    weight: float
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RememberResult:
    memory: Memory
    created: bool
    restored: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "created": self.created,
            "restored": self.restored,
            "memory": self.memory.to_dict(),
        }


@dataclass(frozen=True)
class SearchHit:
    memory: Memory
    score: float
    components: dict[str, float]
    matched_terms: tuple[str, ...] = ()
    via: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory": self.memory.to_dict(),
            "score": round(self.score, 6),
            "components": {
                key: round(value, 6) for key, value in self.components.items()
            },
            "matched_terms": list(self.matched_terms),
            "via": list(self.via),
        }
