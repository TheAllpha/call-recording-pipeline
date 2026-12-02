import os
import socket
import time

from .database import SessionLocal
from .job_queue import claim_next, fail_step, finish_step
from . import steps


def run():
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    print(f"[{worker_id}] işçi başladı. Durdurmak için Ctrl+C.")
    while True:
        with SessionLocal() as db:
            job = claim_next(db, worker_id)
            if job is None:
                time.sleep(2)   # sırada iş yok, biraz bekle
                continue
            tenant_id, rec_id, step = job
            print(f"[{worker_id}] {rec_id}: '{step}' başladı")
            try:
                steps.run(step, db, tenant_id, rec_id)
            except Exception as e:
                db.rollback()
                fail_step(db, tenant_id, rec_id, step, worker_id, f"{type(e).__name__}: {e}")
                print(f"[{worker_id}] {rec_id}: '{step}' HATA -> {e}")
            else:
                if finish_step(db, tenant_id, rec_id, step, worker_id):
                    print(f"[{worker_id}] {rec_id}: '{step}' tamam")
                else:
                    print(f"[{worker_id}] {rec_id}: '{step}' bitti ama kayıt artık bende değil, sonuç yazılmadı")


if __name__ == "__main__":
    run()