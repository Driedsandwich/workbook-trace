# CellTrace (working name)

Work in progress for the Relate by Neo4j Hackathon. This repository was started on 2026-11-24, during the contest period.

A spreadsheet is a program, and the program is a graph. CellTrace reads an `.xlsx` workbook, turns formulas and cell references into a Relate graph, and answers questions such as "where does this number come from?" and "what changes if this assumption moves?" with the exact reference path. People use it in the browser (the file stays in the browser tab), and AI agents use the same questions through MCP.

- `engine/` – Python: workbook parser, Relate store builder, Cypher queries, MCP server (four read-only tools).
- `web/` – static page that runs Relate (WebAssembly) in the browser.

Status: early prototype. Setup instructions, the persistent store, and the demo will be added before submission.

AI-assisted development: this project is built with AI coding tools; details will be listed in the submission.

Licenses: Relate is Apache-2.0 (bundled WebAssembly build under `web/vendor/relate`). Other dependencies are listed in `engine/requirements.txt` and `web/package.json`.
