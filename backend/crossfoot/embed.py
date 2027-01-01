"""Sentence embeddings for semantic search.

all-MiniLM-L6-v2, 8 bit, 23 MB, on ONNX Runtime. It sits in the repository so search works
offline and document text never leaves the machine for it.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

from .config import settings

MODELS = Path(__file__).parent / "models"


@lru_cache
def _load():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(MODELS / "minilm-tokenizer.json"))
    tok.enable_truncation(256)
    tok.enable_padding()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = settings().ocr_threads
    return tok, ort.InferenceSession(str(MODELS / "minilm-l6-v2-int8.onnx"), opts, providers=["CPUExecutionProvider"])


def embed(texts: list[str], batch: int = 32) -> np.ndarray:
    tok, sess = _load()
    out = np.zeros((len(texts), 384), dtype=np.float32)
    # similar lengths together, otherwise one long text pads the whole batch
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    for s in range(0, len(order), batch):
        idx = order[s : s + batch]
        enc = tok.encode_batch([texts[i] for i in idx])
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        hidden = sess.run(["token_embeddings"], {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
        m = mask[:, :, None]
        v = (hidden * m).sum(1) / np.maximum(m.sum(1), 1)
        out[idx] = v / np.linalg.norm(v, axis=1, keepdims=True)
    return out


def literal(v: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"
