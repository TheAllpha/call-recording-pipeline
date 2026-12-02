"""Şirket ayrımı testleri.

Test verisi (demo + acme) önce kurulur, testler bitince silinir.
Kayıtlar "completed" olarak eklenir; çalışan işçi onlara dokunmaz.
İki katman ayrı ayrı sınanır: API filtresi ve veritabanının kendi kuralı (RLS).
"""
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.database import engine as admin_engine
from app.rls import API_READ_TABLES, TENANT_TABLES

PREFIX = "test_isol_"
DEMO_KEY = "test-demo-key"
ACME_KEY = "test-acme-key"

# (şirket, kayıt no, maskeli metin)
RECORDINGS = [
    ("demo", "test_isol_demo_1", "demo metni"),
    ("acme", "test_isol_acme_1", "acme metni"),
    # Aynı kayıt numarası iki şirkette de var, metinleri farklı
    ("demo", "test_isol_shared", "ortak numara, demo metni"),
    ("acme", "test_isol_shared", "ortak numara, acme metni"),
]


def H(key):
    return {"X-API-Key": key}


def _cleanup(conn):
    pattern = PREFIX.replace("_", r"\_") + "%"
    for table, col in [
        ("raw_transcripts", "recording_id"),
        ("complaints", "recording_id"),
        ("meetings", "recording_id"),
        ("recordings", "id"),
    ]:
        conn.execute(text(f"DELETE FROM {table} WHERE {col} LIKE :p"), {"p": pattern})


@pytest.fixture(scope="module")
def seeded():
    with admin_engine.begin() as conn:
        _cleanup(conn)
        for t in ("demo", "acme"):
            conn.execute(
                text("INSERT INTO tenants (id, name) VALUES (:t, :t) ON CONFLICT (id) DO NOTHING"),
                {"t": t},
            )
        for tenant, rid, masked in RECORDINGS:
            conn.execute(
                text("""INSERT INTO recordings
                        (tenant_id, id, file_path, status, step, attempts, masked_transcript)
                        VALUES (:t, :i, 'test.wav', 'completed', 'done', 0, :m)"""),
                {"t": tenant, "i": rid, "m": masked},
            )
        for tenant, rid in [("demo", "test_isol_demo_1"), ("acme", "test_isol_acme_1")]:
            conn.execute(
                text("""INSERT INTO meetings (tenant_id, recording_id, requested_text, status)
                        VALUES (:t, :i, 'cuma öğleden sonra', 'booked')"""),
                {"t": tenant, "i": rid},
            )
            conn.execute(
                text("""INSERT INTO complaints (tenant_id, recording_id, summary)
                        VALUES (:t, :i, 'test şikayeti')"""),
                {"t": tenant, "i": rid},
            )
        # Ham metin tablosu: API'nin buna erişememesini sınamak için bir satır
        conn.execute(
            text("""INSERT INTO raw_transcripts (tenant_id, recording_id, text)
                    VALUES ('acme', 'test_isol_acme_1', 'ham metin')""")
        )
    yield
    with admin_engine.begin() as conn:
        _cleanup(conn)


@pytest.fixture
def client(seeded, monkeypatch):
    monkeypatch.setenv("API_KEYS", f"demo:{DEMO_KEY},acme:{ACME_KEY}")
    from app.api import app
    return TestClient(app)


def _db_ids(table, col, tenant):
    with admin_engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT {col} FROM {table} WHERE tenant_id = :t"), {"t": tenant}
        )
        return [r[0] for r in rows]


# ---------- 1. katman: API ----------

def test_anahtarsiz_istek_reddedilir(client):
    assert client.get("/recordings").status_code == 401


def test_yanlis_anahtar_reddedilir(client):
    assert client.get("/recordings", headers=H("yanlis")).status_code == 401


@pytest.mark.parametrize("path", ["/recordings", "/meetings", "/complaints"])
@pytest.mark.parametrize("tenant,key", [("demo", DEMO_KEY), ("acme", ACME_KEY)])
def test_liste_sadece_kendi_sirketini_dondurur(client, path, tenant, key):
    table = path.strip("/")
    col = "id" if table == "recordings" else "recording_id"
    r = client.get(path, headers=H(key))
    assert r.status_code == 200
    api_ids = sorted(x[col] for x in r.json())
    assert len(api_ids) > 0  # boş liste "geçti" sanılmasın
    assert api_ids == sorted(_db_ids(table, col, tenant))


def test_acme_demonun_kaydini_listede_gormez(client):
    ids = [x["id"] for x in client.get("/recordings", headers=H(ACME_KEY)).json()]
    assert "test_isol_acme_1" in ids
    assert "test_isol_demo_1" not in ids


def test_demo_acmenin_kaydini_listede_gormez(client):
    ids = [x["id"] for x in client.get("/recordings", headers=H(DEMO_KEY)).json()]
    assert "test_isol_demo_1" in ids
    assert "test_isol_acme_1" not in ids


def test_kendi_transkriptini_gorur(client):
    r = client.get("/recordings/test_isol_demo_1/transcript", headers=H(DEMO_KEY))
    assert r.status_code == 200
    assert r.json()["masked_transcript"] == "demo metni"


def test_baska_sirketin_transkripti_404(client):
    r = client.get("/recordings/test_isol_acme_1/transcript", headers=H(DEMO_KEY))
    assert r.status_code == 404


def test_baska_sirketin_kaydi_ile_olmayan_kayit_ayni_cevabi_verir(client):
    """Kaydın var olduğu bile sızmasın."""
    baska = client.get("/recordings/test_isol_acme_1/transcript", headers=H(DEMO_KEY))
    yok = client.get("/recordings/test_isol_hic_yok/transcript", headers=H(DEMO_KEY))
    assert baska.status_code == yok.status_code == 404
    assert baska.json() == yok.json()


def test_ayni_kayit_numarasi_iki_sirkette_karismaz(client):
    demo = client.get("/recordings/test_isol_shared/transcript", headers=H(DEMO_KEY)).json()
    acme = client.get("/recordings/test_isol_shared/transcript", headers=H(ACME_KEY)).json()
    assert demo["masked_transcript"] == "ortak numara, demo metni"
    assert acme["masked_transcript"] == "ortak numara, acme metni"


# ---------- 2. katman: veritabanı (RLS) ----------
# Burada API'yi hiç kullanmıyoruz, uygulama filtresi YOK sayılıyor.
# Veritabanı tek başına da şirketleri ayırabilmeli.

api_engine = create_engine(os.environ["API_DATABASE_URL"])


def _api_query(sql, tenant=None):
    with api_engine.begin() as conn:
        if tenant is not None:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant})
        return conn.execute(text(sql)).fetchall()


@pytest.mark.parametrize("table", API_READ_TABLES)
@pytest.mark.parametrize("tenant", ["demo", "acme"])
def test_rls_filtresiz_sorguda_sadece_kendi_satirlari_gelir(seeded, table, tenant):
    rows = _api_query(f"SELECT DISTINCT tenant_id FROM {table}", tenant)
    assert {r[0] for r in rows} == {tenant}


@pytest.mark.parametrize("table", API_READ_TABLES)
def test_rls_sirket_belirtilmezse_hic_satir_gelmez(seeded, table):
    assert _api_query(f"SELECT * FROM {table}") == []


@pytest.mark.parametrize("table", API_READ_TABLES)
def test_rls_tanimsiz_sirket_hic_satir_gormez(seeded, table):
    assert _api_query(f"SELECT * FROM {table}", "olmayan_sirket") == []


def test_api_kullanicisi_ham_metin_tablosunu_okuyamaz(seeded):
    with pytest.raises(DBAPIError, match="permission denied"):
        _api_query("SELECT * FROM raw_transcripts", "acme")


@pytest.mark.parametrize("sql", [
    "INSERT INTO recordings (tenant_id, id, file_path) VALUES ('demo', 'test_isol_yaz', 'x')",
    "UPDATE recordings SET status = 'failed'",
    "DELETE FROM recordings",
    "DELETE FROM complaints",
])
def test_api_kullanicisi_yazamaz(seeded, sql):
    with pytest.raises(DBAPIError, match="permission denied"):
        _api_query(sql, "demo")


def test_tenant_id_olan_her_tablo_listede_ve_rls_acik():
    """Yeni tablo eklenip RLS unutulursa bu test kırılır."""
    with admin_engine.connect() as conn:
        tablolar = {r[0] for r in conn.execute(text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'tenant_id'"))}
        rls_acik = {r[0] for r in conn.execute(text(
            "SELECT relname FROM pg_class "
            "WHERE relkind = 'r' AND relrowsecurity AND relnamespace = 'public'::regnamespace"))}
    assert tablolar == set(TENANT_TABLES)
    assert set(TENANT_TABLES) <= rls_acik