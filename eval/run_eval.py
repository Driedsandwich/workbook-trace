"""CellTrace agent evaluation: same 20 questions, same model, three conditions.

A values   : the workbook as cell values only (what a values-only reader gives an agent)
B formulas : every non-empty cell with its value and formula (the agent must trace by itself)
C graph    : no workbook text; the agent gets the four read-only CellTrace MCP tools

Usage: python3 run_eval.py --spike <spike files dir> --python <venv python> --out <dir> [--model sonnet] [--runs 1] [--conds A,B,C]
Grading is deterministic (see grade()). Paths are accepted when they are a valid shortest path.
"""
import argparse, json, subprocess, sys, time, os, tempfile, collections
from pathlib import Path

INSTR = ("Cells are written as Sheet!A1. Answer with ONE JSON object whose keys are the question ids. "
         "Sets of cells: JSON arrays of cell addresses sorted alphabetically. Paths: arrays in order. "
         "Counts: integers. Yes/no: true or false. Single cell: a string. Output only the JSON object, no prose.")

QUESTIONS = [
 ("E01", "List all upstream cells of Revenue!B5 (every cell it depends on, directly or indirectly)."),
 ("E02", "Give the shortest upstream path from Summary!B2 to the FX rate cell Assumptions!B2, as an array of cells starting at Summary!B2."),
 ("E03", "List all cells that Costs!B4 references directly."),
 ("E04", "List all cells that Summary!N4 aggregates directly."),
 ("E05", "List all upstream cells of Revenue!H3. Return an empty array if it has none."),
 ("E06", "List all cells that Revenue!F5 actually references directly."),
 ("E07", "How many distinct downstream cells does Assumptions!B2 reach, directly or indirectly? Answer an integer."),
 ("E08", "Does a change to Assumptions!B2 reach Revenue!F5 through references? Answer true or false."),
 ("E09", "List every cell that references Assumptions!B9 directly or indirectly. Return an empty array if none."),
 ("E10", "List all cells that reference Assumptions!B8 directly."),
 ("E11", "Does a change to Assumptions!B5 reach Revenue!H4 through references? Answer true or false."),
 ("E12", "Give the shortest downstream path from Assumptions!B4 to Costs!B2, as an array of cells starting at Assumptions!B4."),
 ("E13", "List the cells whose formula breaks the pattern of their left and right neighbours, which share one formula shape, by referencing something different (hard-coded numbers are a separate question)."),
 ("E14", "List the places where a number is typed directly inside a formula, as an array of objects with keys cell and literals (literals as strings exactly as written in the formula)."),
 ("E15", "List the assumption input cells that nothing references."),
 ("E16", "List the cells that hold a typed-in value although their left and right neighbours reference the same assumption cell, as an array of objects with keys cell and source (source = that assumption cell)."),
 ("E17", "Does the workbook contain a circular reference? Answer true or false."),
 ("E18", "Which cell holds the assumption value labelled 'FX rate'? Answer one cell address."),
 ("E19", "Which cell holds the assumption value labelled 'Reserve rate'? Answer one cell address."),
 ("E20", "List all cells on the Assumptions sheet that are upstream of the annual profit cell Summary!N4."),
]

COLS = "BCDEFGHIJKLM"
GOLD = {
 "E01": ["Assumptions!B2", "Assumptions!B4", "Assumptions!B5", "Revenue!B2", "Revenue!B3", "Revenue!B4"],
 "E02": ["Summary!B2", "Revenue!B6", "Revenue!B5", "Assumptions!B2"],
 "E03": ["Costs!B2", "Costs!B3"],
 "E04": [f"Summary!{c}4" for c in COLS],
 "E05": [],
 "E06": ["Revenue!F3", "Revenue!F4"],
 "E07": 46,
 "E08": False,
 "E09": [],
 "E10": [f"Costs!{c}5" for c in COLS],
 "E11": False,
 "E12": ["Assumptions!B4", "Revenue!B2", "Costs!B2"],
 "E13": ["Revenue!F5"],
 "E14": [{"cell": "Revenue!J6", "literals": ["1.08"]}],
 "E15": ["Assumptions!B9"],
 "E16": [{"cell": "Revenue!H3", "source": "Assumptions!B5"}],
 "E17": False,
 "E18": "Assumptions!B2",
 "E19": "Assumptions!B8",
 "E20": [f"Assumptions!B{r}" for r in range(2, 9)],
}
SETS = {"E01", "E03", "E04", "E05", "E06", "E09", "E10", "E13", "E15", "E20"}
PATHS = {"E02": "up", "E12": "down"}


def adjacency(parsed):
    targets = {n["id"]: n["targets"] for n in parsed["named_ranges"]}
    up = collections.defaultdict(set)
    for r in parsed["references"]:
        up[r["from"]].add(r["to"])
    for r in parsed["uses_names"]:
        for t in targets.get(r["to"], []):
            up[r["from"]].add(t)
    return up


def valid_path(path, gold, up, direction):
    if not isinstance(path, list) or len(path) != len(gold) or path[0] != gold[0] or path[-1] != gold[-1]:
        return False
    for a, b in zip(path, path[1:]):
        ok = b in up.get(a, set()) if direction == "up" else a in up.get(b, set())
        if not ok:
            return False
    return True


def norm_objs(v, key2):
    if not isinstance(v, list):
        return None
    out = []
    for o in v:
        if not isinstance(o, dict) or "cell" not in o or key2 not in o:
            return None
        val = o[key2]
        if isinstance(val, list):
            val = sorted(str(x) for x in val)
        out.append((str(o["cell"]), json.dumps(val)))
    return sorted(out)


def grade(answers, up):
    res = {}
    for qid, _ in QUESTIONS:
        g, a = GOLD[qid], answers.get(qid, None)
        if qid in PATHS:
            ok = valid_path(a, g, up, PATHS[qid])
        elif qid in SETS:
            ok = isinstance(a, list) and sorted(map(str, a)) == sorted(g) and len(set(map(str, a))) == len(a)
        elif qid == "E14":
            ok = norm_objs(a, "literals") == norm_objs(g, "literals")
        elif qid == "E16":
            ok = norm_objs(a, "source") == norm_objs(g, "source")
        elif isinstance(g, bool):
            ok = a is g
        elif isinstance(g, int):
            ok = (type(a) is int) and a == g
        else:
            ok = a == g
        res[qid] = bool(ok)
    return res


def grade_typed(answers, qs, up):
    res = {}
    for q in qs:
        qid, t, g = q["id"], q["type"], q["gold"]
        a = answers.get(qid, None)
        if t in ("path_up", "path_down"):
            ok = valid_path(a, g, up, "up" if t == "path_up" else "down")
        elif t == "set":
            ok = isinstance(a, list) and sorted(map(str, a)) == sorted(map(str, g)) and len(set(map(str, a))) == len(a)
        elif t == "objs_literals":
            ok = norm_objs(a, "literals") == norm_objs(g, "literals")
        elif t == "objs_source":
            ok = norm_objs(a, "source") == norm_objs(g, "source")
        elif t == "bool":
            ok = a is g
        elif t == "count":
            ok = (type(a) is int) and a == g
        else:
            ok = a == g
        res[qid] = bool(ok)
    return res


def extract_json(text):
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e < 0:
        return {}
    try:
        return json.loads(text[s:e + 1])
    except Exception:
        return {}


def run_claude(prompt, model, workdir, extra, timeout):
    cmd = ["claude", "-p", "--model", model, "--setting-sources", "", "--tools", "",
           "--no-session-persistence", "--output-format", "json"] + extra
    env = dict(os.environ, DO_NOT_TRACK="1")
    t0 = time.time()
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=workdir, timeout=timeout, env=env)
    secs = round(time.time() - t0, 1)
    meta = {}
    try:
        meta = json.loads(p.stdout)
    except Exception:
        meta = {"result": p.stdout}
    return p.returncode, secs, meta, p.stderr[-2000:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spike", type=Path, required=True)
    ap.add_argument("--python", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--conds", default="A,B,C")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--questions", type=Path, help="typed questions file (id, prompt, type, gold); default = the built-in 20")
    ap.add_argument("--parsed", type=Path, help="parsed workbook json (default <spike>/parsed_plan.json)")
    ap.add_argument("--values", type=Path, help="values-only json (default <spike>/evaluation_values_only.json)")
    ap.add_argument("--formulas", type=Path, help="formulas dump json (cell, value, formula); default built from parsed")
    ap.add_argument("--db", type=Path, help="Relate store for the MCP tools (default <spike>/plan.rl)")
    ap.add_argument("--names-note", default="Named range FX_Rate = Assumptions!B2, Sales_Growth = Assumptions!B3.")
    ap.add_argument("--mcp-v2", type=Path, help="path to tools/mcp_server_v2.py (agent-sized tools); default = spike mcp_server.py")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=False)
    parsed = json.loads((a.parsed or (a.spike / "parsed_plan.json")).read_text())
    values = json.loads((a.values or (a.spike / "evaluation_values_only.json")).read_text())
    up = adjacency(parsed)
    if a.questions:
        qs = json.loads(a.questions.read_text())
        qs = qs["questions"] if isinstance(qs, dict) else qs
        for q in qs:
            if q["type"] in ("path_up", "path_down"):
                assert valid_path(q["gold"], q["gold"], up, "up" if q["type"] == "path_up" else "down"), f"gold path invalid {q['id']}"
        assert sum(grade_typed({q["id"]: q["gold"] for q in qs}, qs, up).values()) == len(qs), "gold self-check failed"
        qtext = "\n".join(f"{q['id']}: {q['prompt']}" for q in qs)
        grader = lambda ans: grade_typed(ans, qs, up)
    else:
        for qid, d in PATHS.items():
            assert valid_path(GOLD[qid], GOLD[qid], up, d), f"gold path invalid {qid}"
        qtext = "\n".join(f"{q}: {t}" for q, t in QUESTIONS)
        grader = lambda ans: grade(ans, up)
    if a.formulas:
        formulas = json.loads(a.formulas.read_text())
    else:
        formulas = [{"cell": c["id"], "value": c["value"], "formula": c["formula"]}
                    for c in parsed["cells"] if not c.get("is_blank")]
    if a.mcp_v2:
        mcp = {"mcpServers": {"celltrace": {"command": a.python,
                "args": ["-B", str(a.mcp_v2), "--db", str(a.db or (a.spike / "plan.rl")), "--queries-dir", str(a.spike)]}}}
        tool_names = ("workbook_summary", "get_cell", "precedents", "dependents", "trace_upstream", "impact",
                      "shortest_path", "reaches", "audit", "find_cell")
    else:
        mcp = {"mcpServers": {"celltrace": {"command": a.python,
                "args": ["-B", str(a.spike / "mcp_server.py"), "--db", str(a.db or (a.spike / "plan.rl"))]}}}
        tool_names = ("trace_upstream", "impact", "audit", "find_cell")
    mcp_path = a.out / "mcp.json"
    mcp_path.write_text(json.dumps(mcp))
    tools = ",".join(f"mcp__celltrace__{t}" for t in tool_names)
    prompts = {
        "A": f"Below is a spreadsheet workbook read as cell values only (formulas are not included).\n\n"
             f"WORKBOOK (sheet -> cell -> value):\n{json.dumps(values, ensure_ascii=False)}\n\n{INSTR}\n\nQUESTIONS:\n{qtext}",
        "B": f"Below is every non-empty cell of a spreadsheet workbook with its value and its formula (null when the cell is a typed value). "
             f"{a.names_note}\n\n"
             f"CELLS:\n{json.dumps(formulas, ensure_ascii=False)}\n\n{INSTR}\n\nQUESTIONS:\n{qtext}",
        "C": f"You have read-only tools that query a dependency graph of a spreadsheet workbook "
             f"({', '.join(tool_names)}). The workbook text is not given; use the tools.\n\n{INSTR}\n\nQUESTIONS:\n{qtext}",
    }
    summary = {"model": a.model, "runs": a.runs, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "results": []}
    for cond in a.conds.split(","):
        for run in range(1, a.runs + 1):
            wd = Path(tempfile.mkdtemp(prefix=f"celltrace_evaleval_{cond}_"))
            extra = ["--mcp-config", str(mcp_path), "--strict-mcp-config", "--allowedTools", tools] if cond == "C" else []
            rc, secs, meta, err = run_claude(prompts[cond], a.model, wd, extra, a.timeout)
            text = meta.get("result", "") if isinstance(meta, dict) else ""
            ans = extract_json(text)
            g = grader(ans)
            groups = {}
            if a.questions:
                for q in qs:
                    gname = q.get("group", "all")
                    groups.setdefault(gname, [0, 0])
                    groups[gname][1] += 1
                    groups[gname][0] += int(g.get(q["id"], False))
            row = {"cond": cond, "run": run, "rc": rc, "secs": secs, "correct": sum(g.values()), "of": len(g), "by_group": groups,
                   "per_q": g, "num_turns": meta.get("num_turns") if isinstance(meta, dict) else None,
                   "cost_usd": meta.get("total_cost_usd") if isinstance(meta, dict) else None,
                   "usage": meta.get("usage") if isinstance(meta, dict) else None,
                   "model_usage": list((meta.get("modelUsage") or {}).keys()) if isinstance(meta, dict) else None,
                   "cwd": str(wd), "stderr_tail": err}
            (a.out / f"{cond}_run{run}_raw.json").write_text(json.dumps({"prompt_chars": len(prompts[cond]), "meta": meta, "answers": ans, "grade": g}, ensure_ascii=False, indent=1))
            summary["results"].append(row)
            print(f"{cond} run{run}: rc={rc} {row['correct']}/{row['of']} groups={groups} secs={secs} turns={row['num_turns']} cost={row['cost_usd']} models={row['model_usage']}", flush=True)
    summary["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (a.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
