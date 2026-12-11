"""Generate the fictional monthly plan and the planted-error answer key."""

import argparse
import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName

ROOT = Path(__file__).resolve().parent
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
ERRORS = [
    {"kind": "a", "sheet": "Revenue", "ref": "F5", "actual": "=F4*F3", "expected": "=F4*FX_Rate"},
    {"kind": "b", "sheet": "Revenue", "ref": "J6", "actual": "=J5*1.08", "literal": "1.08", "expected": "=J5"},
    {"kind": "c", "sheet": "Assumptions", "ref": "B9", "actual": 0.08, "label": "Unused uplift"},
    {"kind": "d", "sheet": "Revenue", "ref": "H3", "actual": 25, "expected": "=Assumptions!$B$5", "source": "Assumptions!B5"},
]


def generate(folder: Path) -> None:
    wb = Workbook()
    wb.properties.creator = None
    wb.properties.lastModifiedBy = None
    assumptions = wb.active
    assumptions.title = "Assumptions"
    for row in [
        ("Assumption", "Value"),
        ("FX rate", 150),
        ("Sales growth factor", 1.02),
        ("Starting units", 120),
        ("Unit price USD", 25),
        ("Unit cost JPY", 900),
        ("Fixed cost JPY", 40_000),
        ("Reserve rate", 0.05),
        ("Unused uplift", 0.08),
    ]:
        assumptions.append(row)
    wb.defined_names.add(DefinedName("FX_Rate", attr_text="'Assumptions'!$B$2"))
    wb.defined_names.add(DefinedName("Sales_Growth", attr_text="'Assumptions'!$B$3"))

    revenue = wb.create_sheet("Revenue")
    costs = wb.create_sheet("Costs")
    summary = wb.create_sheet("Summary")
    for sheet, headings in [
        (revenue, ["Units", "Unit price USD", "Sales USD", "Converted sales JPY", "Forecast sales JPY"]),
        (costs, ["Variable cost JPY", "Fixed cost JPY", "Base cost JPY", "Total cost JPY"]),
        (summary, ["Revenue JPY", "Costs JPY", "Profit JPY"]),
    ]:
        sheet.append(["Measure", *MONTHS])
        for heading in headings:
            sheet.append([heading])

    for i in range(2, 14):
        col = get_column_letter(i)
        prior = get_column_letter(i - 1)
        revenue[f"{col}2"] = "=Assumptions!$B$4" if i == 2 else f"={prior}2*Sales_Growth"
        revenue[f"{col}3"] = "=Assumptions!$B$5"
        revenue[f"{col}4"] = f"={col}2*{col}3"
        revenue[f"{col}5"] = f"={col}4*FX_Rate"
        revenue[f"{col}6"] = f"={col}5"
        costs[f"{col}2"] = f"=Revenue!{col}2*Assumptions!$B$6"
        costs[f"{col}3"] = "=Assumptions!$B$7"
        costs[f"{col}4"] = f"=SUM({col}2:{col}3)"
        costs[f"{col}5"] = f"={col}4+{col}4*Assumptions!$B$8"
        summary[f"{col}2"] = f"=Revenue!{col}6"
        summary[f"{col}3"] = f"=Costs!{col}5"
        summary[f"{col}4"] = f"={col}2-{col}3"
    summary["N1"] = "Annual"
    for row in (2, 3, 4):
        summary[f"N{row}"] = f"=SUM(B{row}:M{row})"

    for error in ERRORS:
        wb[error["sheet"]][error["ref"]] = error["actual"]
    folder.mkdir(parents=True, exist_ok=True)
    wb.save(folder / "sample_plan.xlsx")
    wb.close()
    (folder / "planted_errors.json").write_text(
        json.dumps(ERRORS, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT)
    generate(parser.parse_args().output_dir)
