<h1 align="center">GridMemory</h1>

<p align="center">
  <strong>Give every agent a memory it can inspect, move, and forget.</strong>
</p>

<p align="center">
  Local-first · temporal · relational · zero runtime dependencies
</p>

GridMemory is an embedded memory substrate for AI agents. It stores durable
facts, decisions, preferences, episodes, and notes in one SQLite file, then
retrieves them with an explainable mix of lexical evidence, graph topology,
importance, confidence, and recency.

There is no required LLM, embedding API, vector database, server, or cloud
account. The database and portable JSONL export belong to the operator.

```text
documents / agents / humans
             │
             ▼
     ┌─────────────────┐
     │    GridMemory   │
     │ SQLite + FTS5   │
     ├─────────────────┤
     │ temporal facts  │
     │ provenance      │
     │ typed links     │
     │ namespaces      │
     └────────┬────────┘
              ▼
   ranked, attributable recall
```

## Why

Agent memory often becomes either a giant prompt, an opaque hosted service, or
a vector index that cannot explain why an item was recalled. GridMemory keeps
the small durable layer explicit:

- deterministic IDs and idempotent ingestion;
- namespace isolation for users, agents, teams, and projects;
- `valid_from`, `valid_to`, and `expires_at` temporal boundaries;
- `supersedes` links that retire stale decisions without erasing history;
- source and line-level provenance;
- soft deletion and lossless export/import;
- an auditable ranking score for every result.

It complements full RAG systems. It is the memory kernel underneath them, not a
document-answering model.

## Install

```bash
python -m pip install -e .
```

Python 3.10 or newer. Runtime dependencies: **zero**. FTS5 is used when the
Python SQLite build provides it; a deterministic lexical fallback remains
available otherwise.

## Five-minute tour

The `--db` option goes before the command. If omitted, GridMemory uses
`.gridmemory/gridmemory.db` or `GRIDMEMORY_DB`.

```bash
gridmemory --db hidden-grid.db remember \
  "Field devices must continue working without the cloud." \
  --kind decision --tag edge --importance 0.9

gridmemory --db hidden-grid.db recall "offline field devices" --explain

gridmemory --db hidden-grid.db stats
```

Memories default to the `default` namespace. Cross-namespace recall is always
explicit:

```bash
gridmemory --db hidden-grid.db remember \
  "Serra uses immutable capture manifests." \
  --namespace project/serra --kind decision

gridmemory --db hidden-grid.db recall "capture manifests" \
  --namespace project/serra

gridmemory --db hidden-grid.db recall "capture manifests" --all-namespaces
```

All data commands support JSON where useful:

```bash
gridmemory --db hidden-grid.db recall "capture" --json
gridmemory --db hidden-grid.db list --namespace project/serra --json
```

## Relational recall

Connect facts without duplicating their text:

```bash
gridmemory --db hidden-grid.db link MEMORY_A MEMORY_B \
  --relation requires --weight 0.9

gridmemory --db hidden-grid.db neighbors MEMORY_A
```

A matching memory becomes a retrieval seed. Its one-hop neighbors can enter the
result through a visible `graph` score and a `via` field. Pass `--no-related`
when only direct textual matches are acceptable.

Replace an obsolete decision while preserving the audit trail:

```bash
gridmemory --db hidden-grid.db supersede OLD_MEMORY NEW_MEMORY
```

The old memory remains exportable but disappears from active recall.

## Temporal memory

```bash
gridmemory --db hidden-grid.db remember \
  "The maintenance window starts Tuesday." \
  --valid-from 2026-08-04T08:00:00Z \
  --valid-to 2026-08-04T12:00:00Z

gridmemory --db hidden-grid.db remember \
  "Use the temporary relay endpoint." \
  --expires-at 2026-08-05T00:00:00Z

gridmemory --db hidden-grid.db recall "maintenance relay" \
  --at 2026-08-04T10:00:00Z
```

Recall excludes not-yet-valid, expired, ended, forgotten, and superseded
memories before ranking.

## Ingest files

Markdown headings and paragraphs become provenance-rich chunks. Text, RST,
JSON, JSONL, YAML, and MDX files are also accepted.

```bash
gridmemory --db hidden-grid.db ingest ./docs \
  --namespace project/serra --tag documentation
```

Each memory records its relative document path and source line range. Running
the same ingestion again is idempotent.

OpenClaw workspaces can be indexed without changing their native Markdown
model:

```bash
gridmemory --db openclaw-memory.db ingest \
  ~/.openclaw/workspace/MEMORY.md --namespace openclaw/main

gridmemory --db openclaw-memory.db ingest \
  ~/.openclaw/workspace/memory --namespace openclaw/daily
```

## Portable by design

```bash
gridmemory --db hidden-grid.db export backup.gridmemory.jsonl
gridmemory --db restored.db import backup.gridmemory.jsonl
```

The deterministic JSONL stream preserves IDs, timestamps, metadata, tags,
forgotten records, and links. Import validates IDs against namespace and
content before touching the store.

## Python API

```python
from gridmemory import GridMemory

with GridMemory("hidden-grid.db") as memory:
    project = memory.remember(
        "Serra is the field-vision project.",
        namespace="project/serra",
        kind="fact",
        tags=["vision", "edge"],
    )
    decision = memory.remember(
        "Every capture needs a content checksum.",
        namespace="project/serra",
        kind="decision",
        importance=0.9,
    )
    memory.link(project.memory.id, decision.memory.id, relation="decided")

    for hit in memory.search("Serra vision", namespace="project/serra"):
        print(hit.score, hit.memory.content, hit.components)
```

## Explainable ranking

The current score is intentionally small enough to inspect:

```text
0.65 lexical
+ 0.15 graph
+ 0.10 importance
+ 0.05 confidence
+ 0.05 recency
```

Lexical scoring combines query coverage, term frequency, exact phrase, and tag
matches. Graph scoring uses weighted one-hop links from the strongest textual
seeds. Recency follows a configurable half-life, defaulting to 90 days.

This is deterministic retrieval, not semantic equivalence. Optional embedding
adapters can be added later without changing the storage or portability model.

## Privacy and limits

GridMemory performs no network requests and contains no telemetry. Its SQLite
file is **not encrypted**. Protect it with filesystem permissions or an
encrypted volume when memories are sensitive.

The system does not decide whether a statement is true. `confidence`,
provenance, namespaces, and supersession make that judgment reviewable, but the
caller remains responsible for what it stores.

See [ARCHITECTURE.md](ARCHITECTURE.md) for invariants and
[SECURITY.md](SECURITY.md) for the threat model.

## Development

```bash
python -m unittest discover -s tests -v
python -m compileall -q src tests
```

## Upstream work

GridMemory is an independent implementation. The ideas studied and reuse policy
are documented in [UPSTREAMS.md](UPSTREAMS.md).

## License

MIT © 2026 Makeph.

---

<!-- hiddengrid-agent-stack -->

## Part of the HiddenGrid agent stack

Four small repos, one chain: **vet → run → remember → prove**. Each stands alone,
runs offline, and carries no runtime dependencies outside the standard library.
Together they cover the durable parts an agent needs around the model itself.

| | Repo | What it does |
|---|---|---|
| Vet | [skillhound](https://github.com/Makeph/skillhound) | Deterministic scanner for agent skills and plugins — capability diff, PASS/REVIEW/DENY, SARIF. No LLM, no container, no execution of the target. |
| Run | [gridlet](https://github.com/Makeph/gridlet) | Capability-gated workflow runtime — validated JSON plans, approval gates bound to the resolved step input, crash recovery, tamper-evident journal. |
| Remember | **gridmemory** | Temporal and relational memory in one SQLite file — explainable recall, provenance, typed links, portable JSONL export. |
| Prove | [serra-vision](https://github.com/Makeph/serra-vision) | Evidence-first visual pipeline — content-addressed vault, model-agnostic observation jobs, Merkle manifests that outlive the model. |

You are here: **gridmemory**.

There is also a **HiddenGrid edge stack** for the physical side — controllers,
transport, hub and supervision: [plexus](https://github.com/Makeph/plexus),
[greenhouse](https://github.com/Makeph/greenhouse),
[gorilla-tsc](https://github.com/Makeph/gorilla-tsc) and siblings.
