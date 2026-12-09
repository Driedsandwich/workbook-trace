"""Generate the workbook, design ledger, and independent evaluation fixtures."""

import argparse
from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
from random import Random

from xlsxwriter import Workbook
from xlsxwriter.utility import xl_col_to_name

ROOT = Path(__file__).resolve().parent
SEED = 2331124
FIRST_YEAR = 2027
DEFAULT_YEARS = 3
MAX_YEARS = (16_384 - 1) // 12  # Excel columns, with column A reserved for labels.
REGIONS = {
    "UnitedStates": "USD", "Canada": "CAD", "UnitedKingdom": "GBP", "Germany": "EUR",
    "France": "EUR", "Netherlands": "EUR", "Spain": "EUR", "Japan": "JPY",
    "Austria": "EUR", "Ireland": "EUR", "Belgium": "EUR",
}
# Reference unit prices are denominated in USD. Regional sheets use native currency.
PRODUCTS = {
    "Starter subscription": 19, "Team subscription": 49, "Business subscription": 109,
    "Enterprise seats": 179, "Extended storage": 14, "Analytics add-on": 35,
    "API access": 59, "Compliance add-on": 69, "Priority support": 79,
    "Onboarding packages": 549, "Training packages": 249, "Workflow add-on": 39,
}
FX_RATES = {"USD": 1, "CAD": 0.74, "GBP": 1.27, "EUR": 1.09, "JPY": 0.0067}

REGIONAL_ROWS = [
    *[f"{name} revenue" for name in PRODUCTS],
    "Gross revenue (native)", "USD conversion multiplier", "Revenue (USD)",
    "Operating expense rate", "Operating expenses (USD)", "Contribution profit (USD)",
]
CONSOLIDATION_ROWS = [
    "Quarter demand factor", "Shared services per region (USD)", "Revenue (USD)",
    "Operating expenses (USD)", "Reserve provision (USD)", "Net operating profit (USD)",
]
SUMMARY_ROWS = [
    "Revenue (USD)", "Operating expenses (USD)", "Reserve provision (USD)",
    "Net operating profit (USD)", "Net operating margin",
]


def write_json(path, data):
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.write_text(payload, encoding="utf-8")


def absolute(cell):
    sheet, address = cell.split("!")
    return f"{sheet}!${address[0]}${address[1:]}"


class Plan:
    def __init__(self, regions, years):
        self.regions = regions
        self.years = years
        self.months = [f"{year}-{month:02}" for year in years for month in range(1, 13)]
        self.cols = [xl_col_to_name(index) for index in range(1, len(self.months) + 1)]
        self.audit_region = "Germany" if "Germany" in regions else next(reversed(regions))
        self.values = {}
        self.formulas = {}
        self.references = {}
        self.names = {}
        self.inputs = {}
        self.errors = {kind: [] for kind in "abcd"}

    def __getitem__(self, cell):
        return self.values[cell]

    def put(self, cell, value):
        if cell in self.values:
            raise ValueError(f"Duplicate cell {cell}")
        self.values[cell] = value
        return cell

    def formula(self, cell, expression, refs, value):
        self.put(cell, value)
        self.formulas[cell] = "=" + expression
        self.references[cell] = sorted(set(refs))

    def input(self, label, value, name=None, *, unused=False):
        row = len(self.inputs) + 2
        self.put(f"Assumptions!A{row}", label)
        cell = self.put(f"Assumptions!B{row}", value)
        self.inputs[label] = cell
        if name:
            self.names[name] = cell
        if unused:
            self.errors["c"].append(cell)
        return cell

    def grid(self, sheet, row_labels, column_labels, corner="Measure"):
        self.put(f"{sheet}!A1", corner)
        for index, label in enumerate(column_labels, 1):
            self.put(f"{sheet}!{xl_col_to_name(index)}1", label)
        for row, label in enumerate(row_labels, 2):
            self.put(f"{sheet}!A{row}", label)


def build_plan(region_count=len(REGIONS), year_count=DEFAULT_YEARS):
    region_names = list(REGIONS)[:region_count]
    if region_count == 3:
        region_names[2] = "Germany"  # Keep the EUR questions when reducing to three regions.
    regions = {name: REGIONS[name] for name in region_names}
    years = range(FIRST_YEAR, FIRST_YEAR + year_count)
    plan = Plan(regions, years)
    cols = plan.cols

    def month_col_with_neighbors(month):
        return cols[min(month, len(cols) - 1) - 1]

    shape_region = "Japan" if "Japan" in regions else "UnitedStates"
    first_literal_region = "Canada" if "Canada" in regions else "UnitedStates"
    literal_region = "Netherlands" if "Netherlands" in regions else plan.audit_region
    copy_region = next((name for name in ("UnitedKingdom", "Canada") if name in regions), "UnitedStates")
    shape_errors = {f"{plan.audit_region}!H16", f"{shape_region}!{month_col_with_neighbors(15)}16"}
    literal_errors = {
        f"{first_literal_region}!J19": "1.08",
        f"{literal_region}!{month_col_with_neighbors(28)}19": "1.04",
    }
    copy_col = "F" if copy_region == "UnitedStates" and year_count == 1 else month_col_with_neighbors(23)
    copies = {"UnitedStates!L17", f"{copy_region}!{copy_col}17"}

    rng = Random(SEED)
    plan.grid("Assumptions", (), ["Value"], "Assumption")
    fx = {
        currency: plan.input(f"FX rate {currency} (USD per {currency})", value, f"FX_{currency}")
        for currency, value in FX_RATES.items() if currency in regions.values()
    }
    growth = plan.input("Monthly growth factor", 1.016, "Monthly_Growth")
    prices = {
        product: plan.input(f"{product} reference price (USD)", price)
        for product, price in PRODUCTS.items()
    }
    units = {
        region: plan.input(f"{region} starting units per product", rng.randint(85, 420))
        for region in regions
    }
    quarter_factors = [
        plan.input(f"Q{quarter} demand factor", factor)
        for quarter, factor in enumerate((0.990, 1.001, 1.006, 1.018), 1)
    ]
    expense_rate = plan.input("Operating expense rate", 0.61, "Expense_Rate")
    reserve = plan.input("Reserve rate", 0.035, "Reserve_Rate")
    services = plan.input("Shared services per region (USD)", 15_000, "Shared_Services")
    plan.input("Retired distributor rebate", 0.027, unused=True)
    plan.input("Retired national campaign budget (USD)", 45_000, unused=True)

    # This order is also the tab order in the workbook.
    for region, currency in regions.items():
        plan.grid(region, REGIONAL_ROWS, plan.months, f"Measure ({currency} market)")
    plan.grid("Consolidation", CONSOLIDATION_ROWS, plan.months)
    plan.grid("Summary", SUMMARY_ROWS, [f"FY {year}" for year in years])

    for month, col in enumerate(cols):
        quarter = quarter_factors[month // 3 % 4]
        plan.formula(f"Consolidation!{col}2", absolute(quarter), [quarter], plan[quarter])
        plan.formula(f"Consolidation!{col}3", "Shared_Services", [services], plan[services])

    for region, currency in regions.items():
        for month, col in enumerate(cols):
            product_sales = []
            for row, price in enumerate(prices.values(), 2):
                cell = f"{region}!{col}{row}"
                product_sales.append(cell)
                if month == 0:
                    start = units[region]
                    plan.formula(
                        cell, f"{absolute(start)}*{absolute(price)}/FX_{currency}",
                        [start, price, fx[currency]], plan[start] * plan[price] / plan[fx[currency]],
                    )
                else:
                    prior = f"{cols[month - 1]}{row}"
                    previous_sales = f"{region}!{prior}"
                    demand = f"Consolidation!{col}2"
                    plan.formula(
                        cell, f"{prior}*Monthly_Growth*Consolidation!{col}$2",
                        [previous_sales, growth, demand], plan[previous_sales] * plan[growth] * plan[demand],
                    )
            gross, exchange, revenue, rate, expenses, profit = (
                f"{region}!{col}{row}" for row in range(14, 20)
            )
            plan.formula(gross, f"SUM({col}2:{col}13)", product_sales, sum(plan[cell] for cell in product_sales))
            plan.formula(exchange, f"FX_{currency}", [fx[currency]], plan[fx[currency]])
            if rate in copies:
                plan.put(rate, plan[expense_rate])
                plan.errors["d"].append({"cell": rate, "source": expense_rate})
            else:
                plan.formula(rate, "Expense_Rate", [expense_rate], plan[expense_rate])
            factor, factor_row = exchange, 15
            if revenue in shape_errors:
                plan.errors["a"].append(revenue)
                factor, factor_row = rate, 17
            plan.formula(revenue, f"{col}14*{col}{factor_row}", [gross, factor], plan[gross] * plan[factor])
            overhead = f"Consolidation!{col}3"
            plan.formula(
                expenses, f"{col}16*{col}17+Consolidation!{col}$3",
                [revenue, rate, overhead], plan[revenue] * plan[rate] + plan[overhead],
            )
            expression, amount = f"{col}16-{col}18", plan[revenue] - plan[expenses]
            if profit in literal_errors:
                literal = literal_errors[profit]
                expression, amount = f"({expression})*{literal}", amount * float(literal)
                plan.errors["b"].append({"cell": profit, "literals": [literal]})
            plan.formula(profit, expression, [revenue, expenses], amount)

    for col in cols:
        revenue, expenses, provision, profit = (f"Consolidation!{col}{row}" for row in range(4, 8))
        for target, regional_row in ((revenue, 16), (expenses, 18)):
            sources = [f"{region}!{col}{regional_row}" for region in regions]
            plan.formula(target, f"SUM({','.join(sources)})", sources, sum(plan[cell] for cell in sources))
        plan.formula(provision, f"{col}4*Reserve_Rate", [revenue, reserve], plan[revenue] * plan[reserve])
        sources = [f"{region}!{col}19" for region in regions]
        plan.formula(
            profit, f"SUM({','.join(sources)})-{col}6", [*sources, provision],
            sum(plan[cell] for cell in sources) - plan[provision],
        )

    for index in range(len(years)):
        months = cols[index * 12:(index + 1) * 12]
        col = cols[index]
        for row in range(2, 6):
            monthly_row = row + 2
            sources = [f"Consolidation!{month}{monthly_row}" for month in months]
            plan.formula(
                f"Summary!{col}{row}", f"SUM(Consolidation!{months[0]}{monthly_row}:{months[-1]}{monthly_row})",
                sources, sum(plan[cell] for cell in sources),
            )
        revenue, profit = f"Summary!{col}2", f"Summary!{col}5"
        plan.formula(f"Summary!{col}6", f"{col}5/{col}2", [profit, revenue], plan[profit] / plan[revenue])
    return plan


def write_workbook(path, plan):
    with Workbook(path) as book:
        book.set_properties({
            "title": f"Northstar Software | {len(plan.months)}-month operating plan",
            "created": datetime(2026, 11, 24, tzinfo=timezone.utc),
        })
        heading = book.add_format({"bold": True, "bg_color": "#173B43", "font_color": "#FFFFFF"})
        money = book.add_format({"num_format": "#,##0.00;[Red](#,##0.00)"})
        rate = book.add_format({"num_format": "0.00%"})
        multiplier = book.add_format({"num_format": "0.0000"})
        sheets = {
            name: book.add_worksheet(name) for name in ("Assumptions", *plan.regions, "Consolidation", "Summary")
        }
        sheets["Summary"].activate()
        for sheet in sheets.values():
            sheet.freeze_panes(1, 1)
            sheet.set_column("A:A", 49 if sheet.name == "Assumptions" else 31)
            sheet.set_column(1, len(plan.cols), 14)
        for name, cell in plan.names.items():
            book.define_name(name, "=" + absolute(cell))
        for cell, value in plan.values.items():
            sheet, address = cell.split("!")
            row = int(address.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
            ws = sheets[sheet]
            if row == 1:
                ws.write(address, value, heading)
            elif address.startswith("A") and address[1:].isdigit():
                ws.write(address, value)
            else:
                label = plan[f"{sheet}!A{row}"]
                style = (rate if label.endswith(" rate") or label.endswith(" margin")
                         else multiplier if label.startswith("FX rate") or "multiplier" in label or label.endswith("factor")
                         else money)
                if cell in plan.formulas:
                    ws.write_formula(address, plan.formulas[cell], style, value)
                else:
                    ws.write(address, value, style)


def bfs(graph, start):
    parents = {start: None}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        for target in graph[current]:
            if target not in parents:
                parents[target] = current
                queue.append(target)
    return parents


def shortest_path(parents, end):
    if end not in parents:
        return None
    path = []
    while end is not None:
        path.append(end)
        end = parents[end]
    return path[::-1]


def evaluation_questions(plan, refs, *, count_long_lists):
    up = {cell: refs.get(cell, []) for cell in plan.values}
    down = {cell: [] for cell in up}
    for source, targets in refs.items():
        for target in targets:
            down[target].append(source)
    for sources in down.values():
        sources.sort()

    # A topological traversal consumes every cell exactly when the design is acyclic.
    pending = {cell: len(targets) for cell, targets in up.items()}
    queue = deque(cell for cell, degree in pending.items() if degree == 0)
    visited = 0
    while queue:
        visited += 1
        for dependent in down[queue.popleft()]:
            pending[dependent] -= 1
            if pending[dependent] == 0:
                queue.append(dependent)

    def reachable(graph, cell):
        return sorted(bfs(graph, cell).keys() - {cell})

    def list_or_count(cells, list_prompt, count_prompt):
        if count_long_lists and len(cells) > 12:
            return count_prompt, "count", len(cells)
        return list_prompt, "set", cells

    region = plan.audit_region
    currency = plan.regions[region]
    fx_label, reserve_label = f"FX rate {currency} (USD per {currency})", "Reserve rate"
    fx, reserve = plan.inputs[fx_label], plan.inputs[reserve_label]
    expense_rate = plan.inputs["Operating expense rate"]
    base = plan.inputs["UnitedStates starting units per product"]
    profit = f"Summary!{plan.cols[len(plan.years) - 1]}5"
    copy = "UnitedStates!L17"
    wrong = f"{region}!H16"
    local_profit = f"{region}!H19"
    revenue = f"{region}!B16"
    downstream = f"{'Canada' if 'Canada' in plan.regions else 'UnitedStates'}!{plan.cols[-5]}7"
    upstream_inputs = [cell for cell in reachable(up, profit) if cell.startswith("Assumptions!")]
    cases = [
        list_or_count(reachable(up, local_profit),
                      f"Which cells are upstream of {local_profit}, including indirect references?",
                      f"How many distinct cells are upstream of {local_profit}, including indirect references?"),
        (f"What is a shortest upstream path from {profit} to {fx}, in that order?", "path_up",
         shortest_path(bfs(up, profit), fx)),
        (f"Which cells does {revenue} reference directly?", "set", up[revenue]),
        (f"Which cells are directly aggregated by {profit}?", "set", up[profit]),
        (f"Which cells are upstream of {copy}? Return an empty array if there are none.", "set",
         reachable(up, copy)),
        (f"Which cells does the formula in {wrong} actually reference directly?", "set", up[wrong]),
        (f"How many distinct downstream cells can {fx} reach, including indirect dependents?", "count",
         len(reachable(down, fx))),
        (f"Does a change to the {currency} FX cell {fx} reach {wrong} through a dependency path?", "bool",
         wrong in bfs(down, fx)),
        list_or_count(reachable(down, downstream),
                      f"Which cells depend on {downstream}, directly or indirectly?",
                      f"How many distinct cells depend on {downstream}, directly or indirectly?"),
        list_or_count(down[reserve],
                      f"Which cells reference the reserve rate {reserve} directly?",
                      f"How many distinct cells reference the reserve rate {reserve} directly?"),
        (f"Does a change to the operating expense rate {expense_rate} reach UnitedStates!L18?", "bool",
         "UnitedStates!L18" in bfs(down, expense_rate)),
        (f"What is a shortest downstream path from {base} to UnitedStates!F2, in that order?", "path_down",
         shortest_path(bfs(down, base), "UnitedStates!F2")),
        ("Which formula cells have matching left and right formula patterns but a different reference pattern "
         "of their own? Exclude formulas with hardcoded numeric literals.", "set", sorted(plan.errors["a"])),
        ("Which formulas contain hardcoded numeric literals? Return objects with cell and literals. "
         "Keep each literal as the string written in the formula.", "objs_literals",
         sorted(plan.errors["b"], key=lambda error: error["cell"])),
        ("Which assumption input cells are never referenced by any formula?", "set",
         sorted(cell for cell in plan.inputs.values() if not down[cell])),
        ("Which cells copy an assumption as a literal while their left and right neighbors directly reference "
         "that assumption? Return objects with cell and source.", "objs_source",
         sorted(plan.errors["d"], key=lambda error: error["cell"])),
        ("Does the workbook contain a circular reference?", "bool", visited != len(up)),
        (f'What is the input cell with the heading "{fx_label}"?', "cell", fx),
        (f'What is the input cell with the heading "{reserve_label}"?', "cell", reserve),
        list_or_count(upstream_inputs,
                      f"Which cells on Assumptions are upstream of the final annual net operating profit in {profit}?",
                      f"How many distinct cells on Assumptions are upstream of the final annual net operating profit "
                      f"in {profit}, including indirect references?"),
    ]
    return {
        "instructions": (
            "Use Sheet!A1 addresses. Set answers and object arrays are sorted by cell address. "
            "Path answers include both endpoints in traversal order. The gold gives one shortest path "
            "where multiple paths qualify."
        ),
        "questions": [
            {"id": f"E{index:02}", "prompt": prompt, "type": kind, "gold": gold}
            for index, (prompt, kind, gold) in enumerate(cases, 1)
        ],
    }


def generate(folder, region_count, year_count):
    folder.mkdir(parents=True, exist_ok=True)
    plan = build_plan(region_count, year_count)
    large = (region_count, year_count) == (len(REGIONS), DEFAULT_YEARS)
    scale = "large" if large else "medium"
    for kind, entries in plan.errors.items():
        if len(entries) != 2:
            raise ValueError(f"Expected two planted errors of kind {kind}, got {entries}")
    write_workbook(folder / f"{scale}_plan.xlsx", plan)
    design_path = folder / ("design_refs.json" if large else "design_refs_medium.json")
    write_json(design_path, plan.references)
    refs = json.loads(design_path.read_text(encoding="utf-8"))
    write_json(folder / f"questions_{scale}.json", evaluation_questions(plan, refs, count_long_lists=not large))
    values = {}
    rows = []
    for cell, value in plan.values.items():
        sheet, address = cell.split("!")
        values.setdefault(sheet, {})[address] = value
        rows.append({"cell": cell, "value": value, "formula": plan.formulas.get(cell)})
    write_json(folder / f"values_{scale}.json", values)
    write_json(folder / f"formulas_{scale}.json", rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output-dir", type=Path, default=ROOT)
    cli.add_argument("--regions", type=int, default=len(REGIONS), help="number of regional sheets (default: %(default)s)")
    cli.add_argument("--years", type=int, default=DEFAULT_YEARS, help="number of plan years (default: %(default)s)")
    args = cli.parse_args()
    if not 1 <= args.regions <= len(REGIONS):
        cli.error(f"--regions must be between 1 and {len(REGIONS)}")
    if not 1 <= args.years <= MAX_YEARS:
        cli.error(f"--years must be between 1 and {MAX_YEARS}")
    generate(args.output_dir, args.regions, args.years)
