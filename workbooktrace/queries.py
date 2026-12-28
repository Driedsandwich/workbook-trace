"""Cypher for dependency traces, impact, workbook audit and cell lookup."""

from collections import Counter
import re

from .build_graph import counts

UPSTREAM = """
MATCH (start:Cell {id: $id}), (target:Cell)
WHERE target <> start
MATCH p=shortestPath((start)-[:REFERENCES*1..]->(target))
RETURN target.id AS cell, length(p) AS hops, [n IN nodes(p) | n.id] AS path,
       target.value AS value, target.formula AS formula, target.trace_issues AS trace_issues, target.sheet AS sheet
ORDER BY cell
""".strip()
IMPACT = """
MATCH (start:Cell {id: $id}), (target:Cell)
WHERE target <> start
MATCH p=shortestPath((start)<-[:REFERENCES*1..]-(target))
RETURN target.id AS cell, length(p) AS hops, [n IN nodes(p) | n.id] AS path,
       target.value AS value, target.formula AS formula, target.trace_issues AS trace_issues, target.sheet AS sheet
ORDER BY cell
""".strip()
AUDIT = {
    "a": """
MATCH (l:Cell), (c:Cell), (r:Cell)
WHERE l.sheet = c.sheet AND r.sheet = c.sheet AND l.row = c.row AND r.row = c.row
  AND l.col = c.col - 1 AND r.col = c.col + 1
  AND l.is_formula AND c.is_formula AND r.is_formula
  AND size(l.trace_issues) = 0 AND size(c.trace_issues) = 0 AND size(r.trace_issues) = 0
  AND l.formula_shape = r.formula_shape AND c.formula_shape <> l.formula_shape
  AND size(c.literals) = 0
RETURN c.id AS cell, c.formula AS formula, l.id AS left, r.id AS right ORDER BY cell
""".strip(),
    "b": """
MATCH (c:Cell) WHERE c.is_formula AND coalesce(size(c.trace_issues), 0) = 0 AND size(c.literals) > 0
RETURN c.id AS cell, c.formula AS formula, c.literals AS literals ORDER BY cell
""".strip(),
    "c": """
MATCH (c:Cell) WHERE c.is_input AND NOT EXISTS { MATCH (:Cell)-[:REFERENCES]->(c) }
RETURN c.id AS cell, c.label AS label, c.value AS value ORDER BY cell
""".strip(),
    "d": """
MATCH (l:Cell)-[:REFERENCES]->(input:Cell)<-[:REFERENCES]-(r:Cell), (c:Cell)
WHERE l.sheet = c.sheet AND r.sheet = c.sheet AND l.row = c.row AND r.row = c.row
  AND l.col = c.col - 1 AND r.col = c.col + 1
  AND l.direct_ref AND r.direct_ref AND l.formula_shape = r.formula_shape
  AND NOT c.is_formula AND input.is_input AND c.label = input.label AND c.value = input.value
RETURN c.id AS cell, input.id AS source, c.value AS value, l.id AS left, r.id AS right ORDER BY cell
""".strip(),
}
CHECKED_REFERENCES = """
MATCH (source:Cell)-[:REFERENCES]->(target:Cell)
WHERE coalesce(size(source.trace_issues), 0) = 0
  AND coalesce(size(target.trace_issues), 0) = 0
RETURN source.id AS source, target.id AS target
""".strip()
GET_CELL = """
MATCH (c:Cell {id: $id})
RETURN c.id AS cell, c.sheet AS sheet, c.label AS label, c.value AS value, c.formula AS formula,
       c.is_formula AS is_formula, c.is_input AS is_input, c.trace_issues AS trace_issues
""".strip()
FIND_CELL = """
CALL db.index.fulltext.queryNodes('cell_labels', $search) YIELD node, score
RETURN node.id AS cell, node.label AS label, node.value AS value, node.formula AS formula, score
ORDER BY score DESC, cell LIMIT $limit
""".strip()

FIND_EXACT = """
MATCH (c:Cell)
WHERE toLower(c.id) = $term
   OR EXISTS { MATCH (n:NamedRange)-[:RESOLVES_TO]->(c) WHERE toLower(n.name) = $term }
RETURN c.id AS cell, c.label AS label, c.value AS value, c.formula AS formula
ORDER BY cell LIMIT $limit
""".strip()
PATH = """
MATCH (a:Cell {id: $a}), (b:Cell {id: $b})
MATCH p=shortestPath((a)-[:REFERENCES*1..]->(b))
RETURN [n IN nodes(p) | n.id] AS path
""".strip()
PRECEDENTS = "MATCH (c:Cell {id: $id})-[:REFERENCES]->(t:Cell) RETURN t.id AS cell ORDER BY cell"
DEPENDENTS = "MATCH (c:Cell {id: $id})<-[:REFERENCES]-(t:Cell) RETURN t.id AS cell ORDER BY cell"
SHEETS = """
MATCH (s:Sheet)
OPTIONAL MATCH (s)-[:CONTAINS]->(c:Cell)
RETURN s.name AS sheet, count(c) AS cells,
       sum(CASE WHEN c.is_formula THEN 1 ELSE 0 END) AS formulas ORDER BY sheet
""".strip()


def run(db, cypher, params=None):
    return db.execute(cypher, params or {}).data()


def trace(db, cell, *, downstream=False):
    source = get_cell(db, cell)
    hits = run(db, IMPACT if downstream else UPSTREAM, {"id": cell})
    return {"source": source, "direction": "downstream" if downstream else "upstream",
            "count": len(hits), "cells": hits}


def cycle(db):
    # Filter unchecked cells before searching so we never enumerate paths through them.
    edges = {}
    for row in run(db, CHECKED_REFERENCES):
        edges.setdefault(row["source"], []).append(row["target"])

    finished = set()
    for start in edges:
        if start in finished:
            continue
        stack = [(start, iter(edges[start]))]
        active = {start: 0}
        while stack:
            source, neighbors = stack[-1]
            target = next(neighbors, None)
            if target is None:
                stack.pop()
                del active[source]
                finished.add(source)
            elif target in active:
                path = [cell for cell, _ in stack[active[target]:]]
                return {"has_cycle": True, "path": [*path, target]}
            elif target not in finished:
                active[target] = len(stack)
                stack.append((target, iter(edges.get(target, ()))))
    return {"has_cycle": False, "path": None}


AUDIT_FORMULAS = """
MATCH (c:Cell) WHERE c.is_formula AND size(c.trace_issues) = 0
RETURN c.id AS cell, c.sheet AS sheet, c.row AS row, c.col AS col, c.formula AS formula,
       c.formula_shape AS shape, size(c.literals) AS literals
""".strip()
AUDIT_DIRECT = """
MATCH (c:Cell)-[:REFERENCES]->(input:Cell) WHERE c.direct_ref AND input.is_input
RETURN c.id AS cell, c.sheet AS sheet, c.row AS row, c.col AS col, c.formula_shape AS shape,
       input.id AS source, input.label AS label, input.value AS value
""".strip()
AUDIT_TYPED = """
MATCH (c:Cell) WHERE NOT c.is_formula AND c.label IS NOT NULL AND c.value IS NOT NULL
RETURN c.id AS cell, c.sheet AS sheet, c.row AS row, c.col AS col, c.label AS label, c.value AS value
""".strip()
NOT_CHECKED = """
MATCH (c:Cell) WHERE c.is_formula AND size(c.trace_issues) > 0
RETURN c.id AS cell, c.trace_issues AS reasons ORDER BY cell
""".strip()


def by_place(rows):
    return {(row["sheet"], row["row"], row["col"]): row for row in rows}


def sides(cells, row):
    """The cells directly left and right, when both share one known formula shape."""
    left = cells.get((row["sheet"], row["row"], row["col"] - 1))
    right = cells.get((row["sheet"], row["row"], row["col"] + 1))
    if left and right and left["shape"] is not None and left["shape"] == right["shape"]:
        return left, right
    return None


def audit_breaks(db):
    """AUDIT["a"], with neighbours looked up by position instead of joining every cell with every cell."""
    cells = by_place(run(db, AUDIT_FORMULAS))
    found = []
    for row in cells.values():
        pair = sides(cells, row)
        if pair and row["literals"] == 0 and row["shape"] is not None and row["shape"] != pair[0]["shape"]:
            found.append({"cell": row["cell"], "formula": row["formula"], "left": pair[0]["cell"], "right": pair[1]["cell"]})
    return sorted(found, key=lambda item: item["cell"])


def audit_copies(db):
    """AUDIT["d"], in the same way."""
    direct_cells = by_place(run(db, AUDIT_DIRECT))
    found = []
    for row in run(db, AUDIT_TYPED) if direct_cells else ():
        pair = sides(direct_cells, row)
        if not pair or pair[0]["source"] != pair[1]["source"]:
            continue
        source = pair[0]
        if (row["label"] == source["label"] and row["value"] == source["value"]
                and isinstance(row["value"], bool) == isinstance(source["value"], bool)):
            found.append({"cell": row["cell"], "source": source["source"], "value": row["value"],
                          "left": pair[0]["cell"], "right": pair[1]["cell"]})
    return sorted(found, key=lambda item: item["cell"])


def audit(db):
    return {"a": audit_breaks(db), "b": run(db, AUDIT["b"]), "c": run(db, AUDIT["c"]), "d": audit_copies(db)}


def search_terms(text):
    terms = re.findall(r"[^\W_]+", text)
    if not terms:
        raise ValueError("Search text must contain at least one word")
    return " AND ".join('"' + term + '"' for term in terms)


def find_cell(db, text, limit=10):
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    params = {"term": text.strip().casefold(), "limit": limit}
    exact = run(db, FIND_EXACT, params)
    if exact:
        return exact
    return run(db, FIND_CELL, {"search": search_terms(text), "limit": limit})


def summary(db):
    sheets = run(db, SHEETS)
    return {**counts(db), "formulas": sum(sheet["formulas"] for sheet in sheets), "sheets": sheets}


def get_cell(db, cell):
    rows = run(db, GET_CELL, {"id": cell})
    if not rows:
        raise ValueError(f"Cell not found: {cell}")
    return rows[0]


def page(items, limit, offset):
    if offset < 0 or limit < 1:
        raise ValueError("offset must be non-negative and limit must be positive")
    end = offset + limit
    return {"cells": items[offset:end], "truncated": len(items) > end,
            "next_offset": end if len(items) > end else None}


def direct(db, cell, *, downstream, limit, offset):
    get_cell(db, cell)
    cells = [row["cell"] for row in run(db, DEPENDENTS if downstream else PRECEDENTS, {"id": cell})]
    return {"cell": cell, "count": len(cells), **page(cells, limit, offset)}


def trace_page(db, cell, *, downstream, sheet, limit, offset):
    result = trace(db, cell, downstream=downstream)
    rows = result["cells"]
    by_sheet = Counter(row["sheet"] for row in rows)
    cells = [row["cell"] for row in rows if sheet is None or row["sheet"] == sheet]
    return {"cell": cell, "direction": result["direction"], "count": len(rows),
            "count_in_sheet": len(cells) if sheet is not None else None,
            "by_sheet": dict(sorted(by_sheet.items())), **page(cells, limit, offset)}


def reference_path(db, start, end):
    rows = run(db, PATH, {"a": start, "b": end})
    return rows[0]["path"] if rows else None


def shortest_path(db, start, end):
    get_cell(db, start)
    get_cell(db, end)
    upstream = reference_path(db, start, end)
    if upstream:
        return {"direction": "upstream", "path": upstream}
    downstream = reference_path(db, end, start)
    if downstream:
        return {"direction": "downstream", "path": downstream[::-1]}
    return {"direction": None, "path": None}


def reaches(db, input_cell, target_cell):
    get_cell(db, input_cell)
    get_cell(db, target_cell)
    return {"reaches": bool(reference_path(db, target_cell, input_cell))}


def audit_report(db):
    # Formulas whose references were not all read: the findings and the cycle check say nothing about them.
    return {"findings": audit(db), "cycle": cycle(db), "not_checked": run(db, NOT_CHECKED)}
