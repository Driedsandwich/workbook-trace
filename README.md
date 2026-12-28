# WorkbookTrace

WorkbookTrace turns an Excel workbook into a dependency graph in Relate. Follow a reported figure back to its inputs, see what an assumption can affect, or inspect formulas that differ from their neighbors. Use the browser to inspect a workbook privately, or point a CLI or MCP client at a local Relate store and ask the same dependency questions.

![WorkbookTrace showing the annual profit formula and its five-link path to the FX rate](docs/screenshot.png)

## Use case

A finance analyst reviewing a forecast needs to explain where the annual profit figure comes from and determine which outputs to revisit before changing an exchange-rate assumption. WorkbookTrace shows which formulas connect those cells across sheets. In the sample, `Summary!N4` depends on 151 cells. The FX rate in `Assumptions!B2` can affect 46 cells. The audit also finds a month where a formula points to a different input than its neighbors.

## How it uses Relate

**Mode.** Single file. An embedded Relate Python store in one `.rl` file (`data/sample_plan.rl`) backs the CLI and local read-only MCP server. The browser runs Relate as WebAssembly and creates an in-memory graph. Both execute Cypher for dependency tracing and audit checks.

**Why this mode.** A formula can reference ranges on other sheets, and a single assumption can be referenced indirectly by hundreds of cells. Relate follows those relationships in either direction. Its shortest-path query yields the exact cell addresses in a reference chain, and the embedded store and WASM put that capability next to the workbook. The single file is committed with the repo, so the CLI and MCP tools can query it right after install with no database server to run. WASM cannot open a native `.rl` file, so the browser builds the same kind of graph in memory and the workbook never leaves the tab.

**Graph model.** A `Sheet` has a `name`. A `Cell` has an `id` such as `Summary!N4`, address, formula, saved value, row heading, period and trace issues. A `NamedRange` has a name, scope and definition. `REFERENCES` goes from a formula cell to each directly referenced cell, including the cells in a range. Named ranges retain their own relationships and contribute their resolved cells to `REFERENCES`.

```mermaid
flowchart LR
    S["Sheet · Revenue"] -->|CONTAINS| F["Cell · Revenue!M5"]
    F -->|REFERENCES| I["Cell · Assumptions!B2"]
    F -->|USES_NAME| N["NamedRange · FX_Rate"]
    N -->|RESOLVES_TO| I
```

## Setup and run

Use macOS or Linux with Python 3.11 or newer. Run these commands from the repository root. The browser, CLI and MCP server all run without an API key.

**Relate version: 1.6.0.** Python uses `relate-db==1.6.0` from PyPI (pinned in `engine/requirements.txt`). The browser uses `@relate/relate-wasm` 1.6.0, vendored in `web/vendor/relate/`. Node.js 22 or newer is needed only for `scripts/verify_all.py` and the recording script.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m workbooktrace build engine/sample_plan.xlsx data/sample_plan.rl --replace
```

The final command rebuilds the included store. You can also use the included store immediately after installation. Replace the two paths to build a store for another workbook. Add `--input-sheet Inputs` to identify labelled scalar inputs on a custom sheet. Repeat the option for multiple sheets.

```text
$ python -m workbooktrace summary
{"nodes": 223, "relationships": 503, "node_labels": {"Cell": 217, "NamedRange": 2, "Sheet": 4}, "relationship_types": {"CONTAINS": 217, "REFERENCES": 262, "RESOLVES_TO": 2, "USES_NAME": 22}, "formulas": 146, "sheets": [{"sheet": "Assumptions", "cells": 18, "formulas": 0}, {"sheet": "Costs", "cells": 65, "formulas": 48}, {"sheet": "Revenue", "cells": 78, "formulas": 59}, {"sheet": "Summary", "cells": 56, "formulas": 39}]}
$ python -m workbooktrace path 'Summary!N4' 'Assumptions!B2'
{"direction": "upstream", "path": ["Summary!N4", "Summary!M4", "Summary!M2", "Revenue!M6", "Revenue!M5", "Assumptions!B2"]}
$ python -m workbooktrace reaches 'Assumptions!B2' 'Summary!N4'
{"reaches": true}
$ python -m workbooktrace find 'Assumptions!B2'
{"cells": [{"cell": "Assumptions!B2", "label": "FX rate", "value": 150, "formula": null}]}
```

```sh
python -m workbooktrace upstream 'Summary!N4'
python -m workbooktrace impact 'Assumptions!B2'
python -m workbooktrace audit
python -m workbooktrace find 'FX rate'
```

`audit` also returns `not_checked`: formulas whose references could not all be read, for example a range of more than 10,000 cells. Those formulas are excluded from formula findings. The returned cycle, if present, uses only checked cells.

Use `python -m workbooktrace --db my_workbook.rl summary` to query a different store. The `wbtrace` entry point accepts the same commands.

### MCP

**Claude Code.** Run this from the repository root with the project's venv installed.

```sh
claude mcp add --transport stdio --scope local workbooktrace -- "$PWD/.venv/bin/python" -m workbooktrace.mcp_server --db "$PWD/data/sample_plan.rl"
```

**Claude Desktop.** In Settings → Developer → Edit Config, merge the `workbooktrace` entry into `mcpServers`, replace each `REPO` with the absolute path to the checkout, and restart the client.

```json
{
  "mcpServers": {
    "workbooktrace": {
      "command": "REPO/.venv/bin/python",
      "args": ["-m", "workbooktrace.mcp_server", "--db", "REPO/data/sample_plan.rl"]
    }
  }
}
```

Ask the agent to call `shortest_path` from `Summary!N4` to `Assumptions!B2`. Try `impact` for `Assumptions!B2` with `limit: 5`. The tools report totals and per-sheet counts for a trace, return a page of cells, and give a `next_offset` to continue. The other tools cover sheet summaries, individual cells, direct references, reachability, audit and search.

### Browser demo

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory web
```

Open the local demo at [port 8000](http://127.0.0.1:8000/). Choose **Where does Profit JPY · Annual come from?**, then click an address under **Explore all 151 cells** to see a different path. Try the FX rate and audit examples, inspect the executed Cypher, or drop in your own `.xlsx`. On another workbook, type a query such as `upstream Sheet1!D7` or `impact Sheet1!B2`. **Load large sample** opens a prebuilt 7,357-formula graph and reports the time to its first answer.

The [hosted demo](https://driedsandwich.github.io/workbook-trace/) runs the same page in the browser with nothing to install. A GitHub Actions workflow publishes `web/` to GitHub Pages on pushes to `main`.

### Verify and record

With the Python environment active and Node.js 22 or newer on the path, run:

```sh
python scripts/verify_all.py
```

This rebuilds the sample in a temporary directory, reopens it in a new process, checks counts and answers, calls the ten MCP tools over stdio, and runs the sample and large graph verification in WASM.

To record the browser demo, run the following. Playwright saves a 1920×1080 video and six screenshots in the ignored `demo-recording/` directory.

```sh
npm ci --no-audit
npx playwright install chromium
npm run record
```

## Where the data lives

The included `data/sample_plan.rl` is a single Relate file. The CLI and MCP server read it locally. Connecting an external MCP client allows that client to receive the tool results it requests.

The browser keeps your workbook and its graph in memory inside that tab and never uploads the file. The demo downloads its own static assets and sample graph exports. Closing the tab clears the in-memory graph.

## Results

Measured on 2026-11-24 on synthetic workbooks of 146, 1,448 and 7,357 formulas. Claude Sonnet via Claude Code and GPT-6.2 Sol via an OpenRouter zero-data-retention route each answered the same 20 questions per size, three times per condition.

| Condition | Correct answers, both models | Perfect runs |
| --- | ---: | ---: |
| A · Cell values only | 244/360 | 0/18 |
| B · All formulas and values pasted into the prompt | 356/360 | 14/18 |
| C · WorkbookTrace tools only | 360/360 | 18/18 |

Pasting everything and using the tools produced similar answers. They differed by at most one answer per run. The graph returned the exact reference path for traced cells, and first-run tool cost stayed about $0.05 or less as workbook size grew. On the largest workbook, first-run prompt costs were about $1.72 for Sonnet and $1.51 for GPT. The corresponding tool runs cost about $0.05 and $0.02. Cached GPT repeats took the largest prompt down to about $0.075. The tools still cost about a quarter as much. Values-only answers were unreliable across the two models. [Measured results](eval/results/measured.json) · [Evaluation and reproduction](eval/README.md)

## What broke and how I fixed it

The first MCP prototype returned whole lists. On the small workbook (Claude Sonnet, the same 20 questions, measured 2026-11-24), the agent needed 15 round trips and $0.227, about four times the $0.058 it cost to paste the workbook. I changed the tools to return counts, per-sheet breakdowns, the first page of cells and a continuation marker; the same questions then cost $0.044 in that comparison run. The paired results above are a separate set of runs (three per condition) and show how the revised tools behave as the workbook grows.

Relate 1.6.0 still omits null-valued keys from `properties()`. Graph queries return explicit cell fields when callers need nulls. Full-text searches join quoted terms with `AND` so all searched words must match. WASM cannot open a native `.rl` directly, so the demo loads a JSON export into an in-memory Relate graph. A second writer gets `storage locked`, so the builder uses a single writer and publishes the closed file. Variable-length upper bounds cannot be query parameters. The trace queries use an unbounded `shortestPath`. The MCP SDK alias issue was previously worked around with `validation_alias`. The pinned SDK now handles the wire aliases used by the tools, as checked in verification.

## AI use

This is a solo entry built with heavy AI assistance, under my direction:

- **Ideas and naming.** Claude and OpenAI Codex each proposed project ideas and names from the contest rules. The candidates were compared against the judging criteria, and the selected idea was prototyped before it was chosen.
- **Code.** Claude Code and OpenAI Codex wrote and refactored most of the code, tests and this README.
- **Submission text and video.** ChatGPT drafted the first version of the submission text, which was then checked against the measured results. The demo video was recorded with Playwright, and its narration is synthetic speech from Kokoro-82M (Apache-2.0).
- **Evaluation.** The optional evaluation calls Claude Sonnet through the Claude Code CLI and GPT-6.2 Sol through the OpenRouter API. Judges who rerun it use their own keys; the provider, model and where to enter each key are in the [evaluation README](eval/README.md). The browser, CLI and MCP server need no key.

## Project timeline and prior work

Work started on 24 November 2026, inside the Contest Period. The first commit is `7eb99f2` (2026-11-24). The project was first called CellTrace and was renamed WorkbookTrace on 9 December 2026. No earlier code of mine is reused; the open-source libraries are listed below.

## Third-party components and licences

WorkbookTrace is Apache-2.0. Relate Python and the vendored `@relate/relate-wasm` build are Apache-2.0. openpyxl and the MCP Python SDK are MIT. Optional evaluation workbook generation uses XlsxWriter (BSD-2-Clause). Optional browser recording uses Playwright (Apache-2.0) and its Chromium browser. The demo video narration was generated with Kokoro-82M (Apache-2.0) through kokoro-onnx (MIT); neither is needed to run the project. [Project license](LICENSE) · [Vendored Relate license](web/vendor/relate/LICENSE)

## Limitations

- The shipped workbooks and evaluation are synthetic. Regularly generated sheets can let strong models infer structure from values. Real workbooks tend to be less regular.
- The graph captures explicit A1 cell references, absolute or mixed references, rectangular ranges of up to 10,000 cells, cross-sheet references including quoted sheet names, and workbook- or sheet-scoped names that resolve to static ranges. It reads these references inside formulas and operators, including function arguments. It models the written references across both branches of a conditional.
- Dynamic references such as `INDIRECT` and `OFFSET`, external workbooks, 3D ranges, structured table references, whole-row or whole-column ranges, intersections, spill references and formula names that need evaluation are outside the supported reference model. Array and data-table formula semantics are unsupported. The browser also flags shared-formula cells with omitted formula text. The parser can retain identified references when other parts are unresolved, so traces can be incomplete. For your own workbook, the browser accepts `.xlsx` files up to 12 MiB, reads up to 8 MiB of expanded workbook parts, and rejects workbooks with more than 400 populated or referenced cells, 2,000 references, 100 defined names or 8 worksheets. The CLI builder (`python -m workbooktrace build`) does not apply these cell, reference, name or sheet caps.
- WorkbookTrace reads saved values when present. In the browser, common date, time and duration formats are displayed as text using the workbook’s date system. Conditional or unavailable number formats leave the stored number as-is. The small example has no saved formula values. There is no formula recalculation or VBA/macro support. Impact shows which cells can depend on an input. Audit findings are heuristics for review.

GitHub topics `relate` and `relate-neo4j-hackathon`.
