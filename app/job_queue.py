import os
from sqlalchemy import text

MAX_ATTEMPTS = 5                                     # bir adım en fazla kaç kez denensin
LEASE_SECONDS = int(os.getenv("LEASE_SECONDS", "600"))  # işçinin bir kaydı "kiralama" süresi
STEPS = ["transcribe", "mask", "analyze", "crm"]     # adımların sırası


def claim_next(db, worker_id: str):
    """Sıradaki kaydı alır. Yoksa None döner."""
    # Sahibi ölmüş ve deneme hakkı bitmiş kayıtları 'failed' yap (kaybolmasın)
    db.execute(text("""
        UPDATE recordings
        SET status='failed', failed_step=step,
            last_error='Worker cevap vermedi, deneme hakkı bitti',
            locked_by=NULL, lease_expires_at=NULL, updated_at=now()
        WHERE status='running' AND lease_expires_at < now() AND attempts >= :max
    """), {"max": MAX_ATTEMPTS})

    # Sırada bekleyen ya da sahibi ölmüş (kiralaması dolmuş) kaydı al
    row = db.execute(text("""
        UPDATE recordings
        SET status='running', locked_by=:worker,
            lease_expires_at = now() + make_interval(secs => :lease),
            attempts = attempts + 1, updated_at=now()
        WHERE (tenant_id, id) = (
            SELECT tenant_id, id FROM recordings
            WHERE (status='queued' AND next_attempt_at <= now())
               OR (status='running' AND lease_expires_at < now())
            ORDER BY next_attempt_at
            FOR UPDATE SKIP LOCKED
            LIMIT 1
        )
        RETURNING tenant_id, id, step
    """), {"worker": worker_id, "lease": LEASE_SECONDS}).first()
    db.commit()
    return row


def finish_step(db, tenant_id: str, rec_id: str, step: str, worker_id: str) -> bool:
    """Adım başarılı: kaydı sonraki adıma geçirir (son adımsa 'completed' yapar)."""
    i = STEPS.index(step)
    nxt = STEPS[i + 1] if i + 1 < len(STEPS) else "done"
    res = db.execute(text("""
        UPDATE recordings
        SET step=:nxt,
            status = CASE WHEN :nxt='done' THEN 'completed' ELSE 'queued' END,
            attempts=0, failed_step=NULL, last_error=NULL,
            next_attempt_at=now(), locked_by=NULL, lease_expires_at=NULL, updated_at=now()
        WHERE tenant_id=:t AND id=:r AND locked_by=:w
    """), {"nxt": nxt, "t": tenant_id, "r": rec_id, "w": worker_id})
    db.commit()
    return res.rowcount == 1   # 0 ise kayıt başka işçiye geçmiş demektir


def fail_step(db, tenant_id: str, rec_id: str, step: str, worker_id: str, error: str) -> bool:
    """Adım hata verdi: nedeni yazar, biraz sonra tekrar denemeyi planlar.
    Deneme hakkı bittiyse 'failed' olarak saklar (silinmez)."""
    res = db.execute(text("""
        UPDATE recordings
        SET failed_step=:step, last_error=:err,
            status = CASE WHEN attempts >= :max THEN 'failed' ELSE 'queued' END,
            next_attempt_at = now() + make_interval(secs => LEAST(power(2, attempts) * 2, 60)),
            locked_by=NULL, lease_expires_at=NULL, updated_at=now()
        WHERE tenant_id=:t AND id=:r AND locked_by=:w
    """), {"step": step, "err": error[:2000], "max": MAX_ATTEMPTS,
           "t": tenant_id, "r": rec_id, "w": worker_id})
    db.commit()
    return res.rowcount == 1