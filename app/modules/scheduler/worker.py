"""
Legacy scheduled_posts worker (process_due_posts). Run as a separate process on the VPS.

Usage:
  cd backend && source venv/bin/activate
  python -m app.modules.scheduler.worker
"""
from __future__ import annotations

import logging
import time

from app.config import settings
from app.database import SessionLocal
from app.modules.auth import models as _auth_models  # ensure SQLAlchemy mapper registry
from app.modules.agencies import models as _agency_models  # ensure relationship targets exist
from app.modules.tenants import models as _tenant_models  # ensure relationship targets exist
from app.modules.scheduler.service import SchedulerService

logger = logging.getLogger(__name__)


def run_scheduler_worker(interval_seconds: float | None = None) -> None:
    interval = (
        interval_seconds
        if interval_seconds is not None
        else float(settings.SCHEDULER_WORKER_POLL_INTERVAL)
    )
    logging.basicConfig(level=logging.INFO)
    logger.info("Scheduler worker started (interval=%ss, legacy scheduled_posts)", interval)
    while True:
        db = SessionLocal()
        try:
            published = SchedulerService.process_due_posts(db)
            if published:
                logger.info("Legacy scheduler published %s post(s)", len(published))
        except Exception:
            logger.exception("Scheduler worker iteration failed")
        finally:
            db.close()
        time.sleep(interval)


if __name__ == "__main__":
    run_scheduler_worker()
