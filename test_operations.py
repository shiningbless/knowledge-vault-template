import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import indexer
import projection
import queries
import records
import storage
import vault
from search import edges


class Operations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for folder in vault.GROUPS:
            (self.root / folder).mkdir()
        self.path = self.root / "知識/例.md"
        self.path.write_text("項目\n" * 200 + "見つけたい本文です\n")
        self.db = indexer.connect(self.root / "test.sqlite")
        self.addCleanup(self.db.close)
        vault.migrate(self.db, self.root)

    def change(self, text=None):
        row = vault.get(self.db, "知識/例.md")
        raw = text.encode() if text is not None else None
        return vault.commit(self.db, [(row["path"], raw, row["id"])])

    def test_records(self):
        self.change("---\nlifecycle: draft\n---\n# 主担当")

        def save(rev, entry, close=False):
            return records.write(self.db, "知識/例.md", entry, rev, close)

        rev = vault.get(self.db, "知識/例.md")["id"]
        line = "記憶｜展示会｜主担当｜青木｜2025-01-01｜"
        next_rev = save(rev, line)[0]["revision"]
        with self.assertRaises(ValueError):
            save(rev, line)
        self.assertFalse(save(next_rev, line))
        with self.assertRaises(ValueError):
            save(next_rev, "記憶｜展示会｜主担当｜山田｜2025-02-01｜")
        self.assertEqual(vault.get(self.db, "知識/例.md")["id"], next_rev)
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
        self.change("置き換え")
        self.assertFalse(queries.fulltext(self.db, "見つけたい", "", False, 1))
        self.change()
        self.assertFalse(queries.fulltext(self.db, "置き換え", "", False, 1))
        storage.check(self.db)

    def test_overlap(self):
        self.change(
            "記憶｜A｜状態｜B｜2026-01-01｜2026-04-01\n記憶｜A｜状態｜C｜2026-03-01｜"
        )
        self.assertEqual(queries.audit(self.db, "")[0]["warning"], "要照合")

    def test_graph(self):
        self.change("記憶｜A｜担当｜B｜2026-01-01｜\n記憶｜B｜所属｜C｜2026-03-01｜")
        self.assertEqual(len(queries.related(self.db, "A", "", "2026-02-01", 2, 5)), 1)
        self.assertEqual(len(queries.related(self.db, "A", "", "2026-04-01", 2, 5)), 2)

    def test_archived(self):
        self.change("---\nlifecycle: archived\n---\n記憶｜A｜担当｜B｜2026-01-01｜")
        self.assertFalse(edges(self.db, at="2026-02-01"))
        self.assertTrue(edges(self.db, history=True))

    def test_backup_restore(self):
        dest = self.root / "snapshots"
        saved = storage.backup(self.db, dest)
        self.change()
        with self.assertRaises(ValueError):
            storage.restore(self.db, saved, self.root / "別", dest)
        rollback = storage.restore(self.db, saved, self.root, dest)["rollback"]
        self.assertTrue(Path(rollback).exists())
        self.assertTrue(queries.fulltext(self.db, "本文", "", False, 1))
        self.assertTrue(queries.fulltext(self.db, "本文", "", False, 1))

    def test_rebuild_and_root_guard(self):
        with self.assertRaises(ValueError):
            vault.bound(self.db, self.root / "別")
        vault.rebuild(self.db)
        storage.check(self.db)
        self.assertEqual(self.db.execute("select count(*) from docs").fetchone()[0], 1)

    def test_migrate_only_once(self):
        self.path.write_text("外部変更")
        with self.assertRaises(ValueError):
            vault.migrate(self.db, self.root)
        vault.rebuild(self.db)
        self.assertTrue(queries.fulltext(self.db, "本文", "", False, 1))
        self.assertFalse(queries.fulltext(self.db, "外部変更", "", False, 1))

    def test_projection(self):
        def sync():
            return projection.materialize(self.db, self.root, self.root / ".state")

        sync()
        self.assertFalse(self.path.stat().st_mode & 0o222)
        self.assertEqual(sync()["rendered"], 0)
        self.path.chmod(0o600)
        self.path.write_text("直接編集")
        saved = sync()["conflicts"]
        self.assertEqual(Path(saved[0]).read_text(), "直接編集")
        self.assertIn("本文", self.path.read_text())
        self.path.unlink()
        self.assertEqual(sync()["rendered"], 1)
        self.change()
        sync()
        self.assertFalse(self.path.exists())
        self.assertEqual(len(vault.history(self.db, "知識/例.md")), 2)
        self.assertIn("本文", vault.get(self.db, "知識/例.md", 1)["raw"].decode())

    def test_batch(self):
        with self.assertRaises(ValueError):
            vault.commit(
                self.db, [("知識/a.md", b"A", "new"), ("知識/例.md", b"B", 999)]
            )
        self.assertFalse(vault.history(self.db, "知識/a.md"))
        with self.assertRaises(ValueError):
            vault.commit(self.db, [("知識/../AGENTS.md", b"test", "new")])

    def test_links(self):
        self.path.unlink()
        self.path.symlink_to(self.root / "other")
        with self.assertRaises(ValueError):
            projection.materialize(self.db, self.root, self.root)
        self.assertFalse((self.root / "other").exists())

    def test_grep(self):
        projection.materialize(self.db, self.root, self.root)
        if not __import__("shutil").which("rg"):
            self.skipTest("requires ripgrep")
        self.assertEqual(
            projection.grep(self.db, self.root, "本文|別", "", 1, False)[0]["line"], 201
        )

    def test_parallel_cli(self):
        env = dict(
            os.environ, VAULT_ROOT=str(self.root), VAULT_STATE=str(self.root / ".cache")
        )

        subprocess.run(
            [
                sys.executable,
                "-B",
                str(Path(__file__).with_name("search.py")),
                "migrate",
            ],
            env=env,
            check=True,
            capture_output=True,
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
