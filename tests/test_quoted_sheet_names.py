from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
import relate

from workbooktrace.build_graph import graph_rows, load
from workbooktrace.parse_workbook import parse
from workbooktrace.queries import audit_report, trace


class QuotedSheetNamesTest(unittest.TestCase):
    def test_static_names_trace_into_a_sheet_with_an_apostrophe(self):
        book = Workbook()
        raw = book.active
        raw.title = "Owner's 表 😀"
        raw["A1"] = 17
        calc = book.create_sheet("Calc")
        book.defined_names.add(DefinedName("GlobalRate", attr_text="'Owner''s 表 😀'!$A$1"))
        calc.defined_names.add(DefinedName("LocalValues", attr_text="'Owner''s 表 😀'!$A$1:$A$2"))
        calc["B1"] = "=SUM(GlobalRate,LocalValues)"
        calc["B2"] = "='Owner''s 表 😀'!$A$1"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rates.xlsx"
            book.save(path)
            book.close()
            parsed = parse(path)
            with relate.connect(":memory:") as db:
                load(db, graph_rows(parsed))
                self.assertEqual(trace(db, "Calc!B2")["count"], 1)
                self.assertEqual(
                    [(cell["cell"], cell["value"], cell["path"]) for cell in trace(db, "Calc!B1")["cells"]],
                    [
                        ("Owner's 表 😀!A1", 17, ["Calc!B1", "Owner's 表 😀!A1"]),
                        ("Owner's 表 😀!A2", None, ["Calc!B1", "Owner's 表 😀!A2"]),
                    ],
                )
                self.assertEqual(audit_report(db)["not_checked"], [])
