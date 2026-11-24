"""Verify full-text and toy vector lookup combined with variable-length impact."""

import argparse
import json
from pathlib import Path

import relate

from build_graph import export_graph, load
from parse_workbook import ROOT, write_json
from queries import FIND_CELL, find_cell, run, search_terms, trace

FULLTEXT_IMPACT = """
CALL db.index.fulltext.queryNodes('cell_labels', $search) YIELD node, score
WITH node, score ORDER BY score DESC, node.id LIMIT 1
MATCH (target:Cell) WHERE target <> node
MATCH p=shortestPath((node)<-[:REFERENCES*1..]-(target))
RETURN node.id AS source, score, target.id AS cell, [n IN nodes(p) | n.id] AS path ORDER BY cell
""".strip()
VECTOR_EMBED = """
UNWIND $rows AS r MATCH (c:Cell {id: r.id})
SET c.label_vector = vector(r.values, 4, FLOAT32)
""".strip()
VECTOR_INDEX = """
CREATE VECTOR INDEX cell_vectors FOR (c:Cell) ON c.label_vector
OPTIONS {indexConfig: {`vector.dimensions`: 4, `vector.similarity_function`: 'cosine'}}
""".strip()
VECTOR_IMPACT = """
CALL db.index.vector.queryNodes('cell_vectors', 1, $vector) YIELD node, score
MATCH (target:Cell) WHERE target <> node
MATCH p=shortestPath((node)<-[:REFERENCES*1..]-(target))
RETURN node.id AS source, score, target.id AS cell, [n IN nodes(p) | n.id] AS path ORDER BY cell
""".strip()
VOCAB = ("fx", "rate", "price", "cost")


def toy_vector(label):
    words = label.casefold().split()
    return [float(words.count(word)) for word in VOCAB]


def check(rows, impact):
    source_ok = {row["source"] for row in rows} == {impact["source"]["cell"]}
    expected = {row["cell"]: row["path"] for row in impact["cells"]}
    actual = {row["cell"]: row["path"] for row in rows}
    if not source_ok or actual.keys() != expected.keys():
        raise RuntimeError("Search + traversal differed from standalone impact")
    return {"hit": rows[0]["source"], "score": rows[0]["score"], "downstream_count": len(rows),
            "same_endpoints_as_Q2": True, "same_paths_as_Q2": actual == expected, "rows": rows}


def probe(path):
    text = "FX rate"
    with relate.connect(str(path), read_only=True) as source:
        lookup = find_cell(source, text)
        if [row["cell"] for row in lookup] != ["Assumptions!B2"]:
            raise RuntimeError(f"Unexpected full-text lookup: {lookup}")
        params = {"search": search_terms(text)}
        quote_probe = run(source, FIND_CELL, {"search": '"FX rate"', "limit": 10})
        impact = trace(source, "Assumptions!B2", downstream=True)
        fulltext = check(run(source, FULLTEXT_IMPACT, params), impact)
        data = export_graph(source)
    with relate.connect(":memory:") as db:
        load(db, data)
        embeddings = []
        for cell in data["cells"]:
            if cell["is_input"] and cell.get("label"):
                values = toy_vector(cell["label"])
                if any(values):
                    embeddings.append({"id": cell["id"], "values": values})
        db.execute(VECTOR_EMBED, {"rows": embeddings}).consume()
        db.execute(VECTOR_INDEX).consume()
        vector = check(run(db, VECTOR_IMPACT, {"vector": toy_vector(text)}), impact)
    return {
        "query_text": text, "find_cell": lookup, "quoted_phrase_probe": quote_probe,
        "fulltext_impact": fulltext, "vector_impact": vector, "vector_dimensions": list(VOCAB),
        "vector_indexed_cells": len(embeddings),
        "cypher": {"find_cell": FIND_CELL, "fulltext_impact": FULLTEXT_IMPACT, "vector_embed": VECTOR_EMBED,
                   "vector_index": VECTOR_INDEX, "vector_impact": VECTOR_IMPACT},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "plan.rl")
    parser.add_argument("--output", type=Path, default=ROOT / "search_results.json")
    args = parser.parse_args()
    result = probe(args.db)
    write_json(args.output, result)
    print(json.dumps({key: {field: value for field, value in result[key].items() if field != "rows"}
                      for key in ("fulltext_impact", "vector_impact")}))
