"""One serialized background task queue with stage progress."""

from __future__ import annotations

import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from typing import Any, Callable
from uuid import uuid4


class TaskContext:
    def __init__(self, manager: "TaskManager", task_id: str) -> None:
        self._manager = manager
        self.task_id = task_id

    def stage(self, stage_id: str, *, mutation: bool = False) -> None:
        self._manager._stage(self.task_id, stage_id, mutation=mutation)


class TaskManager:
    def __init__(self, *, max_results: int = 100) -> None:
        if max_results < 1:
            raise ValueError("max_results must be positive")
        self.max_results = max_results
        self._lock = RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="origin-workflow")
        self._tasks: dict[str, dict[str, Any]] = {}
        self._finished: deque[str] = deque()

    @property
    def task_count(self) -> int:
        with self._lock:
            return len(self._tasks)

    def submit(self, name: str, function: Callable[[TaskContext], Any]) -> str:
        task_id = uuid4().hex
        record: dict[str, Any] = {
            "task_id": task_id,
            "name": name,
            "state": "queued",
            "current_stage": None,
            "completed_stages": [],
            "mutation_active": False,
            "result": None,
            "error_code": None,
            "error_message": None,
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "future": None,
        }

        def run() -> None:
            with self._lock:
                record.update(state="running", started_at=time.time())
            try:
                result = function(TaskContext(self, task_id))
            except Exception as exc:
                result = {
                    "success": False,
                    "error_code": getattr(exc, "code", "TASK_FAILED"),
                    "error_message": str(exc),
                }

            with self._lock:
                record["result"] = result
                if isinstance(result, dict) and result.get("success") is False:
                    record.update(
                        state="failed",
                        error_code=result.get("error_code") or "TASK_FAILED",
                        error_message=result.get("error_message") or "Workflow failed",
                    )
                else:
                    record["state"] = "succeeded"
                if isinstance(result, dict) and "completed_stages" in result:
                    # A failed stage followed by successful cleanup was never completed.
                    record["completed_stages"] = list(result["completed_stages"])
                self._finish(task_id)

        with self._lock:
            record["future"] = self._executor.submit(run)
            self._tasks[task_id] = record
        return task_id

    def _stage(self, task_id: str, stage_id: str, *, mutation: bool) -> None:
        with self._lock:
            record = self._tasks[task_id]
            previous = record["current_stage"]
            if previous and previous not in record["completed_stages"]:
                record["completed_stages"].append(previous)
            record["current_stage"] = stage_id
            record["mutation_active"] = mutation

    def status(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            record = self._tasks[task_id]
            completed = list(record["completed_stages"])
            if record["state"] == "succeeded" and record["current_stage"]:
                if record["current_stage"] not in completed:
                    completed.append(record["current_stage"])
            return {key: value for key, value in record.items() if key != "future"} | {
                "completed_stages": completed
            }

    def cancel(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            record = self._tasks[task_id]
            if record["state"] == "queued" and record["future"].cancel():
                record["state"] = "cancelled"
                self._finish(task_id)
                return self.status(task_id)
            return {
                **self.status(task_id),
                "error_code": "TASK_CANCEL_NOT_SAFE",
                "error_message": "Running Origin tasks cannot be cancelled safely",
            }

    def _finish(self, task_id: str) -> None:
        # Only completed tasks count towards retention. Keep them in completion order.
        self._tasks[task_id].update(finished_at=time.time(), mutation_active=False)
        self._finished.append(task_id)
        if len(self._finished) > self.max_results:
            del self._tasks[self._finished.popleft()]

    def shutdown(self) -> None:
        with self._lock:
            for task_id in list(self._tasks):
                if self._tasks.get(task_id, {}).get("state") == "queued":
                    self.cancel(task_id)
        self._executor.shutdown(wait=True)
