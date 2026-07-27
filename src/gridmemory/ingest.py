"""Deterministic ingestion for text and Markdown documents."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Iterator

from .normalize import Chunk, chunk_text
from .store import GridMemory


SUPPORTED_SUFFIXES = frozenset(
    {".json", ".jsonl", ".md", ".mdx", ".rst", ".text", ".txt", ".yaml", ".yml"}
)
IGNORED_DIRECTORIES = frozenset(
    {
        ".git",
        ".gridmemory",
        ".hg",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "vendor",
    }
)


@dataclass(frozen=True)
class IngestResult:
    files_seen: int
    files_ingested: int
    chunks_seen: int
    memories_created: int
    memories_existing: int
    skipped: tuple[str, ...]
    memory_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["skipped"] = list(self.skipped)
        value["memory_ids"] = list(self.memory_ids)
        return value


def _files(path: Path) -> Iterator[Path]:
    if path.is_file():
        yield path
        return
    for candidate in sorted(path.rglob("*"), key=lambda item: item.as_posix().lower()):
        try:
            parts = candidate.relative_to(path).parts
        except ValueError:
            continue
        if any(part in IGNORED_DIRECTORIES for part in parts):
            continue
        if candidate.is_file():
            yield candidate


def _chunks(path: Path, text: str, max_chars: int) -> list[Chunk]:
    if path.suffix.lower() == ".jsonl":
        chunks: list[Chunk] = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if line.strip():
                chunks.extend(
                    Chunk(
                        content=chunk.content,
                        start_line=line_number,
                        end_line=line_number,
                        heading=chunk.heading,
                    )
                    for chunk in chunk_text(line, max_chars=max_chars)
                )
        return chunks
    return chunk_text(text, max_chars=max_chars)


def ingest_path(
    store: GridMemory,
    path: str | Path,
    *,
    namespace: str = "default",
    kind: str = "note",
    tags: Iterable[str] = (),
    importance: float = 0.5,
    confidence: float = 1.0,
    max_chars: int = 1_600,
    max_file_bytes: int = 2_000_000,
) -> IngestResult:
    target = Path(path).expanduser()
    if not target.exists():
        raise FileNotFoundError(f"ingest path does not exist: {target}")
    if max_file_bytes < 1:
        raise ValueError("max_file_bytes must be positive")
    base = target if target.is_dir() else target.parent
    skipped: list[str] = []
    ids: list[str] = []
    files_seen = 0
    files_ingested = 0
    chunks_seen = 0
    created = 0
    existing = 0

    for document in _files(target):
        files_seen += 1
        relative = document.relative_to(base).as_posix()
        if document.is_symlink():
            skipped.append(f"{relative}: symbolic links are not ingested")
            continue
        if document.suffix.lower() not in SUPPORTED_SUFFIXES:
            skipped.append(f"{relative}: unsupported suffix")
            continue
        try:
            size = document.stat().st_size
        except OSError as exc:
            skipped.append(f"{relative}: {exc}")
            continue
        if size > max_file_bytes:
            skipped.append(f"{relative}: exceeds {max_file_bytes} bytes")
            continue
        try:
            text = document.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            skipped.append(f"{relative}: {exc}")
            continue
        document_chunks = _chunks(document, text, max_chars)
        if not document_chunks:
            skipped.append(f"{relative}: empty")
            continue
        files_ingested += 1
        for chunk in document_chunks:
            chunks_seen += 1
            metadata: dict[str, object] = {"document": relative}
            if chunk.heading:
                metadata["heading"] = chunk.heading
            result = store.remember(
                chunk.content,
                namespace=namespace,
                kind=kind,
                tags=tags,
                source="file",
                source_ref=(
                    f"{relative}#L{chunk.start_line}-L{chunk.end_line}"
                ),
                importance=importance,
                confidence=confidence,
                metadata=metadata,
            )
            ids.append(result.memory.id)
            if result.created:
                created += 1
            else:
                existing += 1

    return IngestResult(
        files_seen=files_seen,
        files_ingested=files_ingested,
        chunks_seen=chunks_seen,
        memories_created=created,
        memories_existing=existing,
        skipped=tuple(skipped),
        memory_ids=tuple(ids),
    )
