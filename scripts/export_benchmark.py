"""Prepare the two-model benchmark data served by the demo."""

from collections import defaultdict
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONDITIONS = {"A_values_only": "A", "B_all_formulas_and_values": "B", "C_graph_tools_mcp": "C"}
MODELS = {
    "claude-sonnet-5-5 (Claude Code CLI)": "Claude Sonnet",
    "openai/gpt-6.2-sol via OpenRouter": "GPT-6.2 Sol",
}


def benchmark(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[CONDITIONS[row["condition"]]].append(row)
    totals = {
        key: {"correct": sum(row["correct"] for row in batch), "questions": sum(row["of"] for row in batch),
              "perfect": sum(row["correct"] == row["of"] for row in batch), "runs": len(batch)}
        for key, batch in sorted(groups.items())
    }
    costs = []
    for size in sorted({row["formulas"] for row in rows}):
        costs.append({
            "formulas": size,
            "models": {
                model: {
                    key: next(row["cost_usd"] for row in groups[key]
                              if row["model"] == source and row["formulas"] == size and row["run"] == 1)
                    for key in ("B", "C")
                }
                for source, model in MODELS.items()
            },
        })
    return {"totals": totals, "costs": costs}


def load_benchmark():
    source = json.loads((ROOT / "eval/results/measured.json").read_text(encoding="utf-8"))
    return benchmark(source["rows"])


if __name__ == "__main__":
    result = load_benchmark()
    (ROOT / "web/benchmark.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Benchmark: {len(result['costs'])} workbook sizes, {len(MODELS)} models, "
          f"{sum(group['runs'] for group in result['totals'].values())} runs")
