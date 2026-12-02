import json
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from .database import SessionLocal
from .models import Recording, Tenant

ROOT = Path(__file__).resolve().parent.parent


def ingest(manifest_path: str = "manifest.json") -> None:
    manifest = json.loads((ROOT / manifest_path).read_text(encoding="utf-8"))

    with SessionLocal() as db:
        # Şirketler yoksa ekle
        for t in manifest["tenants"]:
            if not db.get(Tenant, t["id"]):
                db.add(Tenant(id=t["id"], name=t["name"]))
        db.commit()

        added = 0
        for r in manifest["recordings"]:
            stmt = (
                insert(Recording)
                .values(
                    tenant_id=r["tenant_id"],
                    id=r["id"],
                    file_path=r["file"],
                    language=r["language"],
                    recorded_at=datetime.fromisoformat(r["recorded_at"]),
                    status="queued",
                    step="transcribe",
                )
                .on_conflict_do_nothing()   # zaten varsa atla, çift kayıt açma
            )
            result = db.execute(stmt)
            added += result.rowcount
        db.commit()

    print(f"{len(manifest['recordings'])} kayıt manifest'te, {added} tanesi yeni eklendi.")


if __name__ == "__main__":
    ingest(sys.argv[1] if len(sys.argv) > 1 else "manifest.json")