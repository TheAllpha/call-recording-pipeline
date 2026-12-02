# Call Recording Pipeline

A multi-tenant backend that turns phone call recordings (Turkish) into structured CRM actions:

1. **Transcribes** each recording locally with faster-whisper (no audio leaves the machine).
2. **Masks personal data** (names, phone numbers, e-mails, ID numbers, card numbers, IBANs) with local rules.
3. **Extracts** meeting requests and complaints from the *masked* text with an LLM (Groq).
4. **Books meetings and files complaints** in a CRM, choosing the right slot in code.

Built so that no recording is ever lost: a PostgreSQL-backed job queue with leases, retries,
per-step state and a reprocess command that resumes from the failed step.

Design decisions and trade-offs: [`DECISIONS.md`](DECISIONS.md). How AI tools were used: [`AI-Agents.md`](AI-Agents.md).

## Highlights

- **Database queue** with `SELECT ... FOR UPDATE SKIP LOCKED` and leases: parallel workers never take the same job; a killed worker's job is picked up after its lease expires.
- **Step-based state** (`transcribe → mask → analyze → crm`): every recording shows its current step, failed step, last error and attempt count. Failed jobs resume from where they stopped.
- **Tenant isolation in two layers:** every API query is tenant-scoped in the application, and PostgreSQL row-level security enforces it again for a read-only API database user. A test fails if a new tenant table is added without RLS.
- **No duplicate CRM records:** records are written to the database before sending, with idempotency keys, so retries, re-runs and parallel workers are safe.
- **Privacy:** raw transcripts are deleted after masking; only masked text reaches the LLM.
- **71 tests:** isolation, queue (errors, parallel workers, killed worker), reprocessing, CRM idempotency, masking, slot scheduling.

## Stack

Python, FastAPI, SQLAlchemy, PostgreSQL (RLS), faster-whisper, Groq API, Docker Compose.
A small fake CRM (`crm-mock/`) with an optional chaos mode (rate limits, 500s, lost responses) is included.

## Quick start

Requirements: Docker (with Compose) and a free Groq API key (https://console.groq.com).

```bash
cp .env.example .env          # set GROQ_API_KEY
# put your .wav files in recordings/ and list them in manifest.json
docker compose up --build
```

The first build downloads the Whisper model, which takes a few minutes.

## Using the API

Each request acts as one tenant, chosen by the `X-API-Key` header (demo keys are in `.env.example`).

```bash
KEY=demo-key
curl -s -H "X-API-Key: $KEY" http://localhost:8000/recordings                       # status of every recording
curl -s -H "X-API-Key: $KEY" http://localhost:8000/recordings/call_001/transcript    # masked transcript
curl -s -H "X-API-Key: $KEY" http://localhost:8000/meetings
curl -s -H "X-API-Key: $KEY" http://localhost:8000/complaints
curl -s -H "X-API-Key: acme-demo-key" http://localhost:8000/recordings               # another tenant: []
```

What the CRM received: `curl -s http://localhost:8080/bookings` and `/complaints`. API docs: http://localhost:8000/docs

## Scaling and failures

```bash
docker compose up -d --scale worker=3                                       # more workers
docker compose run --rm worker python -m app.reprocess --tenant demo        # re-run all failed recordings
docker compose run --rm worker python -m app.reprocess --tenant demo --id call_001
```

A failing step is retried with exponential backoff (5 attempts); after that the recording stays
`failed` with its error and can be reprocessed later. Steps that already succeeded are not repeated.

## Tests

```bash
docker compose run --rm --build test
```

Queue and reprocess tests use a temporary database, so they never touch real data.

## Security notes

- Secrets only live in `.env` (git-ignored); `.env.example` contains local demo values.
- The API connects with a read-only database user that cannot read raw transcripts.
- API keys are compared in constant time. In production they would be hashed and stored in the database.
