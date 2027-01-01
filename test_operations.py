import concurrent.futures
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import indexer
import queries
import records
import storage
from search import edges


class Operations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for folder in indexer.GROUPS:
            (self.root / folder).mkdir()
        self.path = self.root / "知識/例.md"
        self.path.write_text("項目\n" * 200 + "見つけたい本文です\n")
        self.db = indexer.connect(self.root / "test.sqlite")
        self.addCleanup(self.db.close)
        indexer.sync(self.db, self.root)

    def test_records(self):
        self.path.write_text("---\nlifecycle: draft\n---\n# 主担当")
        indexer.sync(self.db, self.root)

        def save(rev, entry, close=False):
            return records.write(self.db, self.root, "知識/例.md", entry, rev, close)

        rev = records.version(self.path.read_bytes())
        line = "記憶｜展示会｜主担当｜青木｜2025-01-01｜"
        next_rev = save(rev, line)["revision"]
        with self.assertRaises(ValueError):
            save(rev, line)
        self.assertFalse(save(next_rev, line)["changed"])
        with self.assertRaises(ValueError):
            save(next_rev, "記憶｜展示会｜主担当｜山田｜2025-02-01｜")
        self.assertEqual(records.version(self.path.read_bytes()), next_rev)
        save(next_rev, line + "2025-03-01", True)
        self.assertFalse(edges(self.db, at="2025-03-01"))
        self.assertEqual(len(edges(self.db, at="2025-02-28")), 1)

    def test_protected(self):
        for status in ("verified", "archived", "reviewed"):
            with self.assertRaises(ValueError):
                records.amend(
                    f"---\nlifecycle: {status}\n---\n".encode(),
                    "記憶｜A｜状態｜B｜2025-01-01｜",
                    False,
                )

    def test_fts(self):
        for q in ["見つけたい", "本文", "本"]:
            self.assertEqual(queries.fulltext(self.db, q, "", False, 1)[0]["line"], 201)
        self.assertFalse(queries.fulltext(self.db, '" OR *', "", False, 10))
        self.path.write_text("置き換え")
        indexer.sync(self.db, self.root)
        self.assertFalse(queries.fulltext(self.db, "見つけたい", "", False, 1))
        self.path.unlink()
        indexer.sync(self.db, self.root)
        self.assertFalse(queries.fulltext(self.db, "置き換え", "", False, 1))
        storage.check(self.db)

    def test_overlap(self):
        self.path.write_text(
            "記憶｜A｜状態｜B｜2026-01-01｜2026-04-01\n記憶｜A｜状態｜C｜2026-03-01｜"
        )
        indexer.sync(self.db, self.root)
        self.assertEqual(queries.audit(self.db, "")[0]["warning"], "要照合")

    def test_graph(self):
        self.path.write_text(
            "記憶｜A｜担当｜B｜2026-01-01｜\n記憶｜B｜所属｜C｜2026-03-01｜"
        )
        indexer.sync(self.db, self.root)
        self.assertEqual(len(queries.related(self.db, "A", "", "2026-02-01", 2, 5)), 1)
        self.assertEqual(len(queries.related(self.db, "A", "", "2026-04-01", 2, 5)), 2)

    def test_archived(self):
        self.path.write_text(
            "---\nlifecycle: archived\n---\n記憶｜A｜担当｜B｜2026-01-01｜"
        )
        indexer.sync(self.db, self.root)
        self.assertFalse(edges(self.db, at="2026-02-01"))
        self.assertTrue(edges(self.db, history=True))

    def test_backup_restore(self):
        dest = self.root / "snapshots"
        saved = storage.backup(self.db, dest)
        self.path.unlink()
        indexer.sync(self.db, self.root)
        with self.assertRaises(ValueError):
            storage.restore(self.db, saved, self.root / "別", dest)
        rollback = storage.restore(self.db, saved, self.root, dest)["rollback"]
        self.assertTrue(Path(rollback).exists())
        self.assertTrue(queries.fulltext(self.db, "本文", "", False, 1))
        indexer.sync(self.db, self.root)
        self.assertFalse(queries.fulltext(self.db, "本文", "", False, 1))

    def test_rebuild_and_root_guard(self):
        with self.assertRaises(ValueError):
            indexer.sync(self.db, self.root / "別", True)
        indexer.sync(self.db, self.root, True)
        storage.check(self.db)
        self.assertEqual(self.db.execute("select count(*) from docs").fetchone()[0], 1)

    def test_upgrade(self):
        old = sqlite3.connect(self.root / "old.sqlite")
        old.executescript(indexer.SCHEMA)
        old.execute("insert into docs(path,digest) values('知識/例.md','v1')")
        old.commit()
        old.close()
        db = indexer.connect(self.root / "old.sqlite")
        self.addCleanup(db.close)
        indexer.sync(db, self.root)
        self.assertTrue(queries.fulltext(db, "本文", "", False, 1))
        storage.check(db)

    def test_parallel_cli(self):
        env = dict(
            os.environ, VAULT_ROOT=str(self.root), VAULT_STATE=str(self.root / ".cache")
        )

        def run(_):
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(Path(__file__).with_name("search.py")),
                    "text",
                    "本文",
                ],
                env=env,
                capture_output=True,
                timeout=25,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)["件数"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(run, range(8))), [1] * 8)
