"""Local multilingual-e5-small, revision 614241f622f53c4eeff9890bdc4f31cfecc418b3."""

from functools import lru_cache

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from models import MODEL, ensure


@lru_cache
def load():
    ensure()
    model = MODEL
    tok = Tokenizer.from_file(str(model / "tokenizer.json"))
    tok.enable_truncation(max_length=128)
    tok.enable_padding(pad_id=1, pad_token="<pad>")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(
        str(model / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )
    return tok, session


def embed(texts, prefix="passage: "):
    tok, session = load()
    tokens = tok.encode_batch([prefix + s for s in texts])
    inputs = {
        "input_ids": np.array([t.ids for t in tokens]),
        "attention_mask": np.array([t.attention_mask for t in tokens]),
        "token_type_ids": np.array([t.type_ids for t in tokens]),
    }
    output = session.run(None, {i.name: inputs[i.name] for i in session.get_inputs()})[
        0
    ]
    mask = inputs["attention_mask"][:, :, None].astype("float32")
    pooled = (output * mask).sum(axis=1) / mask.sum(axis=1)
    return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def update(db):
    for table in ("docs", "sections"):
        fill(db, table)


def fill(db, table):
    rows = sorted(
        db.execute(f"select rowid,description from {table} where vector is null"),
        key=lambda r: len(r[1]),
    )
    for i in range(0, len(rows), 16):
        batch = rows[i : i + 16]
        vectors = embed([r[1] for r in batch])
        db.executemany(
            f"update {table} set vector=? where rowid=?",
            [(v.tobytes(), r[0]) for v, r in zip(vectors, batch)],
        )


def nearest(rows, query, limit):
    if not rows:
        return []
    matrix = np.stack([np.frombuffer(r["vector"], dtype="float32") for r in rows])
    scores = matrix @ embed([query], "query: ")[0]
    return [rows[i] for i in scores.argsort()[::-1][:limit]]
