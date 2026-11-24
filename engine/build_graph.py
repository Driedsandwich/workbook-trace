"""Load and reopen a single-file Relate graph, then optionally export it."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import relate

from parse_workbook import ROOT, parse, write_json

CREATE_SHEETS = "UNWIND $rows AS r CREATE (:Sheet {name: r.name})"
CREATE_CELLS = """
UNWIND $rows AS r
CREATE (:Cell {id: r.id, sheet: r.sheet, ref: r.ref, row: r.row, col: r.col,
  formula: r.formula, value: r.value, is_formula: r.is_formula, is_input: r.is_input,
  label: r.label, period: r.period, formula_shape: r.formula_shape, literals: r.literals,
  trace_issues: r.trace_issues, direct_ref: r.direct_ref, is_blank: r.is_blank})
""".strip()
CREATE_NAMES = """
UNWIND $rows AS r
CREATE (:NamedRange {id: r.id, name: r.name, scope: r.scope,
  definition: r.definition, issues: r.issues})
""".strip()
CREATE_CONTAINS = """
UNWIND $rows AS r MATCH (s:Sheet {name: r.from}), (c:Cell {id: r.to})
CREATE (s)-[:CONTAINS]->(c)
""".strip()
CREATE_REFERENCES = """
UNWIND $rows AS r MATCH (a:Cell {id: r.from}), (b:Cell {id: r.to})
CREATE (a)-[:REFERENCES]->(b)
""".strip()
CREATE_RESOLVES = """
UNWIND $rows AS r MATCH (n:NamedRange {id: r.from}), (c:Cell {id: r.to})
CREATE (n)-[:RESOLVES_TO]->(c)
""".strip()
CREATE_USES = """
UNWIND $rows AS r MATCH (c:Cell {id: r.from}), (n:NamedRange {id: r.to})
CREATE (c)-[:USES_NAME]->(n)
""".strip()
FULLTEXT_INDEX = "CREATE FULLTEXT INDEX cell_labels FOR (c:Cell) ON EACH [c.label]"

LOAD = {
    "sheets": CREATE_SHEETS, "cells": CREATE_CELLS, "names": CREATE_NAMES,
    "contains": CREATE_CONTAINS, "references": CREATE_REFERENCES,
    "resolves": CREATE_RESOLVES, "uses": CREATE_USES,
}
EXPORT = {
    "sheets": "MATCH (s:Sheet) RETURN properties(s) AS item ORDER BY id(s)",
    "cells": "MATCH (c:Cell) RETURN properties(c) AS item ORDER BY id(c)",
    "names": "MATCH (n:NamedRange) RETURN properties(n) AS item ORDER BY id(n)",
    "contains": "MATCH (s:Sheet)-[r:CONTAINS]->(c:Cell) RETURN {from: s.name, to: c.id} AS item ORDER BY id(r)",
    "references": "MATCH (a:Cell)-[r:REFERENCES]->(b:Cell) RETURN {from: a.id, to: b.id} AS item ORDER BY id(r)",
    "resolves": "MATCH (n:NamedRange)-[r:RESOLVES_TO]->(c:Cell) RETURN {from: n.id, to: c.id} AS item ORDER BY id(r)",
    "uses": "MATCH (c:Cell)-[r:USES_NAME]->(n:NamedRange) RETURN {from: c.id, to: n.id} AS item ORDER BY id(r)",
}
COUNTS = {
    "nodes": "MATCH (n) RETURN count(n) AS count",
    "relationships": "MATCH ()-[r]->() RETURN count(r) AS count",
    "node_labels": "MATCH (n) UNWIND labels(n) AS kind RETURN kind, count(*) AS count ORDER BY kind",
    "relationship_types": "MATCH ()-[r]->() RETURN type(r) AS kind, count(*) AS count ORDER BY kind",
}
NODE_GROUPS = {"sheets": "Sheet", "cells": "Cell", "names": "NamedRange"}
REL_GROUPS = {"contains": "CONTAINS", "references": "REFERENCES", "resolves": "RESOLVES_TO", "uses": "USES_NAME"}


def graph_rows(parsed):
    return {
        "sheets": [{"name": name} for name in parsed["sheets"]],
        "cells": parsed["cells"],
        "names": [{key: value for key, value in name.items() if key != "targets"} for name in parsed["named_ranges"]],
        "contains": [{"from": cell["sheet"], "to": cell["id"]} for cell in parsed["cells"]],
        "references": parsed["references"],
        "resolves": [{"from": name["id"], "to": target} for name in parsed["named_ranges"] for target in name["targets"]],
        "uses": parsed["uses_names"],
    }


def load(db, rows):
    for group, cypher in LOAD.items():
        entries = rows[group]
        for offset in range(0, len(entries), 1000):
            db.execute(cypher, {"rows": entries[offset:offset + 1000]}).consume()


def counts(db):
    return {
        "nodes": db.execute(COUNTS["nodes"]).single()["count"],
        "relationships": db.execute(COUNTS["relationships"]).single()["count"],
        **{
            key: {row["kind"]: row["count"] for row in db.execute(COUNTS[key])}
            for key in ("node_labels", "relationship_types")
        },
    }


def export_graph(db):
    return {key: [row["item"] for row in db.execute(cypher).data()] for key, cypher in EXPORT.items()}


def check_counts(actual, rows):
    for result_key, groups in (("node_labels", NODE_GROUPS), ("relationship_types", REL_GROUPS)):
        expected = {label: len(rows[group]) for group, label in groups.items() if rows[group]}
        if expected != actual[result_key]:
            raise RuntimeError(f"{result_key}: expected {expected}, got {actual[result_key]}")
    if actual["nodes"] != sum(actual["node_labels"].values()) or actual["relationships"] != sum(actual["relationship_types"].values()):
        raise RuntimeError(f"Unexpected graph totals: {actual}")


def build(parsed, path, *, replace=False, export_path=None):
    path = Path(path)
    if path.suffix != ".rl":
        raise ValueError("database filename must end in .rl")
    if path.exists() and not replace:
        raise FileExistsError(f"{path} already exists (use --replace to rebuild it)")
    rows = graph_rows(parsed)
    with TemporaryDirectory(prefix=".relate-build-", dir=path.parent) as stage:
        staging = Path(stage) / path.name
        with relate.connect(str(staging)) as db:
            load(db, rows)
            before = counts(db)
            check_counts(before, rows)
            db.execute(FULLTEXT_INDEX).consume()
        with relate.connect(str(staging), read_only=True) as db:
            after = counts(db)
            if after != before:
                raise RuntimeError(f"Counts changed after reopening: {before} -> {after}")
        if replace:
            os.replace(staging, path)
        else:
            os.link(staging, path)
    with relate.connect(str(path), read_only=True) as db:
        published = counts(db)
        if published != before:
            raise RuntimeError(f"Counts changed at final path: {before} -> {published}")
        if export_path is not None:
            write_json(export_path, {"graph": export_graph(db), "load_cypher": LOAD, "counts_cypher": COUNTS})
    return {"before_close": before, "after_reopen": published, "same_counts": before == published,
            "database_bytes": path.stat().st_size, "coverage": parsed["coverage"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path, nargs="?", default=ROOT / "sample_plan.xlsx")
    parser.add_argument("--db", type=Path, default=ROOT / "plan.rl")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--export", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--input-sheet", action="append", help="Sheet with labelled scalar inputs. Repeat as needed.")
    args = parser.parse_args()
    report = build(parse(args.workbook, args.input_sheet or ("Assumptions",)), args.db,
                   replace=args.replace, export_path=args.export)
    if args.report:
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False))
