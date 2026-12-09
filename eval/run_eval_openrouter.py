"""Second-vendor run of the CellTrace evaluation through OpenRouter (zero-data-retention route only).

Same questions, prompts and grading as run_eval.py. Condition C gets the same ten read-only tools as
tools/mcp_server_v2.py, called in-process (OpenAI-style function calling) instead of over MCP.

Usage: python3 run_eval_openrouter.py --spike <dir with queries.py> --out <new dir> --model openai/gpt-6.2-sol
         [--questions q.json --parsed p.json --values v.json --formulas f.json --db store.rl --names-note "..."]
         [--runs 3] [--conds C,A,B] [--max-usd 8] [--min-room 10]
The key is read from the OPENROUTER_API_KEY environment variable and never printed or stored.
"""
import argparse, importlib.util, json, sys, time, urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
API = "https://openrouter.ai/api/v1"
PROVIDER = {"only": ["azure"], "allow_fallbacks": False, "zdr": True, "data_collection": "deny"}
UA, TITLE = "workbooktrace-eval/0.1", "workbooktrace-eval"


def load_run_eval():
    spec = importlib.util.spec_from_file_location("run_eval", HERE / "run_eval.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def key():
    import os
    k = os.environ.get("OPENROUTER_API_KEY", "")
    if not k:
        sys.exit("Set OPENROUTER_API_KEY to run the second-vendor evaluation.")
    return k


def req(path, k, body=None, timeout=900):
    h = {"Authorization": "Bearer " + k, "Content-Type": "application/json", "User-Agent": UA, "X-Title": TITLE}
    r = urllib.request.Request(API + path, data=None if body is None else json.dumps(body).encode(),
                               method="GET" if body is None else "POST", headers=h)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


class Tools:
    """Same Cypher and shapes as tools/mcp_server_v2.py."""
    PRE = "MATCH (c:Cell {id: $id})-[:REFERENCES]->(t:Cell) RETURN t.id AS cell ORDER BY cell"
    DEP = "MATCH (c:Cell {id: $id})<-[:REFERENCES]-(t:Cell) RETURN t.id AS cell ORDER BY cell"
    GET = ("MATCH (c:Cell {id: $id}) RETURN c.id AS cell, c.sheet AS sheet, c.label AS label, "
           "c.value AS value, c.formula AS formula, c.is_input AS is_input, c.trace_issues AS trace_issues")
    PATH = ("MATCH (a:Cell {id: $a}), (b:Cell {id: $b}) "
            "MATCH p=shortestPath((a)-[:REFERENCES*1..]->(b)) RETURN [n IN nodes(p) | n.id] AS path")
    SHEETS = ("MATCH (c:Cell) RETURN c.sheet AS sheet, count(c) AS cells, "
              "sum(CASE WHEN c.is_formula THEN 1 ELSE 0 END) AS formulas ORDER BY sheet")

    def __init__(self, db, qdir):
        sys.path.insert(0, str(qdir))
        import queries, relate
        self.q, self.relate, self.db = queries, relate, str(db)

    def run(self, cy, p=None):
        with self.relate.connect(self.db, read_only=True) as db:
            return db.execute(cy, p or {}).data()

    def reach(self, cell, down, sheet, limit):
        with self.relate.connect(self.db, read_only=True) as db:
            res = self.q.trace(db, cell, downstream=down)
        cells = [r["cell"] for r in res["cells"]]
        by = Counter(c.split("!")[0] for c in cells)
        picked = [c for c in cells if sheet is None or c.split("!")[0] == sheet]
        limit = max(1, min(int(limit or 30), 200))
        return {"cell": cell, "direction": "downstream" if down else "upstream", "count": len(cells),
                "count_in_sheet": len(picked) if sheet else None, "by_sheet": dict(sorted(by.items())),
                "cells": picked[:limit], "truncated": len(picked) > limit}

    def call(self, name, a):
        if name == "workbook_summary":
            return {"sheets": self.run(self.SHEETS)}
        if name == "get_cell":
            r = self.run(self.GET, {"id": a["cell"]}); return r[0] if r else {"cell": a["cell"], "error": "not found"}
        if name == "precedents":
            c = [r["cell"] for r in self.run(self.PRE, {"id": a["cell"]})]; return {"cell": a["cell"], "count": len(c), "cells": c}
        if name == "dependents":
            c = [r["cell"] for r in self.run(self.DEP, {"id": a["cell"]})]; return {"cell": a["cell"], "count": len(c), "cells": c}
        if name == "trace_upstream":
            return self.reach(a["cell"], False, a.get("sheet"), a.get("limit", 30))
        if name == "impact":
            return self.reach(a["cell"], True, a.get("sheet"), a.get("limit", 30))
        if name == "shortest_path":
            up = self.run(self.PATH, {"a": a["from_cell"], "b": a["to_cell"]})
            if up: return {"direction": "upstream", "path": up[0]["path"]}
            dn = self.run(self.PATH, {"a": a["to_cell"], "b": a["from_cell"]})
            if dn: return {"direction": "downstream", "path": list(reversed(dn[0]["path"]))}
            return {"direction": None, "path": None}
        if name == "reaches":
            return {"reaches": bool(self.run(self.PATH, {"a": a["target_cell"], "b": a["input_cell"]}))}
        if name == "audit":
            with self.relate.connect(self.db, read_only=True) as db:
                return {"findings": self.q.audit(db), "cycle": self.q.cycle(db)}
        if name == "find_cell":
            with self.relate.connect(self.db, read_only=True) as db:
                return {"cells": self.q.find_cell(db, a["text"], max(1, min(int(a.get("limit", 5)), 20)))}
        return {"error": f"unknown tool {name}"}


def fn(name, desc, props=None, req_=None):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": req_ or []}}}


CELL = {"cell": {"type": "string", "description": "Sheet!A1"}}
TOOLS = [
    fn("workbook_summary", "Sheets with their cell and formula counts."),
    fn("get_cell", "Value, formula, row label and trace issues of one cell (Sheet!A1).", CELL, ["cell"]),
    fn("precedents", "Cells that the formula in Sheet!A1 references directly (one hop).", CELL, ["cell"]),
    fn("dependents", "Cells whose formulas reference Sheet!A1 directly (one hop).", CELL, ["cell"]),
    fn("trace_upstream", "All cells that Sheet!A1 depends on, directly or indirectly: total count, per-sheet counts, and the first `limit` cells (optionally only those on `sheet`).",
       {**CELL, "sheet": {"type": "string"}, "limit": {"type": "integer"}}, ["cell"]),
    fn("impact", "All cells that depend on Sheet!A1, directly or indirectly: total count, per-sheet counts, and the first `limit` cells (optionally only those on `sheet`).",
       {**CELL, "sheet": {"type": "string"}, "limit": {"type": "integer"}}, ["cell"]),
    fn("shortest_path", "Shortest reference path. Upstream: from a formula cell to a cell it depends on. If none exists that way, tries the other way and reports it as downstream (input -> dependent).",
       {"from_cell": {"type": "string"}, "to_cell": {"type": "string"}}, ["from_cell", "to_cell"]),
    fn("reaches", "Does a change to input_cell reach target_cell through references?",
       {"input_cell": {"type": "string"}, "target_cell": {"type": "string"}}, ["input_cell", "target_cell"]),
    fn("audit", "Formula-shape outliers, numeric literals inside formulas, unused inputs, values copied instead of referenced, and whether a circular reference exists."),
    fn("find_cell", "Find cells by the words in their row heading, e.g. 'FX rate EUR'.",
       {"text": {"type": "string"}, "limit": {"type": "integer"}}, ["text"]),
]


def chat(k, model, messages, tools=None):
    body = {"model": model, "messages": messages, "provider": PROVIDER, "usage": {"include": True}, "max_tokens": 16000}
    if tools:
        body["tools"] = tools
    return req("/chat/completions", k, body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spike", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", default="openai/gpt-6.2-sol")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--conds", default="C,A,B")
    ap.add_argument("--questions", type=Path); ap.add_argument("--parsed", type=Path)
    ap.add_argument("--values", type=Path); ap.add_argument("--formulas", type=Path)
    ap.add_argument("--db", type=Path)
    ap.add_argument("--names-note", default="Named range FX_Rate = Assumptions!B2, Sales_Growth = Assumptions!B3.")
    ap.add_argument("--max-usd", type=float, default=8.0)
    ap.add_argument("--min-room", type=float, default=10.0)
    ap.add_argument("--max-turns", type=int, default=40)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=False)
    E = load_run_eval()
    parsed = json.loads((a.parsed or a.spike / "parsed_plan.json").read_text())
    values = json.loads((a.values or a.spike / "evaluation_values_only.json").read_text())
    up = E.adjacency(parsed)
    if a.questions:
        qs = json.loads(a.questions.read_text()); qs = qs["questions"] if isinstance(qs, dict) else qs
        assert sum(E.grade_typed({q["id"]: q["gold"] for q in qs}, qs, up).values()) == len(qs)
        qtext = "\n".join(f"{q['id']}: {q['prompt']}" for q in qs)
        grader = lambda ans: E.grade_typed(ans, qs, up)
    else:
        qs = None
        qtext = "\n".join(f"{q}: {t}" for q, t in E.QUESTIONS)
        grader = lambda ans: E.grade(ans, up)
    formulas = json.loads(a.formulas.read_text()) if a.formulas else [
        {"cell": c["id"], "value": c["value"], "formula": c["formula"]} for c in parsed["cells"] if not c.get("is_blank")]
    names = [t["function"]["name"] for t in TOOLS]
    prompts = {
        "A": f"Below is a spreadsheet workbook read as cell values only (formulas are not included).\n\nWORKBOOK (sheet -> cell -> value):\n{json.dumps(values, ensure_ascii=False)}\n\n{E.INSTR}\n\nQUESTIONS:\n{qtext}",
        "B": f"Below is every non-empty cell of a spreadsheet workbook with its value and its formula (null when the cell is a typed value). {a.names_note}\n\nCELLS:\n{json.dumps(formulas, ensure_ascii=False)}\n\n{E.INSTR}\n\nQUESTIONS:\n{qtext}",
        "C": f"You have read-only tools that query a dependency graph of a spreadsheet workbook ({', '.join(names)}). The workbook text is not given; use the tools.\n\n{E.INSTR}\n\nQUESTIONS:\n{qtext}",
    }
    k = key()
    info = req("/key", k).get("data", {})
    room = info.get("limit_remaining")
    print(f"key room={room} usage={info.get('usage')} limit={info.get('limit')}", flush=True)
    if room is not None and room < a.min_room:
        print("STOP: key room below --min-room"); sys.exit(2)
    tools = Tools(a.db or a.spike / "plan.rl", a.spike)
    spent, rows = 0.0, []
    for cond in a.conds.split(","):
        for run in range(1, a.runs + 1):
            if spent >= a.max_usd:
                print(f"STOP: spent {spent:.3f} >= max {a.max_usd}"); break
            t0, cost, turns, providers, log = time.time(), 0.0, 0, set(), []
            msgs = [{"role": "user", "content": prompts[cond]}]
            text, err = "", None
            try:
                while True:
                    turns += 1
                    r = chat(k, a.model, msgs, TOOLS if cond == "C" else None)
                    cost += float((r.get("usage") or {}).get("cost") or 0); providers.add(r.get("provider"))
                    m = r["choices"][0]["message"]
                    calls = m.get("tool_calls") or []
                    if cond != "C" or not calls or turns >= a.max_turns:
                        text = m.get("content") or ""; break
                    msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
                    for c in calls:
                        try:
                            args = json.loads(c["function"].get("arguments") or "{}")
                            out = tools.call(c["function"]["name"], args)
                        except Exception as e:  # tool errors go back to the model, as MCP would
                            out = {"error": f"{type(e).__name__}: {e}"}
                        log.append({"tool": c["function"]["name"], "args": c["function"].get("arguments")})
                        msgs.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(out, ensure_ascii=False)[:60000]})
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
            spent += cost
            ans = E.extract_json(text); g = grader(ans)
            groups = {}
            if qs:
                for q in qs:
                    gn = q.get("group", "all"); groups.setdefault(gn, [0, 0]); groups[gn][1] += 1; groups[gn][0] += int(g.get(q["id"], False))
            row = {"cond": cond, "run": run, "correct": sum(g.values()), "of": len(g), "by_group": groups, "per_q": g,
                   "secs": round(time.time() - t0, 1), "turns": turns, "cost_usd": round(cost, 5),
                   "providers": sorted(p for p in providers if p), "error": err}
            (a.out / f"{cond}_run{run}_raw.json").write_text(json.dumps({"answers": ans, "grade": g, "tool_log": log, "error": err}, ensure_ascii=False, indent=1))
            rows.append(row)
            print(f"{cond} run{run}: {row['correct']}/{row['of']} groups={groups} secs={row['secs']} turns={turns} cost={row['cost_usd']} providers={row['providers']} err={err}", flush=True)
    (a.out / "summary.json").write_text(json.dumps({"model": a.model, "provider": PROVIDER, "spent_usd": round(spent, 4), "results": rows}, ensure_ascii=False, indent=1))
    print(f"spent={spent:.4f}")


if __name__ == "__main__":
    main()
