"""Record dated evidence in a draft note, then refresh the disposable index."""

import hashlib
import os
import re
import tempfile
from datetime import date
from pathlib import Path

from indexer import extract, fact, metadata, sync
from queries import audit


def version(raw):
    return hashlib.sha256(raw).hexdigest()


def inspect_note(db, root, name):
    row = db.execute("select digest from docs where path=?", (name,)).fetchone()
    if not row:
        raise ValueError("索引にある相対パスを指定してください")
    path = root / name
    if (
        path.resolve() != root.resolve() / name
        or path.is_symlink()
        or path.stat().st_nlink != 1
    ):
        raise ValueError("リンクは編集できません")
    raw = path.read_bytes()
    if hashlib.sha256(b"4" + raw).hexdigest() != row[0]:
        raise ValueError("同期後に変更されました")
    return path, raw


def amend(raw, entry, close):
    text = raw.decode("utf-8")
    if "\r" in text or text.startswith("\ufeff"):
        raise ValueError("編集対象は UTF-8・LF のノートです")
    meta, offset = metadata(text)
    if meta.get("lifecycle") != "draft":
        raise ValueError("draft のノートだけを変更できます")
    if any(ord(c) < 32 for c in entry) or not entry.startswith("記憶｜"):
        raise ValueError("記憶の行を指定してください")
    values = fact(entry)
    if close and not values[4]:
        raise ValueError("終了日を含めてください")
    lines = text.split("\n")
    rows = list(extract("note.md", lines, offset, "", "", ""))
    matches = [r[0] for r in rows if r[-1] == "明記" and r[1:5] == values[:4]]
    if any(lines[n - 1] == entry for n in matches):
        return raw
    if close:
        if (
            len(matches) != 1
            or lines[matches[0] - 1] != entry.rsplit("｜", 1)[0] + "｜"
        ):
            raise ValueError("対応する未終了の行を一意に特定できません")
        lines[matches[0] - 1] = entry
        text = "\n".join(lines)
    elif matches:
        raise ValueError("既存の期間を確認してください")
    else:
        text = text + ("\n" if text.endswith("\n") else "\n\n") + entry + "\n"
    header, body = text.split("\n", offset)[0:offset], text.split("\n", offset)[-1]
    header = [
        re.sub("^updated:.*$", f"updated: {date.today().isoformat()}", line)
        for line in header
    ]
    return ("\n".join(header + [body])).encode()


def write(db, root, name, entry, expected, close=False):
    path, raw = inspect_note(db, root, name)
    if version(raw) != expected:
        raise ValueError("版が変わりました。原文を確認してください")
    updated = amend(raw, entry, close)
    if raw == updated:
        return {"changed": False, "revision": expected}
    # Validate through the same parser and conflict checks before replacing a file.
    from indexer import ingest

    before = audit(db, "")
    db.execute("savepoint preview")
    try:
        ingest(db, name, updated, "preview")
        if len(audit(db, "")) > len(before):
            raise ValueError("有効期間の重複があります")
        if not db.execute(
            "select 1 from edges where path=? and subject=? and relation=? and object=? and start=? and stop is ? and evidence='明記'",
            (name, *fact(entry)[:5]),
        ).fetchone():
            raise ValueError("記憶の行を読み取れません")
    finally:
        db.execute("rollback to preview")
        db.execute("release preview")
    replace(path, raw, updated)
    try:
        sync(db, root)
    except Exception as error:
        raise RuntimeError(
            "原文の更新済み。索引は sync で再試行してください"
        ) from error
    return {"changed": True, "revision": version(updated)}


def replace(path, raw, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        staged = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            if path.read_bytes() != raw:
                raise ValueError("編集中に原文が変更されました")
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)
