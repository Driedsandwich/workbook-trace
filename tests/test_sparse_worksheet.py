import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook


class SparseWorksheetTest(unittest.TestCase):
    def test_parses_a_formula_at_the_last_excel_cell_without_expanding_the_grid(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Sparse"
        sheet["A1"] = "Growth"
        sheet["XFD1"] = "FY 2029"
        sheet["A1048576"] = "Profit"
        sheet["XFD1048576"] = "=A1+XFD1048575"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sparse.xlsx"
            book.save(path)
            book.close()
            result = subprocess.run(
                [
                    sys.executable, "-c",
                    """
import json
import resource
import sys

from workbooktrace.parse_workbook import parse

# Bound memory in the child so a dense-grid regression cannot exhaust the test runner.
# macOS rejects this limit, so the test timeout is the bound there.
if sys.platform == "linux":
    memory_limit = 192 * 1024**2
    _, hard_limit = resource.getrlimit(resource.RLIMIT_AS)
    if hard_limit != resource.RLIM_INFINITY:
        memory_limit = min(memory_limit, hard_limit)
    resource.setrlimit(resource.RLIMIT_AS, (memory_limit, hard_limit))
print(json.dumps(parse(sys.argv[1])))
""",
                    str(path),
                ],
                check=False, capture_output=True, text=True, timeout=15,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertEqual(
            [(cell["id"], cell["is_blank"]) for cell in parsed["cells"]],
            [
                ("Sparse!A1", False), ("Sparse!XFD1", False), ("Sparse!A1048576", False),
                ("Sparse!XFD1048576", False), ("Sparse!XFD1048575", True),
            ],
        )
        self.assertEqual(parsed["cells"][3]["label"], "Profit")
        self.assertEqual(parsed["cells"][3]["period"], "FY 2029")
        self.assertEqual(
            parsed["references"],
            [
                {"from": "Sparse!XFD1048576", "to": "Sparse!A1"},
                {"from": "Sparse!XFD1048576", "to": "Sparse!XFD1048575"},
            ],
        )
