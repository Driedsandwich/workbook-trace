"""Check unsupported Excel syntax, cycles and Cypher paths against independent traversal."""

from collections import defaultdict, deque
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
import relate

from build_graph import graph_rows, load
from parse_workbook import ROOT, parse, write_json
from queries import cycle, trace


def edge_fixture(path):
    book = Workbook()
    raw = book.active
    raw.title = "Raw Data"
    raw.append([4, 6, 8])
    calc = book.create_sheet("Calc")
    book.defined_names.add(DefinedName("Multi", attr_text="'Raw Data'!$A$1:$A$2,'Raw Data'!$B$1"))
    book.defined_names.add(DefinedName("Shared", attr_text="'Raw Data'!$A$1"))
    calc.defined_names.add(DefinedName("Shared", attr_text="'Raw Data'!$C$1"))
    formulas = {
        "B1": "=SUM('Raw Data'!$A$2:$A$1)", "B2": "=SUM(Multi)",
        "B3": "=INDIRECT(\"'Raw Data'!A1\")", "B4": "=OFFSET('Raw Data'!A1,1,0)",
        "B5": "='[elsewhere.xlsx]Inputs'!A1+'Raw Data'!B1",
        "B6": "=C6", "C6": "=B6", "B8": "=Shared", "B9": "=SUM('Raw Data'!A:A)",
        "B10": "=SUM('Raw Data'!A1:XFD1)", "B11": "=#REF!",
    }
    for ref, formula in formulas.items():
        calc[ref] = formula
    book.save(path)
    book.close()


def check_edge_fixture(parsed):
    blocked = {item["cell"]: item["reasons"] for item in parsed["coverage"]["untraceable"]}
    expected_blocked = {
        "Calc!B3": "dynamic reference: INDIRECT", "Calc!B4": "dynamic reference: OFFSET",
        "Calc!B5": "external workbook:", "Calc!B9": "unsupported reference:",
        "Calc!B10": "range exceeds 10000 cells:", "Calc!B11": "broken reference: #REF!",
    }
    assert blocked.keys() == expected_blocked.keys()
    assert all(any(reason.startswith(prefix) for reason in blocked[cell]) for cell, prefix in expected_blocked.items())
    actual = defaultdict(set)
    for edge in parsed["references"]:
        actual[edge["from"]].add(edge["to"])
    expected = {
        "Calc!B1": {"Raw Data!A1", "Raw Data!A2"}, "Calc!B2": {"Raw Data!A1", "Raw Data!A2", "Raw Data!B1"},
        "Calc!B4": {"Raw Data!A1"}, "Calc!B5": {"Raw Data!B1"}, "Calc!B6": {"Calc!C6"},
        "Calc!C6": {"Calc!B6"}, "Calc!B8": {"Raw Data!C1"},
    }
    assert actual == expected
    assert [c["id"] for c in parsed["cells"] if c["is_blank"]] == ["Raw Data!A2"]
    assert parsed["coverage"]["formulas"] == 11 and parsed["coverage"]["traceable"] == 5
    with relate.connect(":memory:") as db:
        load(db, graph_rows(parsed))
        positive = cycle(db)
        assert positive["has_cycle"] and positive["path"] in [["Calc!B6", "Calc!C6", "Calc!B6"],
                                                              ["Calc!C6", "Calc!B6", "Calc!C6"]]
        # Check the same Cypher also detects a single-edge self reference.
        db.execute("MATCH ()-[r:REFERENCES]->() DELETE r").consume()
        db.execute("MATCH (c:Cell {id: 'Calc!B6'}) CREATE (c)-[:REFERENCES]->(c)").consume()
        self_loop = cycle(db)
        assert self_loop == {"has_cycle": True, "path": ["Calc!B6", "Calc!B6"]}
    return {"coverage": parsed["coverage"], "edges_match": True, "explicit_blank": "Raw Data!A2",
            "cycle": positive, "self_loop": self_loop}


def bfs(edges, first):
    distance, queue = {first: 0}, deque([first])
    while queue:
        current = queue.popleft()
        for target in edges[current]:
            if target not in distance:
                distance[target] = distance[current] + 1
                queue.append(target)
    del distance[first]
    return distance


def check_trace(db, parsed, start, downstream):
    edges = defaultdict(set)
    for edge in parsed["references"]:
        source, target = edge["from"], edge["to"]
        if downstream:
            source, target = target, source
        edges[source].add(target)
    expected = bfs(edges, start)
    answer = trace(db, start, downstream=downstream)
    assert len(expected) == answer["count"]
    assert expected == {item["cell"]: item["hops"] for item in answer["cells"]}
    for item in answer["cells"]:
        path = item["path"]
        assert path[0] == start and path[-1] == item["cell"] and len(path) == item["hops"] + 1
        assert all(target in edges[source] for source, target in zip(path, path[1:]))
    return {"cell": start, "count": answer["count"], "same_endpoints_and_distances_as_bfs": True, "paths_valid": True}


if __name__ == "__main__":
    parsed = parse(ROOT / "sample_plan.xlsx")
    with relate.connect(str(ROOT / "plan.rl"), read_only=True) as db:
        result = {"Q1": check_trace(db, parsed, "Summary!N4", False),
                  "Q2": check_trace(db, parsed, "Assumptions!B2", True), "sample_cycle": cycle(db)}
        assert not result["sample_cycle"]["has_cycle"]
    with TemporaryDirectory(prefix=".verify-", dir=ROOT) as scratch:
        path = Path(scratch) / "edge_fixture.xlsx"
        edge_fixture(path)
        result["parser_and_cycle_fixture"] = check_edge_fixture(parse(path))
    write_json(ROOT / "verification_results.json", result)
    print(json.dumps(result))
