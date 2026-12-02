import os
import random
import time
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from .masking import mask_text
from .analysis import analyze_text
from . import crm_client
from .models import Complaint, Meeting, RawTranscript, Recording
from .scheduling import TR, choose_slot

ROOT = Path(__file__).resolve().parent.parent
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
FAKE_FAIL_RATE = float(os.getenv("FAKE_FAIL_RATE", "0"))  # 0.3 = %30 ihtimalle sahte hata
KEEP_RAW = os.getenv("KEEP_RAW", "0") == "1"  # 1 = ham metni silme (sadece geliştirirken)

_model = None


def _get_model():
    """Whisper modelini bir kez yükler, sonra tekrar kullanır."""
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        _model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    return _model


def _fake(name):
    time.sleep(1)
    if random.random() < FAKE_FAIL_RATE:
        raise RuntimeError(f"Sahte hata: {name} adımı patladı")


def transcribe(db, tenant_id, rec_id):
    rec = db.get(Recording, (tenant_id, rec_id))
    audio = ROOT / rec.file_path
    if not audio.exists():
        raise FileNotFoundError(f"Ses dosyası bulunamadı: {rec.file_path}")

    segments, _ = _get_model().transcribe(
        str(audio), language=rec.language, vad_filter=False
    )
    text = " ".join(s.text.strip() for s in segments).strip()
    if not text:
        raise RuntimeError("Transkript boş çıktı")

    db.execute(
        insert(RawTranscript)
        .values(tenant_id=tenant_id, recording_id=rec_id, text=text)
        .on_conflict_do_update(
            index_elements=["tenant_id", "recording_id"], set_={"text": text}
        )
    )
    rec.masked_transcript = None  # yeni metin geldi, eski maskeli metin geçersiz
    db.commit()


def mask(db, tenant_id, rec_id):
    rec = db.get(Recording, (tenant_id, rec_id))
    if rec.masked_transcript:
        return  # zaten yapılmış, tekrar çalıştırmak güvenli
    raw = db.get(RawTranscript, (tenant_id, rec_id))
    if raw is None:
        raise RuntimeError("Ham transkript bulunamadı, 'transcribe' adımından yeniden başlatın")
    rec.masked_transcript = mask_text(raw.text)
    if not KEEP_RAW:
        db.delete(raw)
    db.commit()



def analyze(db, tenant_id, rec_id):
    rec = db.get(Recording, (tenant_id, rec_id))
    if rec.analysis:
        return  # zaten yapılmış, tekrar çalıştırmak güvenli
    if not rec.masked_transcript:
        raise RuntimeError("Maskeli metin yok, 'mask' adımından yeniden başlatın")
    rec.analysis = analyze_text(rec.masked_transcript)
    db.commit()


def _send_complaint(db, tenant_id, rec_id, analysis):
    c = analysis.get("complaint") or {}
    if not c.get("present"):
        return
    row = db.query(Complaint).filter_by(tenant_id=tenant_id, recording_id=rec_id).first()
    if row is None:
        # Önce veritabanına yaz, sonra gönder
        row = Complaint(
            tenant_id=tenant_id, recording_id=rec_id,
            summary=c.get("summary") or "Caller raised a complaint during the call",
            idempotency_key=f"{tenant_id}:{rec_id}:complaint",
        )
        db.add(row)
        db.commit()
    if row.crm_response:
        return  # CRM'e zaten gitmiş
    row.crm_response = crm_client.create_complaint(rec_id, row.summary, row.idempotency_key)
    db.commit()


def _book_meeting(db, tenant_id, rec_id, rec, analysis):
    m = analysis.get("meeting") or {}
    if not m.get("requested"):
        return
    row = db.query(Meeting).filter_by(tenant_id=tenant_id, recording_id=rec_id).first()
    if row is not None and row.status in ("booked", "needs_followup", "cancelled"):
        return  # bu iş zaten bitmiş
    if m.get("cancelled"):
        # Arayan vazgeçti: CRM'e gitmez, ama kayıt kaybolmasın diye saklarız
        db.add(Meeting(tenant_id=tenant_id, recording_id=rec_id,
                       requested_text=m.get("caller_words"), status="cancelled"))
        db.commit()
        return

    for _ in range(5):
        if row is None:
            requested, slot = choose_slot(m, rec.recorded_at, crm_client.get_slots())
            row = Meeting(tenant_id=tenant_id, recording_id=rec_id,
                          requested_text=m.get("caller_words"), requested_start=requested)
            if slot is None:
                row.status = "needs_followup"  # uygun slot kalmadı
                db.add(row)
                db.commit()
                return
            row.booked_start = slot
            row.status = "pending"
            row.idempotency_key = f"{tenant_id}:{rec_id}:booking:{slot.astimezone(TR).isoformat()}"
            db.add(row)
            db.commit()  # CRM'e gitmeden önce yazıldı
        try:
            requested = row.requested_start.astimezone(TR).isoformat() if row.requested_start else None
            row.crm_response = crm_client.book(
                rec_id, row.booked_start.astimezone(TR).isoformat(), requested, row.idempotency_key
            )
        except crm_client.SlotTaken:
            db.delete(row)  # başkası aldı, yeni slot seçilecek
            db.commit()
            row = None
            continue
        row.status = "booked"
        db.commit()
        return
    raise RuntimeError("Toplantı için 5 kez slot denendi, hepsi başkası tarafından alındı")


def crm(db, tenant_id, rec_id):
    rec = db.get(Recording, (tenant_id, rec_id))
    if not rec.analysis:
        raise RuntimeError("Analiz yok, 'analyze' adımından yeniden başlatın")
    # İkisi de "zaten yapıldıysa atla" mantığıyla çalışır; adım tekrar edilse de çift kayıt olmaz
    _send_complaint(db, tenant_id, rec_id, rec.analysis)
    _book_meeting(db, tenant_id, rec_id, rec, rec.analysis)
    
STEP_FUNCS = {"transcribe": transcribe, "mask": mask, "analyze": analyze, "crm": crm}


def run(step, db, tenant_id, rec_id):
    STEP_FUNCS[step](db, tenant_id, rec_id)