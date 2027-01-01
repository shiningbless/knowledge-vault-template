"""Send workspace rule changes to a single agent session. Standard library only."""
import fcntl
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse")
LIMIT = 4200


def fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sources(root, client):
    paths = [root / "AGENTS.md"]
    if client == "claude":
        paths.append(root / "CLAUDE.md")
    folder = root / ".agents/rules"
    if folder.is_dir() and folder.resolve() == folder:
        paths.extend(sorted(folder.rglob("*.md")))
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in paths
        if p.is_file() and p.resolve() == p
    }


def message(texts, changes, first):
    summary = "知識庫の現在のルールです。以前の版と異なる場合は最新版を参照してください。"
    if not first:
        summary += "\n変更・削除されたファイル：" + "、".join(changes)[:650]
    parts = [summary]
    names = ["AGENTS.md", "CLAUDE.md"]
    if not first:
        names += [n for n in changes if n not in names]
    for name in names:
        if name not in texts:
            continue
        section = "\n" + name + "\n" + texts[name].strip()
        if sum(map(len, parts)) + len(section) <= LIMIT:
            parts.append(section)
        else:
            parts.append("\n作業前に " + name + " の全文を読み直してください。")
    return "".join(parts) + "\n適用する個別ルールは必要なものだけ最新のファイルで確認してください。"


def state_path(root, client, data):
    folder = Path(tempfile.gettempdir()) / ("vault-rule-state-" + str(os.getuid()))
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("unsafe state directory")
    identity = [str(root), client, data["session_id"], data.get("agent_id") or ""]
    return folder / fingerprint(json.dumps(identity))


def update(root, client, data, event):
    path = state_path(root, client, data)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            old = json.loads(stream.read())
        except ValueError:
            old = {}
        if not isinstance(old, dict):
            old = {}
        texts = sources(root, client)
        current = {n: fingerprint(t) for n, t in texts.items()}
        changes = sorted(k for k in old.keys() | current.keys() if old.get(k) != current.get(k))
        reset = event == "SessionStart" and data.get("source") in ("compact", "clear", "resume", "fork")
        if not changes and not reset:
            return None
        result = message(texts, changes, not old or reset)
        stream.seek(0)
        json.dump(current, stream)
        stream.truncate()
        return result


def notify(client, event, data, root=ROOT):
    if client not in ("codex", "claude") or event not in EVENTS or not data.get("session_id"):
        return
    if data.get("hook_event_name", event) != event:
        return
    if data.get("cwd"):
        cwd = Path(data["cwd"]).resolve()
        if root != cwd and root not in cwd.parents:
            return
    try:
        context = update(root, client, data, event)
    except (OSError, UnicodeError):
        context = "ルールの更新を確認できません。作業前に AGENTS.md と該当ルールを確認してください。"
    if context:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": event, "additionalContext": context
        }}, ensure_ascii=False))


if __name__ == "__main__":
    notify(sys.argv[1], sys.argv[2], json.load(sys.stdin))
