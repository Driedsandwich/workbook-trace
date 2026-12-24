"""Serve the ten read-only WorkbookTrace MCP tools over stdio."""

import argparse
from functools import wraps
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
import relate

from . import queries


TOOL_NAMES = (
    "workbook_summary", "get_cell", "precedents", "dependents", "trace_upstream",
    "impact", "shortest_path", "reaches", "audit", "find_cell",
)


class StrictArguments(MCPServer):
    """Reject misspelled argument names. The SDK would drop them and use the defaults."""

    async def call_tool(self, name, arguments, *args, **kwargs):
        for tool in await self.list_tools():
            if tool.name == name:
                allowed = list(tool.input_schema.get("properties", {}))
                unknown = [key for key in arguments or {} if key not in allowed]
                if unknown:
                    raise ToolError(f"Unknown argument: {', '.join(unknown)}. "
                                    f"{name} accepts: {', '.join(allowed) or '(no arguments)'}.")
        return await super().call_tool(name, arguments, *args, **kwargs)


def explain_errors(function):
    """The SDK hides the text of an ordinary ValueError; ToolError reaches the caller."""
    @wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ValueError as problem:
            raise ToolError(f"{problem}. Cells are written Sheet!A1; use find_cell or workbook_summary to look them up.") from problem
    return call


class WorkbookTools:
    """The same query interface for MCP and the optional evaluation runner."""

    def __init__(self, db_path):
        self.db_path = db_path

    def workbook_summary(self) -> dict[str, Any]:
        """Workbook totals and per-sheet counts of cells and formulas."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.summary(db)

    def get_cell(self, cell: str) -> dict[str, Any]:
        """Value, formula, row label and trace issues of one cell (Sheet!A1)."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.get_cell(db, cell)

    def precedents(self, cell: str, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        """Direct references from a formula. Use next_offset to continue."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.direct(db, cell, downstream=False, limit=min(limit, 200), offset=offset)

    def dependents(self, cell: str, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        """Formulas that directly reference this cell. Use next_offset to continue."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.direct(db, cell, downstream=True, limit=min(limit, 200), offset=offset)

    def trace_upstream(self, cell: str, sheet: str | None = None, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        """Upstream count, counts by sheet and a page of cells. Use next_offset to continue."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.trace_page(db, cell, downstream=False, sheet=sheet, limit=min(limit, 200), offset=offset)

    def impact(self, cell: str, sheet: str | None = None, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        """Downstream count, counts by sheet and a page of cells. Use next_offset to continue."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.trace_page(db, cell, downstream=True, sheet=sheet, limit=min(limit, 200), offset=offset)

    def shortest_path(self, from_cell: str, to_cell: str) -> dict[str, Any]:
        """Shortest path between two cells, with its direction. Checks upstream first."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.shortest_path(db, from_cell, to_cell)

    def reaches(self, input_cell: str, target_cell: str) -> dict[str, Any]:
        """Check whether references carry a change from input_cell to target_cell."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.reaches(db, input_cell, target_cell)

    def audit(self) -> dict[str, Any]:
        """Find formula-shape outliers, numeric literals, unused inputs, copied inputs and cycles."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return queries.audit_report(db)

    def find_cell(self, text: str, limit: int = 5) -> dict[str, Any]:
        """Find a cell address or defined name, or search words in row headings."""
        with relate.connect(str(self.db_path), read_only=True) as db:
            return {"cells": queries.find_cell(db, text, min(limit, 20))}


def make_server(db_path):
    server = StrictArguments("workbooktrace")
    tools = WorkbookTools(db_path)
    for name in TOOL_NAMES:
        server.tool(structured_output=True, annotations=ToolAnnotations(read_only_hint=True))(explain_errors(getattr(tools, name)))
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args()
    make_server(args.db).run(transport="stdio")


if __name__ == "__main__":
    main()
