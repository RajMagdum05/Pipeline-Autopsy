"""Reproducible versioned embeddings for policy chunks and search queries."""
import hashlib
import math
import os
import re

from app.policy_rag.models import EMBEDDING_DIMENSIONS

TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)
HASH_MODEL = f"hashing-bow-v1-{EMBEDDING_DIMENSIONS}"


def embedding_model_id() -> str:
    provider = os.getenv("POLICY_EMBEDDING_PROVIDER", "hash").strip().lower()
    if provider == "gemini":
        return os.getenv("POLICY_EMBEDDING_MODEL", "gemini-embedding-001") + f"-d{EMBEDDING_DIMENSIONS}"
    if provider != "hash":
        raise ValueError("POLICY_EMBEDDING_PROVIDER must be 'hash' or 'gemini'")
    return HASH_MODEL


def _hash_embedding(text: str) -> list[float]:
    tokens = [item.lower() for item in TOKEN_RE.findall(text)]
    vector = [0.0] * EMBEDDING_DIMENSIONS
    features = [(word, 1.0) for word in tokens]
    features.extend((tokens[i] + " " + tokens[i + 1], 0.65) for i in range(len(tokens) - 1))
    for feature, weight in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        number = int.from_bytes(digest, "big")
        index = number % EMBEDDING_DIMENSIONS
        sign = 1.0 if number & (1 << 63) else -1.0
        vector[index] += sign * weight
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def embed_texts(texts: list[str], *, task: str = "document") -> tuple[list[list[float]], str]:
    model_id = embedding_model_id()
    if model_id.startswith("hashing-"):
        return [_hash_embedding(item) for item in texts], model_id
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("Gemini embeddings selected but GEMINI_API_KEY/GOOGLE_API_KEY is missing")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    response = client.models.embed_content(
        model=os.getenv("POLICY_EMBEDDING_MODEL", "gemini-embedding-001"),
        contents=texts,
        config=types.EmbedContentConfig(
            task_type="RETRIEVAL_QUERY" if task == "query" else "RETRIEVAL_DOCUMENT",
            output_dimensionality=EMBEDDING_DIMENSIONS,
        ),
    )
    vectors = [list(item.values) for item in (response.embeddings or [])]
    if len(vectors) != len(texts) or any(len(vector) != EMBEDDING_DIMENSIONS for vector in vectors):
        raise RuntimeError("Embedding provider returned an invalid vector count or dimension")
    return vectors, model_id
