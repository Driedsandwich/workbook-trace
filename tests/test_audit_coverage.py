import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook
import relate

from workbooktrace.build_graph import graph_rows, load
from workbooktrace.parse_workbook import parse
from workbooktrace.queries import audit_report


class AuditCoverageTest(unittest.TestCase):
    def report(self, include_checked_cycle=False):
        book = Workbook()
        sheet = book.active
        sheet.title = "Calc"
        sheet["A1"] = '=IF(FALSE,A1,10)+INDIRECT("A2")'
        sheet["B1"] = "=B2+20"
        sheet["C1"] = "=C2"
        sheet["C2"] = "=C1+OFFSET(C3,0,0)"
        if include_checked_cycle:
            sheet["B2"] = "=B1"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "audit.xlsx"
            book.save(path)
            book.close()
            with relate.connect(":memory:") as db:
                load(db, graph_rows(parse(path)))
                return audit_report(db)

    def test_unchecked_formulas_are_excluded_from_findings_and_cycles(self):
        report = self.report()
        self.assertEqual(
            report["not_checked"],
            [
                {"cell": "Calc!A1", "reasons": ["dynamic reference: INDIRECT"]},
                {"cell": "Calc!C2", "reasons": ["dynamic reference: OFFSET"]},
            ],
        )
        self.assertEqual(
            (report["cycle"], [finding["cell"] for finding in report["findings"]["b"]]),
            ({"has_cycle": False, "path": None}, ["Calc!B1"]),
        )

    def test_a_checked_cycle_is_reported_when_an_unchecked_cycle_also_exists(self):
        result = self.report(include_checked_cycle=True)["cycle"]
        self.assertTrue(result["has_cycle"])
        self.assertIn(result["path"], [["Calc!B1", "Calc!B2", "Calc!B1"], ["Calc!B2", "Calc!B1", "Calc!B2"]])

    def test_audit_finishes_for_dense_unchecked_references(self):
        book = Workbook()
        for row in range(1, 10):
            book.active[f"A{row}"] = '=SUM(A1:A9)+INDIRECT("B1")'
        with TemporaryDirectory() as folder:
            path = Path(folder) / "dense.xlsx"
            store = Path(folder) / "dense.rl"
            book.save(path)
            book.close()
            command = [sys.executable, "-m", "workbooktrace"]
            subprocess.run([*command, "build", str(path), str(store)],
                           check=True, capture_output=True, timeout=10)
            process = subprocess.run([*command, "--db", str(store), "audit"],
                                     check=True, capture_output=True, timeout=10)
        report = json.loads(process.stdout)
        self.assertEqual(len(report["not_checked"]), 9)
        self.assertEqual(report["cycle"], {"has_cycle": False, "path": None})
