"""Generate a 20-question evaluation and run its graph-side oracle checks."""

import argparse
import json
from pathlib import Path
from typing import Callable, NamedTuple

from openpyxl import load_workbook
import relate

from parse_workbook import ROOT, cell_id, scalar, write_json
from queries import audit, cycle, find_cell, trace

COLS = "BCDEFGHIJKLM"


def values_only(path):
    """Compute the supplied fixture's display values independently of the parser and graph."""
    wb = load_workbook(path)
    try:
        inputs = wb["Assumptions"]
        fx, growth, units, standard_price, unit_cost, fixed_cost, reserve = (
            inputs[f"B{row}"].value for row in range(2, 9)
        )
        computed = {}
        totals = [0.0, 0.0, 0.0]
        for col in COLS:
            if col != "B":
                units *= growth
            price = wb["Revenue"]["H3"].value if col == "H" else standard_price
            usd = units * price
            converted = usd * (price if col == "F" else fx)
            forecast = converted * 1.08 if col == "J" else converted
            variable = units * unit_cost
            base = variable + fixed_cost
            total = base + base * reserve
            profit = forecast - total
            for sheet, amounts in (
                ("Revenue", (units, price, usd, converted, forecast)),
                ("Costs", (variable, fixed_cost, base, total)),
                ("Summary", (forecast, total, profit)),
            ):
                computed.update({cell_id(sheet, f"{col}{row}"): amount for row, amount in enumerate(amounts, 2)})
            totals = [a + b for a, b in zip(totals, (forecast, total, profit))]
        computed.update({f"Summary!N{row}": total for row, total in enumerate(totals, 2)})
        seen = set()
        values = {}
        for ws in wb.worksheets:
            values[ws.title] = {}
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is None:
                        continue
                    value = cell.value
                    if cell.data_type == "f":
                        key = cell_id(ws.title, cell.coordinate)
                        value = computed[key]
                        seen.add(key)
                    values[ws.title][cell.coordinate] = scalar(value)
        if seen != computed.keys() - {"Revenue!H3"}:
            raise RuntimeError("Values-only evaluator must match the fixture's formula addresses")
        return values
    finally:
        wb.close()


def rows(db, cell, downstream=False):
    return trace(db, cell, downstream=downstream)["cells"]


def cells(items, *, hops=None):
    return sorted(item["cell"] for item in items if hops is None or item["hops"] == hops)


def path_to(items, target):
    return next((item["path"] for item in items if item["cell"] == target), None)


def audit_cells(db, kind):
    return cells(audit(db)[kind])


class Case(NamedTuple):
    prompt: str
    expected: object
    resolve: Callable


# Expected answers were read from the fixture design, independently of Cypher.
CASES = [
    Case("Revenue!B5 の上流セルをすべて挙げてください。",
         ["Assumptions!B2", "Assumptions!B4", "Assumptions!B5", "Revenue!B2", "Revenue!B3", "Revenue!B4"],
         lambda db: cells(rows(db, "Revenue!B5"))),
    Case("Summary!B2 から為替レート Assumptions!B2 への最短上流経路をセルの配列で答えてください。",
         ["Summary!B2", "Revenue!B6", "Revenue!B5", "Assumptions!B2"],
         lambda db: path_to(rows(db, "Summary!B2"), "Assumptions!B2")),
    Case("Costs!B4 が直接参照するセルをすべて挙げてください。",
         ["Costs!B2", "Costs!B3"], lambda db: cells(rows(db, "Costs!B4"), hops=1)),
    Case("Summary!N4 が直接集計するセルをすべて挙げてください。",
         [f"Summary!{col}4" for col in COLS], lambda db: cells(rows(db, "Summary!N4"), hops=1)),
    Case("Revenue!H3 の上流セルをすべて挙げてください。上流がなければ空の配列を返してください。",
         [], lambda db: cells(rows(db, "Revenue!H3"))),
    Case("Revenue!F5 が実際に直接参照するセルをすべて挙げてください。",
         ["Revenue!F3", "Revenue!F4"], lambda db: cells(rows(db, "Revenue!F5"), hops=1)),
    Case("Assumptions!B2 の参照が届く下流セルは何個ですか。間接参照も含め、重複を除いてください。",
         46, lambda db: len(rows(db, "Assumptions!B2", True))),
    Case("Assumptions!B2 の変更は Revenue!F5 の参照経路に届きますか。真偽値を答えてください。",
         False, lambda db: "Revenue!F5" in cells(rows(db, "Assumptions!B2", True))),
    Case("Assumptions!B9 を直接または間接的に参照する全セルを挙げてください。なければ空の配列を返してください。",
         [], lambda db: cells(rows(db, "Assumptions!B9", True))),
    Case("Assumptions!B8 を直接参照するセルをすべて挙げてください。",
         [f"Costs!{col}5" for col in COLS], lambda db: cells(rows(db, "Assumptions!B8", True), hops=1)),
    Case("Assumptions!B5 の変更は Revenue!H4 の参照経路に届きますか。真偽値を答えてください。",
         False, lambda db: "Revenue!H4" in cells(rows(db, "Assumptions!B5", True))),
    Case("Assumptions!B4 から Costs!B2 への最短下流経路を、前提から順にセルの配列で答えてください。",
         ["Assumptions!B4", "Revenue!B2", "Costs!B2"],
         lambda db: path_to(rows(db, "Assumptions!B4", True), "Costs!B2")),
    Case("左右の式が同型なのに、式の参照の形だけが異なるセルを挙げてください。直書きの数は別問です。",
         ["Revenue!F5"], lambda db: audit_cells(db, "a")),
    Case("式に数値が直接書かれた箇所を、cell と literals のキーを持つオブジェクトの配列で答えてください。数値は式中の表記の文字列で返してください。",
         [{"cell": "Revenue!J6", "literals": ["1.08"]}],
         lambda db: [{"cell": item["cell"], "literals": item["literals"]} for item in audit(db)["b"]]),
    Case("参照元が一つもない前提入力セルを挙げてください。",
         ["Assumptions!B9"], lambda db: audit_cells(db, "c")),
    Case("左右では同じ前提を参照するのに値が直書きされたセルと、その前提を答えてください。cell と source のキーを持つオブジェクトの配列で返してください。",
         [{"cell": "Revenue!H3", "source": "Assumptions!B5"}],
         lambda db: [{"cell": item["cell"], "source": item["source"]} for item in audit(db)["d"]]),
    Case("ブックに循環参照はありますか。真偽値を答えてください。", False, lambda db: cycle(db)["has_cycle"]),
    Case("見出し『FX rate』に該当する前提値のセルはどこですか。セル番地で答えてください。",
         "Assumptions!B2", lambda db: find_cell(db, "FX rate", 1)[0]["cell"]),
    Case("見出し『Reserve rate』に該当する前提値のセルはどこですか。セル番地で答えてください。",
         "Assumptions!B8", lambda db: find_cell(db, "Reserve rate", 1)[0]["cell"]),
    Case("年次利益 Summary!N4 の上流にある Assumptions シートの全セルを挙げてください。",
         [f"Assumptions!B{row}" for row in range(2, 9)],
         lambda db: sorted(item["cell"] for item in rows(db, "Summary!N4") if item["cell"].startswith("Assumptions!"))),
]


def score(db):
    results = []
    for index, case in enumerate(CASES, 1):
        answer = case.resolve(db)
        results.append({"id": f"E{index:02}", "prompt": case.prompt, "expected": case.expected,
                        "graph_answer": answer, "correct": type(answer) is type(case.expected) and answer == case.expected})
    correct = sum(item["correct"] for item in results)
    return {"size": len(results), "graph_correct": correct, "graph_accuracy": correct / len(results),
            "values_only_correct": None, "llm_called": False, "items": results}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--db", type=Path, default=ROOT / "plan.rl")
    cli.add_argument("--output-dir", type=Path, default=ROOT)
    args = cli.parse_args()
    with relate.connect(str(args.db), read_only=True) as db:
        result = score(db)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_json(args.output_dir / "evaluation_questions.json", {
        "instructions": "セルは Sheet!A1 で表記。経路は順番どおり、集合はセル番地を辞書順に並べた JSON 配列で回答。",
        "questions": [{"id": item["id"], "prompt": item["prompt"]} for item in result["items"]],
    })
    write_json(args.output_dir / "evaluation_values_only.json", values_only(ROOT / "sample_plan.xlsx"))
    write_json(args.output_dir / "evaluation_results.json", result)
    print(json.dumps({key: value for key, value in result.items() if key != "items"}))
    return int(result["graph_correct"] != result["size"])


if __name__ == "__main__":
    raise SystemExit(main())
