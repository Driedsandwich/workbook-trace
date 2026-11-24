// Dependency and audit statements from the CellTrace spike (queries.py).

export const UPSTREAM = `MATCH (start:Cell {id: $id}), (target:Cell)
WHERE target <> start
MATCH p=shortestPath((start)-[:REFERENCES*1..]->(target))
RETURN target.id AS cell, length(p) AS hops, [n IN nodes(p) | n.id] AS path,
       target.value AS value, target.formula AS formula, target.trace_issues AS trace_issues
ORDER BY cell`;

export const IMPACT = `MATCH (start:Cell {id: $id}), (target:Cell)
WHERE target <> start
MATCH p=shortestPath((start)<-[:REFERENCES*1..]-(target))
RETURN target.id AS cell, length(p) AS hops, [n IN nodes(p) | n.id] AS path,
       target.value AS value, target.formula AS formula, target.trace_issues AS trace_issues
ORDER BY cell`;

export const GET_CELL = `MATCH (c:Cell {id: $id})
RETURN c.id AS cell, c.label AS label, c.value AS value, c.formula AS formula,
       c.is_formula AS is_formula, c.is_input AS is_input, c.trace_issues AS trace_issues`;

export const AUDIT = {
  a: `MATCH (l:Cell), (c:Cell), (r:Cell)
WHERE l.sheet = c.sheet AND r.sheet = c.sheet AND l.row = c.row AND r.row = c.row
  AND l.col = c.col - 1 AND r.col = c.col + 1
  AND l.is_formula AND c.is_formula AND r.is_formula
  AND size(l.trace_issues) = 0 AND size(c.trace_issues) = 0 AND size(r.trace_issues) = 0
  AND l.formula_shape = r.formula_shape AND c.formula_shape <> l.formula_shape
  AND size(c.literals) = 0
RETURN c.id AS cell, c.formula AS formula, l.id AS left, r.id AS right ORDER BY cell`,
  b: `MATCH (c:Cell) WHERE c.is_formula AND size(c.literals) > 0
RETURN c.id AS cell, c.formula AS formula, c.literals AS literals ORDER BY cell`,
  c: `MATCH (c:Cell) WHERE c.is_input AND NOT EXISTS { MATCH (:Cell)-[:REFERENCES]->(c) }
RETURN c.id AS cell, c.label AS label, c.value AS value ORDER BY cell`,
  d: `MATCH (l:Cell)-[:REFERENCES]->(input:Cell)<-[:REFERENCES]-(r:Cell), (c:Cell)
WHERE l.sheet = c.sheet AND r.sheet = c.sheet AND l.row = c.row AND r.row = c.row
  AND l.col = c.col - 1 AND r.col = c.col + 1
  AND l.direct_ref AND r.direct_ref AND l.formula_shape = r.formula_shape
  AND NOT c.is_formula AND input.is_input AND c.label = input.label AND c.value = input.value
RETURN c.id AS cell, input.id AS source, c.value AS value, l.id AS left, r.id AS right ORDER BY cell`,
};
