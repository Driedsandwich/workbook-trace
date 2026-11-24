"""CellTrace MCP tools, version 2: agent-sized answers.

Read-only tools over a Relate store built by build_graph.py. Large answers return a count,
a per-sheet breakdown, the first N cells and a `truncated` flag instead of thousands of rows
(the same idea as Relate's own row cap for agents).

Run: python mcp_server_v2.py --db <store.rl> --queries-dir <dir with queries.py and parse_workbook.py>
"""
import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
import relate

PRECEDENTS = "MATCH (c:Cell {id: $id})-[:REFERENCES]->(t:Cell) RETURN t.id AS cell ORDER BY cell"
DEPENDENTS = "MATCH (c:Cell {id: $id})<-[:REFERENCES]-(t:Cell) RETURN t.id AS cell ORDER BY cell"
GET = ("MATCH (c:Cell {id: $id}) RETURN c.id AS cell, c.sheet AS sheet, c.label AS label, "
       "c.value AS value, c.formula AS formula, c.is_input AS is_input, c.trace_issues AS trace_issues")
PATH_UP = ("MATCH (a:Cell {id: $a}), (b:Cell {id: $b}) "
           "MATCH p=shortestPath((a)-[:REFERENCES*1..]->(b)) RETURN [n IN nodes(p) | n.id] AS path")
SHEETS = ("MATCH (c:Cell) RETURN c.sheet AS sheet, count(c) AS cells, "
          "sum(CASE WHEN c.is_formula THEN 1 ELSE 0 END) AS formulas ORDER BY sheet")


def make_server(db_path: Path, qdir: Path):
    sys.path.insert(0, str(qdir))
    import queries  # noqa: E402  (the same Cypher the web page and the tests use)

    server = MCPServer("CellTrace")

    def run(cypher, params=None):
        with relate.connect(str(db_path), read_only=True) as db:
            return db.execute(cypher, params or {}).data()

    def reach(cell, downstream, sheet, limit):
        with relate.connect(str(db_path), read_only=True) as db:
            result = queries.trace(db, cell, downstream=downstream)
        cells = [r["cell"] for r in result["cells"]]
        by_sheet = Counter(c.split("!")[0] for c in cells)
        picked = [c for c in cells if sheet is None or c.split("!")[0] == sheet]
        return {"cell": cell, "direction": "downstream" if downstream else "upstream",
                "count": len(cells), "count_in_sheet": len(picked) if sheet else None,
                "by_sheet": dict(sorted(by_sheet.items())), "cells": picked[:limit],
                "truncated": len(picked) > limit}

    @server.tool(structured_output=True)
    def workbook_summary() -> dict[str, Any]:
        """Sheets with their cell and formula counts."""
        return {"sheets": run(SHEETS)}

    @server.tool(structured_output=True)
    def get_cell(cell: str) -> dict[str, Any]:
        """Value, formula, row label and trace issues of one cell (Sheet!A1)."""
        rows = run(GET, {"id": cell})
        return rows[0] if rows else {"cell": cell, "error": "not found"}

    @server.tool(structured_output=True)
    def precedents(cell: str) -> dict[str, Any]:
        """Cells that the formula in Sheet!A1 references directly (one hop)."""
        cells = [r["cell"] for r in run(PRECEDENTS, {"id": cell})]
        return {"cell": cell, "count": len(cells), "cells": cells}

    @server.tool(structured_output=True)
    def dependents(cell: str) -> dict[str, Any]:
        """Cells whose formulas reference Sheet!A1 directly (one hop)."""
        cells = [r["cell"] for r in run(DEPENDENTS, {"id": cell})]
        return {"cell": cell, "count": len(cells), "cells": cells}

    @server.tool(structured_output=True)
    def trace_upstream(cell: str, sheet: str | None = None, limit: int = 30) -> dict[str, Any]:
        """All cells that Sheet!A1 depends on, directly or indirectly: total count, per-sheet counts,
        and the first `limit` cells (optionally only those on `sheet`)."""
        return reach(cell, False, sheet, max(1, min(limit, 200)))

    @server.tool(structured_output=True)
    def impact(cell: str, sheet: str | None = None, limit: int = 30) -> dict[str, Any]:
        """All cells that depend on Sheet!A1, directly or indirectly: total count, per-sheet counts,
        and the first `limit` cells (optionally only those on `sheet`)."""
        return reach(cell, True, sheet, max(1, min(limit, 200)))

    @server.tool(structured_output=True)
    def shortest_path(from_cell: str, to_cell: str) -> dict[str, Any]:
        """Shortest reference path. Upstream: from a formula cell to a cell it depends on.
        If none exists that way, tries the other way and reports it as downstream (input -> dependent)."""
        up = run(PATH_UP, {"a": from_cell, "b": to_cell})
        if up:
            return {"direction": "upstream", "path": up[0]["path"]}
        down = run(PATH_UP, {"a": to_cell, "b": from_cell})
        if down:
            return {"direction": "downstream", "path": list(reversed(down[0]["path"]))}
        return {"direction": None, "path": None}

    @server.tool(structured_output=True)
    def reaches(input_cell: str, target_cell: str) -> dict[str, Any]:
        """Does a change to input_cell reach target_cell through references?"""
        return {"reaches": bool(run(PATH_UP, {"a": target_cell, "b": input_cell}))}

    @server.tool(structured_output=True)
    def audit() -> dict[str, Any]:
        """Formula-shape outliers, numeric literals inside formulas, unused inputs, values copied
        instead of referenced, and whether a circular reference exists."""
        with relate.connect(str(db_path), read_only=True) as db:
            return {"findings": queries.audit(db), "cycle": queries.cycle(db)}

    @server.tool(structured_output=True)
    def find_cell(text: str, limit: int = 5) -> dict[str, Any]:
        """Find cells by the words in their row heading, e.g. 'FX rate EUR'."""
        with relate.connect(str(db_path), read_only=True) as db:
            return {"cells": queries.find_cell(db, text, max(1, min(limit, 20)))}

    return server


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--queries-dir", type=Path, required=True)
    a = ap.parse_args()
    make_server(a.db, a.queries_dir).run(transport="stdio")
