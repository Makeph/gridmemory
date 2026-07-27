# Security policy

## Reporting a vulnerability

Do not publish an issue containing real memories, database files, private paths,
or an exploit that bypasses namespace or temporal filtering. Until private
GitHub security advisories are enabled, use the contact address on the Makeph
profile with a redacted reproducer.

Include the GridMemory version, Python and SQLite versions, operating system,
expected result, and observed result.

## Security properties

GridMemory must:

- make no network requests and include no telemetry;
- never execute or import ingested content;
- skip symbolic links during directory ingestion;
- keep cross-namespace recall explicit;
- enforce temporal and supersession filters during graph expansion;
- validate JSONL record types, deterministic IDs, links, bounds, and timestamps;
- import an export transactionally or leave the destination unchanged;
- treat FTS as a rebuildable index, never as authoritative storage;
- soft-delete by default so accidental forgetting remains recoverable;
- fail closed on unsupported database and export versions.

## Operator responsibilities

The database is not encrypted. Use operating-system permissions, an encrypted
volume, and separate files for trust domains that must not share an operator.

Ingested text may contain prompt injection. GridMemory stores and retrieves text;
it does not make retrieved instructions trustworthy. Agents must preserve their
instruction hierarchy and treat memory as untrusted evidence.

Portable exports include deleted memories, metadata, source references, and
links so that a restore is lossless. Protect them like the original database.

SQLite WAL and SHM sidecar files can temporarily contain recent content. Include
them in storage and backup policies.
