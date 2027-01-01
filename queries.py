"""Read models for full-text search, audit, and relationship traversal."""

from datetime import date


def fulltext(db, query, scope, history, limit):
    sql = "select path,text,category,lifecycle from body join docs using(path) where instr(path,?)"
    args = [scope]
    if not history:
        sql += " and lifecycle not in ('archived','disputed')"
    if len(query) >= 3:
        sql += " and body match ? order by bm25(body),path"
        args.append('"' + query.replace('"', '""') + '"')
    else:
        sql += " and instr(lower(text),lower(?)) order by path"
        args.append(query)
    results = []
    for row in db.execute(sql, args):
        for n, line in enumerate(row["text"].split("\n"), 1):
            pos = line.lower().find(query.lower())
            if pos < 0:
                continue
            results.append(
                dict(
                    path=row["path"],
                    line=n,
                    category=row["category"],
                    lifecycle=row["lifecycle"],
                    description=line[max(0, pos - 95) : pos + len(query) + 145],
                )
            )
            if limit and len(results) >= limit:
                return results
    return results


def audit(db, scope):
    # A person can have many tasks. Only explicitly single-valued predicates conflict.
    sql = """select a.path,a.line,a.subject,a.relation,b.path as other,b.line as other_line,
        case when a.object=b.object then '期間重複' else '要照合' end as warning
        from edges a join edges b on a.rowid<b.rowid and a.subject=b.subject
        and a.relation=b.relation and a.evidence='明記' and b.evidence='明記'
        and (a.object=b.object or a.relation in ('状態','正式名称','期限','主担当'))
        and (a.stop is null or a.stop>b.start) and (b.stop is null or b.stop>a.start)
        where instr(a.path,?) or instr(b.path,?)"""
    warnings = [dict(r) for r in db.execute(sql, (scope, scope))]
    warnings.extend(
        dict(r)
        for r in db.execute(
            """select path,lifecycle as warning from docs
        where lifecycle in ('YAML要確認','disputed') and instr(path,?)""",
            (scope,),
        )
    )
    return warnings


def related(db, query, scope, at, hops, limit):
    """Follow exact endpoints. Do not promote transitive candidates to facts."""
    when = at or date.today().isoformat()
    sql = """select e.rowid as edge_id,e.*,lifecycle from edges e join docs using(path)
           where (subject=? or object=?) and instr(path,?) and lifecycle not in ('disputed','archived')
           and (start is null or start<=?) and (stop is null or stop>?)"""
    if at:
        sql += " and evidence='明記'"
    frontier = [query]
    nodes = {query}
    found = {}
    for depth in range(1, hops + 1):
        upcoming = []
        for node in frontier:
            for row in db.execute(
                sql + " order by path,line", (node, node, scope, when, when)
            ):
                if row["edge_id"] in found:
                    continue
                found[row["edge_id"]] = dict(row, depth=depth, via=node)
                if len(found) >= limit:
                    return list(found.values())
                other = row["subject"] if row["object"] == node else row["object"]
                if other not in nodes:
                    upcoming.append(other)
                    nodes.add(other)
        frontier = upcoming
    return list(found.values())
