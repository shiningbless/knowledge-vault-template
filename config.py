import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = (
    Path(os.environ.get("VAULT_ROOT", Path.home() / "KnowledgeVault"))
    .expanduser()
    .absolute()
)
STATE = Path(os.environ.get("VAULT_STATE", ROOT / ".memory")).expanduser().absolute()
CACHE = STATE / "memory.sqlite"
GROUPS = ("プロジェクト", "ノウハウ", "知識")


def prepare():
    os.umask(0o077)
    if (
        not ROOT.is_dir()
        or ROOT.is_symlink()
        or STATE.is_symlink()
        or CACHE.is_symlink()
    ):
        raise ValueError("知識庫のパスを確認してください")
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if STATE.stat().st_mode & 0o077:
        raise ValueError("DB専用ディレクトリの権限を700にしてください")
