from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from gridmemory import GridMemory


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary.name) / "memory.db"
        self.store = GridMemory(self.database)

    def tearDown(self) -> None:
        self.store.close()
        self.temporary.cleanup()

    def test_remember_is_deterministic_and_merges_tags(self) -> None:
        first = self.store.remember(
            "HiddenGrid is local-first.",
            namespace="team/core",
            kind="fact",
            tags=["architecture"],
            importance=0.6,
        )
        second = self.store.remember(
            "  HiddenGrid   is local-first.  ",
            namespace="team/core",
            kind="fact",
            tags=["product"],
            importance=0.9,
        )

        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.memory.id, second.memory.id)
        self.assertEqual(second.memory.tags, ("architecture", "product"))
        self.assertEqual(second.memory.importance, 0.9)
        self.assertEqual(self.store.stats()["active_memories"], 1)

    def test_namespace_isolation_and_cross_namespace_opt_in(self) -> None:
        private = self.store.remember(
            "The launch code is violet.",
            namespace="agent/private",
        )
        self.store.remember(
            "The public launch guide is ready.",
            namespace="shared",
        )

        private_hits = self.store.search("launch", namespace="agent/private")
        all_hits = self.store.search("launch", namespace=None)

        self.assertEqual([hit.memory.id for hit in private_hits], [private.memory.id])
        self.assertEqual(len(all_hits), 2)

    def test_lexical_phrase_ranks_above_partial_match(self) -> None:
        exact = self.store.remember(
            "Edge agents operate offline by default.",
            kind="decision",
        )
        self.store.remember(
            "Agents can coordinate through the mesh while online.",
            kind="note",
            importance=1.0,
        )

        hits = self.store.search("agents operate offline", include_related=False)

        self.assertEqual(hits[0].memory.id, exact.memory.id)
        self.assertGreater(hits[0].components["lexical"], hits[1].components["lexical"])

    def test_graph_expansion_recalls_related_memory(self) -> None:
        project = self.store.remember(
            "Project Serra is the field vision system.",
            tags=["serra"],
        )
        decision = self.store.remember(
            "Use an immutable event log for every capture.",
            kind="decision",
        )
        self.store.link(project.memory.id, decision.memory.id, relation="decided")

        hits = self.store.search("Serra vision", include_related=True)
        by_id = {hit.memory.id: hit for hit in hits}

        self.assertIn(project.memory.id, by_id)
        self.assertIn(decision.memory.id, by_id)
        self.assertEqual(by_id[decision.memory.id].components["lexical"], 0.0)
        self.assertGreater(by_id[decision.memory.id].components["graph"], 0.0)

    def test_expiry_forget_and_supersession_hide_stale_memories(self) -> None:
        now = datetime.now(timezone.utc)
        expired = self.store.remember(
            "Temporary launch window is Monday.",
            expires_at=now - timedelta(minutes=1),
        )
        old = self.store.remember("Deploy production in Paris.", kind="decision")
        new = self.store.remember("Deploy production in Lyon.", kind="decision")
        self.store.supersede(old.memory.id, new.memory.id)
        forgotten = self.store.remember("Forget this launch note.")
        self.assertTrue(self.store.forget(forgotten.memory.id))

        hits = self.store.search("launch production deploy", namespace="default")
        ids = {hit.memory.id for hit in hits}

        self.assertNotIn(expired.memory.id, ids)
        self.assertNotIn(old.memory.id, ids)
        self.assertNotIn(forgotten.memory.id, ids)
        self.assertIn(new.memory.id, ids)

    def test_future_validity_can_be_queried_at_a_later_time(self) -> None:
        now = datetime.now(timezone.utc)
        future = self.store.remember(
            "The new retention policy becomes active.",
            valid_from=now + timedelta(days=1),
        )

        current = self.store.search("retention policy", at=now)
        later = self.store.search("retention policy", at=now + timedelta(days=2))

        self.assertNotIn(future.memory.id, {hit.memory.id for hit in current})
        self.assertIn(future.memory.id, {hit.memory.id for hit in later})

    def test_reopen_preserves_memories_and_search(self) -> None:
        memory = self.store.remember("Portable memory survives process restarts.")
        self.store.close()
        self.store = GridMemory(self.database)

        restored = self.store.get(memory.memory.id)
        hits = self.store.search("process restarts")

        self.assertIsNotNone(restored)
        self.assertEqual(hits[0].memory.id, memory.memory.id)

    def test_search_falls_back_when_fts5_is_unavailable(self) -> None:
        memory = self.store.remember("Fallback retrieval remains deterministic.")
        self.store._fts_available = False

        hits = self.store.search("fallback deterministic")

        self.assertEqual(hits[0].memory.id, memory.memory.id)


if __name__ == "__main__":
    unittest.main()
