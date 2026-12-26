"""Authenticated worker API for isolated Python execution.

Run only on a dedicated execution host with a preloaded Docker image. Keep the
service on a private network and set RUNNER_SHARED_SECRET on both ends.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import time
from threading import Lock

from fastapi import FastAPI, Header, HTTPException, Request

SECRET = os.getenv("RUNNER_SHARED_SECRET", "").strip()
IMAGE = os.getenv("NYVEXA_PYTHON_IMAGE", "python:3.12-slim")
_seen: dict[str, int] = {}
_lock = Lock()
_execution_slots = asyncio.Semaphore(4)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.post("/run")
async def run_code(
    request: Request,
    x_nyvexa_time: str = Header(default=""),
    x_nyvexa_nonce: str = Header(default=""),
    x_nyvexa_signature: str = Header(default=""),
):
    global _seen
    if not SECRET or not re.fullmatch(r"[a-f0-9]{32}", x_nyvexa_nonce):
        raise HTTPException(503, "Runner unavailable")
    try:
        stamp = int(x_nyvexa_time)
    except ValueError:
        raise HTTPException(401, "Invalid request") from None
    now = int(time.time())
    if abs(now - stamp) > 30:
        raise HTTPException(401, "Expired request")
    if (request.headers.get("content-length", "").isdigit()
            and int(request.headers["content-length"]) > 16000):
        raise HTTPException(413, "Code exceeds size limit")
    body = bytearray()
    async for part in request.stream():
        body.extend(part)
        if len(body) > 16000:
            raise HTTPException(413, "Code exceeds size limit")
    code = bytes(body)
    if not code or len(code) > 16000:
        raise HTTPException(413, "Code exceeds size limit")
    expected = hmac.new(SECRET.encode(), f"{x_nyvexa_time}.{x_nyvexa_nonce}.".encode() + code,
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, x_nyvexa_signature):
        raise HTTPException(401, "Invalid request")
    with _lock:
        _seen = {nonce: expiry for nonce, expiry in _seen.items() if expiry > now}
        if x_nyvexa_nonce in _seen:
            raise HTTPException(409, "Request already used")
        _seen[x_nyvexa_nonce] = stamp + 30
    try:
        from backend.services.python_runner_exec import run_container

        async with _execution_slots:
            return await asyncio.to_thread(run_container, code, IMAGE, 8.0)
    except OSError:
        raise HTTPException(503, "Execution backend unavailable") from None
