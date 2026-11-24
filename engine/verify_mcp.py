"""Exercise the MCP server from the official SDK over a local stdio subprocess."""

import asyncio
import json
import os
import sys

from mcp.client import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from parse_workbook import ROOT, write_json

CALLS = {
    "trace_upstream": {"cell": "Summary!N4"},
    "impact": {"cell": "Assumptions!B2"},
    "audit": {},
    "find_cell": {"text": "FX rate"},
}


async def verify():
    parameters = StdioServerParameters(command=sys.executable, args=["-B", str(ROOT / "mcp_server.py")],
                                       cwd=ROOT, env={"PYTHONPATH": os.environ.get("PYTHONPATH", "")})
    async with stdio_client(parameters) as streams:
        async with ClientSession(*streams, read_timeout_seconds=15) as client:
            initialized = await client.initialize()
            tools = sorted(tool.name for tool in (await client.list_tools()).tools)
            if tools != sorted(CALLS):
                raise RuntimeError(f"Unexpected tools: {tools}")
            answers = {}
            for tool, args in CALLS.items():
                result = await client.call_tool(tool, arguments=args)
                if result.is_error or result.structured_content is None:
                    raise RuntimeError(f"{tool} failed or returned no structured result (is_error={result.is_error})")
                answers[tool] = result.structured_content
    sample = json.loads((ROOT / "query_results.json").read_text(encoding="utf-8"))
    search = json.loads((ROOT / "search_results.json").read_text(encoding="utf-8"))
    expected = {"trace_upstream": sample["Q1"], "impact": sample["Q2"],
                "audit": {"findings": sample["Q3"]["findings"], "cycle": sample["Q4"]},
                "find_cell": {"cells": search["find_cell"]}}
    equality = {tool: answers[tool] == expected[tool] for tool in tools}
    if not all(equality.values()):
        raise RuntimeError(f"MCP and local query results differed: {equality}")
    return {"protocol": initialized.protocol_version, "tools": tools, "same_results": equality,
            "upstream_count": answers["trace_upstream"]["count"],
            "impact_count": answers["impact"]["count"],
            "lookup_hits": [row["cell"] for row in answers["find_cell"]["cells"]]}


if __name__ == "__main__":
    result = asyncio.run(verify())
    write_json(ROOT / "mcp_results.json", result)
    print(json.dumps(result))
