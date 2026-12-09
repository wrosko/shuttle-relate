"""Local text embeddings behind the provider interface.

Embedders, chosen by `SHUTTLE_EMBEDDER` (shown by `shuttle config show`):

    hash            a dependency-free hashed bag of words and character trigrams: matches
                    spelling, not meaning; the fallback when no model is installed
    model2vec       `minishlab/potion-base-8M`, a static embedding model (the `embed` extra:
                    no torch, about 30 MB of weights)
    embeddinggemma  `google/embeddinggemma-2` through sentence-transformers, its text tower,
                    truncated to 256 dimensions (Matryoshka) (the `gemma` extra: torch, about
                    1.4 GB of weights)
    auto            (default) model2vec when installed and loadable, else hash

A chosen model that is not installed or does not load falls back to the hash embedder with a
one-line note on stderr. A vector is only comparable with vectors from the same embedder, so
every embedder has a `name` ("model@dimensions") that is stored beside the vectors it made, and
a change of embedder re-embeds rather than mixing spaces. `embed` is for stored texts and
`embed_query` for the question being asked (EmbeddingGemma can prefix them differently).
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import sys
from collections.abc import Sequence
from typing import Any

from shuttle.config import EMBEDDERS

Vectors = tuple[tuple[float, ...], ...]
DIMS = 256
GEMMA = "google/embeddinggemma-2"
_WORDS = re.compile(r"[a-z0-9]+")


def _normalised(rows: Any) -> Vectors:
    out = []
    for row in rows:
        values = [float(x) for x in row]
        norm = math.sqrt(sum(x * x for x in values)) or 1.0
        out.append(tuple(x / norm for x in values))
    return tuple(out)


class HashEmbedder:
    """Hashed bag of lower-cased words and character trigrams, L2-normalised."""

    def __init__(self, dims: int = DIMS):
        self.dims = dims
        self.name = f"hash-bow@{dims}"

    def embed(self, texts: Sequence[str]) -> Vectors:
        return tuple(self._one(text) for text in texts)

    def embed_query(self, texts: Sequence[str]) -> Vectors:
        return self.embed(texts)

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
        self.dims = DIMS
        self.name = f"{model.rsplit('/', 1)[-1]}@{DIMS}"

    def embed(self, texts: Sequence[str]) -> Vectors:
        if not texts:
            return ()
        return _normalised(self._model.encode(list(texts)))

    def embed_query(self, texts: Sequence[str]) -> Vectors:
        return self.embed(texts)


class SentenceTransformerEmbedder:
    """A sentence-transformers model (EmbeddingGemma 2 by default), truncated to `dims`.

    EmbeddingGemma 2 is one multimodal checkpoint; only its text tower is loaded. `query` and
    `document` name the model's prompt prefixes for the question and for stored texts.
    """

    def __init__(
        self,
        model: str = GEMMA,
        dims: int = DIMS,
        *,
        query_prompt: str = "query",
        document_prompt: str = "document",
        device: str | None = None,
    ):
        import warnings

        warnings.filterwarnings("ignore", message=".*torch.jit.*", category=FutureWarning)
        from sentence_transformers import SentenceTransformer

        text_only = {"vision_config": None, "audio_config": None}
        kwargs = text_only if "embeddinggemma-2" in model else None
        self._model: Any = SentenceTransformer(model, device=device, config_kwargs=kwargs)
        self.dims = dims
        self.query_prompt, self.document_prompt = query_prompt, document_prompt
        self.name = f"{model.rsplit('/', 1)[-1]}@{dims}"

    def _encode(self, texts: Sequence[str], prompt: str) -> Vectors:
        if not texts:
            return ()
        rows = self._model.encode(
            list(texts), prompt_name=prompt, truncate_dim=self.dims, convert_to_numpy=True
        )
        return _normalised(rows)

    def embed(self, texts: Sequence[str]) -> Vectors:
        return self._encode(texts, self.document_prompt)

    def embed_query(self, texts: Sequence[str]) -> Vectors:
        return self._encode(texts, self.query_prompt)

    def close(self) -> None:
        """Drop the weights and give accelerator memory back."""
        import gc

        self._model = None
        gc.collect()
        try:
            import torch

            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except ImportError:
            pass


Embedder = HashEmbedder | Model2VecEmbedder | SentenceTransformerEmbedder
_cache: dict[str, Any] = {}
_EXTRA = {"model2vec": "embed", "embeddinggemma": "gemma"}


def load_embedder(choice: str) -> Embedder:
    """The embedder `choice` names (one of `EMBEDDERS` but auto), loaded now; raises if it
    cannot be imported or loaded."""
    if choice == "hash":
        return HashEmbedder()
    if choice == "model2vec":
        return Model2VecEmbedder()
    if choice == "embeddinggemma":
        return SentenceTransformerEmbedder()
    raise ValueError(f"SHUTTLE_EMBEDDER must be one of {', '.join(EMBEDDERS)}; got {choice!r}")


def configure(choice: str) -> None:
    """Use this embedder (from `Settings.embedder`) unless `SHUTTLE_EMBEDDER` is set in the
    environment, which always wins."""
    _cache["configured"] = choice if choice in EMBEDDERS else "auto"


def embedder_choice() -> str:
    """`SHUTTLE_EMBEDDER` from the environment, else the configured choice, else auto."""
    choice = os.environ.get("SHUTTLE_EMBEDDER", "").strip().lower()
    if choice in EMBEDDERS:
        return choice
    return _cache.get("configured") or "auto"


def default_embedder() -> Embedder:
    """The process-wide embedder `SHUTTLE_EMBEDDER` names, else the hash fallback."""
    choice = embedder_choice()
    if choice == "hash":
        return _hash()
    if choice not in _cache:
        target = "model2vec" if choice == "auto" else choice
        try:
            _cache[choice] = load_embedder(target)
        except Exception as exc:  # not installed, no network, no weights: fall back
            _cache[choice] = None
            if choice != "auto":
                missing = isinstance(exc, ImportError)
                why = (
                    f"needs the `{_EXTRA[target]}` extra (uv sync --extra {_EXTRA[target]})"
                    if missing
                    else f"did not load ({type(exc).__name__})"
                )
                print(f"shuttle: embedder {target} {why}; using the hash embedder", file=sys.stderr)
    return _cache[choice] or _hash()


NAMES = {
    "hash": f"hash-bow@{DIMS}",
    "model2vec": f"potion-base-8M@{DIMS}",
    "embeddinggemma": f"embeddinggemma-2@{DIMS}",
}


def planned_name() -> str:
    """The name the default embedder would have, from what is installed; loads nothing (a
    model that is installed but fails to load would still fall back to hash)."""
    from importlib.util import find_spec

    choice = embedder_choice()
    if choice == "auto":
        choice = "model2vec" if find_spec("model2vec") else "hash"
    module = {"model2vec": "model2vec", "embeddinggemma": "sentence_transformers"}.get(choice)
    if module and find_spec(module) is None:
        choice = "hash"
    return NAMES[choice]


def _hash() -> HashEmbedder:
    if "hash" not in _cache:
        _cache["hash"] = HashEmbedder()
    return _cache["hash"]


def embed_question(embedder: Any, text: str) -> tuple[float, ...]:
    """The question's vector: `embed_query` when the embedder (or provider) has one."""
    embed = getattr(embedder, "embed_query", None) or embedder.embed
    return tuple(embed([text])[0])


class LocalEmbedding:
    """Mixin giving a provider `embed`, `embed_query` and `embedding_model` from the default
    embedder."""

    def embed(self, texts: Sequence[str]) -> Vectors:
        return default_embedder().embed(texts)

    def embed_query(self, texts: Sequence[str]) -> Vectors:
        return default_embedder().embed_query(texts)

    @property
    def embedding_model(self) -> str:
        return default_embedder().name


class HashEmbedding:
    """Mixin for tests: always the hash embedder, never loads weights."""

    def embed(self, texts: Sequence[str]) -> Vectors:
        return _hash().embed(texts)

    def embed_query(self, texts: Sequence[str]) -> Vectors:
        return _hash().embed(texts)

    @property
    def embedding_model(self) -> str:
        return _hash().name
