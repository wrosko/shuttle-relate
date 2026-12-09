"""Local embedders behind the provider interface. No weights are loaded except when opted in."""

import math
import os

import pytest

from shuttle.providers import FakeProvider, ReplayProvider, RoutedProvider, embedding
from shuttle.providers.embedding import HashEmbedder, Model2VecEmbedder, default_embedder
from shuttle.providers.layered import CachedDecisions, CachedGenerations, RecordedFirstProvider


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_embedder_is_deterministic_unit_length_and_sized():
    embedder = HashEmbedder()
    first, again = embedder.embed(["Which movies did Keanu act in?"] * 2)
    assert first == again and len(first) == 256
    assert math.isclose(dot(first, first), 1.0, rel_tol=1e-9)
    assert embedder.name == "hash-bow@256"
    assert len(HashEmbedder(64).embed(["x y"])[0]) == 64


def test_all_zero_text_gets_a_fixed_unit_vector():
    empty, punctuation = HashEmbedder().embed(["", "?!"])
    assert empty == punctuation and math.isclose(dot(empty, empty), 1.0)


def test_similar_texts_are_closer_than_unrelated_ones():
    a, b, c = HashEmbedder().embed(
        [
            "which customers raised support tickets",
            "customers who raised a support ticket",
            "average temperature of the ocean in june",
        ]
    )
    assert dot(a, b) > dot(a, c) + 0.2


def test_default_embedder_honours_the_env_override(monkeypatch):
    monkeypatch.setenv("SHUTTLE_EMBEDDER", "hash")
    assert isinstance(default_embedder(), HashEmbedder)


def test_default_embedder_falls_back_when_the_model_cannot_load(monkeypatch):
    monkeypatch.delenv("SHUTTLE_EMBEDDER", raising=False)
    monkeypatch.setattr(embedding, "_cache", {})

    def broken(*args, **kwargs):
        raise OSError("no weights")

    monkeypatch.setattr(embedding, "Model2VecEmbedder", broken)
    assert isinstance(default_embedder(), HashEmbedder)


def test_every_provider_has_embed_and_a_model_name():
    fake = FakeProvider()
    assert fake.embedding_model == "hash-bow@256" and len(fake.embed(["a", "b"])) == 2
    inner = FakeProvider()
    wrappers = [
        ReplayProvider([]),
        RoutedProvider(inner, inner),
        RecordedFirstProvider([], inner),
        CachedDecisions(inner, "unused.jsonl", max_spend_usd=1.0),
        CachedGenerations(inner, "unused.jsonl", max_spend_usd=1.0),
    ]
    for provider in wrappers:  # env forces the hash fallback in tests (see conftest)
        assert provider.embedding_model == "hash-bow@256"
        assert len(provider.embed(["one"])[0]) == 256


@pytest.mark.skipif(os.environ.get("SHUTTLE_REAL_EMBED") != "1", reason="downloads weights")
def test_model2vec_embedder_real_weights():
    embedder = Model2VecEmbedder()
    vector = embedder.embed(["hello world"])[0]
    assert len(vector) == 256 and embedder.name == "potion-base-8M@256"
    assert math.isclose(dot(vector, vector), 1.0, rel_tol=1e-6)
