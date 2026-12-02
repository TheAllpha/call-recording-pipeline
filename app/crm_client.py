"""CRM ile konuşan tek yer. Hata olursa bekleyip tekrar dener."""
import os
import time

import httpx
from dotenv import load_dotenv

load_dotenv()

BASE_URL = os.getenv("CRM_BASE_URL", "http://localhost:8080")
MAX_TRIES = 6
MIN_GAP = 0.6  # CRM saniyede 2 isteğe izin veriyor; biz daha yavaş gidiyoruz

_client = httpx.Client(timeout=15)  # CRM bazen 8 sn bekletiyor
_last_call = 0.0


class SlotTaken(Exception):
    """CRM 409 dedi: o slot başkasına gitmiş."""


class CrmRejected(Exception):
    """CRM isteği reddetti (422 gibi). Tekrar denemek işe yaramaz."""


class CrmUnavailable(Exception):
    """CRM tekrar denemelere rağmen cevap vermedi. Kuyruk sonra tekrar dener."""


def _request(method, path, body=None, key=None):
    global _last_call
    headers = {"Idempotency-Key": key} if key else {}
    for attempt in range(MAX_TRIES):
        wait = MIN_GAP - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()
        try:
            r = _client.request(method, BASE_URL + path, json=body, headers=headers)
        except httpx.TransportError:
            # Bağlantı koptu ya da zaman aşımı. Yazma başarılı olmuş olabilir;
            # aynı anahtarla tekrar göndermek güvenli.
            time.sleep(min(2 ** attempt, 10))
            continue
        if r.status_code == 429:
            try:
                time.sleep(float(r.headers.get("Retry-After", 1)) + 0.2)
            except ValueError:
                time.sleep(1.2)
            continue
        if r.status_code >= 500:
            time.sleep(min(2 ** attempt, 10))
            continue
        return r
    raise CrmUnavailable(f"CRM {MAX_TRIES} denemede cevap vermedi: {method} {path}")


def get_slots():
    r = _request("GET", "/slots")
    r.raise_for_status()
    return r.json()["slots"]


def book(call_id, slot_start, requested_start, key):
    body = {"call_id": call_id, "slot_start": slot_start}
    if requested_start:
        body["requested_start"] = requested_start
    r = _request("POST", "/bookings", body, key)
    if r.status_code == 409:
        raise SlotTaken(slot_start)
    if r.status_code in (200, 201):
        return r.text
    raise CrmRejected(f"{r.status_code}: {r.text[:300]}")


def create_complaint(call_id, summary, key):
    r = _request("POST", "/complaints", {"call_id": call_id, "summary": summary}, key)
    if r.status_code in (200, 201):
        return r.text
    raise CrmRejected(f"{r.status_code}: {r.text[:300]}")