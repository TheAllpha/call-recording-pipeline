"""Küçük API: her istek tek bir şirket adına çalışır."""
import hmac
import os
from dataclasses import dataclass

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from .models import Complaint, Meeting, Recording

app = FastAPI(title="Call Recording Pipeline")

# API, sınırlı yetkili ayrı bir kullanıcıyla bağlanır (RLS bunun için geçerli)
ApiSession = sessionmaker(bind=create_engine(os.environ["API_DATABASE_URL"]))


def _load_api_keys() -> dict:
    """API_KEYS='demo:anahtar1,acme:anahtar2' -> {'demo': 'anahtar1', ...}"""
    keys = {}
    for pair in os.getenv("API_KEYS", "").split(","):
        if ":" in pair:
            tenant, key = pair.split(":", 1)
            keys[tenant.strip()] = key.strip()
    if not keys:
        raise HTTPException(500, "API_KEYS ayarlanmamış")
    return keys


def _tenant_for_key(api_key):
    """Anahtardan şirketi bulur. Anahtar yanlışsa None."""
    if not api_key:
        return None
    found = None
    for tenant, key in _load_api_keys().items():
        # compare_digest: karşılaştırma süresinden anahtar tahmin edilmesin
        if hmac.compare_digest(key.encode(), api_key.encode()):
            found = tenant
    return found


@dataclass
class TenantContext:
    tenant_id: str
    db: Session


def get_ctx(x_api_key: str = Header(default=None)):
    """Her istekte: anahtarı kontrol et, şirketi belirle, veritabanı oturumu aç."""
    tenant_id = _tenant_for_key(x_api_key)
    if tenant_id is None:
        raise HTTPException(401, "Geçersiz veya eksik X-API-Key")
    db = ApiSession()
    try:
        # Sonraki adımda (RLS) veritabanı bu değere bakarak kendi de filtreleyecek
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
        yield TenantContext(tenant_id, db)
    finally:
        db.close()


def scoped(ctx: TenantContext, model):
    """Tüm sorgular buradan geçer: her zaman sadece o şirketin satırları gelir."""
    return ctx.db.query(model).filter(model.tenant_id == ctx.tenant_id)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/recordings")
def list_recordings(ctx: TenantContext = Depends(get_ctx)):
    rows = scoped(ctx, Recording).order_by(Recording.id).all()
    return [
        {
            "id": r.id,
            "status": r.status,
            "step": r.step,
            "failed_step": r.failed_step,
            "last_error": r.last_error,
            "attempts": r.attempts,
            "recorded_at": r.recorded_at,
        }
        for r in rows
    ]


@app.get("/recordings/{recording_id}/transcript")
def get_transcript(recording_id: str, ctx: TenantContext = Depends(get_ctx)):
    rec = scoped(ctx, Recording).filter(Recording.id == recording_id).first()
    if rec is None:
        # Başka şirketin kaydı da "yok" gibi görünür (varlığını bile sızdırmayız)
        raise HTTPException(404, "Kayıt bulunamadı")
    return {
        "id": rec.id,
        "status": rec.status,
        "masked_transcript": rec.masked_transcript,
    }


@app.get("/meetings")
def list_meetings(ctx: TenantContext = Depends(get_ctx)):
    rows = scoped(ctx, Meeting).order_by(Meeting.recording_id).all()
    return [
        {
            "recording_id": m.recording_id,
            "requested_text": m.requested_text,
            "requested_start": m.requested_start,
            "booked_start": m.booked_start,
            "status": m.status,
        }
        for m in rows
    ]


@app.get("/complaints")
def list_complaints(ctx: TenantContext = Depends(get_ctx)):
    rows = scoped(ctx, Complaint).order_by(Complaint.recording_id).all()
    return [{"recording_id": c.recording_id, "summary": c.summary} for c in rows]
