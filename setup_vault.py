"""Create an independent private vault; never overwrite an existing folder."""

import argparse
import json
import os
import shutil
import subprocess
import sys

from config import HERE, ROOT
from install_hooks import install


def create(target, source):
    target = target.expanduser().absolute()
    if target.resolve().is_relative_to(HERE):
        raise ValueError("保存先にはリポジトリ外を指定してください")
    if any(p.is_symlink() for p in source.rglob("*")) or source.is_symlink():
        raise ValueError("ひな型にリンクが含まれています")
    shutil.copytree(source, target)
    return target


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--project")
    p.add_argument("--demo", action="store_true")
    a = p.parse_args()
    os.umask(0o077)
    if a.project is not None:
        if (
            not a.project.strip()
            or a.project.startswith(".")
            or any(c in a.project for c in "/\\\n\r")
        ):
            p.error("テーマ名には単一のフォルダ名を指定してください")
        parent = ROOT / "プロジェクト"
        if not parent.is_dir() or parent.is_symlink() or ROOT.is_symlink():
            p.error("先に知識庫を作成してください")
        folder = parent / a.project
        if folder.exists() or folder.is_symlink():
            p.error("既に存在するフォルダです")
        source = ROOT / "テンプレート/プロジェクト"
        if (
            source.is_symlink()
            or not source.is_dir()
            or any(x.is_symlink() for x in source.rglob("*"))
        ):
            p.error("ひな型を確認してください")
        docs = []
        for file in source.rglob("*.md"):
            dest = folder / file.relative_to(source)
            body = file.read_text()
            if file.name == "ダッシュボード.md":
                body = body.replace(
                    "title: テーマ名",
                    "title: " + json.dumps(a.project, ensure_ascii=False),
                )
                body = body.replace("# テーマ名", "# " + a.project)
            docs.append(
                dict(path=str(dest.relative_to(ROOT)), content=body, revision="new")
            )
        subprocess.run(
            [sys.executable, "-EsB", str(HERE / "search.py"), "batch"],
            input=json.dumps(docs),
            text=True,
            check=True,
        )
        for sub in ("ノウハウ", "ルール"):
            (folder / sub).mkdir(exist_ok=True)
    else:
        folder = create(ROOT, HERE / "template")
        if a.demo:
            (folder / "知識/架空の展示会.md").write_text(
                "# 架空の展示会\n\n記憶｜展示会｜主担当｜青木｜2025-01-01｜2025-04-01\n"
                "記憶｜展示会｜主担当｜山田｜2025-04-01｜\n"
                "記憶｜山田｜所属｜企画班｜2025-04-01｜\n\n"
                "## 2025-04-02 印刷見本の確認\n\n原因：用紙の指定漏れ\n再発防止：発注前に仕様表を照合する。\n"
            )
        subprocess.run(
            [sys.executable, "-EsB", str(HERE / "search.py"), "migrate"], check=True
        )
        install(folder)
    print(folder)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
