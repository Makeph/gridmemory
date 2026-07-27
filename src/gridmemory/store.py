"""SQLite-backed memory store and hybrid retrieval engine."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable, Iterator

from .model import Link, Memory, RememberResult, SearchHit
from .normalize import (
    clean_content,
    normalize_content,
    normalize_tag,
    tokenize,
    validate_kind,
    validate_namespace,
)


SCHEMA_VERSION = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _timestamp(value: str | datetime | None, *, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _bounded(value: float, *, field: str) -> float:
    result = float(value)
    if not 0.0 <= result <= 1.0:
        raise ValueError(f"{field} must be between 0 and 1")
    return result


def _json_object(value: dict[str, Any] | None, *, field: str) -> str:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be JSON-serializable") from exc


def _memory_id(namespace: str, content: str) -> str:
    payload = namespace + "\x00" + normalize_content(content)
    return "gm_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


class GridMemory:
    """Embedded local memory store.

    A store owns one SQLite connection. Create one instance per thread or
    process and use the context-manager protocol to close it deterministically.
    """

    def __init__(self, path: str | Path = ".gridmemory/gridmemory.db") -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path), timeout=10)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = NORMAL")
        self.connection.execute("PRAGMA secure_delete = ON")
        self.connection.execute("PRAGMA busy_timeout = 10000")
        self._fts_available = False
        self._initialize()

    def __enter__(self) -> "GridMemory":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    @property
    def fts_available(self) -> bool:
        return self._fts_available

    def _initialize(self) -> None:
        with self.connection:
            self.connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    source TEXT NOT NULL,
                    source_ref TEXT,
                    importance REAL NOT NULL CHECK (importance BETWEEN 0 AND 1),
                    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    valid_from TEXT,
                    valid_to TEXT,
                    expires_at TEXT,
                    deleted_at TEXT,
                    metadata_json TEXT NOT NULL,
                    UNIQUE(namespace, content_hash)
                );

                CREATE TABLE IF NOT EXISTS tags (
                    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    tag TEXT NOT NULL,
                    PRIMARY KEY(memory_id, tag)
                );

                CREATE TABLE IF NOT EXISTS links (
                    from_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    to_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    relation TEXT NOT NULL,
                    weight REAL NOT NULL CHECK (weight BETWEEN 0 AND 1),
                    created_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    PRIMARY KEY(from_id, to_id, relation),
                    CHECK(from_id <> to_id)
                );

                CREATE INDEX IF NOT EXISTS memories_namespace_idx
                    ON memories(namespace, deleted_at, updated_at);
                CREATE INDEX IF NOT EXISTS memories_temporal_idx
                    ON memories(valid_from, valid_to, expires_at);
                CREATE INDEX IF NOT EXISTS links_to_idx
                    ON links(to_id, relation);
                """
            )
            row = self.connection.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None:
                self.connection.execute(
                    "INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            elif int(row["value"]) != SCHEMA_VERSION:
                raise RuntimeError(
                    f"unsupported schema version {row['value']}; expected {SCHEMA_VERSION}"
                )
            try:
                self.connection.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
                    USING fts5(
                        memory_id UNINDEXED,
                        content,
                        tags,
                        source,
                        tokenize = 'unicode61 remove_diacritics 2'
                    )
                    """
                )
                self._fts_available = True
            except sqlite3.OperationalError:
                self._fts_available = False

    def _tags_for(self, memory_id: str) -> tuple[str, ...]:
        rows = self.connection.execute(
            "SELECT tag FROM tags WHERE memory_id = ? ORDER BY tag", (memory_id,)
        ).fetchall()
        return tuple(row["tag"] for row in rows)

    def _row_to_memory(self, row: sqlite3.Row) -> Memory:
        return Memory(
            id=row["id"],
            namespace=row["namespace"],
            kind=row["kind"],
            content=row["content"],
            source=row["source"],
            source_ref=row["source_ref"],
            importance=float(row["importance"]),
            confidence=float(row["confidence"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            expires_at=row["expires_at"],
            metadata=json.loads(row["metadata_json"]),
            tags=self._tags_for(row["id"]),
            deleted_at=row["deleted_at"],
        )

    def _refresh_fts(self, memory_id: str) -> None:
        if not self._fts_available:
            return
        self.connection.execute(
            "DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,)
        )
        row = self.connection.execute(
            "SELECT content, source, deleted_at FROM memories WHERE id = ?",
            (memory_id,),
        ).fetchone()
        if row is None or row["deleted_at"] is not None:
            return
        tags = " ".join(self._tags_for(memory_id))
        self.connection.execute(
            """
            INSERT INTO memories_fts(memory_id, content, tags, source)
            VALUES(?, ?, ?, ?)
            """,
            (memory_id, row["content"], tags, row["source"]),
        )

    def remember(
        self,
        content: str,
        *,
        namespace: str = "default",
        kind: str = "note",
        tags: Iterable[str] = (),
        source: str = "manual",
        source_ref: str | None = None,
        importance: float = 0.5,
        confidence: float = 1.0,
        valid_from: str | datetime | None = None,
        valid_to: str | datetime | None = None,
        expires_at: str | datetime | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> RememberResult:
        namespace = validate_namespace(namespace)
        kind = validate_kind(kind)
        content = clean_content(content)
        source = source.strip()
        if not source or len(source) > 128:
            raise ValueError("source must contain 1-128 characters")
        importance = _bounded(importance, field="importance")
        confidence = _bounded(confidence, field="confidence")
        valid_from_value = _timestamp(valid_from, field="valid_from")
        valid_to_value = _timestamp(valid_to, field="valid_to")
        expires_value = _timestamp(expires_at, field="expires_at")
        if (
            valid_from_value
            and valid_to_value
            and valid_from_value >= valid_to_value
        ):
            raise ValueError("valid_from must be before valid_to")
        metadata_json = _json_object(metadata, field="metadata")
        normalized_tags = sorted({normalize_tag(tag) for tag in tags})
        content_hash = hashlib.sha256(
            normalize_content(content).encode("utf-8")
        ).hexdigest()
        memory_id = _memory_id(namespace, content)
        now = _utc_now()

        existing = self.connection.execute(
            "SELECT * FROM memories WHERE namespace = ? AND content_hash = ?",
            (namespace, content_hash),
        ).fetchone()
        created = existing is None
        restored = existing is not None and existing["deleted_at"] is not None

        with self.connection:
            if existing is None:
                self.connection.execute(
                    """
                    INSERT INTO memories(
                        id, namespace, kind, content, content_hash, source,
                        source_ref, importance, confidence, created_at, updated_at,
                        valid_from, valid_to, expires_at, deleted_at, metadata_json
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        memory_id,
                        namespace,
                        kind,
                        content,
                        content_hash,
                        source,
                        source_ref,
                        importance,
                        confidence,
                        now,
                        now,
                        valid_from_value,
                        valid_to_value,
                        expires_value,
                        metadata_json,
                    ),
                )
            else:
                memory_id = existing["id"]
                merged_metadata = json.loads(existing["metadata_json"])
                merged_metadata.update(json.loads(metadata_json))
                self.connection.execute(
                    """
                    UPDATE memories
                    SET kind = ?, content = ?, source = ?, source_ref = ?,
                        importance = MAX(importance, ?),
                        confidence = MAX(confidence, ?), updated_at = ?,
                        valid_from = COALESCE(?, valid_from),
                        valid_to = COALESCE(?, valid_to),
                        expires_at = COALESCE(?, expires_at),
                        deleted_at = NULL, metadata_json = ?
                    WHERE id = ?
                    """,
                    (
                        kind,
                        content,
                        source,
                        source_ref,
                        importance,
                        confidence,
                        now,
                        valid_from_value,
                        valid_to_value,
                        expires_value,
                        _json_object(merged_metadata, field="metadata"),
                        memory_id,
                    ),
                )
            self.connection.executemany(
                "INSERT OR IGNORE INTO tags(memory_id, tag) VALUES(?, ?)",
                ((memory_id, tag) for tag in normalized_tags),
            )
            self._refresh_fts(memory_id)

        memory = self.get(memory_id)
        assert memory is not None
        return RememberResult(memory=memory, created=created, restored=restored)

    def get(self, memory_id: str, *, include_deleted: bool = False) -> Memory | None:
        sql = "SELECT * FROM memories WHERE id = ?"
        parameters: list[Any] = [memory_id]
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        row = self.connection.execute(sql, parameters).fetchone()
        return self._row_to_memory(row) if row is not None else None

    def list(
        self,
        *,
        namespace: str | None = None,
        kind: str | None = None,
        tags: Iterable[str] = (),
        limit: int = 50,
        include_deleted: bool = False,
    ) -> list[Memory]:
        if limit < 1 or limit > 10_000:
            raise ValueError("limit must be between 1 and 10000")
        conditions: list[str] = []
        parameters: list[Any] = []
        if namespace is not None:
            conditions.append("m.namespace = ?")
            parameters.append(validate_namespace(namespace))
        if kind is not None:
            conditions.append("m.kind = ?")
            parameters.append(validate_kind(kind))
        if not include_deleted:
            conditions.append("m.deleted_at IS NULL")
        normalized_tags = sorted({normalize_tag(tag) for tag in tags})
        for tag in normalized_tags:
            conditions.append(
                "EXISTS(SELECT 1 FROM tags t WHERE t.memory_id = m.id AND t.tag = ?)"
            )
            parameters.append(tag)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        parameters.append(limit)
        rows = self.connection.execute(
            f"SELECT m.* FROM memories m{where} "
            "ORDER BY m.updated_at DESC, m.id LIMIT ?",
            parameters,
        ).fetchall()
        return [self._row_to_memory(row) for row in rows]

    def forget(self, memory_id: str) -> bool:
        now = _utc_now()
        with self.connection:
            cursor = self.connection.execute(
                """
                UPDATE memories SET deleted_at = ?, updated_at = ?
                WHERE id = ? AND deleted_at IS NULL
                """,
                (now, now, memory_id),
            )
            if cursor.rowcount:
                self._refresh_fts(memory_id)
        return bool(cursor.rowcount)

    def link(
        self,
        from_id: str,
        to_id: str,
        *,
        relation: str = "related",
        weight: float = 1.0,
        metadata: dict[str, Any] | None = None,
    ) -> Link:
        if from_id == to_id:
            raise ValueError("a memory cannot link to itself")
        relation = validate_kind(relation)
        weight = _bounded(weight, field="weight")
        for memory_id in (from_id, to_id):
            if self.get(memory_id) is None:
                raise KeyError(f"memory not found: {memory_id}")
        created_at = _utc_now()
        metadata_json = _json_object(metadata, field="metadata")
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO links(
                    from_id, to_id, relation, weight, created_at, metadata_json
                ) VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(from_id, to_id, relation) DO UPDATE SET
                    weight = excluded.weight,
                    metadata_json = excluded.metadata_json
                """,
                (
                    from_id,
                    to_id,
                    relation,
                    weight,
                    created_at,
                    metadata_json,
                ),
            )
        return Link(
            from_id=from_id,
            to_id=to_id,
            relation=relation,
            weight=weight,
            created_at=created_at,
            metadata=json.loads(metadata_json),
        )

    def supersede(self, old_id: str, new_id: str) -> Link:
        return self.link(new_id, old_id, relation="supersedes", weight=1.0)

    def links(self) -> list[Link]:
        rows = self.connection.execute(
            "SELECT * FROM links ORDER BY from_id, to_id, relation"
        ).fetchall()
        return [
            Link(
                from_id=row["from_id"],
                to_id=row["to_id"],
                relation=row["relation"],
                weight=float(row["weight"]),
                created_at=row["created_at"],
                metadata=json.loads(row["metadata_json"]),
            )
            for row in rows
        ]

    def neighbors(
        self,
        memory_id: str,
        *,
        relation: str | None = None,
        limit: int = 50,
    ) -> list[tuple[Memory, Link]]:
        if self.get(memory_id, include_deleted=True) is None:
            raise KeyError(f"memory not found: {memory_id}")
        if limit < 1 or limit > 1_000:
            raise ValueError("limit must be between 1 and 1000")
        parameters: list[Any] = [memory_id, memory_id]
        condition = ""
        if relation is not None:
            condition = " AND relation = ?"
            parameters.append(validate_kind(relation))
        parameters.append(limit)
        rows = self.connection.execute(
            """
            SELECT * FROM links
            WHERE (from_id = ? OR to_id = ?)
            """
            + condition
            + " ORDER BY weight DESC, relation, from_id, to_id LIMIT ?",
            parameters,
        ).fetchall()
        result: list[tuple[Memory, Link]] = []
        for row in rows:
            other_id = row["to_id"] if row["from_id"] == memory_id else row["from_id"]
            memory = self.get(other_id)
            if memory is None:
                continue
            result.append(
                (
                    memory,
                    Link(
                        from_id=row["from_id"],
                        to_id=row["to_id"],
                        relation=row["relation"],
                        weight=float(row["weight"]),
                        created_at=row["created_at"],
                        metadata=json.loads(row["metadata_json"]),
                    ),
                )
            )
        return result

    def _active_conditions(
        self, namespace: str | None, at: str
    ) -> tuple[str, list[Any]]:
        conditions = [
            "m.deleted_at IS NULL",
            "(m.valid_from IS NULL OR m.valid_from <= ?)",
            "(m.valid_to IS NULL OR m.valid_to > ?)",
            "(m.expires_at IS NULL OR m.expires_at > ?)",
            """
            NOT EXISTS(
                SELECT 1 FROM links superseding
                WHERE superseding.to_id = m.id
                  AND superseding.relation = 'supersedes'
            )
            """,
        ]
        parameters: list[Any] = [at, at, at]
        if namespace is not None:
            conditions.append("m.namespace = ?")
            parameters.append(validate_namespace(namespace))
        return " AND ".join(conditions), parameters

    def _candidate_rows(
        self, terms: list[str], namespace: str | None, at: str, limit: int
    ) -> list[sqlite3.Row]:
        conditions, parameters = self._active_conditions(namespace, at)
        if self._fts_available and terms:
            expression = " OR ".join(f'"{term}"' for term in dict.fromkeys(terms))
            try:
                return self.connection.execute(
                    """
                    SELECT m.*
                    FROM memories_fts f
                    JOIN memories m ON m.id = f.memory_id
                    WHERE memories_fts MATCH ? AND
                    """
                    + conditions
                    + " ORDER BY bm25(memories_fts) ASC LIMIT ?",
                    [expression, *parameters, limit],
                ).fetchall()
            except sqlite3.OperationalError:
                pass
        return self.connection.execute(
            "SELECT m.* FROM memories m WHERE "
            + conditions
            + " ORDER BY m.updated_at DESC LIMIT ?",
            [*parameters, min(10_000, max(limit, 1_000))],
        ).fetchall()

    @staticmethod
    def _lexical(
        query: str, terms: list[str], memory: Memory
    ) -> tuple[float, tuple[str, ...]]:
        if not terms:
            return 0.0, ()
        content_tokens = Counter(tokenize(memory.content))
        tag_tokens = set(tokenize(" ".join(memory.tags)))
        source_tokens = set(tokenize(memory.source))
        unique_terms = tuple(dict.fromkeys(terms))
        matched = tuple(
            term
            for term in unique_terms
            if term in content_tokens or term in tag_tokens or term in source_tokens
        )
        if not matched:
            return 0.0, ()
        coverage = len(matched) / len(unique_terms)
        frequency = sum(min(3, content_tokens[term]) for term in matched)
        frequency_score = min(1.0, frequency / (3 * len(unique_terms)))
        tag_score = len(set(matched) & tag_tokens) / len(unique_terms)
        phrase_score = (
            1.0 if normalize_content(query).casefold() in memory.content.casefold() else 0.0
        )
        score = (
            0.68 * coverage
            + 0.15 * frequency_score
            + 0.10 * phrase_score
            + 0.07 * tag_score
        )
        return min(1.0, score), matched

    @staticmethod
    def _recency(memory: Memory, at: datetime, half_life_days: float) -> float:
        updated = datetime.fromisoformat(memory.updated_at)
        age_days = max(0.0, (at - updated).total_seconds() / 86_400)
        return math.exp(-math.log(2) * age_days / half_life_days)

    def _is_active_memory(
        self, memory: Memory, *, namespace: str | None, at: str
    ) -> bool:
        if memory.deleted_at is not None:
            return False
        if namespace is not None and memory.namespace != namespace:
            return False
        if memory.valid_from is not None and memory.valid_from > at:
            return False
        if memory.valid_to is not None and memory.valid_to <= at:
            return False
        if memory.expires_at is not None and memory.expires_at <= at:
            return False
        superseded = self.connection.execute(
            """
            SELECT 1 FROM links
            WHERE to_id = ? AND relation = 'supersedes'
            LIMIT 1
            """,
            (memory.id,),
        ).fetchone()
        return superseded is None

    def search(
        self,
        query: str,
        *,
        namespace: str | None = None,
        limit: int = 10,
        at: str | datetime | None = None,
        include_related: bool = True,
        half_life_days: float = 90.0,
    ) -> list[SearchHit]:
        query = normalize_content(query)
        if not query:
            raise ValueError("query cannot be empty")
        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100")
        if half_life_days <= 0:
            raise ValueError("half_life_days must be positive")
        at_value = _timestamp(at or datetime.now(timezone.utc), field="at")
        assert at_value is not None
        at_datetime = datetime.fromisoformat(at_value)
        terms = tokenize(query)
        if not terms:
            raise ValueError("query must contain searchable words")

        rows = self._candidate_rows(terms, namespace, at_value, limit * 20)
        scored: dict[str, SearchHit] = {}
        for row in rows:
            memory = self._row_to_memory(row)
            lexical, matched = self._lexical(query, terms, memory)
            if lexical <= 0:
                continue
            recency = self._recency(memory, at_datetime, half_life_days)
            components = {
                "lexical": lexical,
                "graph": 0.0,
                "importance": memory.importance,
                "confidence": memory.confidence,
                "recency": recency,
            }
            score = (
                0.65 * lexical
                + 0.10 * memory.importance
                + 0.05 * memory.confidence
                + 0.05 * recency
            )
            scored[memory.id] = SearchHit(
                memory=memory,
                score=score,
                components=components,
                matched_terms=matched,
            )

        if include_related and scored:
            seeds = sorted(
                scored.values(), key=lambda hit: (-hit.score, hit.memory.id)
            )[:3]
            for seed in seeds:
                for neighbor, link in self.neighbors(seed.memory.id, limit=25):
                    if not self._is_active_memory(
                        neighbor, namespace=namespace, at=at_value
                    ):
                        continue
                    graph = min(1.0, link.weight * max(seed.score, 0.1))
                    existing = scored.get(neighbor.id)
                    if existing is not None:
                        if graph <= existing.components["graph"]:
                            continue
                        components = dict(existing.components)
                        components["graph"] = graph
                        scored[neighbor.id] = SearchHit(
                            memory=existing.memory,
                            score=existing.score + 0.15 * graph,
                            components=components,
                            matched_terms=existing.matched_terms,
                            via=tuple(sorted(set(existing.via) | {seed.memory.id})),
                        )
                        continue
                    recency = self._recency(neighbor, at_datetime, half_life_days)
                    components = {
                        "lexical": 0.0,
                        "graph": graph,
                        "importance": neighbor.importance,
                        "confidence": neighbor.confidence,
                        "recency": recency,
                    }
                    score = (
                        0.15 * graph
                        + 0.10 * neighbor.importance
                        + 0.05 * neighbor.confidence
                        + 0.05 * recency
                    )
                    scored[neighbor.id] = SearchHit(
                        memory=neighbor,
                        score=score,
                        components=components,
                        via=(seed.memory.id,),
                    )

        return sorted(
            scored.values(),
            key=lambda hit: (
                -hit.score,
                -datetime.fromisoformat(hit.memory.updated_at).timestamp(),
                hit.memory.id,
            ),
        )[:limit]

    def stats(self) -> dict[str, Any]:
        active = self.connection.execute(
            "SELECT COUNT(*) AS count FROM memories WHERE deleted_at IS NULL"
        ).fetchone()["count"]
        deleted = self.connection.execute(
            "SELECT COUNT(*) AS count FROM memories WHERE deleted_at IS NOT NULL"
        ).fetchone()["count"]
        links = self.connection.execute(
            "SELECT COUNT(*) AS count FROM links"
        ).fetchone()["count"]
        namespaces = self.connection.execute(
            """
            SELECT namespace, COUNT(*) AS count
            FROM memories WHERE deleted_at IS NULL
            GROUP BY namespace ORDER BY namespace
            """
        ).fetchall()
        return {
            "schema_version": SCHEMA_VERSION,
            "database": str(self.path.resolve()),
            "fts5": self._fts_available,
            "active_memories": active,
            "deleted_memories": deleted,
            "links": links,
            "namespaces": {row["namespace"]: row["count"] for row in namespaces},
        }

    def iter_memories(self, *, include_deleted: bool = True) -> Iterator[Memory]:
        condition = "" if include_deleted else " WHERE deleted_at IS NULL"
        rows = self.connection.execute(
            "SELECT * FROM memories" + condition + " ORDER BY id"
        ).fetchall()
        for row in rows:
            yield self._row_to_memory(row)

    def restore_memory(self, memory: Memory) -> None:
        """Restore one validated portable record while preserving provenance."""

        with self.connection:
            self._restore_memory(memory)

    def _restore_memory(self, memory: Memory) -> None:
        namespace = validate_namespace(memory.namespace)
        kind = validate_kind(memory.kind)
        content = clean_content(memory.content)
        if memory.id != _memory_id(namespace, content):
            raise ValueError(f"memory id does not match content: {memory.id}")
        if not memory.source or len(memory.source) > 128:
            raise ValueError("source must contain 1-128 characters")
        importance = _bounded(memory.importance, field="importance")
        confidence = _bounded(memory.confidence, field="confidence")
        created_at = _timestamp(memory.created_at, field="created_at")
        updated_at = _timestamp(memory.updated_at, field="updated_at")
        valid_from = _timestamp(memory.valid_from, field="valid_from")
        valid_to = _timestamp(memory.valid_to, field="valid_to")
        expires_at = _timestamp(memory.expires_at, field="expires_at")
        deleted_at = _timestamp(memory.deleted_at, field="deleted_at")
        assert created_at is not None and updated_at is not None
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        if deleted_at is not None and deleted_at < created_at:
            raise ValueError("deleted_at cannot be before created_at")
        if valid_from and valid_to and valid_from >= valid_to:
            raise ValueError("valid_from must be before valid_to")
        tags = sorted({normalize_tag(tag) for tag in memory.tags})
        metadata_json = _json_object(memory.metadata, field="metadata")
        content_hash = hashlib.sha256(
            normalize_content(content).encode("utf-8")
        ).hexdigest()

        self.connection.execute(
            """
            INSERT INTO memories(
                id, namespace, kind, content, content_hash, source,
                source_ref, importance, confidence, created_at, updated_at,
                valid_from, valid_to, expires_at, deleted_at, metadata_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                namespace = excluded.namespace,
                kind = excluded.kind,
                content = excluded.content,
                content_hash = excluded.content_hash,
                source = excluded.source,
                source_ref = excluded.source_ref,
                importance = excluded.importance,
                confidence = excluded.confidence,
                created_at = excluded.created_at,
                updated_at = excluded.updated_at,
                valid_from = excluded.valid_from,
                valid_to = excluded.valid_to,
                expires_at = excluded.expires_at,
                deleted_at = excluded.deleted_at,
                metadata_json = excluded.metadata_json
            """,
            (
                memory.id,
                namespace,
                kind,
                content,
                content_hash,
                memory.source,
                memory.source_ref,
                importance,
                confidence,
                created_at,
                updated_at,
                valid_from,
                valid_to,
                expires_at,
                deleted_at,
                metadata_json,
            ),
        )
        self.connection.execute("DELETE FROM tags WHERE memory_id = ?", (memory.id,))
        self.connection.executemany(
            "INSERT INTO tags(memory_id, tag) VALUES(?, ?)",
            ((memory.id, tag) for tag in tags),
        )
        self._refresh_fts(memory.id)

    def restore_link(self, link: Link) -> None:
        """Restore one validated portable link."""

        with self.connection:
            self._restore_link(link)

    def _restore_link(self, link: Link) -> None:
        if link.from_id == link.to_id:
            raise ValueError("a memory cannot link to itself")
        relation = validate_kind(link.relation)
        weight = _bounded(link.weight, field="weight")
        created_at = _timestamp(link.created_at, field="created_at")
        assert created_at is not None
        metadata_json = _json_object(link.metadata, field="metadata")
        for memory_id in (link.from_id, link.to_id):
            if self.get(memory_id, include_deleted=True) is None:
                raise ValueError(f"link references missing memory: {memory_id}")
        self.connection.execute(
            """
            INSERT INTO links(
                from_id, to_id, relation, weight, created_at, metadata_json
            ) VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(from_id, to_id, relation) DO UPDATE SET
                weight = excluded.weight,
                created_at = excluded.created_at,
                metadata_json = excluded.metadata_json
            """,
            (
                link.from_id,
                link.to_id,
                relation,
                weight,
                created_at,
                metadata_json,
            ),
        )

    def reindex(self) -> int:
        if not self._fts_available:
            return 0
        rows = self.connection.execute(
            "SELECT id FROM memories WHERE deleted_at IS NULL ORDER BY id"
        ).fetchall()
        with self.connection:
            self.connection.execute("DELETE FROM memories_fts")
            for row in rows:
                self._refresh_fts(row["id"])
        return len(rows)


__all__ = ["GridMemory", "SCHEMA_VERSION"]
