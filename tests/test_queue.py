"""Kuyruk testleri: hata, paralel işçiler, öldürülen işçi.

Ayrı bir test veritabanı kurulur (pipeline_queue_test) ve bitince silinir.
Böylece çalışan işçi ve gerçek veriler bu testlerden etkilenmez.
"""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401  (tabloların Base'e kaydolması için)
from app.database import Base
from app.job_queue import MAX_ATTEMPTS, STEPS, claim_next, fail_step, finish_step

TEST_DB = "pipeline_queue_test"


@pytest.fixture(scope="module")
def Session():
    base_url = make_url(os.environ["DATABASE_URL"])
    server = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with server.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {TEST_DB}"))
    test_engine = create_engine(base_url.set(database=TEST_DB))
    Base.metadata.create_all(test_engine)
    yield sessionmaker(bind=test_engine)
    test_engine.dispose()
    with server.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
    server.dispose()


@pytest.fixture
def db(Session):
    """Her test temiz bir kuyrukla başlar."""
    with Session() as s:
        s.execute(text("DELETE FROM recordings"))
        s.execute(text(
            "INSERT INTO tenants (id, name) VALUES ('demo', 'demo') ON CONFLICT (id) DO NOTHING"))
        s.commit()
        yield s


def add_recordings(db, n, step="transcribe"):
    for i in range(n):
        db.execute(text("""
            INSERT INTO recordings (tenant_id, id, file_path, status, step, attempts, next_attempt_at)
            VALUES ('demo', :i, 'x.wav', 'queued', :s, 0, now())
        """), {"i": f"q_{i:03d}", "s": step})
    db.commit()


def get(db, rec_id):
    return db.execute(
        text("SELECT *, next_attempt_at > now() AS waiting FROM recordings WHERE id = :r"),
        {"r": rec_id},
    ).mappings().first()


def make_due(db, rec_id):
    """Bekleme süresini atlar (hata sonrası bekleme planlanmıştı)."""
    db.execute(text("UPDATE recordings SET next_attempt_at = now() WHERE id = :r"), {"r": rec_id})
    db.commit()


# ---------- Hata durumu ----------

def test_hata_verince_kayit_kaybolmaz_nedeni_yazilir(db):
    add_recordings(db, 1, step="analyze")
    tenant, rec, step = claim_next(db, "w1")
    assert fail_step(db, tenant, rec, step, "w1", "Groq 429") is True

    r = get(db, rec)
    assert r["status"] == "queued"            # tekrar denenecek
    assert r["failed_step"] == "analyze"
    assert "Groq 429" in r["last_error"]
    assert r["attempts"] == 1
    assert r["waiting"] is True               # hemen değil, biraz sonra
    assert claim_next(db, "w2") is None       # bekleme bitmeden kimse almaz


def test_deneme_hakki_bitince_failed_olarak_saklanir_silinmez(db):
    add_recordings(db, 1, step="crm")
    for _ in range(MAX_ATTEMPTS):
        make_due(db, "q_000")
        tenant, rec, step = claim_next(db, "w1")
        fail_step(db, tenant, rec, step, "w1", "CRM 500")

    r = get(db, "q_000")
    assert r["status"] == "failed"
    assert r["failed_step"] == "crm"
    assert "CRM 500" in r["last_error"]
    assert r["step"] == "crm"                 # yeniden başlatılacak adım korunuyor
    make_due(db, "q_000")
    assert claim_next(db, "w1") is None       # failed kayıt kendiliğinden alınmaz
    assert db.execute(text("SELECT count(*) FROM recordings")).scalar() == 1


def test_adim_bitince_ilerler_hata_olunca_ayni_adimdan_devam_eder(db):
    add_recordings(db, 1)
    tenant, rec, step = claim_next(db, "w1")
    assert step == "transcribe"
    assert finish_step(db, tenant, rec, step, "w1") is True

    r = get(db, rec)
    assert (r["step"], r["status"], r["attempts"]) == ("mask", "queued", 0)

    tenant, rec, step = claim_next(db, "w1")
    assert step == "mask"
    fail_step(db, tenant, rec, step, "w1", "boom")
    make_due(db, rec)
    _, _, step = claim_next(db, "w2")
    assert step == "mask"                     # transcribe baştan yapılmadı


# ---------- Paralel işçiler ----------

@pytest.mark.parametrize("worker_count", [2, 4])
def test_paralel_iscilerde_hicbir_adim_iki_kez_islenmez(Session, db, worker_count):
    n = 12
    add_recordings(db, n)
    processed = []
    lock = threading.Lock()

    def worker(name):
        with Session() as s:
            while True:
                job = claim_next(s, name)
                if job is None:
                    return
                tenant, rec, step = job
                with lock:
                    processed.append((rec, step))
                time.sleep(0.01)              # küçük bir iş yapıyormuş gibi
                assert finish_step(s, tenant, rec, step, name)

    with ThreadPoolExecutor(worker_count) as ex:
        list(ex.map(worker, [f"w{i}" for i in range(worker_count)]))

    assert len(processed) == n * len(STEPS)           # her kayıt her adımı yaptı
    assert len(set(processed)) == len(processed)      # hiçbiri iki kez yapılmadı
    statuses = db.execute(text("SELECT DISTINCT status FROM recordings")).scalars().all()
    assert statuses == ["completed"]


# ---------- Öldürülen işçi ----------

def test_oldurulen_iscinin_isi_baska_isciye_gecer(db):
    add_recordings(db, 1, step="analyze")
    tenant, rec, step = claim_next(db, "worker_A")    # A işi aldı ve öldü
    assert claim_next(db, "worker_B") is None         # kiralama dolmadan B alamaz

    # Kiralama süresi doldu (600 sn geçmiş gibi)
    db.execute(text("UPDATE recordings SET lease_expires_at = now() - interval '1 second'"))
    db.commit()

    assert tuple(claim_next(db, "worker_B")) == (tenant, rec, "analyze")   # B devraldı
    # A "hortlayıp" sonucu yazmaya çalışırsa reddedilir
    assert finish_step(db, tenant, rec, step, "worker_A") is False
    assert get(db, rec)["step"] == "analyze"
    assert finish_step(db, tenant, rec, step, "worker_B") is True
    assert get(db, rec)["step"] == "crm"
    assert finish_step(db, tenant, rec, step, "worker_A") is False         # geç gelen yine reddedildi


def test_surekli_olen_isci_kaydi_kaybettirmez_failed_olarak_saklar(db):
    add_recordings(db, 1)
    db.execute(text("""
        UPDATE recordings SET status = 'running', attempts = :m, locked_by = 'olu',
               lease_expires_at = now() - interval '1 second'
    """), {"m": MAX_ATTEMPTS})
    db.commit()

    assert claim_next(db, "w1") is None               # tekrar tekrar alınmaz
    r = get(db, "q_000")
    assert r["status"] == "failed"
    assert r["failed_step"] == "transcribe"
    assert "cevap vermedi" in r["last_error"]