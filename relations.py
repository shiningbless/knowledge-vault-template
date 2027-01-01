"""Map explicit metadata to graph edges without inventing dates."""

import os
import re
from pathlib import Path


def metadata_edges(path, meta, lines, offset):
    start = {}
    for n, line in enumerate(lines[:offset], 1):
        if match := re.match(r"^([a-z_]+):", line):
            start[match[1]] = n
    for key, rel in [
        ("project", "所属"),
        ("tags", "タグ"),
        ("sources", "出典"),
        ("status", "記載状態"),
    ]:
        values = meta.get(key, [])
        for raw in values if isinstance(values, list) else [values]:
            if not isinstance(raw, str) or not raw.strip() or raw == "TBD":
                continue
            dest = raw.strip()
            if key in ("project", "sources"):
                if "://" in dest or dest.startswith(("/", "~")):
                    continue
                if dest != "共通":
                    dest = os.path.normpath(
                        os.path.join(str(Path(path).parent), dest.split("#")[0])
                    )
                    if dest.startswith("../") or dest == path:
                        continue
            yield start.get(key, 1), path, rel, dest, None, None, "", "", "属性"


def decision(n, lines, title, status):
    if lines[n - 1].strip() not in ("## 結論", "## 結論と理由", "## 決定事項"):
        return
    for line_no, raw in enumerate(lines[n:], n + 1):
        text = raw.strip()
        if text.startswith(("#", ">", "~~~", chr(96) * 3)):
            break
        if text:
            yield (
                line_no,
                title,
                "結論候補",
                text,
                None,
                None,
                str(status),
                "",
                "記述候補",
            )
            break
