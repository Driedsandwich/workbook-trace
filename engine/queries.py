"""Cypher for dependency traces, impact, workbook audit and cell lookup."""

import argparse
import json
from pathlib import Path
import re

import relate

from parse_workbook import ROOT, cell_id, write_json

UPSTREAM = """
MATCH (start:Cell {id: $id}), (target:Cell)
WHERE target <> start
MATCH p=shortestPath((start)-[:REFERENCES*1..]->(target))
RETURN target.id AS cell, length(p) AS hops, [n IN nodes(p) | n.id] AS path,
       target.value AS value, target.formula AS formula, target.trace_issues AS trace_issues
ORDER BY cell
""".strip()
IMPACT = """
MATCH (start:Cell {id: $id}), (target:Cell)
WHERE target <> start
MATCH p=shortestPath((start)<-[:REFERENCES*1..]-(target))
RETURN target.id AS cell, length(p) AS hops, [n IN nodes(p) | n.id] AS path,
       target.value AS value, target.formula AS formula, target.trace_issues AS trace_issues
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
MATCH (c:Cell) WHERE c.is_formula AND size(c.literals) > 0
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
CYCLE = """
MATCH p=(c:Cell)-[:REFERENCES*1..]->(c)
RETURN [n IN nodes(p) | n.id] AS path LIMIT 1
""".strip()
GET_CELL = """
MATCH (c:Cell {id: $id})
RETURN c.id AS cell, c.label AS label, c.value AS value, c.formula AS formula,
       c.is_formula AS is_formula, c.is_input AS is_input, c.trace_issues AS trace_issues
""".strip()
FIND_CELL = """
CALL db.index.fulltext.queryNodes('cell_labels', $search) YIELD node, score
RETURN node.id AS cell, node.label AS label, node.value AS value, node.formula AS formula, score
ORDER BY score DESC, cell LIMIT $limit
""".strip()


def run(db, cypher, params=None):
    return db.execute(cypher, params or {}).data()


def trace(db, cell, *, downstream=False):
    params = {"id": cell}
    source = run(db, GET_CELL, params)
    if not source:
        raise ValueError(f"Cell not found: {cell}")
    hits = run(db, IMPACT if downstream else UPSTREAM, params)
    return {"source": source[0], "direction": "downstream" if downstream else "upstream",
            "count": len(hits), "cells": hits}


def cycle(db):
    rows = run(db, CYCLE)
    return {"has_cycle": bool(rows), "path": rows[0]["path"] if rows else None}


def audit(db):
    return {kind: run(db, cypher) for kind, cypher in AUDIT.items()}


def score_audit(findings, truth):
    expected = {(item["kind"], cell_id(item["sheet"], item["ref"])) for item in truth}
    predicted = {(kind, item["cell"]) for kind, items in findings.items() for item in items}
    correct = len(expected & predicted)
    return {"found": correct, "planted": len(expected), "reported": len(predicted),
            "recall": correct / len(expected) if expected else None,
            "precision": correct / len(predicted) if predicted else None,
            "missed": sorted(expected - predicted), "extra": sorted(predicted - expected)}


def search_terms(text):
    terms = re.findall(r"[^\W_]+", text)
    if not terms:
        raise ValueError("Search text must contain at least one word")
    return " AND ".join('"' + term + '"' for term in terms)


def find_cell(db, text, limit=10):
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    return run(db, FIND_CELL, {"search": search_terms(text), "limit": limit})


def demo(db, truth):
    findings = audit(db)
    return {
        "Q1": trace(db, "Summary!N4"), "Q2": trace(db, "Assumptions!B2", downstream=True),
        "Q3": {"findings": findings, "score": score_audit(findings, truth)}, "Q4": cycle(db),
        "cypher": {"Q1": UPSTREAM, "Q2": IMPACT, "Q3": AUDIT, "Q4": CYCLE, "cell": GET_CELL},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "plan.rl")
    parser.add_argument("--output", type=Path)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("trace_upstream", "impact"):
        subs.add_parser(name).add_argument("cell", help="Sheet!A1")
    subs.add_parser("audit")
    subs.add_parser("cycle")
    find = subs.add_parser("find_cell")
    find.add_argument("text")
    find.add_argument("--limit", type=int, default=10)
    subs.add_parser("demo").add_argument("--truth", type=Path, default=ROOT / "planted_errors.json")
    args = parser.parse_args()
    try:
        with relate.connect(str(args.db), read_only=True) as db:
            if args.command in {"trace_upstream", "impact"}:
                result = trace(db, args.cell, downstream=args.command == "impact")
            elif args.command == "audit":
                result = {"findings": audit(db), "cycle": cycle(db)}
            elif args.command == "cycle":
                result = cycle(db)
            elif args.command == "find_cell":
                result = find_cell(db, args.text, args.limit)
            else:
                result = demo(db, json.loads(args.truth.read_text(encoding="utf-8")))
    except (ValueError, OSError, relate.RelateError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1
    if args.output:
        write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
