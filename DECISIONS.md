# Decisions

## 1. Queue: inside PostgreSQL

**Goal:** no recording is ever lost, a dead worker's job moves to another worker, and no recording is processed twice at the same time.

**Choice:** the queue lives in the database. A worker takes the next job with `FOR UPDATE SKIP LOCKED` and writes a lease on it (10 minutes, `LEASE_SECONDS`). If the worker dies, another worker takes the job once the lease expires. All state is already in the database, so no separate recovery logic is needed.

**Alternative:** Redis + RQ. I started with it and dropped it: a job can get stuck when a worker is killed, and state would live in two places.

**Limits:** workers poll every 2 seconds (at high volume `LISTEN/NOTIFY` or a real broker would be better). No lease heartbeat; the longest step takes about a minute, well under the lease.

## 2. Each step is resumable

Order: `transcribe → mask → analyze → crm`. The `step` column holds the next step; on success the recording moves on, on error it stays.

- Errors write `last_error`, increase `attempts` and back off exponentially (4, 8, 16, 32 s).
- After 5 attempts the recording becomes `failed`. It is never deleted.
- `python -m app.reprocess --tenant <t> [--id <id>]` re-queues only failed recordings without touching `step`, so finished steps are not repeated.
- Every write checks `locked_by`, so a late, stale worker cannot overwrite a newer result.

Permanent errors (e.g. 401) are retried too. Separating permanent from temporary errors would add code; the cost is a few seconds of pointless retries.

## 3. Multi-tenant data model

Shared tables with `tenant_id`; primary keys are `(tenant_id, id)` and child tables use composite foreign keys, so equal IDs in two tenants can never be mixed up.

Two layers of isolation:

1. **Application:** every API query goes through one helper (`scoped`) that adds the tenant filter.
2. **Database:** the API uses a separate read-only user (`pipeline_api`) that cannot see the raw transcript table, and row-level security filters every query by tenant. A forgotten filter in the code still returns nothing from another tenant.

Workers serve all tenants, so they use the privileged user.

**Tests** cover the API and the database layer with a second tenant (`acme`), plus a test that fails if a table with `tenant_id` is missing from the RLS list.

**Limit:** the API user can set `app.tenant_id` in its own session, so RLS protects against application mistakes, not a compromised API process. One database role per tenant would close that.

**Alternative:** a database or schema per tenant. Stronger, but much harder to operate at this scale.

## 4. API keys

One key per tenant from `API_KEYS` (`tenant:key,...`), compared with `compare_digest`. In production they would be hashed and stored in the database.

## 5. Speech-to-text: local faster-whisper

`small` model, CPU, int8. Free, no API key, and audio never leaves the machine. The model is downloaded at image build time so workers start without internet. About 30-45 s per short call on a laptop CPU.

**Quality:** names and e-mail addresses come out distorted ("@" becomes "et"). Two platform issues were fixed: a crash on Windows (`vad_filter=False`) and Docker Desktop rejecting `ctranslate2`'s executable-stack flag (cleared with `patchelf`).

**Alternative:** hosted services (Groq, Deepgram, ElevenLabs). Local was chosen for privacy and zero cost.

## 6. Masking: local rules, not an LLM

So that raw text never leaves the system. Phones, IBANs, cards, ID numbers, e-mails (including spoken forms) and names are caught; names are learned from cues like "Bey/Hanım", "adım" and the answer to "adınızı alabilir miyim?", then masked everywhere in the text. The raw text is stored separately and deleted after masking (`KEEP_RAW=0`).

Not 100%: a badly distorted name can slip through.

## 7. Analysis: LLM on masked text only

`openai/gpt-oss-120b` on Groq decides whether there is a meeting request or complaint and what time was asked for. Only masked text is sent. Rate limits are caught and waited out. Date and slot calculation is done in code (`scheduling.py`), not by the model.

The model is not fully deterministic even at temperature 0, so an ambiguous call can be classified differently between runs. Finished recordings are not re-analysed, so the first CRM record stands.

## 8. CRM: no duplicates

- Records are written to the database **before** sending.
- Idempotency keys: `{tenant}:{recording}:complaint` and `{tenant}:{recording}:booking:{slot}`.
- A sent record is marked; a re-run skips it.
- On `409` (slot taken) a new slot is chosen, up to 5 times; if nothing fits the request is stored as `needs_followup`.
- If the caller withdraws the request, it is stored as `cancelled` and not sent.

## 9. Slot selection

Relative expressions ("yarın", "akşam 6", "cumartesi dört") are resolved against the recording's `recorded_at`, not today.

- Requested slot free: book it. Taken: book the earliest free slot after it.
- No exact time: earliest free slot after the call that matches what was said.
- No weekend slots; weekend requests move to the next working day.
- At most one meeting and one complaint per call (unique constraint).

## Not done

- Complaint summaries are in English.
- No lease heartbeat, no `LISTEN/NOTIFY`.
- No permanent vs. temporary error distinction.
- API keys not hashed; no per-tenant database roles.
- Masking is rule-based and cannot be guaranteed complete.
