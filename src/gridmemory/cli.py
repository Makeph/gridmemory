"""Command-line interface for GridMemory."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any, Sequence

from . import __version__
from .ingest import ingest_path
from .model import Memory, SearchHit
from .portable import import_export, render_export
from .store import GridMemory


def _json_object(value: str | None) -> dict[str, Any]:
    if value is None:
        return {}
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("metadata must be a JSON object")
    return parsed


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")


def _add_namespace(
    parser: argparse.ArgumentParser, *, all_namespaces: bool = False
) -> None:
    if all_namespaces:
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--namespace", "-n", default="default")
        group.add_argument(
            "--all-namespaces",
            action="store_true",
            help="search across namespace boundaries",
        )
    else:
        parser.add_argument("--namespace", "-n", default="default")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gridmemory",
        description="Local-first temporal and relational memory for AI agents.",
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("GRIDMEMORY_DB", ".gridmemory/gridmemory.db"),
        help="SQLite database path (default: GRIDMEMORY_DB or .gridmemory/gridmemory.db)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    remember = subparsers.add_parser("remember", help="store a durable memory")
    remember.add_argument("content", nargs="?", help="content; reads stdin when omitted")
    _add_namespace(remember)
    remember.add_argument("--kind", default="note")
    remember.add_argument("--tag", action="append", default=[])
    remember.add_argument("--source", default="manual")
    remember.add_argument("--source-ref")
    remember.add_argument("--importance", type=float, default=0.5)
    remember.add_argument("--confidence", type=float, default=1.0)
    remember.add_argument("--valid-from")
    remember.add_argument("--valid-to")
    remember.add_argument("--expires-at")
    remember.add_argument("--metadata")
    _add_json(remember)

    recall = subparsers.add_parser("recall", help="hybrid text + graph retrieval")
    recall.add_argument("query")
    _add_namespace(recall, all_namespaces=True)
    recall.add_argument("--limit", type=int, default=10)
    recall.add_argument("--at", help="evaluate temporal validity at an ISO timestamp")
    recall.add_argument(
        "--no-related", action="store_true", help="disable one-hop graph expansion"
    )
    recall.add_argument("--half-life-days", type=float, default=90.0)
    recall.add_argument(
        "--explain", action="store_true", help="show ranking components"
    )
    _add_json(recall)

    show = subparsers.add_parser("show", help="show one memory")
    show.add_argument("memory_id")
    show.add_argument("--include-deleted", action="store_true")
    _add_json(show)

    list_parser = subparsers.add_parser("list", help="list recent memories")
    _add_namespace(list_parser, all_namespaces=True)
    list_parser.add_argument("--kind")
    list_parser.add_argument("--tag", action="append", default=[])
    list_parser.add_argument("--limit", type=int, default=50)
    list_parser.add_argument("--include-deleted", action="store_true")
    _add_json(list_parser)

    link = subparsers.add_parser("link", help="connect two memories")
    link.add_argument("from_id")
    link.add_argument("to_id")
    link.add_argument("--relation", default="related")
    link.add_argument("--weight", type=float, default=1.0)
    link.add_argument("--metadata")
    _add_json(link)

    supersede = subparsers.add_parser(
        "supersede", help="mark an old memory as replaced by a new one"
    )
    supersede.add_argument("old_id")
    supersede.add_argument("new_id")
    _add_json(supersede)

    neighbors = subparsers.add_parser("neighbors", help="show graph neighbors")
    neighbors.add_argument("memory_id")
    neighbors.add_argument("--relation")
    neighbors.add_argument("--limit", type=int, default=50)
    _add_json(neighbors)

    forget = subparsers.add_parser("forget", help="soft-delete a memory")
    forget.add_argument("memory_id")
    _add_json(forget)

    ingest = subparsers.add_parser(
        "ingest", help="ingest Markdown, text, JSON, or YAML documents"
    )
    ingest.add_argument("path")
    _add_namespace(ingest)
    ingest.add_argument("--kind", default="note")
    ingest.add_argument("--tag", action="append", default=[])
    ingest.add_argument("--importance", type=float, default=0.5)
    ingest.add_argument("--confidence", type=float, default=1.0)
    ingest.add_argument("--max-chars", type=int, default=1_600)
    ingest.add_argument("--max-file-bytes", type=int, default=2_000_000)
    _add_json(ingest)

    export = subparsers.add_parser("export", help="export portable JSONL")
    export.add_argument("output", help="destination path or - for stdout")

    import_parser = subparsers.add_parser("import", help="merge portable JSONL")
    import_parser.add_argument("input", help="source path or - for stdin")
    _add_json(import_parser)

    stats = subparsers.add_parser("stats", help="show store health and counts")
    _add_json(stats)

    reindex = subparsers.add_parser("reindex", help="rebuild the local FTS index")
    _add_json(reindex)

    return parser


def _emit(value: Any, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(str(value))
        if not str(value).endswith("\n"):
            sys.stdout.write("\n")


def _memory_text(memory: Memory) -> str:
    tags = f"  tags={','.join(memory.tags)}" if memory.tags else ""
    state = "  deleted" if memory.deleted_at else ""
    return (
        f"{memory.id}  [{memory.namespace}/{memory.kind}]"
        f"  importance={memory.importance:.2f}{tags}{state}\n"
        f"{memory.content}\n"
        f"source={memory.source}"
        + (f"  ref={memory.source_ref}" if memory.source_ref else "")
        + "\n"
    )


def _hits_text(hits: list[SearchHit], explain: bool) -> str:
    if not hits:
        return "No memories found.\n"
    lines: list[str] = []
    for index, hit in enumerate(hits, start=1):
        content = " ".join(hit.memory.content.split())
        if len(content) > 180:
            content = content[:177] + "..."
        lines.append(
            f"{index:>2}. {hit.score:.3f}  {hit.memory.id}  "
            f"[{hit.memory.namespace}/{hit.memory.kind}]"
        )
        lines.append(f"    {content}")
        if explain:
            components = " ".join(
                f"{key}={value:.3f}" for key, value in hit.components.items()
            )
            lines.append(f"    {components}")
            if hit.matched_terms:
                lines.append(f"    matched={','.join(hit.matched_terms)}")
            if hit.via:
                lines.append(f"    via={','.join(hit.via)}")
    return "\n".join(lines) + "\n"


def _run(store: GridMemory, args: argparse.Namespace) -> int:
    if args.command == "remember":
        content = args.content
        if content is None:
            content = sys.stdin.read()
        result = store.remember(
            content,
            namespace=args.namespace,
            kind=args.kind,
            tags=args.tag,
            source=args.source,
            source_ref=args.source_ref,
            importance=args.importance,
            confidence=args.confidence,
            valid_from=args.valid_from,
            valid_to=args.valid_to,
            expires_at=args.expires_at,
            metadata=_json_object(args.metadata),
        )
        if args.json:
            _emit(result.to_dict(), True)
        else:
            action = "created" if result.created else "restored" if result.restored else "exists"
            _emit(f"{action}: {result.memory.id}", False)
        return 0

    if args.command == "recall":
        namespace = None if args.all_namespaces else args.namespace
        hits = store.search(
            args.query,
            namespace=namespace,
            limit=args.limit,
            at=args.at,
            include_related=not args.no_related,
            half_life_days=args.half_life_days,
        )
        if args.json:
            _emit([hit.to_dict() for hit in hits], True)
        else:
            sys.stdout.write(_hits_text(hits, args.explain))
        return 0

    if args.command == "show":
        memory = store.get(args.memory_id, include_deleted=args.include_deleted)
        if memory is None:
            raise KeyError(f"memory not found: {args.memory_id}")
        _emit(memory.to_dict() if args.json else _memory_text(memory), args.json)
        return 0

    if args.command == "list":
        namespace = None if args.all_namespaces else args.namespace
        memories = store.list(
            namespace=namespace,
            kind=args.kind,
            tags=args.tag,
            limit=args.limit,
            include_deleted=args.include_deleted,
        )
        if args.json:
            _emit([memory.to_dict() for memory in memories], True)
        else:
            _emit(
                "".join(_memory_text(memory) for memory in memories)
                or "No memories found.\n",
                False,
            )
        return 0

    if args.command == "link":
        link = store.link(
            args.from_id,
            args.to_id,
            relation=args.relation,
            weight=args.weight,
            metadata=_json_object(args.metadata),
        )
        _emit(
            link.to_dict() if args.json else (
                f"linked: {link.from_id} -[{link.relation}:{link.weight:.2f}]-> "
                f"{link.to_id}"
            ),
            args.json,
        )
        return 0

    if args.command == "supersede":
        link = store.supersede(args.old_id, args.new_id)
        _emit(
            link.to_dict()
            if args.json
            else f"superseded: {args.old_id} -> {args.new_id}",
            args.json,
        )
        return 0

    if args.command == "neighbors":
        neighbors = store.neighbors(
            args.memory_id, relation=args.relation, limit=args.limit
        )
        if args.json:
            _emit(
                [
                    {"memory": memory.to_dict(), "link": link.to_dict()}
                    for memory, link in neighbors
                ],
                True,
            )
        else:
            lines = [
                (
                    f"{memory.id}  [{link.relation}:{link.weight:.2f}]  "
                    f"{' '.join(memory.content.split())[:140]}"
                )
                for memory, link in neighbors
            ]
            _emit("\n".join(lines) + ("\n" if lines else "No neighbors.\n"), False)
        return 0

    if args.command == "forget":
        forgotten = store.forget(args.memory_id)
        if not forgotten:
            raise KeyError(f"active memory not found: {args.memory_id}")
        _emit(
            {"forgotten": True, "memory_id": args.memory_id}
            if args.json
            else f"forgotten: {args.memory_id}",
            args.json,
        )
        return 0

    if args.command == "ingest":
        result = ingest_path(
            store,
            args.path,
            namespace=args.namespace,
            kind=args.kind,
            tags=args.tag,
            importance=args.importance,
            confidence=args.confidence,
            max_chars=args.max_chars,
            max_file_bytes=args.max_file_bytes,
        )
        if args.json:
            _emit(result.to_dict(), True)
        else:
            _emit(
                f"Ingested {result.files_ingested}/{result.files_seen} files: "
                f"{result.memories_created} created, "
                f"{result.memories_existing} existing, "
                f"{len(result.skipped)} skipped.",
                False,
            )
        return 0

    if args.command == "export":
        payload = render_export(store)
        if args.output == "-":
            sys.stdout.write(payload)
        else:
            destination = Path(args.output)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(payload, encoding="utf-8")
            _emit(f"Wrote {destination}", False)
        return 0

    if args.command == "import":
        payload = (
            sys.stdin.read()
            if args.input == "-"
            else Path(args.input).read_text(encoding="utf-8")
        )
        result = import_export(store, payload)
        _emit(
            result
            if args.json
            else f"Imported {result['memories']} memories and {result['links']} links.",
            args.json,
        )
        return 0

    if args.command == "stats":
        value = store.stats()
        if args.json:
            _emit(value, True)
        else:
            namespaces = ", ".join(
                f"{key}={count}" for key, count in value["namespaces"].items()
            )
            _emit(
                f"GridMemory schema={value['schema_version']} fts5={value['fts5']}\n"
                f"active={value['active_memories']} deleted={value['deleted_memories']} "
                f"links={value['links']}\n"
                f"namespaces: {namespaces or 'none'}\n"
                f"database: {value['database']}",
                False,
            )
        return 0

    if args.command == "reindex":
        count = store.reindex()
        _emit(
            {"reindexed": count, "fts5": store.fts_available}
            if args.json
            else f"Reindexed {count} memories (fts5={store.fts_available}).",
            args.json,
        )
        return 0

    raise AssertionError(f"unhandled command: {args.command}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        with GridMemory(args.db) as store:
            return _run(store, args)
    except (FileNotFoundError, KeyError, OSError, sqlite3.Error, ValueError) as exc:
        print(f"gridmemory: {exc}", file=sys.stderr)
        return 1
