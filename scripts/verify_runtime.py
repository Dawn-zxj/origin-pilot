"""Exercise the installed MCP server through the plugin launcher, without importing its source."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def exercise(session, folder):
    data = folder / "input.csv"
    data.write_text("Time,Current\n0,1\n1,3\n2,5\n3,7\n", encoding="ascii")
    opju, png = folder / "result.opju", folder / "result.png"
    spec = {
        "route": "data_to_project",
        "input": {
            "path": str(data),
            "worksheet_ref": "Example",
            "source_mode": "snapshot",
            "has_header": True,
        },
        "analyses": [
            {
                "id": "fit",
                "method": "linear_fit",
                "worksheet_ref": "[Example]Sheet1",
                "x_column": 0,
                "y_column": 1,
            }
        ],
        "plots": [
            {
                "id": "plot",
                "graph_type": "scatter",
                "style": {
                    "theme": "paper",
                    "x": {"title": "Time", "unit": "s"},
                    "y": {"title": "Current", "unit": "mA", "limits": [0, 8], "step": 2},
                },
                "roles": {"worksheet": "[Example]Sheet1", "x": 0, "y": 1},
            }
        ],
        "outputs": {
            "project_path": str(opju),
            "exports": [{"graph_id": "plot", "path": str(png), "format": "png"}],
        },
        "qa": {
            "minimum_rows": 4,
            "expected_colors": ["#0072B2"],
            "critical_columns": ["A", "B"],
            "reopen_project": True,
        },
    }

    async def call(name, **args):
        reply = await session.call_tool(name, args)
        if reply.isError or not reply.structuredContent["success"]:
            raise RuntimeError(reply.content)
        return reply.structuredContent["data"]

    plan = await call("origin_plan_figure", spec=spec)
    if not plan["executor_executable"]:
        raise RuntimeError(plan["blockers"])
    task = await call("origin_execute_figure", spec=spec, plan_digest=plan["digest"])
    while task["state"] in {"queued", "running"}:
        await asyncio.sleep(1)
        task = await call("origin_task_status", task_id=task["task_id"])
    if task["state"] != "succeeded":
        raise RuntimeError(task)
    result = task["result"]
    if (
        not result["analyses"]["fit"]["native_operation_created"]
        or "reopen" not in result["completed_stages"]
        or result["styles"]["plot"]["axes"]["y"] != [0, 8, 2]
        or result["qa"]["previews"][0]["blank"]
    ):
        raise RuntimeError(result)
    if opju.stat().st_size <= 64 or not png.read_bytes().startswith(b"\x89PNG"):
        raise RuntimeError("Missing or invalid output")
    if any(folder.glob(".origin-*.opju")):
        raise RuntimeError("A temporary reopen copy remains after shutdown")
    print("Verified", result["completed_stages"], result["styles"], result["stage_ms"])


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run a temporary owned Origin workflow")
    options = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    server = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"][
        "origin-com-automation"
    ]
    params = StdioServerParameters(
        command=server["command"],
        args=server["args"],
        cwd=str(root / server.get("cwd", ".")),
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            health = (await session.call_tool("origin_health_check", {})).structuredContent
            if len(tools) != 45 or not health or not health["data"]["healthy"]:
                raise RuntimeError(health)
            print(
                f"{len(tools)} tools, Origin {health['origin_version']}, {health['data']['python_executable']}"
            )
            if options.live:
                if health["data"]["active_origin_processes"]:
                    raise RuntimeError("An Origin process is already running")
                with tempfile.TemporaryDirectory() as path:
                    await exercise(session, Path(path))
                final = (await session.call_tool("origin_health_check", {})).structuredContent
                if final["data"]["active_origin_processes"]:
                    raise RuntimeError("Origin process remains after workflow")


if __name__ == "__main__":
    asyncio.run(main())
