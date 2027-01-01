"""Read-only Markdown projections. Files are never input to normal DB updates."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

from vault import digest, validate


def target(root, name):
    p = root / validate(name)
    for ancestor in p.relative_to(root).parents:
        if (root / ancestor).is_symlink():
            raise ValueError(f"リンク経由の出力を拒否: {name}")
    if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1)):
        raise ValueError(f"通常ファイル以外への出力を拒否: {name}")
    return p


def atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fchmod(stream.fileno(), 0o400)
            os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def materialize(db, root, state, names=None):
    sql = """select h.path,r.raw,r.sha from heads h join revisions r on r.id=h.id"""
    if names is None:
        rows = db.execute(sql)
    else:
        rows = (
            db.execute(sql + " where h.path=?", (name,)).fetchone() for name in names
        )
    changed = 0
    saved = []
    for row in rows:
        name, raw, sha = row
        p = target(root, name)
        old = p.read_bytes() if p.exists() else None
        if raw is not None and digest(raw) != sha:
            raise ValueError(f"{name}: 正本のハッシュ不一致")
        if old == raw:
            if old is not None and p.stat().st_mode & 0o777 != 0o400:
                p.chmod(0o400)
                changed += 1
            continue
        if (
            old is not None
            and not db.execute(
                "select 1 from revisions where path=? and sha=?", (name, digest(old))
            ).fetchone()
        ):
            # Preserve unexpected editor changes outside the searchable tree.
            conflict = state / "conflicts" / digest(old) / name
            atomic(conflict, old)
            saved.append(str(conflict))
        if raw is None:
            p.unlink()
        else:
            atomic(p, raw)
        changed += 1
    return {"rendered": changed, "conflicts": saved}


def grep(db, root, pattern, scope, limit, history):
    sql = """select path from docs where instr(path,?)"""
    if not history:
        sql += " and lifecycle not in ('archived','disputed')"
    paths = [validate(r[0]) for r in db.execute(sql + " order by path", (scope,))]
    hits = []
    for i in range(0, len(paths), 128):
        args = [
            "rg",
            "--no-config",
            "--json",
            "--line-number",
            "--with-filename",
            "--",
            pattern,
            *paths[i : i + 128],
        ]
        proc = subprocess.run(args, cwd=root, capture_output=True)
        if proc.returncode not in (0, 1):
            raise ValueError(proc.stderr.decode(errors="replace")[:500])
        for line in proc.stdout.splitlines():
            item = json.loads(line)
            if item["type"] != "match":
                continue
            data = item["data"]
            hits.append(
                dict(
                    path=data["path"]["text"],
                    line=data["line_number"],
                    description=data["lines"]["text"].rstrip("\r\n"),
                )
            )
            if limit and len(hits) >= limit:
                return hits
    return hits
