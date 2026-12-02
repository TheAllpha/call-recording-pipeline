"""A small fake CRM used for local runs and demos.

Endpoints: GET /health, GET /slots, POST /bookings, POST /complaints,
GET /bookings, GET /complaints. POST requests need an Idempotency-Key header;
repeating a key returns the first answer instead of writing twice.

With CHAOS=1 it misbehaves on purpose (rate limits, slow answers, 500s and
answers lost after the write), so the client's retry logic gets exercised.
Slots: weekdays, 09:00-17:00, one hour each, for SLOT_DAYS days starting
SLOT_START (YYYY-MM-DD, default: Monday of the current week). Some are
pre-booked so that "next free slot" logic matters.
"""
import json
import os
import random
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.getenv("PORT", "8080"))
CHAOS = os.getenv("CHAOS", "1") != "0"
TZ = timezone(timedelta(hours=3))  # Europe/Istanbul, no DST
rng = random.Random(os.getenv("CHAOS_SEED"))


def build_slots():
    start = os.getenv("SLOT_START")
    day = date.fromisoformat(start) if start else date.today() - timedelta(days=date.today().weekday())
    days = int(os.getenv("SLOT_DAYS", "28"))
    pick = random.Random(42)  # same pre-booked slots on every start
    slots = {}
    for i in range(days):
        d = day + timedelta(days=i)
        if d.weekday() >= 5:
            continue
        for hour in range(9, 17):
            s = datetime(d.year, d.month, d.day, hour, tzinfo=TZ)
            slots[s.isoformat()] = {"end": (s + timedelta(hours=1)).isoformat(),
                                    "prebooked": pick.random() < 0.25}
    return slots


SLOTS = build_slots()
lock = threading.Lock()
bookings, complaints, replies = [], [], {}  # replies: idempotency key -> (path, body, status, answer)
calls = []  # timestamps for the rate limit


def taken():
    return {s for s, v in SLOTS.items() if v["prebooked"]} | {b["slot_start"] for b in bookings}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def misbehave(self):
        """Returns True if this request already got a failure answer."""
        if not CHAOS:
            return False
        now = time.time()
        with lock:
            calls[:] = [t for t in calls if now - t < 1]
            calls.append(now)
            if len(calls) > 2:
                self.reply(429, {"error": "rate_limited"}, {"Retry-After": "1"})
                return True
        if rng.random() < 0.05:
            time.sleep(8)
        if rng.random() < 0.15:
            self.reply(500, {"error": "internal_error"})
            return True
        return False

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"ok": True, "chaos": CHAOS})
        if self.path == "/bookings":
            return self.reply(200, bookings)
        if self.path == "/complaints":
            return self.reply(200, complaints)
        if self.path != "/slots":
            return self.reply(404, {"error": "not_found"})
        if self.misbehave():
            return
        busy = taken()
        self.reply(200, {"timezone": "Europe/Istanbul", "slots": [
            {"start": s, "end": v["end"], "available": s not in busy} for s, v in SLOTS.items()]})

    def do_POST(self):
        if self.path not in ("/bookings", "/complaints"):
            return self.reply(404, {"error": "not_found"})
        if self.misbehave():
            return
        key = self.headers.get("Idempotency-Key")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except json.JSONDecodeError:
            return self.reply(400, {"error": "invalid_json"})
        if not key:
            return self.reply(400, {"error": "missing_idempotency_key"})

        with lock:
            if key in replies:
                path, old_body, status, answer = replies[key]
                if (path, old_body) != (self.path, body):
                    return self.reply(422, {"error": "key_reused_with_different_request"})
                return self.reply(status, answer, {"Idempotent-Replayed": "true"})
            status, answer = (self.book if self.path == "/bookings" else self.complain)(body)
            if status in (201, 409):
                replies[key] = (self.path, body, status, answer)

        if CHAOS and status == 201 and rng.random() < 0.1:
            self.close_connection = True  # written, but the client never hears back
            return
        self.reply(status, answer)

    def book(self, body):
        slot = body.get("slot_start")
        if not body.get("call_id") or not slot:
            return 422, {"error": "call_id_and_slot_start_required"}
        if slot not in SLOTS:
            return 422, {"error": "unknown_slot"}
        if slot in taken():
            return 409, {"error": "slot_taken"}
        b = {"id": "bk_" + uuid.uuid4().hex[:8], **body}
        bookings.append(b)
        return 201, b

    def complain(self, body):
        if not body.get("call_id") or not body.get("summary"):
            return 422, {"error": "call_id_and_summary_required"}
        c = {"id": "cp_" + uuid.uuid4().hex[:8], **body}
        complaints.append(c)
        return 201, c


if __name__ == "__main__":
    print(f"Fake CRM on :{PORT} (chaos={'on' if CHAOS else 'off'}, {len(SLOTS)} slots)", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
