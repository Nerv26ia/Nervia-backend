"""
Run publication worker: process due ScheduledPublicationTask rows.

Usage (VPS):
  cd backend && source venv/bin/activate
  python -m app.modules.publishing.worker
"""
from __future__ import annotations

import logging
import time
import uuid

from app.config import BACKEND_ROOT, settings
from app.database import SessionLocal
from app.modules.auth import models as _auth_models  # ensure SQLAlchemy mapper registry
from app.modules.agencies import models as _agency_models  # ensure relationship targets exist
from app.modules.tenants import models as _tenant_models  # ensure relationship targets exist
from app.modules.publishing.task_service import PublishingTaskService

logger = logging.getLogger(__name__)


def run_publication_worker(
    interval_seconds: float | None = None,
    batch_size: int | None = None,
) -> None:
    interval = interval_seconds if interval_seconds is not None else float(settings.PUBLICATION_WORKER_POLL_INTERVAL)
    batch = batch_size if batch_size is not None else int(settings.PUBLICATION_WORKER_BATCH_SIZE)

    worker_id = (settings.PUBLICATION_WORKER_ID or "").strip() or f"worker-{uuid.uuid4().hex[:8]}"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logger.info(
        "Publication worker started (id=%s, interval=%ss, batch=%s, backend=%s). "
        "Publish failures are logged at ERROR with full provider response; rows are also written to "
        "publication_execution_logs (view in app: post editor → publish attempts, or GET "
        "/api/posts/{post_id}/publication-executions).",
        worker_id,
        interval,
        batch,
        BACKEND_ROOT,
    )
    while True:
        db = SessionLocal()
        try:
            n = PublishingTaskService.process_due_batch(db, batch_size=batch, worker_id=worker_id)
            if n:
                logger.info("Processed %s publication task(s)", n)
        except Exception:
            logger.exception("Publication worker iteration failed")
        finally:
            db.close()
        time.sleep(interval)


if __name__ == "__main__":
    run_publication_worker()
