# AI Usage

I used AI assistants (Claude, briefly Grok) as a pair-programming partner: for reviewing my design,
drafting boilerplate and tests, and debugging error messages. I made the architecture decisions,
ran everything myself and verified the results before moving on.

## Where it helped

- **Design review.** I started with Redis + RQ. Discussing failure cases (a worker killed mid-job,
  two workers taking the same job) led me to move the queue into PostgreSQL with
  `FOR UPDATE SKIP LOCKED` and leases, which keeps all state in one place.
- **Boilerplate and test drafts.** First drafts of the queue SQL, masking regexes and test files,
  which I then ran, extended and corrected.
- **Debugging.** Narrowing down a faster-whisper crash on Windows and a Docker Desktop issue with
  `ctranslate2`.

## Where I had to correct it

- **Wrong root cause.** It blamed the Whisper crash on numpy; my own trials showed the VAD filter
  was the real cause (`vad_filter=False`).
- **Masking gaps.** The first rules missed several names in real transcripts; I tested against actual
  output and iterated until it came out clean.
- **"Works on my machine" bugs.** A compose service read a variable that only existed in my local
  `.env`, and `db`/CRM had no restart policy. Both only surfaced when I ran a clean clone from scratch.
- **Responsibility boundaries.** Early suggestions let the LLM pick meeting slots; I kept the model
  to classification and moved all date/slot logic into tested code (`scheduling.py`).

## How I verified

Beyond the test suite, I rehearsed real failures by hand: killing a worker mid-job, breaking the LLM
API key and reprocessing, restarting the machine, and running parallel workers. Each time I checked
that no recording was lost and no CRM record was duplicated.
