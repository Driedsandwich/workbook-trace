"""Run WorkbookTrace and return one JSON result on stdout."""

import argparse
import json
from pathlib import Path
import sys

import relate

from . import queries
from .build_graph import build
from .parse_workbook import parse


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"error": message}))
        self.exit(2)


def main():
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/sample_plan.rl"), help="Relate store to read")
    commands = parser.add_subparsers(dest="command", required=True)

    builder = commands.add_parser("build", help="Build an .rl store from an .xlsx workbook")
    builder.add_argument("workbook", type=Path)
    builder.add_argument("output", type=Path)
    builder.add_argument("--replace", action="store_true")
    builder.add_argument("--export", type=Path, help="Write a JSON graph export for the browser")
    builder.add_argument("--input-sheet", action="append", help="Sheet with labelled inputs. Repeat as needed.")
    commands.add_parser("summary")
    for name in ("upstream", "impact"):
        commands.add_parser(name).add_argument("cell", help="Sheet!A1")
    for name in ("path", "reaches"):
        pair = commands.add_parser(name)
        pair.add_argument("start", help="Sheet!A1")
        pair.add_argument("end", help="Sheet!A1")
    commands.add_parser("audit")
    find = commands.add_parser("find")
    find.add_argument("text")
    find.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    try:
        if args.command == "build":
            if args.export and args.export.resolve() == args.workbook.resolve():
                raise ValueError("Graph export and input workbook must have different paths")
            result = build(parse(args.workbook, args.input_sheet or ("Assumptions",)), args.output,
                           replace=args.replace, export_path=args.export)
        else:
            with relate.connect(str(args.db), read_only=True) as db:
                result = read_command(db, args)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1
    return 0


def read_command(db, args):
    if args.command == "summary":
        return queries.summary(db)
    if args.command in ("upstream", "impact"):
        return queries.trace(db, args.cell, downstream=args.command == "impact")
    if args.command == "path":
        return queries.shortest_path(db, args.start, args.end)
    if args.command == "reaches":
        return queries.reaches(db, args.start, args.end)
    if args.command == "audit":
        return queries.audit_report(db)
    return {"cells": queries.find_cell(db, args.text, args.limit)}


if __name__ == "__main__":
    sys.exit(main())
