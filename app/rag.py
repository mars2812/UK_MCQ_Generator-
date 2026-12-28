"""RAG: retrieval over evidence chunks by meaning, with every vector stored in the database so a chunk is embedded once, ever.

Embedders (no model call, no tokens, no API key):
  * a local ONNX model through `fastembed` (default sentence-transformers/all-MiniLM-L6-v2, ~90 MB, downloaded once), or
  * a built-in hashing embedder (word stems + character n-grams). It needs no download and works offline, but it matches on shared
    words and word shapes, NOT on meaning. It is the safe fallback and the one the tests use.
EMBED_MODEL=auto (default) tries the local model and falls back; EMBED_MODEL=hash forces the fallback; any other value is a fastembed model name.

Retrieval is hybrid: cosine similarity of the vectors plus a keyword score, so a paraphrase is found and an exact term is not lost."""
from __future__ import annotations
import hashlib, os, re, threading
import numpy as np
from .db import norm_text, topic_tokens

DIM = 384
_lock = threading.Lock()
_embedder = None


def _h(s: str, mod: int) -> tuple[int, float]:
    d = hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(); n = int.from_bytes(d, "big")
    return n % mod, 1.0 if (n >> 63) & 1 else -1.0


class HashEmbedder:
    name = "hash-384"; semantic = False
    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            n = norm_text(t); toks = [w for w in n.split() if len(w) > 1]
            feats = [("w:" + w, 1.0) for w in topic_tokens(n)]
            for w in toks:
                p = f"^{w}$"
                feats += [("c:" + p[j:j + 3], 0.35) for j in range(len(p) - 2)]
            for a, b in zip(toks, toks[1:]): feats.append(("b:" + a + " " + b, 0.5))
            for f, wt in feats:
                idx, sg = _h(f, DIM); out[i, idx] += sg * wt
            nrm = np.linalg.norm(out[i]); out[i] /= nrm if nrm else 1.0
        return out


class FastEmbedder:
    semantic = True
    def __init__(self, model: str):
        from fastembed import TextEmbedding
        self.name = model; self._m = TextEmbedding(model)
    def embed(self, texts: list[str]) -> np.ndarray:
        v = np.asarray(list(self._m.embed(texts)), dtype=np.float32)
        n = np.linalg.norm(v, axis=1, keepdims=True); return v / np.where(n == 0, 1, n)


def get_embedder():
    global _embedder
    with _lock:
        if _embedder is not None: return _embedder
        want = (os.getenv("EMBED_MODEL") or "auto").strip()
        if want.lower() == "hash": _embedder = HashEmbedder(); return _embedder
        try:
            _embedder = FastEmbedder("sentence-transformers/all-MiniLM-L6-v2" if want.lower() == "auto" else want)
        except Exception as e:                                           # no package, no network, bad model name: fall back, never fail the job
            print(f"[rag] semantic model not available ({type(e).__name__}); using the built-in hashing embedder.", flush=True)
            _embedder = HashEmbedder()
        return _embedder

def reset_embedder():
    global _embedder
    with _lock: _embedder = None


def chash(text: str) -> str:
    return hashlib.sha256(norm_text(text).encode("utf-8")).hexdigest()


def embed_cached(db, texts: list[str]) -> tuple[np.ndarray, int]:
    """Vectors for the texts, reading from the database where they exist. Returns (matrix, number newly embedded)."""
    emb = get_embedder(); keys = [chash(t) for t in texts]
    have = {}
    for i in range(0, len(keys), 400):
        part = keys[i:i + 400]
        for r in db.q(f"SELECT chash, vec FROM chunk_vectors WHERE model=? AND chash IN ({','.join('?' * len(part))})", (emb.name, *part)):
            have[r["chash"]] = np.frombuffer(r["vec"], dtype=np.float32)
    missing = [i for i, k in enumerate(keys) if k not in have]
    if missing:
        uniq = list(dict.fromkeys(keys[i] for i in missing)); first = {keys[i]: texts[i] for i in missing}
        for s in range(0, len(uniq), 64):
            batch = uniq[s:s + 64]; vecs = emb.embed([first[k] for k in batch])
            for k, v in zip(batch, vecs):
                have[k] = v.astype(np.float32); db.put_vector(k, emb.name, have[k].tobytes())
    return np.vstack([have[k] for k in keys]) if keys else np.zeros((0, DIM), dtype=np.float32), len(missing)


def _lexical(query: str, text: str) -> float:
    q, w = topic_tokens(query), topic_tokens(text)
    return len(q & w) / (len(q) ** 0.5 * (len(w) ** 0.5) + 1e-9) if q and w else 0.0


def retrieve(db, query: str, chunks: list, k: int, boost: dict | None = None, w_vec: float = 0.65, max_chunks: int = 600) -> tuple[list, dict]:
    """The k chunks that best answer `query`. `boost` adds a small bonus per chunk id (e.g. official sources). Returns (chunks, info)."""
    boost = boost or {}
    if not chunks: return [], {"embedder": get_embedder().name, "new_vectors": 0, "considered": 0}
    if len(chunks) > max_chunks:                                         # keep the cost of one request bounded on very large documents
        step = len(chunks) / max_chunks; chunks = [chunks[int(i * step)] for i in range(max_chunks)]
    mat, new = embed_cached(db, [c.text for c in chunks]); qv, _ = embed_cached(db, [query])
    cos = mat @ qv[0]
    lex = np.array([_lexical(query, c.text) for c in chunks], dtype=np.float32)
    def mm(a):
        lo, hi = float(a.min()), float(a.max()); return (a - lo) / (hi - lo) if hi - lo > 1e-9 else np.zeros_like(a)
    wv = w_vec if get_embedder().semantic else 0.35                      # the hashing fallback is mostly lexical already: lean on keywords more
    score = wv * mm(cos) + (1 - wv) * mm(lex) + np.array([boost.get(c.chunk_id, 0.0) for c in chunks], dtype=np.float32)
    order = np.argsort(-score, kind="stable")[:k]
    return [chunks[int(i)] for i in order], {"embedder": get_embedder().name, "semantic": get_embedder().semantic, "new_vectors": new, "considered": len(chunks)}
