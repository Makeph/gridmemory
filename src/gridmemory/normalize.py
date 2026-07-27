"""Normalization, validation, tokenization, and document chunking."""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


TOKEN_RE = re.compile(r"[^\W_][\w'-]*", re.UNICODE)
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
KIND_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")
TAG_RE = re.compile(r"^[\w][\w./:-]{0,63}$", re.UNICODE)


def normalize_content(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"\s+", " ", normalized).strip()


def clean_content(value: str) -> str:
    value = unicodedata.normalize("NFC", value).replace("\r\n", "\n")
    value = value.replace("\r", "\n").strip()
    if not value:
        raise ValueError("memory content cannot be empty")
    return value


def validate_namespace(value: str) -> str:
    value = value.strip()
    if (
        not NAME_RE.fullmatch(value)
        or ".." in value.split("/")
        or "//" in value
        or value.endswith("/")
    ):
        raise ValueError(
            "namespace must be 1-128 safe characters and cannot contain '..' or '//'"
        )
    return value


def validate_kind(value: str) -> str:
    normalized = value.strip().lower().replace(" ", "_")
    if not KIND_RE.fullmatch(normalized):
        raise ValueError("kind must match [a-z][a-z0-9_-]{0,47}")
    return normalized


def normalize_tag(value: str) -> str:
    normalized = re.sub(r"\s+", "-", value.strip().casefold())
    if not TAG_RE.fullmatch(normalized):
        raise ValueError(f"invalid tag: {value!r}")
    return normalized


def tokenize(value: str) -> list[str]:
    return [
        match.group(0).casefold()
        for match in TOKEN_RE.finditer(unicodedata.normalize("NFKC", value))
        if len(match.group(0)) > 1
    ]


@dataclass(frozen=True)
class Chunk:
    content: str
    start_line: int
    end_line: int
    heading: str | None = None


def chunk_text(text: str, max_chars: int = 1_600) -> list[Chunk]:
    if max_chars < 200:
        raise ValueError("max_chars must be at least 200")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    if not lines:
        return []

    paragraphs: list[tuple[str, int, int, str | None]] = []
    buffer: list[str] = []
    start_line = 1
    heading: str | None = None

    def flush(end_line: int) -> None:
        nonlocal buffer, start_line
        content = "\n".join(buffer).strip()
        if content:
            paragraphs.append((content, start_line, end_line, heading))
        buffer = []

    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("#") and stripped.lstrip("#").startswith(" "):
            flush(number - 1)
            heading = stripped.lstrip("#").strip() or None
            start_line = number
            continue
        if not stripped:
            flush(number - 1)
            start_line = number + 1
            continue
        if not buffer:
            start_line = number
        buffer.append(line.rstrip())
    flush(len(lines))

    chunks: list[Chunk] = []
    for paragraph, first, last, paragraph_heading in paragraphs:
        prefix = f"{paragraph_heading}\n\n" if paragraph_heading else ""
        if len(prefix) > max_chars // 3:
            prefix = prefix[: max_chars // 3 - 1].rstrip() + "…\n\n"
        remaining = paragraph
        offset_line = first
        while len(prefix) + len(remaining) > max_chars:
            available = max_chars - len(prefix)
            split_at = remaining.rfind(" ", 0, available)
            if split_at < max(80, available // 2):
                split_at = available
            piece = remaining[:split_at].strip()
            line_count = piece.count("\n")
            chunks.append(
                Chunk(
                    content=prefix + piece,
                    start_line=offset_line,
                    end_line=offset_line + line_count,
                    heading=paragraph_heading,
                )
            )
            remaining = remaining[split_at:].strip()
            offset_line += line_count
        if remaining:
            chunks.append(
                Chunk(
                    content=prefix + remaining,
                    start_line=offset_line,
                    end_line=last,
                    heading=paragraph_heading,
                )
            )
    return chunks
