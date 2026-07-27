# Upstream projects and reuse policy

GridMemory is an original, zero-runtime-dependency implementation. No source
files were copied from the projects below.

The design was informed by:

- [HKUDS/LightRAG](https://github.com/HKUDS/LightRAG) — graph-enhanced
  retrieval and explicit knowledge export (MIT).
- [HKUDS/MiniRAG](https://github.com/HKUDS/MiniRAG) — lightweight
  topology-enhanced retrieval suitable for constrained devices (MIT).
- [OpenClaw memory](https://github.com/openclaw/openclaw/blob/main/docs/concepts/memory.md)
  — inspectable Markdown memory, daily notes, and explicit local persistence
  (MIT repository).
- [steipete/birdclaw](https://github.com/steipete/birdclaw) — local-first,
  Git-backed archive archaeology and durable source ownership.

## Deliberate differences

- GridMemory does not generate answers or require an LLM.
- SQLite is the complete default deployment.
- Ranking is deterministic and returned as score components.
- Validity, expiry, supersession, tombstones, and namespaces are first-class.
- JSONL, rather than a service API, is the durable interchange boundary.

## Reuse policy

- Generic fixes belong upstream when they apply there.
- Imported code must retain its copyright and license notice.
- A repository without a clear reuse license is reference material only.
- This file must be updated when code or a substantial algorithm is
  incorporated.
