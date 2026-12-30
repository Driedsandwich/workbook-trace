"""Extract lexical Excel A1 dependencies, marking unresolved references."""

from datetime import date, time, timedelta
from itertools import product
import json
from pathlib import Path
import re

from openpyxl import load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import Token, TokenizerError
from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

MAX_RANGE_CELLS = 10_000
A1 = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)([1-9][0-9]{0,6})")
A1_RANGE = re.compile(rf"{A1.pattern}(?::{A1.pattern})?")
EXTERNAL = re.compile(r"\[[^\]]+\][^!]*!")


def cell_id(sheet, ref):
    return f"{sheet}!{ref}"


def scalar(value):
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return value


def split_target(value):
    if "!" not in value:
        return None, value
    sheet, coordinate = value.rsplit("!", 1)
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, coordinate


def expand(sheet, coordinate):
    if not A1_RANGE.fullmatch(coordinate):
        raise ValueError(f"unsupported reference: {coordinate}")
    col1, row1, col2, row2 = range_boundaries(coordinate.upper())
    lo_col, hi_col = sorted((col1, col2))
    lo_row, hi_row = sorted((row1, row2))
    if not (1 <= lo_col <= hi_col <= 16384 and 1 <= lo_row <= hi_row <= 1048576):
        raise ValueError(f"invalid range: {coordinate}")
    if (hi_col - lo_col + 1) * (hi_row - lo_row + 1) > MAX_RANGE_CELLS:
        raise ValueError(f"range exceeds {MAX_RANGE_CELLS} cells: {coordinate}")
    return [(sheet, f"{get_column_letter(col)}{row}") for row, col in product(
        range(lo_row, hi_row + 1), range(lo_col, hi_col + 1)
    )]


def normalized_reference(value, row, col):
    sheet, coordinate = split_target(value)
    if not A1_RANGE.fullmatch(coordinate):
        return value.casefold()

    def relative(match):
        col_lock, letters, row_lock, digits = match.groups()
        index = column_index_from_string(letters.upper())
        x = f"${index}" if col_lock else f"[{index - col}]"
        y = f"${digits}" if row_lock else f"[{int(digits) - row}]"
        return f"C{x}R{y}"

    prefix = "" if sheet is None else f"{sheet.casefold()}!"
    return prefix + A1.sub(relative, coordinate)


def reference_tokens(formula):
    tokens = Tokenizer(formula).items
    result = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        end, value = i, token.value
        if token.subtype == Token.RANGE:
            while end + 2 < len(tokens):
                space, right = tokens[end + 1:end + 3]
                if (space.type != Token.WSPACE or right.subtype != Token.RANGE
                        or not (value.endswith(":") or right.value.startswith(":"))):
                    break
                value += right.value
                end += 2
            if end > i:
                sheet, area = split_target(value)
                if ":" in area and A1_RANGE.fullmatch(area) and not any(c in (sheet or "") for c in ":["):
                    token.value = value
                    i = end
        result.append(token)
        i += 1
    return result


def defined_ranges(wb, sheet_names):
    names = {}
    groups = [(None, wb.defined_names)] + [(ws.title, ws.defined_names) for ws in wb.worksheets]
    for scope, mapping in groups:
        for definition in mapping.values():
            targets = set()
            issues = []
            try:
                parts = [token for token in Tokenizer("=" + definition.value).items if token.type != Token.WSPACE]
                if (definition.type != "RANGE" or len(parts) % 2 == 0
                        or any(token.subtype != Token.RANGE for token in parts[::2])
                        or any((token.type, token.value) != (Token.OP_IN, ",") for token in parts[1::2])):
                    raise ValueError(f"unsupported defined name: {definition.attr_text}")
                for sheet, area in definition.destinations:
                    sheet = sheet.replace("''", "'")
                    if sheet.casefold() not in sheet_names:
                        raise ValueError(f"unresolved named-range sheet: {sheet}")
                    targets.update(expand(sheet_names[sheet.casefold()], area))
                if not targets:
                    raise ValueError(f"unresolved defined name: {definition.attr_text}")
            except (ValueError, AttributeError, TokenizerError, IndexError) as error:
                issues.append(str(error))
            names[(scope, definition.name.casefold())] = {
                "id": f"{scope or ''}!{definition.name}", "name": definition.name,
                "scope": scope, "definition": definition.attr_text,
                "targets": sorted(targets), "issues": issues,
            }
    return names


def formula_dependencies(formula, sheet, names, sheet_names, row, col):
    references, used_names, issues = set(), set(), set()
    numbers, shape = [], []
    try:
        tokens = reference_tokens(formula) if formula else []
        if not tokens:
            raise ValueError("unsupported formula object or empty formula")
    except (TokenizerError, ValueError) as error:
        return references, used_names, [str(error)], numbers, None, False

    for i, token in enumerate(tokens):
        if token.type == Token.WSPACE:
            if 0 < i < len(tokens) - 1 and all(
                neighbor.type == Token.OPERAND and neighbor.subtype == Token.RANGE
                for neighbor in (tokens[i - 1], tokens[i + 1])
            ):
                issues.add("unsupported range intersection")
            continue
        value = token.value
        fingerprint = value.upper() if token.type == Token.FUNC else value
        if token.type == Token.FUNC and token.subtype == Token.OPEN:
            function = value[:-1].split(".")[-1].upper()
            if function in {"INDIRECT", "OFFSET"}:
                issues.add(f"dynamic reference: {function}")
        if token.type == Token.OPERAND and token.subtype == Token.NUMBER:
            numbers.append(value)
        if token.type == Token.OPERAND and token.subtype == Token.RANGE:
            # openpyxl splits a deleted sheet's #REF! from its attached address.
            if i and tokens[i - 1].subtype == Token.ERROR and tokens[i - 1].value == "#REF!":
                continue
            fingerprint = normalized_reference(value, row, col)
            target_sheet, coordinate = split_target(value)
            try:
                if EXTERNAL.search(value):
                    raise ValueError(f"external workbook: {value}")
                if target_sheet is not None and target_sheet.casefold() not in sheet_names:
                    raise ValueError(f"unresolved or 3D sheet: {target_sheet}")
                target_sheet = sheet if target_sheet is None else sheet_names[target_sheet.casefold()]
                name_key = coordinate.casefold()
                named = names.get((target_sheet, name_key)) or names.get((None, name_key))
                if named is not None:
                    used_names.add(named["id"])
                    references.update(named["targets"])
                    issues.update(named["issues"])
                else:
                    references.update(expand(target_sheet, coordinate))
            except ValueError as error:
                issues.add(str(error))
        if token.type == Token.OPERAND and token.subtype == Token.ERROR and value.upper() == "#REF!":
            issues.add("broken reference: #REF!")
        shape.append((token.type, token.subtype, fingerprint))
    direct = len(shape) == 1 and shape[0][:2] == (Token.OPERAND, Token.RANGE)
    return references, used_names, sorted(issues), numbers, json.dumps(shape, ensure_ascii=False), (
        direct and len(references) == 1 and not issues
    )


def parse(path, input_sheets=("Assumptions",)):
    book = load_workbook(path, data_only=False)
    try:
        cached = load_workbook(path, data_only=True)
        try:
            return extract(book, cached, input_sheets)
        finally:
            cached.close()
    finally:
        book.close()


def extract(book, cached, input_sheets):
    sheet_names = {ws.title.casefold(): ws.title for ws in book.worksheets}
    assumption_sheets = {name.casefold() for name in input_sheets}
    names = defined_ranges(book, sheet_names)
    cells, references, uses = {}, [], []
    needed = {tuple(target) for name in names.values() for target in name["targets"]}
    for ws in book.worksheets:
        # The loaded cells are sparse; iter_rows() would create the entire used rectangle.
        for _, source in sorted(ws._cells.items()):
            if source.value is None:
                continue
            ref = source.coordinate
            is_formula = source.data_type == "f"
            formula = source.value if is_formula and isinstance(source.value, str) else None
            if is_formula and formula is None:
                formula = getattr(source.value, "text", None)
            value = cached[ws.title][ref].value if is_formula else source.value
            heading = ws._cells.get((source.row, 1))
            label = (heading.value if source.column > 1 and source.row > 1
                     and heading is not None and heading.data_type == "s" else None)
            period = None
            if label:
                column_heading = ws.cell(1, source.column)
                period = column_heading.value
                if column_heading.data_type == "f" and not isinstance(period, str):
                    period = cached[ws.title].cell(1, source.column).value
            # Assumption inputs are labelled scalar literals on configured sheets.
            is_input = (
                ws.title.casefold() in assumption_sheets and label is not None and not is_formula
                and source.data_type not in {"s", "e"}
            )
            cell = cell_id(ws.title, ref)
            issues, literals, fingerprint, direct = [], [], None, False
            if is_formula:
                refs, used, issues, literals, fingerprint, direct = formula_dependencies(
                    formula, ws.title, names, sheet_names, source.row, source.column
                )
                if not isinstance(source.value, str):
                    issues = sorted(set(issues) | {f"formula object: {type(source.value).__name__}"})
                needed.update(refs)
                references.extend({"from": cell, "to": cell_id(*dest)} for dest in sorted(refs))
                uses.extend({"from": cell, "to": name} for name in sorted(used))
            cells[(ws.title, ref)] = {
                "id": cell, "sheet": ws.title, "ref": ref, "row": source.row, "col": source.column,
                "value": scalar(value), "formula": formula, "is_formula": is_formula, "is_input": is_input,
                "label": label, "period": scalar(period), "formula_shape": fingerprint,
                "literals": literals, "trace_issues": issues, "direct_ref": direct and not issues,
                "is_blank": False,
            }
    for sheet, ref in sorted(needed - cells.keys()):
        bounds = range_boundaries(ref)
        cells[(sheet, ref)] = {
            "id": cell_id(sheet, ref), "sheet": sheet, "ref": ref, "row": bounds[1], "col": bounds[0],
            "value": None, "formula": None, "is_formula": False, "is_input": False, "label": None,
            "period": None, "formula_shape": None, "literals": [], "trace_issues": [],
            "direct_ref": False, "is_blank": True,
        }
    formula_cells = [cell for cell in cells.values() if cell["is_formula"]]
    blocked = [cell for cell in formula_cells if cell["trace_issues"]]
    named = [{**name, "targets": [cell_id(*target) for target in name["targets"]]} for name in names.values()]
    return {
        "sheets": [ws.title for ws in book.worksheets], "cells": list(cells.values()),
        "references": references, "named_ranges": named, "uses_names": uses,
        "coverage": {
            "formulas": len(formula_cells), "traceable": len(formula_cells) - len(blocked),
            "untraceable": [{"cell": cell["id"], "reasons": cell["trace_issues"]} for cell in blocked],
            "cached_formula_values": sum(cell["value"] is not None for cell in formula_cells),
        },
    }
