from .database import engine, SessionLocal, Base
from . import models  # tabloların tanınması için gerekli
from .models import Tenant


def init():
    Base.metadata.create_all(bind=engine)  # tablolar yoksa oluşturur
    with SessionLocal() as db:
        for tenant_id, name in [("demo", "Demo Call Center"),
                                ("acme", "Acme Test Company")]:
            if not db.get(Tenant, tenant_id):
                db.add(Tenant(id=tenant_id, name=name))
        db.commit()


if __name__ == "__main__":
    init()
    print("Tablolar hazır.")