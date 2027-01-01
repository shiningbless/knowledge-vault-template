import tempfile
import unittest
from pathlib import Path

import indexer
import vault
from search import edges


class TestMemory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("プロジェクト", "知識", "ノウハウ"):
            (self.root / name).mkdir()
        self.note = self.root / "知識/test.md"
        self.db = indexer.connect(":memory:")
        self.addCleanup(self.db.close)

    def update(self, body):
        name = str(self.note.relative_to(self.root))
        prior = vault.history(self.db, name)
        rev = prior[0]["revision"] if prior else "new"
        return {"changed": len(vault.commit(self.db, [(name, body.encode(), rev)]))}

    def test_boundaries(self):
        self.update(
            "記憶｜A｜担当｜旧｜2026-01-01｜2026-02-01\n記憶｜A｜担当｜新｜2026-02-01｜\n## 2026-01-01 ログ"
        )
        self.assertFalse(edges(self.db, at="2025-12-31"))
        self.assertEqual([r["object"] for r in edges(self.db, at="2026-01-31")], ["旧"])
        self.assertEqual([r["object"] for r in edges(self.db, at="2026-02-01")], ["新"])
        self.assertFalse(edges(self.db, verified=True))
        self.assertEqual(len(edges(self.db, history=True)), 3)

    def test_sync(self):
        self.update("原因：前")
        self.assertEqual(self.update("原因：前")["changed"], 0)
        self.update("原因：後")
        self.assertFalse(edges(self.db, "前"))
        vault.commit(self.db, [("知識/test.md", None, 2)])
        self.assertFalse(edges(self.db))

    def test_rollback(self):
        self.update("失敗：例")
        for day in ("2026-02-29", "2026-2-1", ""):
            with self.assertRaises(ValueError):
                self.update(f"記憶｜A｜担当｜B｜{day}｜")
            self.assertEqual(len(edges(self.db, "例")), 1)

    def test_scope(self):
        (self.root / "知識/external.md").symlink_to(self.note)
        (self.root / "知識/資料").mkdir()
        (self.root / "知識/資料/test.md").write_text("原因：除外")
        self.note.write_text("```\n原因：除外\n```\n原因：採用")
        vault.migrate(self.db, self.root)
        self.assertEqual(len(edges(self.db)), 2)
        self.assertEqual(edges(self.db, "採用")[0]["line"], 4)

    def test_tasks(self):
        self.note = self.root / "プロジェクト/ダッシュボード.md"
        self.update(
            "| ID | 行動 | 担当 | 状態 | 期限 |\n| T001 | 検証 | 太郎 | 未実施 | 未定 |"
        )
        (row,) = edges(self.db, "太郎", relation="担当")
        self.assertEqual((row["state"], row["due"]), ("未実施", "未定"))
        self.assertFalse(edges(self.db, at="2027-01-01"))

    def test_verified(self):
        self.update(
            "---\nlifecycle: verified\n---\n記憶｜A｜担当｜B｜2026-01-01｜\n原因：候補"
        )
        self.assertEqual(len(edges(self.db, verified=True)), 1)


if __name__ == "__main__":
    unittest.main()
