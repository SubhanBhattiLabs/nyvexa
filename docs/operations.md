# Operations and testing

## Sessions

The browser uses an HttpOnly, SameSite=Lax session cookie. HTTPS requests also set Secure.
Browser mutations send `X-Nyvexa-Request: 1` for CSRF protection. Existing bearer clients
remain supported. Login and signup return a bearer token to clients without that header.
The browser migrates an existing valid localStorage token to a cookie at startup.
Terminate TLS at a trusted proxy and configure Uvicorn to trust forwarded headers only from
that proxy. Set `GOOGLE_REDIRECT_URI` explicitly for production OAuth deployments.

## Python execution

The default runner invokes Docker with no network, no host mounts, a read-only filesystem,
resource limits and an unprivileged user. The image must already exist on the Docker host.
Set `NYVEXA_PYTHON_IMAGE` to a trusted, preferably digest-pinned image. If Docker is unavailable,
execution fails closed. The runner caps stdout and stderr at 6 KB each.
NYVEXA_PYTHON_RUNNER=local-dev enables the weaker local subprocess for trusted development only.
It provides no security boundary.

Docker access grants significant host privileges. Use a dedicated isolated host for execution.
Do not mount a production host's Docker socket into the public application container.
The supplied application container does not include a Docker client. For production, run
uvicorn backend.runner:app --host 0.0.0.0 --port 8787 on a separate, dedicated execution host
with Docker installed and the image preloaded. Set NYVEXA_RUNNER_URL and a long random
NYVEXA_RUNNER_SECRET on Nyvexa, and set the same value as RUNNER_SHARED_SECRET on the worker.
Keep port 8787 on a private network behind TLS. The worker authenticates signed requests,
rejects replays, caps each request at 16 KB and runs at most four containers concurrently.
It does not provide a control panel or accept unsigned requests.

## PostgreSQL

Set `DATABASE_URL` to a PostgreSQL connection URL. The application initializes its schema
and uses a connection pool. SQLite remains the default. HF SQLite snapshot sync is disabled
when PostgreSQL is configured. Use database-native backups for PostgreSQL.

For local development, start the optional service with
docker compose --profile postgres up -d postgres and set DATABASE_URL in backend/.env to
postgresql://nyvexa:local-dev-change-me@postgres:5432/nyvexa. Change the sample password
before using this service beyond local development.

To copy an existing SQLite database into an empty PostgreSQL database, stop writes to the
source, back it up, set `DATABASE_URL`, then run
`python -m scripts.migrate_sqlite_to_postgres path/to/nyvexa.db` from the project root.
The migration is transactional and excludes session tokens. Users must sign in again.
Verify record counts and application behavior before switching traffic.

## Retrieval

With OpenRouter configured, document chunks and queries may be sent to its embedding API
on first retrieval. Vectors are cached per user and model. Lexical search remains available
when embeddings fail or OpenRouter is not configured. Review the provider's data policy
before uploading sensitive documents.

## Monitoring

Set `NYVEXA_METRICS_KEY` to enable `/api/metrics`. The endpoint requires an authenticated
session and the `X-Metrics-Key` header. Metrics are process-local and reset on restart.
Request logs include route, status, duration and a request ID. Streaming duration includes
the full response. Logs omit request bodies and query strings.

## Tests

Run `python -m pytest backend/tests -q` and `node --test frontend/tests/streaming.test.mjs`.
For browser tests, install `requirements-dev.txt`, install a Playwright Chromium browser,
then run `python -m pytest tests/e2e -q`. To use installed Microsoft Edge, set
`NYVEXA_BROWSER_CHANNEL=msedge`.

Set `NYVEXA_TEST_POSTGRES_URL` to a disposable PostgreSQL database to run the PostgreSQL
integration test. The test creates and removes its own schema and requires schema privileges.
