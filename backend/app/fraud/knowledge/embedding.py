"""Sparse term vectors and BM25 scoring for Knowledge Base retrieval (Task 08).

``hashing-bm25``: every passage is turned into a sparse vector of term frequencies (lower-cased words without stop
words, plus adjacent word pairs), each term mapped to one of ``dim`` features with a keyed-free BLAKE2b hash. The
vectors are stored in MySQL (``knowledge_chunks.vector``). A query is vectorised the same way and passages are ranked
with Okapi BM25, using document frequencies computed over the passages the caller may retrieve.

This is a LEXICAL retriever, not a neural embedding model: it matches words and phrases, not meaning. It needs no
external service, is deterministic and reproducible, and the same interface (``vectorize``/``score``) can be backed by
a neural embedding model later (``KNOWLEDGE_EMBEDDING_PROVIDER``).
"""

from __future__ import annotations

import math
import re
import struct
from collections import Counter
from collections.abc import Iterable, Mapping
from hashlib import blake2b

MODEL_NAME = "hashing-bm25-v1"
K1 = 1.2
B = 0.75
_WORD = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")
STOP = frozenset(
    """a about above after again against all am an and any are as at be because been before being below between both but by
    can could did do does doing down during each few for from further had has have having he her here hers him his how i if in
    into is it its itself just me more most my no nor not now of off on once only or other our ours out over own same she should
    so some such than that the their theirs them then there these they this those through to too under until up very was we
    were what when where which while who whom why will with would you your yours shall must may also per via""".split()
)
_HEADER = struct.Struct("<I")
_ENTRY = struct.Struct("<IH")


def terms(text: str) -> list[str]:
    ws = words(text)
    return ws + [f"{a}_{b}" for a, b in zip(ws, ws[1:], strict=False)]


def words(text: str) -> list[str]:
    """Content words only (no stop words, no word pairs)."""
    return [w for w in _WORD.findall(text.lower()) if w not in STOP and len(w) > 1]


def feature(term: str, dim: int) -> int:
    return int.from_bytes(blake2b(term.encode("utf-8"), digest_size=8).digest(), "little") % dim


def vectorize(text: str, dim: int) -> Counter[int]:
    return Counter(feature(t, dim) for t in terms(text))


def pack(vector: Mapping[int, int]) -> bytes:
    items = sorted(vector.items())
    return _HEADER.pack(len(items)) + b"".join(_ENTRY.pack(i, min(n, 0xFFFF)) for i, n in items)


def unpack(blob: bytes) -> dict[int, int]:
    (n,) = _HEADER.unpack_from(blob, 0)
    if len(blob) != _HEADER.size + n * _ENTRY.size:
        raise ValueError("corrupt vector")
    return {i: tf for i, tf in _ENTRY.iter_unpack(blob[_HEADER.size :])}


def score(query: Mapping[int, int], passages: Iterable[tuple[int, Mapping[int, int], int]]) -> list[tuple[int, float]]:
    """BM25 scores for ``passages`` = (id, vector, length). Returns (id, score) for passages with a positive score,
    best first. Document frequencies are computed over exactly the passages given (the caller's retrievable set)."""
    passages = list(passages)
    if not passages or not query:
        return []
    n = len(passages)
    avg = sum(max(length, 1) for _, _, length in passages) / n
    df: Counter[int] = Counter()
    for _, vec, _ in passages:
        for f in query:
            if f in vec:
                df[f] += 1
    idf = {f: math.log(1 + (n - df[f] + 0.5) / (df[f] + 0.5)) for f in query if df[f]}
    out = []
    for pid, vec, length in passages:
        s = 0.0
        for f, w in idf.items():
            tf = vec.get(f, 0)
            if tf:
                s += w * tf * (K1 + 1) / (tf + K1 * (1 - B + B * max(length, 1) / avg))
        if s > 0:
            out.append((pid, s))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out
