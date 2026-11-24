"""Expose four read-only CellTrace tools on local MCP stdio."""

import argparse
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
import relate

import queries
from parse_workbook import ROOT


def make_server(path):
    server = MCPServer("CellTrace")

    @server.tool(structured_output=True)
    def trace_upstream(cell: str) -> dict[str, Any]:
        """List all cells feeding Sheet!A1, with one shortest path per cell."""
        with relate.connect(str(path), read_only=True) as db:
            return queries.trace(db, cell)

    @server.tool(structured_output=True)
    def impact(cell: str) -> dict[str, Any]:
        """List all cells that depend on Sheet!A1, with paths pointing away from the input."""
        with relate.connect(str(path), read_only=True) as db:
            return queries.trace(db, cell, downstream=True)

    @server.tool(structured_output=True)
    def audit() -> dict[str, Any]:
        """Find formula-shape outliers, numeric literals, unused inputs, copied values, and a cycle if present."""
        with relate.connect(str(path), read_only=True) as db:
            return {"findings": queries.audit(db), "cycle": queries.cycle(db)}

    @server.tool(structured_output=True)
    def find_cell(text: str, limit: int = 10) -> dict[str, Any]:
        """Find cells whose row labels contain the given words, e.g. FX rate."""
        with relate.connect(str(path), read_only=True) as db:
            return {"cells": queries.find_cell(db, text, limit)}

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "plan.rl")
    make_server(parser.parse_args().db).run(transport="stdio")
