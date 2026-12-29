"""Deterministic serial batch planning and execution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..utils.hashing import sha256_file


class BatchPlanError(ValueError):
    code = "BATCH_PLAN_INVALID"


@dataclass(frozen=True)
class BatchItem:
    index: int
    input_path: str
    input_sha256: str
    output_dir: str


@dataclass(frozen=True)
class BatchPlan:
    items: tuple[BatchItem, ...]
    output_root: str


def build_batch_plan(
    *,
    files: list[str],
    output_root: str,
    preserve_order: bool = True,
) -> BatchPlan:
    if not files:
        raise BatchPlanError("batch files cannot be empty")
    resolved = [Path(item).expanduser().resolve() for item in files]
    if len(set(resolved)) != len(resolved):
        raise BatchPlanError("batch files must be unique")
    if any(not item.is_file() for item in resolved):
        raise BatchPlanError("every batch input must exist")
    if not preserve_order:
        resolved.sort(key=lambda item: str(item).casefold())
    root = Path(output_root).expanduser().resolve()
    items: list[BatchItem] = []
    for index, source in enumerate(resolved, start=1):
        candidate = root / f"{index:04d}-{source.stem}"
        if candidate.exists():
            raise BatchPlanError(f"batch output collision: {candidate}")
        items.append(
            BatchItem(
                index=index,
                input_path=str(source),
                input_sha256=sha256_file(source),
                output_dir=str(candidate),
            )
        )
    return BatchPlan(tuple(items), str(root))


def execute_batch(
    plan: BatchPlan,
    executor: Callable[[BatchItem], dict[str, Any]],
    *,
    on_error: str = "stop",
) -> dict[str, Any]:
    def run(index: int) -> dict[str, Any]:
        item = plan.items[index]
        if sha256_file(item.input_path) != item.input_sha256:
            return {
                "success": False,
                "error_code": "BATCH_INPUT_CHANGED",
                "error_message": f"Input changed since planning: {item.input_path}",
            }
        Path(item.output_dir).mkdir(parents=True, exist_ok=False)
        return executor(item)

    summary = execute_serial(len(plan.items), run, on_error=on_error)
    for record in summary["results"]:
        record["item"] = plan.items[record["index"]].__dict__
    return summary


def execute_serial(
    total: int, run: Callable[[int], dict[str, Any]], *, on_error: str
) -> dict[str, Any]:
    """Use the same failure and continuation rules for file and FigureSpec batches."""
    if on_error not in {"stop", "continue"}:
        raise BatchPlanError("on_error must be stop or continue")
    results = []
    failure: dict[str, Any] = {}
    for index in range(total):
        try:
            result = run(index)
        except Exception as exc:
            result = {
                "success": False,
                "error_code": getattr(exc, "code", "BATCH_ITEM_FAILED"),
                "error_message": str(exc),
            }
        results.append({"index": index, "result": result})
        if not result.get("success"):
            if not failure:
                failure = {
                    "failed_index": index,
                    "error_code": result.get("error_code") or "BATCH_ITEM_FAILED",
                    "error_message": result.get("error_message") or f"Batch item {index} failed",
                }
            if on_error == "stop":
                break
    return {
        "success": not failure,
        "total": total,
        "completed": len(results),
        "stopped_early": len(results) < total,
        "results": results,
        **failure,
    }
