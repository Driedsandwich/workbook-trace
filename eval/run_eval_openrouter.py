"""Evaluate GPT-6.2 Sol through an OpenRouter zero-data-retention route."""

import argparse
import json
import os
import sys
import time
import urllib.request

import run_eval as E
from workbooktrace.mcp_server import WorkbookTools

API = "https://openrouter.ai/api/v1"
PROVIDER = {"only": ["azure"], "allow_fallbacks": False, "zdr": True, "data_collection": "deny"}


def key():
    k = os.environ.get("OPENROUTER_API_KEY", "")
    if not k:
        sys.exit("Set OPENROUTER_API_KEY to run the second-vendor evaluation.")
    return k


def req(path, k, body=None, timeout=900):
    h = {"Authorization": "Bearer " + k, "Content-Type": "application/json"}
    r = urllib.request.Request(API + path, data=None if body is None else json.dumps(body).encode(),
                               method="GET" if body is None else "POST", headers=h)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def fn(name, desc, props=None, req_=None):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": req_ or []}}}


CELL = {"cell": {"type": "string", "description": "Sheet!A1"}}
PAGE = {"limit": {"type": "integer"}, "offset": {"type": "integer"}}
TRACE_PAGE = {**CELL, **PAGE, "sheet": {"type": "string"}}
TOOLS = [
    fn("workbook_summary", "Sheets with their cell and formula counts."),
    fn("get_cell", "Value, formula, row label and trace issues of one cell (Sheet!A1).", CELL, ["cell"]),
    fn("precedents", "Cells that the formula in Sheet!A1 references directly (one hop). Use next_offset to continue.", {**CELL, **PAGE}, ["cell"]),
    fn("dependents", "Cells whose formulas reference Sheet!A1 directly (one hop). Use next_offset to continue.", {**CELL, **PAGE}, ["cell"]),
    fn("trace_upstream", "All cells that Sheet!A1 depends on, directly or indirectly: total count, per-sheet counts, and a page of cells, optionally on one sheet. Use next_offset to continue.",
       TRACE_PAGE, ["cell"]),
    fn("impact", "All cells that depend on Sheet!A1, directly or indirectly: total count, per-sheet counts, and a page of cells, optionally on one sheet. Use next_offset to continue.",
       TRACE_PAGE, ["cell"]),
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
    E.add_workbook_arguments(ap)
    ap.add_argument("--model", default="openai/gpt-6.2-sol")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--conds", default="C,A,B")
    ap.add_argument("--max-usd", type=float, default=8.0)
    ap.add_argument("--min-room", type=float, default=10.0)
    ap.add_argument("--max-turns", type=int, default=40)
    a = ap.parse_args()
    k = key()
    a.out.mkdir(parents=True, exist_ok=False)
    parsed, values, formulas, names_note = E.workbook_inputs(a)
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
    names = [t["function"]["name"] for t in TOOLS]
    prompts = {
        "A": f"Below is a spreadsheet workbook read as cell values only (formulas are not included).\n\nWORKBOOK (sheet -> cell -> value):\n{json.dumps(values, ensure_ascii=False)}\n\n{E.INSTR}\n\nQUESTIONS:\n{qtext}",
        "B": f"Below is every non-empty cell of a spreadsheet workbook with its value and its formula (null when the cell is a typed value). {names_note}\n\nCELLS:\n{json.dumps(formulas, ensure_ascii=False)}\n\n{E.INSTR}\n\nQUESTIONS:\n{qtext}",
        "C": f"You have read-only tools that query a dependency graph of a spreadsheet workbook ({', '.join(names)}). The workbook text is not given; use the tools.\n\n{E.INSTR}\n\nQUESTIONS:\n{qtext}",
    }
    info = req("/key", k).get("data", {})
    room = info.get("limit_remaining")
    print(f"key room={room} usage={info.get('usage')} limit={info.get('limit')}", flush=True)
    if room is not None and room < a.min_room:
        print("STOP: key room below --min-room"); sys.exit(2)
    tools = WorkbookTools(E.eval_store(a, parsed))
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
                            name = c["function"]["name"]
                            if name not in names:
                                raise ValueError(f"Unknown tool: {name}")
                            out = getattr(tools, name)(**args)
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
