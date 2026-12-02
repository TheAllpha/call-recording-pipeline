"""Başarısız kayıtları, başarısız oldukları adımdan yeniden sıraya koyar.

Kullanım:
  python -m app.reprocess --tenant demo              # şirketin tüm failed kayıtları
  python -m app.reprocess --tenant demo --id call_001  # sadece bir kayıt
"""
import argparse

from sqlalchemy import text

from .database import SessionLocal


def reprocess(db, tenant_id, recording_id=None):
    """'step' sütununa dokunmuyoruz: orası zaten başarısız olunan adımı tutuyor.
    Bitmiş adımlar tekrarlanmaz. Sadece status='failed' olanlar etkilenir."""
    rows = db.execute(text("""
        UPDATE recordings
        SET status='queued', attempts=0, next_attempt_at=now(),
            locked_by=NULL, lease_expires_at=NULL, updated_at=now()
        WHERE tenant_id=:t AND status='failed'
          AND (CAST(:r AS text) IS NULL OR id=:r)
        RETURNING id, step
    """), {"t": tenant_id, "r": recording_id}).all()
    db.commit()
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--id", default=None)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        done = reprocess(db, args.tenant, args.id)
    finally:
        db.close()

    if not done:
        print("Yeniden işlenecek başarısız kayıt yok.")
    for rec_id, step in done:
        print(f"{rec_id}: '{step}' adımından yeniden sıraya alındı")
