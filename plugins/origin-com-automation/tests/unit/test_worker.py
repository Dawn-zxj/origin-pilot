import time

import pytest

from origin_com_automation.com.errors import OriginTimeoutError
from origin_com_automation.com.worker import SerialComWorker


def test_worker_initializes_and_finalizes_one_sta_thread():
    events = []
    worker = SerialComWorker(
        initialize=lambda: events.append("init"),
        finalize=lambda: events.append("finalize"),
    )
    worker.start()

    assert worker.submit(lambda: 2 + 2) == 4

    worker.stop()

    assert events == ["init", "finalize"]


def test_worker_reports_timeout_but_keeps_queue_serialized():
    worker = SerialComWorker()
    worker.start()

    with pytest.raises(OriginTimeoutError):
        worker.submit(lambda: time.sleep(0.05), timeout=0.001)

    assert worker.submit(lambda: "after", timeout=1.0) == "after"
    worker.stop()


def test_timeout_raised_by_job_is_not_a_worker_timeout():
    worker = SerialComWorker()
    worker.start()
    try:

        def fail():
            raise TimeoutError("local timeout")

        with pytest.raises(TimeoutError, match="local timeout"):
            worker.submit(fail, timeout=2)
        assert worker.submit(lambda: 42) == 42
    finally:
        worker.stop()


def test_timed_out_queued_mutation_never_executes():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release = Event(), Event()
    writes = []
    worker = SerialComWorker()
    worker.start()

    def occupy():
        started.set()
        release.wait(3)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(worker.submit, occupy)
        try:
            assert started.wait(2)
            with pytest.raises(OriginTimeoutError):
                worker.submit(lambda: writes.append(1), timeout=0.01)
        finally:
            release.set()
            worker.stop()
    assert writes == []
    worker.start()
    assert worker.submit(lambda: 42) == 42
    worker.stop()


def test_stop_releases_session_on_sta_after_running_job_and_before_uninitialize():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, get_ident

    from origin_com_automation.com.errors import WorkerNotRunningError

    started, release = Event(), Event()
    events = []
    worker = SerialComWorker(
        initialize=lambda: events.append(("init", get_ident())),
        finalize=lambda: events.append(("finalize", get_ident())),
    )

    def occupy():
        started.set()
        release.wait(3)
        events.append(("complete", get_ident()))

    worker.start()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(worker.submit, occupy)
        try:
            assert started.wait(2)
            worker.request_stop(lambda: events.append(("cleanup", get_ident())))
            worker.request_stop()
            with pytest.raises(WorkerNotRunningError):
                worker.submit(lambda: None)
        finally:
            release.set()
            worker.stop()
        pending.result()

    assert [name for name, _ in events] == ["init", "complete", "cleanup", "finalize"]
    assert len({thread for _, thread in events}) == 1
    worker.start()
    worker.stop()
    assert [name for name, _ in events[4:]] == ["init", "finalize"]
