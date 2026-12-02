"""Reprocess komutu ve CRM adımının tekrar çalıştırılabilirliği.

Ayrı bir test veritabanı kurulur ve bitince silinir (gerçek veriye dokunulmaz).
CRM, sahte bir istemciyle taklit edilir; gerçek CRM'e istek atılmaz.
"""
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import crm_client, models, steps  # noqa: F401
from app.database import Base
from app.job_queue import claim_next
from app.reprocess import reprocess

TEST_DB = "pipeline_reprocess_test"
SLOT_A = datetime(2026, 11, 3, 7, 0, tzinfo=timezone.utc)
SLOT_B = datetime(2026, 11, 3, 8, 0, tzinfo=timezone.utc)
ANALYSIS = {
    "complaint": {"present": True, "summary": "Test complaint"},
    "meeting": {"requested": True, "caller_words": "yarın dört"},
}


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
    with Session() as s:
        for table in ("meetings", "complaints", "raw_transcripts", "recordings"):
            s.execute(text(f"DELETE FROM {table}"))
        for t in ("demo", "acme"):
            s.execute(text(
                "INSERT INTO tenants (id, name) VALUES (:t, :t) ON CONFLICT (id) DO NOTHING"),
                {"t": t})
        s.commit()
        yield s


def add(db, tenant, rec_id, status, step, analysis=None):
    failed = status == "failed"
    db.execute(text("""
        INSERT INTO recordings
          (tenant_id, id, file_path, status, step, attempts, failed_step, last_error,
           masked_transcript, analysis, recorded_at, next_attempt_at)
        VALUES (:t, :i, 'x.wav', :s, :st, 5, :fs, :le, 'maskeli metin',
                CAST(:a AS jsonb), '2026-10-30T08:49:28+00:00', now() + interval '1 hour')
    """), {"t": tenant, "i": rec_id, "s": status, "st": step,
           "fs": step if failed else None, "le": "CRM 500" if failed else None,
           "a": json.dumps(analysis) if analysis else None})
    db.commit()


def state(db, tenant, rec_id):
    return db.execute(
        text("SELECT * FROM recordings WHERE tenant_id = :t AND id = :r"),
        {"t": tenant, "r": rec_id},
    ).mappings().first()


def count(db, table):
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar()


# ---------- reprocess komutu ----------

def test_basarisiz_kayit_ayni_adimdan_yeniden_siraya_girer(db):
    add(db, "demo", "q_a", "failed", "crm")
    rows = reprocess(db, "demo")
    assert [tuple(r) for r in rows] == [("q_a", "crm")]

    r = state(db, "demo", "q_a")
    assert (r["status"], r["step"], r["attempts"]) == ("queued", "crm", 0)
    assert "CRM 500" in r["last_error"]            # eski hata nedeni görünür kalır
    # İşçi hemen alır ve 'transcribe' değil, kaldığı 'crm' adımından başlar
    assert tuple(claim_next(db, "w1")) == ("demo", "q_a", "crm")


def test_sadece_failed_kayitlara_dokunur(db):
    add(db, "demo", "q_f", "failed", "mask")
    add(db, "demo", "q_q", "queued", "transcribe")
    add(db, "demo", "q_r", "running", "analyze")
    add(db, "demo", "q_c", "completed", "done")

    rows = reprocess(db, "demo")
    assert [tuple(r) for r in rows] == [("q_f", "mask")]
    assert state(db, "demo", "q_q")["status"] == "queued"
    assert state(db, "demo", "q_r")["status"] == "running"
    assert state(db, "demo", "q_c")["status"] == "completed"


def test_id_verilirse_sadece_o_kayit_yeniden_siraya_girer(db):
    add(db, "demo", "q_1", "failed", "analyze")
    add(db, "demo", "q_2", "failed", "analyze")
    rows = reprocess(db, "demo", "q_1")
    assert [tuple(r) for r in rows] == [("q_1", "analyze")]
    assert state(db, "demo", "q_1")["status"] == "queued"
    assert state(db, "demo", "q_2")["status"] == "failed"


def test_komut_iki_kez_calisinca_zarar_vermez(db):
    add(db, "demo", "q_a", "failed", "crm")
    assert len(reprocess(db, "demo")) == 1
    assert reprocess(db, "demo") == []             # ikincisi bir şey bulamaz
    r = state(db, "demo", "q_a")
    assert (r["status"], r["step"]) == ("queued", "crm")


def test_baska_sirketin_kayitlarina_dokunmaz(db):
    add(db, "demo", "q_1", "failed", "crm")
    add(db, "acme", "q_1", "failed", "crm")        # aynı kayıt numarası, başka şirket
    reprocess(db, "demo")
    assert state(db, "demo", "q_1")["status"] == "queued"
    assert state(db, "acme", "q_1")["status"] == "failed"


# ---------- CRM adımı: tekrar çalışınca çift kayıt olmaz ----------

@pytest.fixture
def fake_crm(monkeypatch):
    fake = SimpleNamespace(complaints=[], bookings=[], booking_errors=[],
                           slots=[SLOT_A, SLOT_B], taken=set(), stale={SLOT_A} - {SLOT_A})

    def create_complaint(rec_id, summary, key):
        fake.complaints.append((rec_id, key))
        return json.dumps({"id": f"cp_{len(fake.complaints)}"})

    def book(rec_id, slot_iso, requested_iso, key):
        if fake.booking_errors:
            raise fake.booking_errors.pop(0)
        slot = datetime.fromisoformat(slot_iso)
        if slot in fake.stale:                      # "başkası aldı" taklidi
            fake.taken.add(slot)
            raise crm_client.SlotTaken()
        fake.bookings.append((rec_id, slot, key))
        return json.dumps({"id": f"bk_{len(fake.bookings)}"})

    def choose_slot(meeting, recorded_at, slots):
        return None, next(s for s in fake.slots if s not in fake.taken)

    monkeypatch.setattr(steps.crm_client, "create_complaint", create_complaint)
    monkeypatch.setattr(steps.crm_client, "book", book)
    monkeypatch.setattr(steps.crm_client, "get_slots", lambda: [])
    monkeypatch.setattr(steps, "choose_slot", choose_slot)
    return fake


def test_crm_adimi_iki_kez_calisinca_cift_kayit_olusmaz(db, fake_crm):
    add(db, "demo", "q_a", "running", "crm", ANALYSIS)
    steps.run("crm", db, "demo", "q_a")
    steps.run("crm", db, "demo", "q_a")            # yeniden deneme / yeniden çalıştırma
    assert len(fake_crm.complaints) == 1
    assert len(fake_crm.bookings) == 1
    assert count(db, "complaints") == 1
    assert count(db, "meetings") == 1
    status = db.execute(text("SELECT status FROM meetings")).scalar()
    assert status == "booked"


def test_crm_yarida_kalirsa_tekrar_denemede_sikayet_tekrar_gonderilmez(db, fake_crm):
    add(db, "demo", "q_a", "running", "crm", ANALYSIS)
    fake_crm.booking_errors = [RuntimeError("CRM 500")]
    with pytest.raises(RuntimeError):
        steps.run("crm", db, "demo", "q_a")        # şikayet gitti, rezervasyon patladı
    assert len(fake_crm.complaints) == 1
    assert len(fake_crm.bookings) == 0
    # Toplantı CRM'e gitmeden önce veritabanına yazılmıştı, kaybolmadı
    assert db.execute(text("SELECT status FROM meetings")).scalar() == "pending"

    steps.run("crm", db, "demo", "q_a")            # ikinci deneme
    assert len(fake_crm.complaints) == 1            # şikayet tekrar gönderilmedi
    assert len(fake_crm.bookings) == 1
    assert db.execute(text("SELECT status FROM meetings")).scalar() == "booked"


def test_slot_baskasi_tarafindan_alinmissa_sonraki_slota_gecilir(db, fake_crm):
    fake_crm.stale = {SLOT_A}
    add(db, "demo", "q_a", "running", "crm", ANALYSIS)
    steps.run("crm", db, "demo", "q_a")
    assert count(db, "meetings") == 1
    booked = db.execute(text("SELECT booked_start FROM meetings")).scalar()
    assert booked == SLOT_B
    assert [b[1] for b in fake_crm.bookings] == [SLOT_B]