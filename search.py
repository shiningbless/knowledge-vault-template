"""Query the local, rebuildable Markdown index."""

import argparse
import fcntl
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from datetime import date

import config
import queries
import records
import storage
from indexer import connect, day, sync


def edges(db, query="", relation="", at=None, scope="", verified=False, history=False):
    sql = """select e.*,lifecycle from edges e join docs using(path)
             where instr(path,?) and (?='' or relation=?)
             and instr(lower(subject||' '||object||' '||state||' '||due),lower(?))"""
    args = [scope, relation, relation, query]
    if verified:
        sql += " and lifecycle='verified' and evidence='明記'"
    if not history:
        sql += " and lifecycle not in ('archived','disputed')"
    if at:
        sql += " and evidence='明記' and start<=? and (stop is null or stop>?)"
        args += [at, at]
    elif not history:
        now = date.today().isoformat()
        sql += """ and (start is null or start<=?) and (stop is null or stop>?)"""
        args += [now, now]
    return db.execute(sql + " order by start desc,path,line", args).fetchall()


def find(db, a):
    if a.mode == "stats":
        return [
            dict(
                db.execute(
                    "select count(*) notes,count(vector) vectors,(select count(vector) from sections) sections from docs"
                ).fetchone()
            ),
            dict(db.execute("select relation,count(*) from edges group by relation")),
            dict(db.execute("select lifecycle,count(*) from docs group by lifecycle")),
        ]
    if a.mode == "edges":
        return edges(db, a.query, a.rel, a.at, a.scope, a.verified, a.history)
    if a.mode == "audit":
        return queries.audit(db, a.scope)
    if a.mode == "related":
        return queries.related(db, a.query, a.scope, a.at, a.hops, a.limit or 100)
    if a.mode == "text":
        return queries.fulltext(db, a.query, a.scope, a.history, a.limit)
    if a.mode == "runs":
        return db.execute("select * from runs order by id desc").fetchall()
    sql = """select * from (
        select path,1 line,description,category,lifecycle,vector from docs
        union all select path,line,s.description,category,lifecycle,s.vector
        from sections s join docs using(path)) where instr(path,?)"""
    args = [a.scope]
    if not a.history:
        sql += " and lifecycle not in ('archived','disputed')"
    from vectors import nearest

    return nearest(db.execute(sql, args).fetchall(), a.query, a.limit or 10)


@contextmanager
def lock(exclusive):
    with (config.STATE / "memory.lock").open("a") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


def execute(db, a):
    backups = config.STATE / "backups"
    if a.mode == "restore":
        return storage.restore(db, a.query, config.ROOT, backups)
    if a.mode == "check":
        return storage.check(db)
    changes = sync(
        db, rebuild=a.mode == "rebuild", semantic=a.mode == "similar" or a.embed
    )
    if a.mode == "revision":
        _, raw = records.inspect_note(db, config.ROOT, a.query)
        return {"revision": records.version(raw)}
    if a.mode in ("record", "close"):
        return records.write(
            db, config.ROOT, a.query, a.entry, a.revision, a.mode == "close"
        )
    if a.mode == "backup":
        return {"snapshot": storage.backup(db, backups)}
    if a.mode in ("sync", "rebuild"):
        return dict(changes, **storage.check(db))
    with db:
        db.execute("begin")
        rows = find(db, a)
        return {
            "件数": len(rows),
            "表示": [
                {k: r[k] for k in r.keys() if k != "vector"} for r in rows[: a.limit]
            ],
        }


def parse():
    p = argparse.ArgumentParser(description="Markdown 知識庫のローカル検索")
    p.add_argument(
        "mode",
        choices=[
            "record",
            "close",
            "revision",
            "stats",
            "sync",
            "rebuild",
            "edges",
            "text",
            "similar",
            "check",
            "audit",
            "backup",
            "restore",
            "related",
            "runs",
        ],
    )
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--entry")
    p.add_argument("--revision")
    p.add_argument("--scope", default="")
    p.add_argument("--rel", default="")
    p.add_argument("--verified", action="store_true")
    p.add_argument("--embed", action="store_true")
    p.add_argument("--hops", type=int, choices=(1, 2, 3), default=2)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--at", type=day)
    group.add_argument("--history", action="store_true")
    p.add_argument("--limit", type=int)
    a = p.parse_args()
    if a.mode != "edges" and (a.rel or a.verified):
        p.error("関係・確認状態の指定は edges で使えます")
    if a.at and a.mode not in ("edges", "related"):
        p.error("期間は edges と related で使えます")
    if a.history and a.mode not in ("edges", "text", "similar"):
        p.error("履歴は edges・text・similar で使えます")
    if a.limit is not None and a.limit < 1:
        p.error("件数は正の整数です")
    if a.mode in ("text", "similar", "restore", "related") and not a.query.strip():
        p.error("検索語または復元元が必要です")
    if a.mode in ("record", "close") and not (a.query and a.entry and a.revision):
        p.error("ノートの相対パス、--entry と --revision が必要です")
    return a


def open_db():
    # Serialize first open: SQLite's WAL mode transition may return BUSY immediately.
    with (config.STATE / "open.lock").open("a") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX)
        return connect()


def main():
    a = parse()
    config.prepare()
    with (
        lock(a.mode in ("restore", "rebuild", "similar", "record", "close") or a.embed),
        closing(open_db()) as db,
    ):
        print(json.dumps(execute(db, a), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, ImportError, RuntimeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
