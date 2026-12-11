# Evaluation

The bundled results were measured on 2026-11-24. Each model answered the same 20 questions for each workbook size, three runs per condition. A gives the model cell values only. B pastes every formula and saved value into the prompt. C gives it the ten read-only WorkbookTrace graph tools. Claude calls the tools over MCP, while the OpenRouter runner exposes the same tool implementations through function calling. Paths are graded by their endpoints, valid edges and shortest length, so tied shortest paths are accepted.

## Regenerate the workbooks

Run from the repository root with the project's Python environment active.

```sh
python -m pip install 'XlsxWriter==3.2.9'
python engine/make_sample.py
python eval/samples/make_medium.py --regions 3 --years 2 --output-dir eval/samples/generated/medium
python eval/samples/make_large.py --output-dir eval/samples/generated/large
```

The medium workbook has 1,448 formulas across six sheets. The large workbook has 7,357 across 14 sheets. Both generators save workbook values in the formula cache. They also write the designed reference edges, snapshots and question fixtures. Use `eval/questions_medium_v2.json` or `eval/questions_large_v2.json` for the measured question sets. For the 146-formula sample, omit `--workbook` and `--questions`.

To refresh the prebuilt large browser graph, run:

```sh
python -m workbooktrace build eval/samples/generated/large/large_plan.xlsx \
  eval/samples/generated/large/large_plan.rl --replace --export web/large_export.json
```

## Run the paid evaluation

The core CLI, browser and local MCP server need no key. The following optional evaluation sends synthetic workbook snapshots or tool results to the selected provider and incurs charges. Each `--out` path must be new. The runners build the store for condition C there unless you provide a matching `--db`.

**Claude Sonnet 5.5.** Sign in through the Claude Code CLI using `claude auth login` and your own account.

```sh
python eval/run_eval.py --workbook eval/samples/generated/medium/medium_plan.xlsx \
  --questions eval/questions_medium_v2.json --out .deps/sonnet-medium
```

**GPT-6.2 Sol.** The OpenRouter runner requests a zero-data-retention route. In Bash, enter your own OpenRouter key at the following silent prompt. The environment variable supplies it to the runner.

```sh
read -r -s -p 'OpenRouter key: ' OPENROUTER_API_KEY
export OPENROUTER_API_KEY
python eval/run_eval_openrouter.py --workbook eval/samples/generated/medium/medium_plan.xlsx \
  --questions eval/questions_medium_v2.json --out .deps/gpt-medium
unset OPENROUTER_API_KEY
```

The bundled JSON and CSV keep scores and cost metadata. Regenerate the browser projection with `python scripts/export_benchmark.py`. [Measured JSON](results/measured.json) · [CSV](results/measured.csv)
