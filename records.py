"""Apply dated changes to a SQLite revision."""

import re
from datetime import date

from indexer import extract, fact, metadata
from queries import audit
from vault import commit, get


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


def write(db, name, entry, expected, close=False):
    row = get(db, name)
    updated = amend(row["raw"], entry, close)
    before = audit(db, "")

    def verify():
        if len(audit(db, "")) > len(before):
            raise ValueError("有効期間の重複があります")
        if not db.execute(
            """select 1 from edges where path=? and subject=? and relation=?
            and object=? and start=? and stop is ? and evidence='明記'""",
            (name, *fact(entry)[:5]),
        ).fetchone():
            raise ValueError("記憶の行を読み取れません")

    return commit(db, [(name, updated, expected)], verify)
