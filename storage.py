"""Canonical database and snapshot validation."""

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

VERSION = 3
EXTRA = """
create table if not exists revisions(
 id integer primary key autoincrement,path text not null,raw blob,sha text,
 created text not null default (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 unique(path,id), check((raw is null)=(sha is null)));
create index if not exists versions on revisions(path,sha);
create table if not exists heads(path text primary key,id integer not null,
 normalized text unique not null, foreign key(path,id) references revisions(path,id));
create table if not exists meta(key text primary key, value text not null);
create table if not exists runs(id integer primary key, finished text, changed int, removed int);
create virtual table if not exists body using fts5(path unindexed, text, tokenize='trigram');
create trigger if not exists remove_body after delete on docs begin
 delete from body where rowid=old.rowid;
end;
create index if not exists edge_period on edges(evidence,start,stop);
create index if not exists edge_object on edges(object);
"""


def check(db):
    result = [r[0] for r in db.execute("pragma integrity_check")]
    if result != ["ok"] or db.execute("pragma foreign_key_check").fetchone():
        raise ValueError("DB整合性エラー")
    with db:
        db.execute("insert into body(body) values('integrity-check')")
        missing = db.execute("""select count(*) from (
        select path from docs except select path from body)""").fetchone()[0]
        count = db.execute(
            "select (select count(*) from docs)-(select count(*) from body)"
        ).fetchone()[0]
        broken = db.execute("""select count(*) from heads h join revisions r on h.id=r.id
         left join docs d on h.path=d.path where d.digest is not r.sha""").fetchone()[0]
        import hashlib

        for raw, sha in db.execute(
            "select raw,sha from revisions where raw is not null"
        ):
            if hashlib.sha256(raw).hexdigest() != sha:
                raise ValueError("正本のハッシュ不一致")
        if missing or count or broken:
            raise ValueError("全文索引の不一致")
    return {"integrity": "ok", "version": VERSION}


def connect_db(cache, schema):
    db = sqlite3.connect(cache, timeout=120)
    db.row_factory = sqlite3.Row
    version = db.execute("pragma user_version").fetchone()[0]
    names = {
        r[0] for r in db.execute("select name from sqlite_master where type='table'")
    }
    if version not in (0, VERSION) or (
        names and not {"heads", "revisions", "docs", "edges", "sections"} <= names
    ):
        db.close()
        raise ValueError("未対応のDB。別の保存先を指定してください")
    db.execute("pragma foreign_keys=on")
    db.execute("pragma secure_delete=on")
    db.execute("pragma journal_mode=wal")
    db.execute("pragma synchronous=full")
    if version == 0:
        try:
            db.executescript(
                "begin immediate;\n"
                + schema
                + EXTRA
                + f"\npragma user_version={VERSION};\ncommit;"
            )
        except sqlite3.Error:
            db.close()
            raise
    return db


def bind(db, root):
    key = str(root.resolve())
    previous = db.execute("select value from meta where key='root'").fetchone()
    if previous and previous[0] != key:
        raise ValueError("別の知識庫のDBです")
    db.execute("insert or ignore into meta values('root',?)", (key,))


def log_run(db, changed, removed):
    if changed or removed:
        db.execute(
            "insert into runs(finished,changed,removed) values(?,?,?)",
            (datetime.now(timezone.utc).isoformat(), changed, removed),
        )
        db.execute("delete from runs where id <= (select max(id)-100 from runs)")


def backup(db, directory):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / (
        datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:10] + ".sqlite"
    )
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    copy = sqlite3.connect(target)
    try:
        db.backup(copy)
        check(copy)
    except Exception:
        copy.close()
        target.unlink(missing_ok=True)
        raise
    copy.close()
    return str(target)


def restore(db, path, root, directory):
    current = db.execute("pragma database_list").fetchone()[2]
    if current and Path(path).resolve() == Path(current).resolve():
        raise ValueError("正本自体は復元元に指定できません")
    src = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if src.execute("pragma user_version").fetchone()[0] != VERSION:
            raise ValueError("版が異なるバックアップです")
        if tuple(
            src.execute("select value from meta where key='root'").fetchone() or ()
        ) != (str(root.resolve()),):
            raise ValueError("知識庫が一致しません")
        if (
            src.execute("pragma integrity_check").fetchone()[0] != "ok"
            or src.execute("pragma foreign_key_check").fetchone()
        ):
            raise ValueError("バックアップの破損")
        rollback = backup(db, directory)
        src.backup(db)
        try:
            check(db)
        except Exception:
            saved = sqlite3.connect(rollback)
            saved.backup(db)
            saved.close()
            raise
        return {"restored": str(path), "rollback": rollback}
    finally:
        src.close()
