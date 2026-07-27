# Architecture

GridMemory is an embedded library. One process opens a SQLite file, performs
transactional mutations, and closes it. There is no daemon or network surface.

## Storage

The schema has four logical layers:

```text
meta ───────── schema version
memories ───── content, provenance, time, salience, tombstone
   ├── tags ── normalized many-to-one labels
   └── links ─ directed typed weighted edges
memories_fts ─ rebuildable FTS5 projection
```

SQLite runs with foreign keys, WAL, a busy timeout, normal synchronous mode,
and secure deletion enabled. The FTS table is a derived index. The relational
tables and export stream are authoritative.

## Invariants

- A memory ID is `gm_` plus the first 24 hexadecimal characters of
  `SHA-256(namespace + NUL + normalized_content)`.
- `(namespace, content_hash)` is unique.
- Re-ingesting equivalent whitespace returns the existing memory and merges
  tags and metadata.
- Importance, confidence, and edge weight are bounded to `[0, 1]`.
- Links cannot point to missing memories or to themselves.
- Active recall excludes tombstones, invalid time windows, expiry, and targets
  of a `supersedes` edge.
- Namespace boundaries are preserved during graph expansion.
- Portable import recomputes and verifies every deterministic memory ID.
- Portable import is one transaction: any invalid memory or link rolls it back.
- Unknown schema and export versions fail closed.

## Retrieval

Retrieval has three phases:

1. FTS5 selects textual candidates. If FTS5 is unavailable, bounded relational
   scanning supplies candidates.
2. Python computes a stable lexical, importance, confidence, and recency score.
3. The three best textual seeds may add active one-hop neighbors with a weighted
   graph contribution.

Every returned `SearchHit` includes the score components, matched query terms,
and seed IDs used for graph expansion.

## Concurrency

One `GridMemory` instance owns one SQLite connection and should stay inside one
thread. Multiple processes or threads can use independent instances against
the same database; WAL and the ten-second busy timeout handle ordinary
contention.

Distributed replication and automatic conflict resolution are deliberately
outside v0.1. Portable exports provide the stable interchange boundary for
future GridMesh synchronization.

## Migration policy

The database schema version lives in `meta`. A newer unsupported version aborts
opening instead of attempting a lossy downgrade. Future migrations must be
transactional and covered by fixture-based upgrade tests.
