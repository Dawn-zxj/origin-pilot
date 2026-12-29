import threading
import time

from origin_com_automation.workflows.tasks import TaskManager


def wait_terminal(manager, task_id, timeout=2):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = manager.status(task_id)
        if state["state"] in {"succeeded", "failed", "cancelled"}:
            return state
        time.sleep(0.01)
    raise AssertionError("task did not finish")


def test_task_manager_reports_monotonic_stages_and_success():
    manager = TaskManager(max_results=10)

    def work(context):
        context.stage("preflight")
        context.stage("input")
        return {"ok": True}

    task_id = manager.submit("figure", work)
    state = wait_terminal(manager, task_id)
    assert state["state"] == "succeeded"
    assert state["completed_stages"] == ["preflight", "input"]
    assert state["result"] == {"ok": True}
    manager.shutdown()


def test_pending_task_can_cancel_but_running_mutation_cannot():
    manager = TaskManager(max_results=10)
    release = threading.Event()

    def blocking(context):
        context.stage("mutation", mutation=True)
        release.wait(1)
        return {"done": True}

    first = manager.submit("first", blocking)
    deadline = time.time() + 1
    while manager.status(first)["state"] != "running" and time.time() < deadline:
        time.sleep(0.01)
    second = manager.submit("second", lambda context: {})
    cancelled = manager.cancel(second)
    unsafe = manager.cancel(first)
    assert cancelled["state"] == "cancelled"
    assert unsafe["error_code"] == "TASK_CANCEL_NOT_SAFE"
    release.set()
    wait_terminal(manager, first)
    manager.shutdown()


def test_task_manager_retention_is_bounded():
    manager = TaskManager(max_results=2)
    ids = [manager.submit(str(index), lambda context, index=index: index) for index in range(3)]
    for task_id in ids:
        try:
            wait_terminal(manager, task_id)
        except KeyError:
            pass
    assert manager.task_count <= 2
    manager.shutdown()



def test_failed_result_is_not_success_even_after_shutdown():
    manager = TaskManager()

    def fail(context):
        context.stage("input", mutation=True)
        context.stage("plot", mutation=True)
        context.stage("shutdown", mutation=True)
        return {
            "success": False, "error_code": "PLOT_FAILED", "error_message": "bad plot",
            "completed_stages": ["input", "shutdown"],
        }

    state = wait_terminal(manager, manager.submit("failed", fail))
    manager.shutdown()
    assert state["state"] == "failed"
    assert state["error_code"] == "PLOT_FAILED"
    assert state["error_message"] == "bad plot"
    assert state["completed_stages"] == ["input", "shutdown"]
    assert not state["mutation_active"]


def test_running_tasks_do_not_evict_last_result():
    manager = TaskManager(max_results=1)
    release = threading.Event()
    first = manager.submit("first", lambda context: {"success": True})
    wait_terminal(manager, first)
    manager.submit("blocking", lambda context: release.wait(2))
    queued = manager.submit("queued", lambda context: {})
    assert manager.status(first)["state"] == "succeeded"
    assert manager.cancel(queued)["state"] == "cancelled"
    assert manager.status(queued)["state"] == "cancelled"
    release.set()
    manager.shutdown()
    assert manager.task_count == 1
