"""Maskeli metni okuyup 'toplantı var mı, şikayet var mı' çıkarır.
LLM'e SADECE maskeli metin gider. Tarih hesabı burada yapılmaz."""
import json
import time
import os

import httpx
from dotenv import load_dotenv

load_dotenv()

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

PROMPT = """You read a masked Turkish call-center transcript. The caller phoned the company.
Return ONLY a JSON object with exactly this shape:

{
  "meeting": {
    "requested": true/false,      // caller clearly asks for a meeting/demo with the company's team
    "cancelled": true/false,      // caller changed their mind (e.g. "vazgectim")
    "caller_words": string|null,  // short quote of how they said the time, e.g. "cuma ogleden sonra"
    "relative_day": "today"|"tomorrow"|"day_after_tomorrow"|null,
    "weekday": "monday"|"tuesday"|"wednesday"|"thursday"|"friday"|"saturday"|"sunday"|null,
    "next_week": true/false,      // caller said "gelecek hafta" / "haftaya"
    "day_of_month": number|null,  // e.g. 3 for "3 Kasim"
    "month": number|null,         // 1-12
    "time": "HH:MM"|null,         // only if caller gave an exact hour, 24-hour clock
    "part_of_day": "morning"|"afternoon"|"evening"|null
  },
  "complaint": {
    "present": true/false,        // caller complains about a real problem (billing, errors, service)
    "summary": string|null        // ONE short sentence in English, NO personal data
  }
}

Rules:
- Do not invent anything. If unsure, use false or null.
- "weekday" ONLY if the caller said a weekday name (e.g. "cuma"). Never work out a weekday yourself from "yarin" or "bugun".
- Meetings happen during business hours (10:00-18:00). "saat dort" means 16:00, not 04:00.
- Only give minutes if the caller said them. A vague time like "on iki bir civari" (around 12-13) means "12:00". Never invent minutes like 12:01.
- A complaint is a real problem the caller had with the company's service (billing, outage, errors, the AI behaving badly). Remarks or doubts from someone who is only asking about the company (for example "you sound too robotic", "you could not get my email") are NOT complaints.
- Set meeting "requested" to true only if the caller agreed to a meeting. If the assistant offered one and the caller did not accept, use false.
- Set "cancelled" to true if the caller says they gave up on the meeting (for example "vazgectim"), even if they later agree to be contacted by the team.
- Write the complaint summary in English. Never put names, phone numbers, emails or IDs in it.
- The assistant "Defne" is the call-center AI, not the caller.
- If the caller is only a prospect asking about the company (not an existing customer with a problem), set complaint "present" to false.
- Output JSON only."""

def _business_time(t):
    """Çağrı merkezi 10:00-18:00 çalışır. 1-7 arası saat gelirse öğleden sonra sayılır (4 -> 16:00)."""
    if not t:
        return None
    try:
        h, mi = (int(x) for x in t.split(":"))
    except (ValueError, AttributeError):
        return None
    if 1 <= h <= 7:
        h += 12
    return f"{h:02d}:{mi:02d}"

def _clean(data):
    """LLM bazen alan atlar; eksikleri güvenli varsayılanla doldurur."""
    m = data.get("meeting") or {}
    c = data.get("complaint") or {}
    return {
        "meeting": {
            "requested": bool(m.get("requested")),
            "cancelled": bool(m.get("cancelled")),
            "caller_words": m.get("caller_words"),
            "relative_day": m.get("relative_day"),
            "weekday": m.get("weekday"),
            "next_week": bool(m.get("next_week")),
            "day_of_month": m.get("day_of_month"),
            "month": m.get("month"),
            "time": _business_time(m.get("time")),
            "part_of_day": m.get("part_of_day"),
        },
        "complaint": {
            "present": bool(c.get("present")),
            "summary": c.get("summary"),
        },
    }


def analyze_text(masked_text):
    key = os.getenv("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY .env dosyasında yok")
    model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    body = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": masked_text},
        ],
    }

    for _ in range(6):
        resp = httpx.post(
            GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60
        )
        if resp.status_code == 429:
            # Groq "şu kadar saniye sonra gel" der; ona uyuyoruz.
            try:
                wait = float(resp.headers.get("retry-after", 20))
            except ValueError:
                wait = 20
            wait = min(wait, 60) + 1
            print(f"  Groq yavaş ol dedi, {wait:.0f} sn bekliyorum")
            time.sleep(wait)
            continue
        resp.raise_for_status()  # 500 vb. gelirse kuyruk zaten tekrar dener
        content = resp.json()["choices"][0]["message"]["content"]
        return _clean(json.loads(content))
    raise RuntimeError("Groq 6 kez bekletti, hâlâ 429")