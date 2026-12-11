"""Verify the installed CLI, a reopened Relate store, MCP stdio and the browser's WASM queries."""

import asyncio
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from mcp.client import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import CallToolResult
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
import relate

from export_benchmark import load_benchmark
from workbooktrace.build_graph import check_counts, graph_rows, load
from workbooktrace.parse_workbook import parse
from workbooktrace.queries import cycle, find_cell, run

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "engine/sample_plan.xlsx"
STORE = ROOT / "data/sample_plan.rl"
PROFIT = "Summary!N4"
FX = "Assumptions!B2"
EXPECTED = json.loads((ROOT / "web/verification/sample_expected.json").read_text(encoding="utf-8"))
TRUTH = json.loads((ROOT / "engine/planted_errors.json").read_text(encoding="utf-8"))
CALLS = {
    "workbook_summary": {},
    "get_cell": {"cell": FX},
    "precedents": {"cell": PROFIT},
    "dependents": {"cell": FX, "limit": 2},
    "trace_upstream": {"cell": PROFIT, "sheet": "Assumptions", "limit": 2},
    "impact": {"cell": FX},
    "shortest_path": {"from_cell": PROFIT, "to_cell": FX},
    "reaches": {"input_cell": FX, "target_cell": PROFIT},
    "audit": {},
    "find_cell": {"text": "FX rate"},
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def cli(*args, expected_rc=0):
    process = subprocess.run([sys.executable, "-m", "workbooktrace", *map(str, args)],
                             cwd=ROOT, capture_output=True, text=True, timeout=60)
    result = json.loads(process.stdout)
    require(process.returncode == expected_rc, f"Unexpected CLI result: {result} {process.stderr}")
    return result


def check_trace(result, key):
    expected = EXPECTED[key]
    source = {name: result["source"][name] for name in expected["source"]}
    rows = [{name: value for name, value in row.items() if name != "sheet"} for row in result["cells"]]
    require(source == expected["source"] and rows == expected["cells"] and result["count"] == len(rows),
            f"{key} cells or paths differ from the sample fixture")


def check_zip_metadata(path):
    with ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read("docProps/core.xml"))
    require(all(not field.text for field in root if field.tag.endswith(("creator", "lastModifiedBy"))),
            f"Workbook creator metadata present in {path.name}")


async def verify_mcp(store, summary):
    parameters = StdioServerParameters(command=sys.executable, cwd=ROOT,
                                       args=["-B", "-m", "workbooktrace.mcp_server", "--db", str(store)])
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=20) as client:
            initialized = await client.initialize()
            require(initialized.server_info.name == "workbooktrace", "Unexpected MCP server name")
            tools = (await client.list_tools()).tools
            require({tool.name for tool in tools} == set(CALLS), "Unexpected MCP tool set")
            for tool in tools:
                require(tool.annotations and tool.annotations.read_only_hint, f"{tool.name} must be read-only")
            answers = {}
            for name, args in CALLS.items():
                result = await client.call_tool(name, arguments=args)
                require(not result.is_error and isinstance(result.structured_content, dict), f"MCP {name} failed")
                answers[name] = result.structured_content

            first = answers["trace_upstream"]
            more = await client.call_tool("trace_upstream", {**CALLS["trace_upstream"], "offset": first["next_offset"]})
            require(not more.is_error, "MCP next page failed")
            require(more.structured_content["cells"] == ["Assumptions!B4", "Assumptions!B5"], "MCP page order")
    require(answers["workbook_summary"] == summary, "MCP workbook_summary count mismatch")
    require(answers["get_cell"]["value"] == 150, "MCP get_cell value mismatch")
    require(answers["precedents"]["count"] == 12, "MCP precedents count mismatch")
    require(answers["dependents"]["count"] == 11 and answers["dependents"]["next_offset"] == 2,
            "MCP dependents count or page mismatch")
    require(first["count"] == 151 and first["count_in_sheet"] == first["by_sheet"]["Assumptions"] == 7
            and first["cells"] == ["Assumptions!B2", "Assumptions!B3"]
            and first["truncated"] and first["next_offset"] == 2, "MCP upstream page mismatch")
    require(answers["impact"]["count"] == 46 and answers["impact"]["next_offset"] == 30, "MCP impact mismatch")
    require(answers["shortest_path"] == cli("--db", store, "path", PROFIT, FX), "MCP shortest_path mismatch")
    require(answers["reaches"] == {"reaches": True}, "MCP reaches mismatch")
    require(answers["audit"] == cli("--db", store, "audit"), "MCP audit mismatch")
    require(answers["find_cell"]["cells"][0]["cell"] == FX, "MCP find_cell mismatch")
    print(f"MCP {initialized.protocol_version}: {', '.join(CALLS)}; continuation and read-only annotations pass", flush=True)


def verify_parser_and_cycles(path):
    workbook = Workbook()
    raw = workbook.active
    raw.title = "Raw Data"
    raw["A1"] = 4
    raw["B1"] = 6
    calc = workbook.create_sheet("Calc")
    calc.defined_names.add(DefinedName("Scoped", attr_text="'Raw Data'!$A$1:$A$2"))
    for ref, formula in {
        "A1": "=SUM(Scoped)",
        "A2": "=INDIRECT(\"'Raw Data'!B1\")",
        "A3": "=B3",
        "B3": "=A3",
    }.items():
        calc[ref] = formula
    workbook.save(path)
    workbook.close()
    parsed = parse(path)
    require(parsed["coverage"]["untraceable"] == [
        {"cell": "Calc!A2", "reasons": ["dynamic reference: INDIRECT"]},
    ], "Unsupported reference was missed")
    require({edge["to"] for edge in parsed["references"] if edge["from"] == "Calc!A1"}
            == {"Raw Data!A1", "Raw Data!A2"}, "Scoped named range did not expand")
    require([cell["id"] for cell in parsed["cells"] if cell["is_blank"]] == ["Raw Data!A2"],
            "Referenced blank was omitted")
    with relate.connect(":memory:") as db:
        load(db, graph_rows(parsed))
        require(cycle(db)["path"] in [["Calc!A3", "Calc!B3", "Calc!A3"], ["Calc!B3", "Calc!A3", "Calc!B3"]],
                "Two-cell circular reference was missed")
        run(db, "MATCH ()-[r:REFERENCES]->() DELETE r")
        run(db, "MATCH (c:Cell {id:'Calc!A3'}) CREATE (c)-[:REFERENCES]->(c)")
        require(cycle(db)["path"] == ["Calc!A3", "Calc!A3"], "Self reference was missed")
    print("Parser and audit fixture: scoped range, blank reference, INDIRECT, cycle and self-loop pass", flush=True)


def verify_quirks(path):
    with relate.connect(str(path)) as db:
        run(db, "CREATE (a:Cell {id:'A', label:'FX rate', absent:null})-[:REFERENCES]->(b:Cell {id:'B', label:'FX conversion'})")
        run(db, "CREATE (:Cell {id:'C', label:'Reserve rate'})")
        props = run(db, "MATCH (c:Cell {id:'A'}) RETURN properties(c) AS props")[0]["props"]
        print(f"Quirk probe: properties() {'keeps' if 'absent' in props else 'omits'} null properties")
        run(db, "CREATE FULLTEXT INDEX cell_labels FOR (c:Cell) ON EACH [c.label]")
        query = ("CALL db.index.fulltext.queryNodes('cell_labels', $search) YIELD node "
                 "RETURN node.id AS cell ORDER BY cell")
        hits = [item["cell"] for item in run(db, query, {"search": "FX rate"})]
        and_hits = [item["cell"] for item in find_cell(db, "FX rate")]
        print(f"Quirk probe: bare full-text terms match {hits}; AND-joined terms match {and_hits}")

        variable_bound = "MATCH p=(:Cell {id:'A'})-[:REFERENCES*1..$max]->(:Cell {id:'B'}) RETURN length(p) AS hops"
        try:
            run(db, variable_bound, {"max": 2})
            print("Quirk probe: parameterized traversal bound accepted")
        except relate.RelateError as error:
            print(f"Quirk probe: parameterized traversal bound rejected ({type(error).__name__}: {error})")

        try:
            with relate.connect(str(path)):
                print("Quirk probe: second writer opened")
        except relate.RelateError as error:
            print(f"Quirk probe: second writer rejected ({type(error).__name__}: {str(error).split(':')[0]})")
    result = CallToolResult.model_validate({"content": [], "structuredContent": {"ok": True}, "isError": True})
    require(result.structured_content == {"ok": True} and result.is_error, "MCP result aliases failed")
    print("Quirk probe: MCP structuredContent and isError aliases decode through the pinned SDK", flush=True)


def verify_cli(store, rows):
    summary = cli("--db", store, "summary")
    check_counts(summary, rows)
    require(summary["formulas"] == 146, "Formula count mismatch")
    require(cli("summary") == summary, "Committed store differs from reopened build")
    print(f"CLI summary: fresh process reopened {summary['nodes']} nodes, {summary['relationships']} relationships; "
          "parser and committed-store counts match", flush=True)
    check_trace(cli("--db", store, "upstream", PROFIT), "Q1")
    check_trace(cli("--db", store, "impact", FX), "Q2")
    path = cli("--db", store, "path", PROFIT, FX)
    expected_path = next(row["path"] for row in EXPECTED["Q1"]["cells"] if row["cell"] == FX)
    require(path == {"direction": "upstream", "path": expected_path}, "CLI path mismatch")
    require(cli("--db", store, "path", FX, PROFIT)["path"] == expected_path[::-1], "CLI reverse path mismatch")
    no_path = cli("--db", store, "path", "Assumptions!B9", PROFIT)
    require(no_path == {"direction": None, "path": None}, "CLI disconnected path mismatch")
    require(cli("--db", store, "reaches", FX, PROFIT) == {"reaches": True}, "CLI reaches mismatch")
    require(cli("--db", store, "reaches", "Assumptions!B9", PROFIT) == {"reaches": False}, "CLI false reach mismatch")
    audit = cli("--db", store, "audit")
    findings = {(kind, row["cell"]) for kind, items in audit["findings"].items() for row in items}
    require(findings == {(item["kind"], f"{item['sheet']}!{item['ref']}") for item in TRUTH}
            and not audit["cycle"]["has_cycle"], "CLI audit mismatch")
    for term in ("FX rate", "assumptions!b2", "FX_Rate"):
        require([hit["cell"] for hit in cli("--db", store, "find", term)["cells"]] == [FX], "CLI find mismatch")
    require("error" in cli("--db", store, "upstream", "Summary!Z99", expected_rc=1), "CLI missing cell must fail")
    require("error" in cli("find", expected_rc=2), "CLI syntax errors must return JSON")
    print("CLI upstream, impact, path in both directions, reaches, audit, find and JSON errors pass", flush=True)
    return summary


def main():
    js = json.loads((ROOT / "web/vendor/relate/package.json").read_text(encoding="utf-8"))["version"]
    print(f"Relate: Python {version('relate-db')}, WASM {js}", flush=True)
    require(version("relate-db") == js, "Python and WASM Relate versions differ")
    check_zip_metadata(SAMPLE)
    check_zip_metadata(ROOT / "web/sample_plan.xlsx")
    require(SAMPLE.read_bytes() == (ROOT / "web/sample_plan.xlsx").read_bytes(), "Browser sample workbook differs")
    parsed = parse(SAMPLE)
    with TemporaryDirectory(prefix=".verify-", dir=ROOT) as folder:
        store = Path(folder) / "sample.rl"
        export = Path(folder) / "sample.json"
        built = cli("build", SAMPLE, store, "--export", export)
        rows = graph_rows(parsed)
        check_counts(built["graph"], rows)
        require(built["coverage"] == parsed["coverage"], "CLI build coverage mismatch")
        require(export.read_bytes() == (ROOT / "web/graph_export.json").read_bytes(), "Browser sample export is stale")
        print("CLI build: 146 formulas, 146 traceable; browser export and workbook metadata pass", flush=True)
        summary = verify_cli(store, rows)
        asyncio.run(verify_mcp(store, summary))
        verify_parser_and_cycles(Path(folder) / "parser.xlsx")
        verify_quirks(Path(folder) / "probe.rl")
    require(load_benchmark() == json.loads((ROOT / "web/benchmark.json").read_text(encoding="utf-8")),
            "Browser benchmark is stale")
    subprocess.run(["node", "web/verify_proto.mjs"], cwd=ROOT, check=True, timeout=60)
    print("All verification checks passed.", flush=True)


if __name__ == "__main__":
    main()
