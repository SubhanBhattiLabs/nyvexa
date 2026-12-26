import asyncio
import hashlib
import hmac
import io
import json
import os
import socket
import uuid

import pytest

from backend import db
from backend.services import fetcher, python_runner_exec, rag, tools


def test_connection_rejects_rebound_private_address(monkeypatch):
    async def resolve(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        with pytest.raises(fetcher.httpcore.ConnectError, match="not public"):
            await fetcher.PublicNetworkBackend().connect_tcp("example.com", 443, timeout=1)

    asyncio.run(run())


def test_chunking_and_vector_dimensions():
    chunks = rag.chunk_text("x" * 250, size=100, overlap=20)
    assert [len(c) for c in chunks] == [100, 100, 90]
    assert rag._cosine([1, 2], [1]) == 0
    with pytest.raises(ValueError):
        rag.chunk_text("hello", size=10, overlap=10)


def test_rag_caches_embeddings_and_keeps_user_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_URL", "")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "rag-cache.db")
    db.init_db()
    owner = db.create_user("rag-owner@example.com", "password123")
    other = db.create_user("rag-other@example.com", "password123")
    db.add_rag_file(owner["id"], "notes.txt", ["astronomy facts", "cooking facts"])
    db.add_rag_file(other["id"], "private.txt", ["astronomy private notes"])
    calls = []

    async def fake_embed(texts):
        calls.append(texts)
        if texts == ["astronomy"]:
            return [[1.0, 0.0]]
        return [[1.0, 0.0] if "astronomy" in text else [0.0, 1.0] for text in texts]

    monkeypatch.setattr(rag, "_embed", fake_embed)
    monkeypatch.setattr(rag, "get_settings", lambda: type("Settings", (), {
        "openrouter_configured": True,
    })())
    first = asyncio.run(rag.retrieve("astronomy", user_id=owner["id"]))
    second = asyncio.run(rag.retrieve("astronomy", user_id=owner["id"]))
    assert first[0]["chunk_index"] == 0
    assert second[0]["file"] == "notes.txt"
    assert len(calls) == 3
    assert all(hit["file"] != "private.txt"
               for hit in asyncio.run(rag.retrieve("astronomy", user_id=owner["id"])))


def test_container_runner_fails_closed(monkeypatch):
    monkeypatch.delenv("NYVEXA_PYTHON_RUNNER", raising=False)

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(tools.subprocess, "Popen", unavailable)
    assert "isolated" in json.loads(tools.run_python("print(2 + 2)"))["error"].lower()


def test_container_output_is_capped(monkeypatch):
    class FakeProcess:
        def __init__(self, *args, **kwargs):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(b"x" * 9000)
            self.stderr = io.BytesIO()
            self.returncode = 0

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(python_runner_exec.subprocess, "Popen", FakeProcess)
    result = python_runner_exec.run_container("print(1)", "image")
    assert "output exceeded" in result["error"]
    assert len(result["stdout"]) == 6000


def test_runner_authentication_and_replay(monkeypatch):
    from fastapi.testclient import TestClient

    from backend import runner
    from backend.services import python_runner_exec

    monkeypatch.setattr(runner, "SECRET", "test-secret")
    monkeypatch.setattr(python_runner_exec, "run_container",
                        lambda *args: {"stdout": "4\n", "stderr": "", "returncode": 0})
    now, nonce, body = str(int(__import__("time").time())), uuid.uuid4().hex, b"print(2 + 2)"
    signature = hmac.new(b"test-secret", f"{now}.{nonce}.".encode() + body,
                         hashlib.sha256).hexdigest()
    headers = {"X-Nyvexa-Time": now, "X-Nyvexa-Nonce": nonce,
               "X-Nyvexa-Signature": signature}
    with TestClient(runner.app) as client:
        assert client.post("/run", content=body, headers=headers).json()["stdout"] == "4\n"
        assert client.post("/run", content=body, headers=headers).status_code == 409
        bad_headers = {**headers, "X-Nyvexa-Nonce": uuid.uuid4().hex}
        assert client.post("/run", content=body, headers=bad_headers).status_code == 401


def test_metrics_endpoint_is_protected(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setattr(db, "DATABASE_URL", "")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "metrics.db")
    monkeypatch.setenv("NYVEXA_METRICS_KEY", "metrics-test")
    db.init_db()
    user = db.create_user("metrics@example.com", "password123")
    token = db.create_token(user["id"])
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        client.headers["Authorization"] = f"Bearer {token}"
        assert client.get("/api/metrics").status_code == 404
        response = client.get("/api/metrics", headers={"X-Metrics-Key": "metrics-test"})
        assert response.status_code == 200
        assert "nyvexa_requests_total" in response.text
        assert 'route="/api/health"' in response.text


def test_browser_cookie_and_csrf(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setattr(db, "DATABASE_URL", "")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "cookie.db")
    db.init_db()
    with TestClient(app) as client:
        response = client.post("/api/auth/signup", headers={"X-Nyvexa-Request": "1"},
                               json={"email": "cookie@example.com", "password": "password123"})
        assert response.status_code == 200
        assert "token" not in response.json()
        assert "HttpOnly" in response.headers["set-cookie"]
        assert client.get("/api/auth/me").status_code == 200
        assert client.post("/api/auth/logout").status_code == 403
        assert client.post("/api/auth/logout", headers={"X-Nyvexa-Request": "1"}).status_code == 200
        assert client.get("/api/auth/me").status_code == 401


def test_google_identity_requires_verified_email(monkeypatch):
    import backend.core.auth as auth

    class Response:
        status_code = 200

        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    class Client:
        verified = True

        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, *args, **kwargs):
            return Response({"access_token": "access"})

        async def get(self, *args, **kwargs):
            return Response({"sub": "sub-1", "email": "verified@example.com",
                             "email_verified": self.verified})

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(auth.httpx, "AsyncClient", Client)
    assert asyncio.run(auth.google_exchange_code("code", "https://nyvexa.test/callback"))[
        "email"
    ] == "verified@example.com"
    Client.verified = False
    with pytest.raises(ValueError, match="not verified"):
        asyncio.run(auth.google_exchange_code("code", "https://nyvexa.test/callback"))


@pytest.mark.skipif(not os.getenv("NYVEXA_TEST_POSTGRES_URL"), reason="PostgreSQL test URL not configured")
def test_postgres_integration(monkeypatch):
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    import psycopg
    from psycopg import sql

    url = os.environ["NYVEXA_TEST_POSTGRES_URL"]
    schema = "test_nyvexa_" + uuid.uuid4().hex
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query["options"] = f"-csearch_path={schema}"
    scoped_url = urlunsplit(parts._replace(query=urlencode(query)))
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            monkeypatch.setattr(db, "DATABASE_URL", scoped_url)
            db.init_db()
            user = db.create_user("pg@example.com", "password123")
            conv = db.create_conversation(user["id"], "test")
            message = db.add_message(conv["id"], "user", "hello")
            assert db.get_messages(conv["id"])[0]["id"] == message["id"]
            file = db.add_rag_file(user["id"], "test.txt", ["hello"])
            chunk = db.all_chunks(user["id"])[0]
            db.save_chunk_embeddings(user["id"], "test", {chunk["id"]: [1.0, 0.0]})
            assert db.chunk_embeddings(user["id"], "test")[chunk["id"]] == [1.0, 0.0]
            assert db.delete_rag_file(file["id"], user["id"])
        finally:
            if db._pg_pool:
                db._pg_pool.close()
                monkeypatch.setattr(db, "_pg_pool", None)
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
