"""RAG: chunk documents, embed via OpenRouter (fallback: lexical scoring), retrieve."""

from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from typing import Any

from backend import db
from backend.core.config import get_settings
from backend.services.llm import create_client

CHUNK_SIZE = 1200
CHUNK_OVERLAP = 200
TOP_K = 5
EMBEDDING_MODEL = "openai/text-embedding-3-small"

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError("Require 0 <= overlap < size")
    text = text.strip()
    if not text:
        return []
    chunks: list[str] = []
    # Prefer paragraph boundaries
    paras = re.split(r"\n\s*\n", text)
    buf = ""
    for p in paras:
        if len(buf) + len(p) + 2 <= size:
            buf = f"{buf}\n\n{p}".strip()
        else:
            if buf:
                chunks.append(buf)
            if len(p) <= size:
                buf = p
            else:
                # hard-split long paragraph with overlap
                start = 0
                while start < len(p):
                    end = min(start + size, len(p))
                    chunks.append(p[start:end])
                    if end >= len(p):
                        break
                    start = end - overlap
                buf = ""
    if buf:
        chunks.append(buf)
    return [c for c in chunks if c.strip()]


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _lexical_score(query: str, doc: str) -> float:
    qt = Counter(_tokens(query))
    dt = Counter(_tokens(doc))
    if not qt or not dt:
        return 0.0
    score = 0.0
    for term, qf in qt.items():
        df = dt.get(term, 0)
        if df:
            # simple tf weighting
            score += qf * (1 + math.log(df))
    return score / (len(qt) * (1 + math.log(1 + sum(dt.values())) / 5))


async def _embed(texts: list[str]) -> list[list[float]] | None:
    settings = get_settings()
    if not settings.openrouter_configured:
        return None
    try:
        async with create_client(settings, provider="openrouter") as client:
            resp = await client.embeddings.create(
                model=EMBEDDING_MODEL, input=texts, timeout=8,
            )
        ordered = sorted(resp.data, key=lambda item: item.index)
        if [item.index for item in ordered] != list(range(len(texts))):
            return None
        return [item.embedding for item in ordered]
    except Exception:
        return None


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1e-9
    nb = math.sqrt(sum(y * y for y in b)) or 1e-9
    return dot / (na * nb)


def ingest_document(name: str, raw_text: str, user_id: str) -> dict[str, Any]:
    chunks = chunk_text(raw_text)
    return db.add_rag_file(user_id, name, chunks)


def ingest_bytes(name: str, data: bytes, user_id: str) -> dict[str, Any]:
    """Ingest TXT/MD directly; PDF via pypdf when available."""
    lower = name.lower()
    if lower.endswith(".pdf"):
        try:
            import io

            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            text = "\n\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:
            raise ValueError(f"Could not read PDF: {exc}") from exc
    else:
        text = data.decode("utf-8", errors="replace")
    return ingest_document(name, text, user_id)


async def retrieve(query: str, top_k: int = TOP_K, user_id: str | None = None) -> list[dict[str, Any]]:
    """Retrieve top-k chunks for a query. Embedding search with lexical fallback."""
    from backend.core.context import get_user_id

    uid = user_id or get_user_id()
    if not uid:
        return []
    chunks = db.all_chunks(uid)
    if not chunks:
        return []

    lexical = [_lexical_score(query, c["text"]) for c in chunks]
    semantic = [0.0] * len(chunks)
    if get_settings().openrouter_configured:
        cached = db.chunk_embeddings(uid, EMBEDDING_MODEL)
        # Bound first-query embedding cost. Prioritize lexically relevant chunks.
        missing = sorted((c for c in chunks if c["id"] not in cached),
                         key=lambda c: _lexical_score(query, c["text"]), reverse=True)[:256]
        batches = [missing[i:i + 64] for i in range(0, len(missing), 64)]
        vectors = await asyncio.gather(*(_embed([c["text"] for c in batch]) for batch in batches),
                                       _embed([query]))
        for batch, embedded in zip(batches, vectors[:-1], strict=True):
            if embedded and len(embedded) == len(batch):
                new = {c["id"]: vector for c, vector in zip(batch, embedded, strict=True)}
                db.save_chunk_embeddings(uid, EMBEDDING_MODEL, new)
                cached.update(new)
        if vectors[-1]:
            semantic = [_cosine(vectors[-1][0], cached[c["id"]]) if c["id"] in cached else 0.0
                        for c in chunks]

    # Reciprocal rank fusion keeps exact matches useful alongside semantic matches.
    scores = [0.0] * len(chunks)
    for values in (lexical, semantic):
        for rank, index in enumerate(sorted(range(len(chunks)), key=values.__getitem__, reverse=True), 1):
            if values[index] > 0:
                scores[index] += 1 / (60 + rank)
    ranked = sorted(range(len(chunks)), key=scores.__getitem__, reverse=True)
    return [{"file": chunks[i]["name"], "chunk_index": chunks[i]["idx"],
             "text": chunks[i]["text"][:1500], "score": round(scores[i], 6)}
            for i in ranked[:top_k] if scores[i] > 0]
