"""Install project-local hooks, keeping unrelated entries intact."""
import json
import os
import shlex
import tempfile
from pathlib import Path

from config import HERE, ROOT

SCRIPT = ".agents/scripts/vault_rules.py"
CONFIGS = {"codex": ".codex/hooks.json", "claude": ".claude/settings.json"}
EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse")


def write(path, body):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() == body:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(body)
            f.flush()
            os.fchmod(f.fileno(), path.stat().st_mode & 0o777 if path.exists() else 0o600)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def merged(path, client, script, events):
    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    hooks = settings.setdefault("hooks", {})
    for event in events:
        groups = hooks.setdefault(event, [])
        command = "python3 -I -B -S " + shlex.quote(str(script)) + " " + client + " " + event
        match = [h for g in groups for h in g.get("hooks", [])
                 if h.get("command", "").startswith("python3 -I -B -S ")
                 and h.get("command", "").endswith(("vault_rules.py " + client + " " + event,
                                                     "vault_rules.py' " + client + " " + event))]
        if match:
            for handler in match:
                handler["command"] = command
        else:
            groups.append({"hooks": [{"type": "command", "command": command, "timeout": 5}]})
    return (json.dumps(settings, indent=2, ensure_ascii=False) + "\n").encode()


def install(root=ROOT, events=EVENTS):
    root = root.resolve()
    if not (root / "AGENTS.md").is_file() or root == Path.home() or root == HERE:
        raise ValueError("知識庫のルートを指定してください")
    for name in [SCRIPT, *CONFIGS.values()]:
        path = root / name
        if path.resolve() != path or path.is_symlink():
            raise ValueError("リンク経由のフック設定は変更できません")
    script = root / SCRIPT
    changes = {script: (HERE / "template" / SCRIPT).read_bytes()}
    for client, rel in CONFIGS.items():
        changes[root / rel] = merged(root / rel, client, script, events)
    for path, body in changes.items():
        write(path, body)


if __name__ == "__main__":
    install()
