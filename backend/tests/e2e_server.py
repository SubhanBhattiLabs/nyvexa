"""Local browser-test app with deterministic model output."""

from backend.main import app as app
from backend.routers import chat


async def fake_chat(client, settings, message, history, model, emit, rag_context=""):
    yield "Test answer: "
    yield message
    await emit("done", {"mode": "chat", "usage": {"total_tokens": 4}})


async def no_memory(*args, **kwargs):
    pass


chat.run_chat_only = fake_chat
chat.extract_memories = no_memory
