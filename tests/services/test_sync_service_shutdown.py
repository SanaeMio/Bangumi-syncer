"""SyncService 线程池关闭超时测试。"""

from __future__ import annotations

import threading
from unittest.mock import patch

from app.services.sync_service import SyncService


def test_shutdown_timeout_returns_false_until_worker_finishes():
    started = threading.Event()
    release = threading.Event()

    with patch("app.services.sync_service.config_manager") as cfg:
        cfg.get_scheduler_config.return_value = {"max_concurrent_syncs": 1}
        svc = SyncService()

    def work() -> None:
        started.set()
        release.wait(timeout=2.0)

    svc._executor.submit(work)
    assert started.wait(1.0)

    assert svc.shutdown(timeout=0.05) is False
    release.set()
    for thread in list(svc._executor._threads):
        thread.join(timeout=2.0)
    assert svc.shutdown(timeout=1.0) is True
