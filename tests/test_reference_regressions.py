import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import ArrayFormula


class ReferenceRegressionsTest(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "case.xlsx"
        self.store = Path(folder.name) / "trace.rl"
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.calc = self.book["Sheet"]
        self.calc.title = "Calc"

    def command(self, *args):
        result = subprocess.run(
            [sys.executable, "-m", "workbooktrace", "--db", str(self.store), *map(str, args)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout or result.stderr)
        return json.loads(result.stdout)

    def build(self):
        self.book.save(self.source)
        return self.command("build", self.source, self.store)

    def upstream(self, cell):
        return {row["cell"] for row in self.command("upstream", cell)["cells"]}

    def test_computed_name_does_not_claim_to_be_a_static_range(self):
        self.book.defined_names.add(DefinedName("Product", attr_text="Calc!$B$1*Calc!$C$1"))
        self.calc["D1"] = "=Product+B2"
        self.build()

        self.assertEqual(self.upstream("Calc!D1"), {"Calc!B2"})
        self.assertEqual([row["cell"] for row in self.command("audit")["not_checked"]], ["Calc!D1"])

    def test_space_around_range_colon_keeps_cells_on_the_qualified_sheet(self):
        depot = self.book.create_sheet("North! Depot")
        depot["B4"] = 3
        depot["D5"] = 21
        self.calc["B4"] = 92
        for row, operator in enumerate((" : ", ": ", " :"), start=1):
            self.calc[f"E{row}"] = f"=MAX('North! Depot'!D$5{operator}$B4)"
        self.build()

        expected = {f"North! Depot!{col}{row}" for col in "BCD" for row in (4, 5)}
        for row in range(1, 4):
            with self.subTest(row=row):
                self.assertEqual(self.upstream(f"Calc!E{row}"), expected)

    def test_deleted_sheet_range_only_leaves_the_fallback_reference(self):
        self.calc["B4"] = 53
        self.calc["D5"] = 72
        self.calc["G2"] = 13
        self.calc["A9"] = "=IFERROR(AVERAGE(#REF!D5: B4),G2)"
        self.build()

        self.assertEqual(self.upstream("Calc!A9"), {"Calc!G2"})
        self.assertEqual([row["cell"] for row in self.command("audit")["not_checked"]], ["Calc!A9"])

    def test_array_formula_as_column_heading_allows_build(self):
        self.calc["B1"] = ArrayFormula("B1", "=SUM(C1:C2)")
        self.calc["A2"] = "Amount"
        self.calc["B2"] = 3
        self.build()

        self.assertEqual(self.command("find", "Calc!B2")["cells"][0]["value"], 3)
        self.assertEqual([row["cell"] for row in self.command("audit")["not_checked"]], ["Calc!B1"])
