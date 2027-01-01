"""Immutable SQLite revisions, current heads and transactional search indexes."""

import hashlib
from unicodedata import normalize

import storage
from config import GROUPS
from indexer import ingest

ROOT_FILES = ("ダッシュボード.md", "メモ.md")
SKIP = ("テンプレート", "node_modules", "copilot")
LIVE = """select h.path,r.id,r.raw,r.sha from heads h join revisions r on h.id=r.id
        where r.raw is not null"""


def validate(name):
    parts = name.split("/")
    if (
        not name.endswith(".md")
        or "\\" in name
        or any(
            not s or s.startswith(".") or s in SKIP or any(ord(c) < 32 for c in s)
            for s in parts
        )
        or (name not in ROOT_FILES and parts[0] not in GROUPS)
    ):
        raise ValueError(f"対象外のパス: {name}")
    return name


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def bound(db, root):
    value = db.execute("select value from meta where key='root'").fetchone()
    if not value or value[0] != str(root.resolve()):
        raise ValueError("未移行または別の知識庫です。保存先を確認してください")


def get(db, name, revision=None):
    validate(name)
    if revision is not None:
        row = db.execute(
            "select path,id,raw,sha from revisions where path=? and id=?",
            (name, revision),
        ).fetchone()
    else:
        row = db.execute(LIVE + " and h.path=?", (name,)).fetchone()
    if not row or row["raw"] is None:
        raise ValueError("文書または版がありません")
    return row


def history(db, name):
    validate(name)
    return [
        dict(r)
        for r in db.execute(
            """select id as revision, sha, created,raw is null as deleted
        from revisions where path=? order by id desc""",
            (name,),
        )
    ]


def insert(db, name, raw):
    validate(name)
    sha = digest(raw) if raw is not None else None
    if raw is not None:
        if b"\0" in raw:
            raise ValueError(f"{name}: NULを含む文書")
        try:
            ingest(db, name, raw, sha)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{name}: {exc}") from exc
    else:
        db.execute("delete from docs where path=?", (name,))
    key = normalize("NFC", name).casefold()
    rid = db.execute(
        "insert into revisions(path,raw,sha) values(?,?,?)", (name, raw, sha)
    ).lastrowid
    db.execute(
        """insert into heads(path,id,normalized) values(?,?,?)
        on conflict(path) do update set id=excluded.id""",
        (name, rid, key),
    )
    return rid


def commit(db, changes, verify=None):
    if len({name for name, _, _ in changes}) != len(changes):
        raise ValueError("同じパスが複数あります")
    results = []
    with db:
        db.execute("begin immediate")
        for name, raw, expected in changes:
            row = db.execute(LIVE + " and h.path=?", (name,)).fetchone()
            if expected == "new" and raw is not None:
                if row:
                    raise ValueError(f"{name}: 既存文書です")
            elif not row or str(row["id"]) != str(expected):
                raise ValueError(f"{name}: 版が変わりました。再読してください")
            if row and row["raw"] == raw:
                continue
            results.append({"path": name, "revision": insert(db, name, raw)})
        if verify:
            verify()
        removed = sum(raw is None for _, raw, _ in changes)
        storage.log_run(db, len(results) - removed, removed)
    return results


def fail(error):
    raise error


def initial_files(root):
    for name in ROOT_FILES:
        p = root / name
        if p.is_symlink():
            raise ValueError(name)
        if p.is_file():
            yield name, p.read_bytes()
    for group in GROUPS:
        base = root / group
        if base.is_symlink() or not base.is_dir():
            raise ValueError(group)
        for folder, dirs, names in base.walk(on_error=fail):
            dirs[:] = sorted(
                d
                for d in dirs
                if not d.startswith(".")
                and d not in SKIP
                and not (folder / d).is_symlink()
            )
            for name in sorted(names):
                p = folder / name
                if (
                    name.endswith(".md")
                    and not name.startswith(".")
                    and not p.is_symlink()
                    and p.is_file()
                ):
                    yield p.relative_to(root).as_posix(), p.read_bytes()


def migrate(db, root):
    with db:
        db.execute("begin immediate")
        if (
            db.execute("select 1 from meta where key='root'").fetchone()
            or db.execute("select 1 from revisions").fetchone()
        ):
            raise ValueError("移行済みです。再取り込みはできません")
        storage.bind(db, root)
        expected = {}
        for name, raw in initial_files(root):
            insert(db, name, raw)
            expected[name] = digest(raw)
        if expected != {n: digest(raw) for n, raw in initial_files(root)}:
            raise ValueError("移行中に原文が変更されました")
        if expected != {r["path"]: digest(r["raw"]) for r in db.execute(LIVE)}:
            raise ValueError("移行結果が一致しません")
        storage.log_run(db, len(expected), 0)
    return len(expected)


def rebuild(db):
    with db:
        db.execute("begin immediate")
        db.execute("delete from docs")
        db.execute("delete from body")
        for row in db.execute(LIVE):
            if digest(row["raw"]) != row["sha"]:
                raise ValueError("正本のハッシュ不一致")
            ingest(db, row["path"], row["raw"], row["sha"])


def embed(db):
    from models import ensure

    ensure()
    import vectors

    with db:
        db.execute("begin immediate")
        vectors.update(db)
