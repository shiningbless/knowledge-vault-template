import concurrent.futures
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

from install_hooks import CONFIGS, install


class HookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.root = self.folder / "example vault"
        self.root.mkdir()
        (self.root / "AGENTS.md").write_text("SQLiteが正本")
        (self.root / "CLAUDE.md").write_text("Claude用")
        (self.root / ".agents/rules").mkdir(parents=True)
        install(self.root)

    def call(self, client="codex", event="UserPromptSubmit", **extra):
        config = json.loads((self.root / CONFIGS[client]).read_text())
        command = config["hooks"][event][-1]["hooks"][0]["command"]
        payload = dict(session_id="s1", cwd=str(self.root), hook_event_name=event)
        payload.update(extra)
        proc = subprocess.run(shlex.split(command), cwd=self.root, capture_output=True,
                              text=True, input=json.dumps(payload), check=True,
                              env=dict(os.environ, TMPDIR=str(self.folder)))
        if not proc.stdout:
            return ""
        result = json.loads(proc.stdout)["hookSpecificOutput"]
        self.assertEqual(result["hookEventName"], event)
        self.assertNotIn("permissionDecision", result)
        return result["additionalContext"]

    def test_sessions_and_clients(self):
        self.assertIn("SQLite", self.call())
        self.assertFalse(self.call(event="PreToolUse"))
        self.assertIn("Claude用", self.call("claude"))
        self.assertIn("SQLite", self.call(session_id="s2"))
        self.assertIn("SQLite", self.call(agent_id="sub"))
        self.assertFalse(self.call())
        (self.root / "AGENTS.md").write_text("新しい規則")
        for client in CONFIGS:
            self.assertIn("新しい規則", self.call(client, "PreToolUse"))
            self.assertFalse(self.call(client))

    def test_compaction_and_rule_changes(self):
        self.call()
        rule = self.root / ".agents/rules/記録.md"
        rule.write_text("版番号を確認")
        self.assertIn("版番号を確認", self.call())
        rule.unlink()
        self.assertIn("記録.md", self.call())
        self.assertFalse(self.call())
        self.assertIn("SQLite", self.call(event="SessionStart", source="compact"))

    def test_parallel(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(bool(v) for v in pool.map(lambda _: self.call(), range(6))), 1)

    def test_scope(self):
        self.assertFalse(self.call(cwd=str(self.folder)))
        self.assertFalse(self.call(session_id=""))
        (self.root / ".agents/rules/skip.md").symlink_to(self.root / "CLAUDE.md")
        self.assertNotIn("Claude用", self.call())
        self.assertFalse(self.call())

    def test_preserve_settings(self):
        for name in CONFIGS.values():
            path = self.root / name
            data = json.loads(path.read_text())
            data["other"] = 3
            data["hooks"]["PreToolUse"].insert(0, {"hooks": [{"type":"command", "command":"true"}]})
            path.write_text(json.dumps(data))
        install(self.root)
        install(self.root)
        for name in CONFIGS.values():
            data = json.loads((self.root / name).read_text())
            self.assertEqual(data["other"],3)
            self.assertEqual(len(data["hooks"]["PreToolUse"]),2)
            self.assertEqual(data["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "true")

    def test_never_follow_settings_symlink(self):
        p=self.root/CONFIGS["claude"]
        p.unlink()
        p.symlink_to(self.root / "AGENTS.md")
        with self.assertRaises(ValueError):
            install(self.root)
