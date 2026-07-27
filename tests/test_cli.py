from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from gridmemory.cli import main


class CliTests(unittest.TestCase):
    def test_remember_recall_and_stats_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / "memory.db")
            remembered = StringIO()
            with redirect_stdout(remembered):
                remember_code = main(
                    [
                        "--db",
                        database,
                        "remember",
                        "HiddenGrid works at the edge.",
                        "--kind",
                        "fact",
                        "--tag",
                        "edge",
                        "--json",
                    ]
                )
            memory_id = json.loads(remembered.getvalue())["memory"]["id"]

            recalled = StringIO()
            with redirect_stdout(recalled):
                recall_code = main(
                    [
                        "--db",
                        database,
                        "recall",
                        "edge",
                        "--json",
                    ]
                )
            stats = StringIO()
            with redirect_stdout(stats):
                stats_code = main(["--db", database, "stats", "--json"])

        self.assertEqual(remember_code, 0)
        self.assertEqual(recall_code, 0)
        self.assertEqual(stats_code, 0)
        self.assertEqual(json.loads(recalled.getvalue())[0]["memory"]["id"], memory_id)
        self.assertEqual(json.loads(stats.getvalue())["active_memories"], 1)

    def test_link_then_graph_recall(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / "memory.db")

            def remember(content: str) -> str:
                output = StringIO()
                with redirect_stdout(output):
                    code = main(
                        ["--db", database, "remember", content, "--json"]
                    )
                self.assertEqual(code, 0)
                return json.loads(output.getvalue())["memory"]["id"]

            first = remember("Serra captures field imagery.")
            second = remember("Store checksums for every artifact.")
            with redirect_stdout(StringIO()):
                link_code = main(
                    [
                        "--db",
                        database,
                        "link",
                        first,
                        second,
                        "--relation",
                        "requires",
                    ]
                )
            output = StringIO()
            with redirect_stdout(output):
                recall_code = main(
                    ["--db", database, "recall", "Serra imagery", "--json"]
                )
            ids = {
                hit["memory"]["id"] for hit in json.loads(output.getvalue())
            }

        self.assertEqual(link_code, 0)
        self.assertEqual(recall_code, 0)
        self.assertEqual(ids, {first, second})

    def test_invalid_metadata_is_an_operational_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / "memory.db")
            stderr = StringIO()
            with redirect_stdout(StringIO()), redirect_stderr(stderr):
                code = main(
                    [
                        "--db",
                        database,
                        "remember",
                        "value",
                        "--metadata",
                        "[]",
                    ]
                )

        self.assertEqual(code, 1)
        self.assertIn("metadata must be a JSON object", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
