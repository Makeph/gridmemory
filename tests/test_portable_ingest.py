from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from gridmemory import GridMemory
from gridmemory.ingest import ingest_path
from gridmemory.normalize import chunk_text
from gridmemory.portable import import_export, render_export


class PortableAndIngestTests(unittest.TestCase):
    def test_export_import_preserves_memories_links_and_deletions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with GridMemory(root / "source.db") as source:
                first = source.remember(
                    "A provenance-rich memory.",
                    namespace="shared",
                    tags=["provenance"],
                    metadata={"owner": "makeph"},
                )
                second = source.remember(
                    "A related architectural decision.",
                    namespace="shared",
                    kind="decision",
                )
                source.link(first.memory.id, second.memory.id, relation="supports")
                deleted = source.remember("A deliberately forgotten note.")
                source.forget(deleted.memory.id)
                payload = render_export(source)

            with GridMemory(root / "destination.db") as destination:
                result = import_export(destination, payload)
                exported_again = render_export(destination)
                restored = destination.get(first.memory.id)
                deleted_restored = destination.get(
                    deleted.memory.id, include_deleted=True
                )

        self.assertEqual(result, {"memories": 3, "links": 1})
        self.assertEqual(payload, exported_again)
        self.assertEqual(restored.metadata["owner"], "makeph")
        self.assertIsNotNone(deleted_restored.deleted_at)

    def test_import_rejects_missing_header(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with GridMemory(Path(directory) / "memory.db") as store:
                with self.assertRaisesRegex(ValueError, "export header"):
                    import_export(store, '{"type":"memory","value":{}}\n')

    def test_import_rolls_back_everything_when_a_link_is_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with GridMemory(root / "source.db") as source:
                memory = source.remember("A valid portable memory.")
                payload = render_export(source)
            invalid_link = {
                "type": "link",
                "value": {
                    "from_id": memory.memory.id,
                    "to_id": "gm_missing",
                    "relation": "related",
                    "weight": 1.0,
                    "created_at": memory.memory.created_at,
                    "metadata": {},
                },
            }
            payload += json.dumps(invalid_link) + "\n"

            with GridMemory(root / "destination.db") as destination:
                with self.assertRaisesRegex(ValueError, "missing memory"):
                    import_export(destination, payload)
                active = destination.stats()["active_memories"]

        self.assertEqual(active, 0)

    def test_markdown_ingestion_tracks_provenance_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            documents = root / "docs"
            documents.mkdir()
            (documents / "architecture.md").write_text(
                "# Architecture\n\n"
                "GridMemory keeps durable facts in SQLite.\n\n"
                "## Retrieval\n\n"
                "Search combines lexical evidence with graph topology.\n",
                encoding="utf-8",
            )
            (documents / "ignored.png").write_bytes(b"\x89PNG")

            with GridMemory(root / "memory.db") as store:
                first = ingest_path(
                    store,
                    documents,
                    namespace="hidden-grid",
                    tags=["docs"],
                )
                second = ingest_path(
                    store,
                    documents,
                    namespace="hidden-grid",
                    tags=["docs"],
                )
                memories = store.list(namespace="hidden-grid")

        self.assertEqual(first.files_seen, 2)
        self.assertEqual(first.files_ingested, 1)
        self.assertEqual(first.memories_created, 2)
        self.assertEqual(second.memories_created, 0)
        self.assertEqual(second.memories_existing, 2)
        self.assertEqual(len(memories), 2)
        self.assertTrue(all(memory.source == "file" for memory in memories))
        self.assertTrue(
            all(memory.source_ref.startswith("architecture.md#L") for memory in memories)
        )

    def test_ingestion_skips_symbolic_links(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            documents = root / "docs"
            documents.mkdir()
            outside = root / "outside.md"
            outside.write_text("Secret material outside the ingest root.", encoding="utf-8")
            link = documents / "escape.md"
            try:
                link.symlink_to(outside)
            except OSError as exc:
                self.skipTest(f"symbolic links unavailable: {exc}")

            with GridMemory(root / "memory.db") as store:
                result = ingest_path(store, documents)
                count = store.stats()["active_memories"]

        self.assertEqual(count, 0)
        self.assertIn("symbolic links are not ingested", result.skipped[0])

    def test_very_long_heading_cannot_break_chunk_bounds(self) -> None:
        chunks = chunk_text(
            "# " + ("architecture " * 100) + "\n\n" + ("content " * 300),
            max_chars=400,
        )

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk.content) <= 400 for chunk in chunks))


if __name__ == "__main__":
    unittest.main()
