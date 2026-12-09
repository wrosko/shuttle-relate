"""Local text embeddings behind the provider interface.

`HashEmbedder` is a dependency-free hashed bag of words and character trigrams: deterministic,
fast, and good enough for retrieval over short question texts. `Model2VecEmbedder` is a small
static-embedding model (the optional `embed` extra). `default_embedder()` picks the model when
it is installed and loads, else the hash embedder; `SHUTTLE_EMBEDDER=hash` forces the fallback.
A vector is only comparable with vectors from the same embedder, so every embedder has a `name`
that is stored beside the vectors it made.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections.abc import Sequence
from typing import Any

Vectors = tuple[tuple[float, ...], ...]
DIMS = 256
_WORDS = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    """Hashed bag of lower-cased words and character trigrams, L2-normalised."""

    def __init__(self, dims: int = DIMS):
        self.dims = dims
        self.name = f"hash-bow@{dims}"

    def embed(self, texts: Sequence[str]) -> Vectors:
        return tuple(self._one(text) for text in texts)

    def _one(self, text: str) -> tuple[float, ...]:
        vector = [0.0] * self.dims
        for word in _WORDS.findall(text.lower()):
            self._add(vector, "w:" + word, 1.0)
            padded = f"^{word}$"
            for i in range(len(padded) - 2):
                self._add(vector, "t:" + padded[i : i + 3], 0.5)
        norm = math.sqrt(sum(x * x for x in vector))
        if norm == 0.0:
            fixed = [0.0] * self.dims
            fixed[0] = 1.0
            return tuple(fixed)
        return tuple(x / norm for x in vector)

    def _add(self, vector: list[float], feature: str, weight: float) -> None:
        digest = hashlib.sha256(feature.encode()).digest()
        bucket = int.from_bytes(digest[:4], "big") % self.dims
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[bucket] += sign * weight


class Model2VecEmbedder:
    """A model2vec static embedding model. Imports the package on first use."""

    def __init__(self, model: str = "minishlab/potion-base-8M"):
        from model2vec import StaticModel

        self._model = StaticModel.from_pretrained(model)
        self.name = f"{model.rsplit('/', 1)[-1]}@{DIMS}"

    def embed(self, texts: Sequence[str]) -> Vectors:
        if not texts:
            return ()
        matrix = self._model.encode(list(texts))
        out = []
        for row in matrix:
            values = [float(x) for x in row]
            norm = math.sqrt(sum(x * x for x in values)) or 1.0
            out.append(tuple(x / norm for x in values))
        return tuple(out)


Embedder = HashEmbedder | Model2VecEmbedder
_cache: dict[str, Any] = {}


def default_embedder() -> Embedder:
    """The process-wide embedder: model2vec when installed and loadable, else the hash one."""
    if os.environ.get("SHUTTLE_EMBEDDER", "").lower() == "hash":
        return _hash()
    if "model" not in _cache:
        try:
            _cache["model"] = Model2VecEmbedder()
        except Exception:  # not installed, no network, no weights: fall back
            _cache["model"] = None
    return _cache["model"] or _hash()


def _hash() -> HashEmbedder:
    if "hash" not in _cache:
        _cache["hash"] = HashEmbedder()
    return _cache["hash"]


class LocalEmbedding:
    """Mixin giving a provider `embed` and `embedding_model` from the default embedder."""

    def embed(self, texts: Sequence[str]) -> Vectors:
        return default_embedder().embed(texts)

    @property
    def embedding_model(self) -> str:
        return default_embedder().name


class HashEmbedding:
    """Mixin for tests: always the hash embedder, never loads weights."""

    def embed(self, texts: Sequence[str]) -> Vectors:
        return _hash().embed(texts)

    @property
    def embedding_model(self) -> str:
        return _hash().name
