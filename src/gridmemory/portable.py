"""Portable JSONL export and import."""

from __future__ import annotations

import json
from typing import Any

from .model import Link, Memory
from .store import GridMemory, SCHEMA_VERSION


EXPORT_SCHEMA = "gridmemory-export-v1"


def render_export(store: GridMemory) -> str:
    lines = [
        json.dumps(
            {
                "type": "header",
                "schema_version": EXPORT_SCHEMA,
                "store_schema_version": SCHEMA_VERSION,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    ]
    for memory in store.iter_memories(include_deleted=True):
        lines.append(
            json.dumps(
                {"type": "memory", "value": memory.to_dict()},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )
    for link in store.links():
        lines.append(
            json.dumps(
                {"type": "link", "value": link.to_dict()},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )
    return "\n".join(lines) + "\n"


def _memory(value: Any, line_number: int) -> Memory:
    if not isinstance(value, dict):
        raise ValueError(f"line {line_number}: memory value must be an object")
    payload = dict(value)
    tags = payload.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise ValueError(f"line {line_number}: tags must be a string array")
    payload["tags"] = tuple(tags)
    try:
        return Memory(**payload)
    except TypeError as exc:
        raise ValueError(f"line {line_number}: invalid memory record: {exc}") from exc


def _link(value: Any, line_number: int) -> Link:
    if not isinstance(value, dict):
        raise ValueError(f"line {line_number}: link value must be an object")
    try:
        return Link(**value)
    except TypeError as exc:
        raise ValueError(f"line {line_number}: invalid link record: {exc}") from exc


def import_export(store: GridMemory, payload: str) -> dict[str, int]:
    rows = payload.splitlines()
    if not rows:
        raise ValueError("export is empty")
    try:
        header = json.loads(rows[0])
    except json.JSONDecodeError as exc:
        raise ValueError(f"line 1: invalid JSON: {exc.msg}") from exc
    if (
        not isinstance(header, dict)
        or header.get("type") != "header"
        or header.get("schema_version") != EXPORT_SCHEMA
    ):
        raise ValueError("line 1: unsupported or missing export header")

    memories: list[Memory] = []
    links: list[Link] = []
    for line_number, raw in enumerate(rows[1:], start=2):
        if not raw.strip():
            continue
        if len(raw) > 5_000_000:
            raise ValueError(f"line {line_number}: record exceeds 5 MB")
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"line {line_number}: invalid JSON: {exc.msg}"
            ) from exc
        if not isinstance(row, dict):
            raise ValueError(f"line {line_number}: record must be an object")
        row_type = row.get("type")
        if row_type == "memory":
            memories.append(_memory(row.get("value"), line_number))
        elif row_type == "link":
            links.append(_link(row.get("value"), line_number))
        else:
            raise ValueError(f"line {line_number}: unknown record type {row_type!r}")

    with store.connection:
        for memory in memories:
            store._restore_memory(memory)
        for link in links:
            store._restore_link(link)
    return {"memories": len(memories), "links": len(links)}
