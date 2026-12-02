"""Satır düzeyinde güvenlik (RLS) kurulumu. Tekrar çalıştırılabilir (zarar vermez).

Kullanım: python -m app.rls
"""
import os

from sqlalchemy import text

from .database import engine

API_ROLE = "pipeline_api"
# tenant_id sütunu olan TÜM tablolar. Yeni tablo eklenirse buraya da eklenmeli,
# eklenmezse testlerimiz bunu yakalar.
TENANT_TABLES = ["recordings", "raw_transcripts", "meetings", "complaints"]
# API'nin okuyabildiği tablolar (raw_transcripts bilerek yok: ham metne API erişemez)
API_READ_TABLES = ["recordings", "meetings", "complaints"]


def apply_rls(conn, api_password: str):
    # 1) API kullanıcısı: yoksa oluştur, varsa şifresini güncelle
    exists = conn.execute(
        text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": API_ROLE}
    ).first()
    verb = "ALTER" if exists else "CREATE"
    sql = conn.execute(
        text("SELECT format(:tpl, cast(:r as text), cast(:p as text))"),
        {"tpl": verb + " ROLE %I LOGIN PASSWORD %L", "r": API_ROLE, "p": api_password},
    ).scalar()
    conn.exec_driver_sql(sql)

    # 2) Yetkiler: önce her şeyi kapat, sonra sadece okumayı aç
    conn.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {API_ROLE}"))
    conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {API_ROLE}"))
    for t in API_READ_TABLES:
        conn.execute(text(f"GRANT SELECT ON {t} TO {API_ROLE}"))

    # 3) RLS: kural yoksa kimse bir şey göremez (varsayılan: kapalı)
    for t in TENANT_TABLES:
        conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"DROP POLICY IF EXISTS tenant_isolation ON {t}"))
    for t in API_READ_TABLES:
        conn.execute(text(f"""
            CREATE POLICY tenant_isolation ON {t} FOR SELECT TO {API_ROLE}
            USING (tenant_id = current_setting('app.tenant_id', true))
        """))


if __name__ == "__main__":
    password = os.environ["API_DB_PASSWORD"]
    with engine.begin() as conn:
        apply_rls(conn, password)
    print("RLS kuruldu.")
