"""SQLite vault with read-only Markdown projections."""

import argparse
import fcntl
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from datetime import date

import config
import projection
import queries
import records
import storage
import vault
from indexer import connect, day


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


def refresh(db, names=None):
    try:
        return projection.materialize(db, config.ROOT, config.STATE, names)
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            f"DBの確定内容は保持されています。出力先を確認して sync を実行してください: {exc}"
        ) from exc


def edit(db, a):
    if a.mode != "batch":
        projection.target(config.ROOT, a.query)
    if a.mode in ("record", "close"):
        changes = records.write(db, a.query, a.entry, a.revision, a.mode == "close")
    elif a.mode == "batch":
        data = json.load(sys.stdin)
        if (
            not isinstance(data, list)
            or not data
            or not all(
                isinstance(v, dict)
                and isinstance(v.get("path"), str)
                and isinstance(v.get("content"), str)
                and isinstance(v.get("revision"), (str, int))
                for v in data
            )
        ):
            raise ValueError("path, revision, content の配列を指定してください")
        for item in data:
            projection.target(config.ROOT, item["path"])
        changes = vault.commit(
            db, [(v["path"], v["content"].encode(), v["revision"]) for v in data]
        )
    else:
        raw = None if a.mode == "delete" else sys.stdin.buffer.read()
        if raw == b"":
            raise ValueError("入力が空です")
        changes = vault.commit(db, [(a.query, raw, a.revision)])
    result = {"changed": len(changes), "documents": changes}
    if a.mode != "batch":
        result["revision"] = vault.history(db, a.query)[0]["revision"]
    return dict(result, **refresh(db, [r["path"] for r in changes]))


def execute(db, a):
    root = config.ROOT
    backups = config.STATE / "backups"
    if a.mode == "migrate":
        count = vault.migrate(db, root)
        snapshot = storage.backup(db, backups)
        return dict(migrated=count, snapshot=snapshot, **refresh(db))
    if a.mode == "restore":
        if db.execute("select 1 from meta where key='root'").fetchone():
            vault.bound(db, root)
        return recover(db, a.query, backups)
    vault.bound(db, root)
    if a.mode in ("put", "delete", "batch", "record", "close"):
        return edit(db, a)
    if a.mode == "history":
        return vault.history(db, a.query)
    if a.mode in ("read", "revision"):
        row = vault.get(db, a.query, a.revision)
        result = {"revision": row["id"], "sha256": row["sha"]}
        if a.mode == "read":
            result["content"] = row["raw"].decode("utf-8")
        return result
    if a.mode == "backup":
        return {"snapshot": storage.backup(db, backups)}
    if a.mode == "check":
        return storage.check(db)
    if a.mode == "rebuild":
        vault.rebuild(db)
    if a.mode == "similar" or a.embed:
        vault.embed(db)
    if a.mode in ("sync", "rebuild"):
        return dict(**refresh(db), **storage.check(db))
    cache = {}
    if a.mode == "grep":
        cache = refresh(db)
        rows = projection.grep(db, root, a.query, a.scope, a.limit, a.history)
    else:
        rows = find(db, a)
    return {
        "件数": len(rows),
        "表示": [{k: r[k] for k in r.keys() if k != "vector"} for r in rows[: a.limit]],
        **cache,
    }


def recover(db, path, backups):
    before = {r["path"]: r["sha"] for r in db.execute(vault.LIVE)}
    result = storage.restore(db, path, config.ROOT, backups)
    with db:
        for name in before:
            if not db.execute("select 1 from heads where path=?", (name,)).fetchone():
                vault.insert(db, name, None)
    return dict(result, **refresh(db))


def parse():
    p = argparse.ArgumentParser(description="Markdown 知識庫のローカル検索")
    p.add_argument(
        "mode",
        choices=[
            "migrate",
            "put",
            "delete",
            "batch",
            "grep",
            "history",
            "read",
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
    if a.history and a.mode not in ("edges", "text", "similar", "grep"):
        p.error("履歴は edges・text・similar で使えます")
    if a.limit is not None and a.limit < 1:
        p.error("件数は正の整数です")
    if (
        a.mode in ("text", "similar", "restore", "related", "grep")
        and not a.query.strip()
    ):
        p.error("検索語または復元元が必要です")
    if a.mode in ("record", "close") and not (a.query and a.entry and a.revision):
        p.error("ノートの相対パス、--entry と --revision が必要です")
    if a.mode in ("put", "delete") and not (a.query and a.revision):
        p.error("パスと --revision が必要です")
    return a


def open_db():
    # Serialize first open: SQLite's WAL mode transition may return BUSY immediately.
    with (config.STATE / "open.lock").open("a") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX)
        return connect()


def main():
    a = parse()
    config.prepare()
    if a.mode not in ("migrate", "restore") and not config.CACHE.is_file():
        raise ValueError(
            "正本がありません。初回は migrate、復旧には restore を使ってください"
        )
    with (
        lock(
            a.mode
            not in (
                "stats",
                "runs",
                "read",
                "revision",
                "history",
                "edges",
                "text",
                "related",
                "audit",
            )
            or a.embed
        ),
        closing(open_db()) as db,
    ):
        print(json.dumps(execute(db, a), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, ImportError, RuntimeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
