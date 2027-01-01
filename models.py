"""Explicit installation of checksum-pinned local embeddings."""

import hashlib
import os
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

MODEL = Path(os.environ.get("VAULT_MODEL", Path(__file__).resolve().parent / "model"))
BASE = "https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/"
FILES = {
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "onnx/model.onnx": "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
}


def valid(path, expected):
    if not path.is_file() or path.is_symlink():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


@lru_cache
def ensure(download=False):
    for filename, digest in FILES.items():
        path = MODEL / Path(filename).name
        if valid(path, digest):
            continue
        if not download:
            raise ValueError(
                "モデルが未導入または破損しています。models.py で取得してください"
            )
        MODEL.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=MODEL) as tmp:
            temp = Path(tmp) / path.name
            urllib.request.urlretrieve(BASE + filename, temp)
            if not valid(temp, digest):
                raise ValueError("モデルのハッシュが一致しません")
            temp.replace(path)


if __name__ == "__main__":
    ensure(download=True)
