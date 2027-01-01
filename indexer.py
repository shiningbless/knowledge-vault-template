import hashlib
import os
import re
from datetime import date
from pathlib import Path

import yaml

import storage
from config import CACHE, GROUPS, ROOT
from relations import decision, metadata_edges

SCHEMA = """
create table if not exists docs(path text primary key, digest text, description text,
 category text, lifecycle text, vector blob);
create table if not exists sections(path text references docs on delete cascade,
 line integer,description text,vector blob,primary key(path,line));
create table if not exists edges(path text references docs on delete cascade,
 line integer, subject text, relation text, object text, start text, stop text,
 state text, due text, evidence text);
create index if not exists relations on edges(relation,subject);
create index if not exists sources on edges(path);
"""


def files(root):
    for group in GROUPS:
        base = root / group
        if base.is_symlink() or not base.is_dir():
            raise ValueError(group)
        for folder, dirs, names in base.walk(on_error=fail):
            dirs[:] = [
                d
                for d in dirs
                if not d.startswith(".")
                and d not in ("資料", "テンプレート", "node_modules", "copilot")
                and not (folder / d).is_symlink()
            ]
            for name in names:
                p = folder / name
                if (
                    name.endswith(".md")
                    and not name.startswith(".")
                    and not p.is_symlink()
                    and p.is_file()
                ):
                    yield str(p.relative_to(root)), p.read_bytes()


def fail(error):
    raise error


def metadata(text):
    match = re.match(r"\A---\n(.*?)\n---(?:\n|$)", text, re.S)
    if not match:
        return {}, 0
    try:
        obj = yaml.load(match[1], Loader=yaml.BaseLoader)
    except yaml.YAMLError:
        obj = None
    return (obj if isinstance(obj, dict) else {"lifecycle": "YAML要確認"}), match[
        0
    ].count("\n")


def day(value):
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        raise ValueError(value)
    return date.fromisoformat(value).isoformat()


def fact(line):
    data = line.removeprefix("記憶｜").split("｜")
    if len(data) != 5 or not all(s.strip() for s in data[:4]):
        raise ValueError("記憶欄の形式")
    subject, rel, obj, start, stop = map(str.strip, data)
    if stop and day(stop) <= day(start):
        raise ValueError("有効期間")
    return subject, rel, obj, day(start), stop or None, "", "", "明記"


def table(headers, line, unit):
    cells = [s.strip() for s in re.split(r"(?<!\\)\|", line.strip("|"))]
    if "ID" in cells and "状態" in cells:
        return cells, []
    if len(cells) != len(headers):
        return headers, []
    row = dict(zip(headers, cells))
    key = row.get("ID", "")
    if not re.fullmatch(r"[A-Za-z]+[0-9]+", key):
        return headers, []
    action = row.get("行動") or row.get("やること") or row.get("作業")
    if not action:
        return headers, []
    task = f"{unit} {key} {action}"
    pairs = [(unit, "作業")] + [
        (row[k], k) for k in ("担当", "依頼者", "対象") if row.get(k)
    ]
    return headers, [
        (s, r, task, None, None, row["状態"], row.get("期限", ""), "一覧")
        for s, r in pairs
    ]


def extract(path, lines, offset, title, category, status):
    unit = str(Path(path).parent)
    headers, fence = [], ""
    for n, raw in enumerate(lines[offset:], offset + 1):
        line = raw.strip()
        if line.startswith(("~~~", "```")):
            if not fence or line.startswith(fence):
                fence = "" if fence else line[:3]
            continue
        if fence or not line or raw.startswith(("    ", "\t", ">")):
            headers = []
            continue
        if not line.startswith("|"):
            headers = []
        if category == "意思決定" and line.startswith("## "):
            yield from decision(n, lines, title, status)
        if line.startswith("記憶｜"):
            try:
                yield (n, *fact(line))
            except ValueError as exc:
                raise ValueError(f"{n}行目の記憶の形式または日付が不正") from exc
        elif path.endswith("/ダッシュボード.md") and line.startswith("|"):
            headers, rows = table(headers, line, unit)
            for row in rows:
                yield (n, *row)
        elif m := re.match(
            r"^(?:[-*] )?\**(原因|失敗|再発防止策?|回避策|依頼者|依頼主|決定事項|対策)\**[：:]\s*(.+)",
            line,
        ):
            yield n, title, m[1], m[2], None, None, "", "", "記述候補"
        elif m := re.match(r"^#{2,4} (\d{4}-\d\d-\d\d) (.+)", line):
            try:
                event = day(m[1])
            except ValueError:
                continue
            yield n, title, "記録", m[2], event, None, "", "", "見出し"
        for dest in re.findall(r"(?<!!)\[[^\]]+\]\(([^)#]+\.md)(?:#[^)]*)?\)", line):
            if "://" not in dest and not dest.startswith("/"):
                yield (
                    n,
                    path,
                    "参照",
                    os.path.normpath(os.path.join(unit, dest)),
                    None,
                    None,
                    "",
                    "",
                    "リンク",
                )


def ingest(db, path, raw, digest):
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    meta, offset = metadata(text)
    lines = text.split("\n")
    title = str(meta.get("title") or Path(path).stem)
    category = str(meta.get("category", ""))
    summary = meta.get("summary") or " ".join(lines[offset:])[:300]
    desc = f"{title} {summary}"
    previous = db.execute(
        "select vector from docs where path=? and description=?", (path, desc)
    ).fetchone()
    existing = {
        r[0]: r[1]
        for r in db.execute(
            "select description,vector from sections where path=?", (path,)
        )
    }
    db.execute("delete from docs where path=?", (path,))
    db.execute(
        "insert into docs values(?,?,?,?,?,?)",
        (
            path,
            digest,
            desc,
            category,
            str(meta.get("lifecycle", "未確認")),
            previous[0] if previous else None,
        ),
    )
    db.execute(
        "insert into body(rowid,path,text) select rowid,path,? from docs where path=?",
        (text, path),
    )
    rows = list(extract(path, lines, offset, title, category, meta.get("status", "")))
    rows.extend(metadata_edges(path, meta, lines, offset))
    starts = [r[0] for r in rows if r[-1] == "見出し"]
    for start, end in zip(starts, starts[1:] + [len(lines) + 1]):
        snippet = " ".join(lines[start - 1 : min(end - 1, start + 15)])[:360]
        db.execute(
            "insert into sections values(?,?,?,?)",
            (path, start, snippet, existing.get(snippet)),
        )
    for key, rel in (
        ("requester", "依頼者"),
        ("owner", "担当"),
        ("organization", "組織"),
    ):
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            line = next(
                (n for n, l in enumerate(lines[:offset], 1) if l.startswith(key + ":")),
                1,
            )
            rows.append(
                (
                    line,
                    value,
                    rel,
                    title,
                    None,
                    None,
                    str(meta.get("status", "")),
                    str(meta.get("due", "")),
                    "属性",
                )
            )
    if category in ("意思決定", "ノウハウ", "実行ログ"):
        rows.append(
            (
                1,
                str(Path(path).parent),
                category,
                title,
                None,
                None,
                str(meta.get("status", "")),
                "",
                "分類",
            )
        )
    db.executemany(
        "insert into edges values(?,?,?,?,?,?,?,?,?,?)", [(path, *r) for r in rows]
    )


def connect(cache=CACHE):
    return storage.connect_db(cache, SCHEMA)


def sync(db, root=ROOT, rebuild=False, semantic=False):
    with db:
        db.execute("begin immediate")
        storage.bind(db, root)
        if rebuild:
            db.execute("delete from docs")
        old = dict(db.execute("select path,digest from docs"))
        changed = 0
        for path, raw in files(root):
            digest = hashlib.sha256(b"4" + raw).hexdigest()
            if old.pop(path, None) == digest:
                continue
            try:
                ingest(db, path, raw, digest)
            except (ValueError, TypeError) as e:
                raise ValueError(f"{path} の取り込み失敗: {e}") from e
            changed += 1
        db.executemany("delete from docs where path=?", [(p,) for p in old])
        storage.log_run(db, changed, len(old))
    if semantic:
        from models import ensure

        ensure()
        import vectors

        with db:
            db.execute("begin immediate")
            vectors.update(db)
    return dict(changed=changed, removed=len(old))
