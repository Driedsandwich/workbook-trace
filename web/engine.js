import initRelate, { RelateDb } from './vendor/relate/relate.js';
import { UPSTREAM, IMPACT, GET_CELL, AUDIT } from './cypher.js';

export const EXAMPLES = [
  { kind: 'upstream', question: 'Where does Profit JPY · Annual come from?' },
  { kind: 'impact', question: 'What changes if FX rate moves?' },
  { kind: 'audit', question: 'Which formulas look unusual?' },
];

const CELL_FIELDS = 'c.id AS cell, c.label AS label, c.value AS value, c.formula AS formula, c.trace_issues AS trace_issues';

const LOOKUP = `
MATCH (c:Cell)
WHERE toLower(c.id) = $term OR toLower(c.ref) = $term OR toLower(c.label) CONTAINS $term
   OR toLower(toString(c.period)) CONTAINS $term
   OR toLower(c.display_period) CONTAINS $term
   OR (c.row = 1 AND NOT c.is_formula AND
       (toLower(toString(c.value)) CONTAINS $term OR toLower(c.display_value) CONTAINS $term))
   OR EXISTS { MATCH (n:NamedRange)-[:RESOLVES_TO]->(c) WHERE toLower(n.name) = $term }
RETURN ${CELL_FIELDS}
ORDER BY cell`.trim();

const PROFIT = `
MATCH (c:Cell)
WHERE c.is_formula AND toLower(c.label) = 'profit jpy'
  AND toLower(toString(c.period)) = 'annual'
RETURN ${CELL_FIELDS}
ORDER BY cell`.trim();

// A date saved as text is an input too, but it is not a rate.
const FX_RATE = `
MATCH (c:Cell)
WHERE c.is_input AND c.value <> toString(c.value) AND (toLower(c.label) = 'fx rate' OR c.id = $id)
RETURN ${CELL_FIELDS}
ORDER BY cell`.trim();

const CELL_DISPLAY = `
UNWIND $rows AS r MATCH (c:Cell {id: r.id})
SET c.display_value = r.display_value, c.display_period = r.display_period`.trim();

const AUDIT_TITLES = {
  a: 'Formula differs from both neighbors',
  b: 'Hardcoded number in formula',
  c: 'Unused assumption',
  d: 'Value replaces an assumption reference',
};

export const sampleName = 'sample_plan.xlsx';

export function execute(db, cypher, params) {
  const result = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
  if (result.error) {
    throw new Error(typeof result.error === 'string' ? result.error : JSON.stringify(result.error));
  }
  return result.rows;
}

export async function initEngine(bytes) {
  await initRelate(bytes ? { module_or_path: bytes } : undefined);
}

export function loadGraph({ graph, load_cypher: statements }) {
  const db = new RelateDb();
  try {
    // Retain the export's internal node and relationship order for shortest-path tie breaks.
    for (const [group, statement] of Object.entries(statements)) {
      const rows = graph[group];
      for (let offset = 0; offset < rows.length; offset += 1000) {
        execute(db, statement, { rows: rows.slice(offset, offset + 1000) });
      }
    }
    const formatted = graph.cells?.filter((cell) => cell.display_value != null || cell.display_period != null);
    if (formatted?.length) execute(db, CELL_DISPLAY, { rows: formatted });
    return db;
  } catch (error) {
    db.free();
    throw error;
  }
}

export function getFxCell(db, fxId = null) {
  const rows = execute(db, FX_RATE, { id: fxId });
  return rows.length === 1 ? rows[0] : null;
}

const normalize = (question) => question.trim().toLowerCase().replace(/\?$/, '').trim().replace(/\s+/g, ' ');

export function answerQuestion(db, question, fxId = null) {
  const term = question.trim().toLowerCase();
  const directed = /^(upstream|impact)\s+(.+!.+)$/i.exec(question.trim());
  const kind = directed?.[1].toLowerCase()
    ?? EXAMPLES.find((example) => normalize(example.question) === normalize(question))?.kind
    ?? 'lookup';
  const queries = [];
  const run = (title, text, params) => {
    queries.push({ title, text, params });
    return execute(db, text, params);
  };

  if (kind === 'lookup') {
    if (!term) throw new Error('Enter a cell address or row heading.');
    const rows = run('Find cells', LOOKUP, { term });
    return { kind, rows, count: rows.length, queries };
  }

  if (kind === 'audit') {
    const rows = Object.entries(AUDIT).flatMap(([rule, cypher]) =>
      run(AUDIT_TITLES[rule], cypher).map((row) => ({ ...row, rule, reason: AUDIT_TITLES[rule] })),
    );
    return { kind, rows, count: rows.length, queries };
  }

  const upstream = kind === 'upstream';
  const focus = directed?.[2].trim() ?? (upstream ? 'Profit JPY · Annual' : 'FX rate');
  const candidates = directed
    ? run('Locate starting cell', `MATCH (c:Cell) WHERE toLower(c.id) = $term RETURN ${CELL_FIELDS}`, { term: focus.toLowerCase() })
    : run(`Locate ${focus}`, upstream ? PROFIT : FX_RATE, upstream ? undefined : { id: fxId });
  if (candidates.length !== 1) {
    const message = candidates.length
      ? `Several cells match ${focus}. Look up their addresses to inspect them.`
      : `No ${focus} cell was found in this workbook.`;
    return { kind, message, rows: [], queries };
  }

  const params = { id: candidates[0].cell };
  const [source] = run('Read starting cell', GET_CELL, params);
  const rows = run(upstream ? 'Trace upstream' : 'Trace downstream', upstream ? UPSTREAM : IMPACT, params);
  return { kind, source, rows, count: rows.length, queries };
}

export function changeFxRate(db, cell, value) {
  execute(db, 'MATCH (c:Cell {id: $id}) SET c.value = $value, c.display_value = null', { id: cell, value });
}

export function countFxReach(db, cell) {
  return execute(db, IMPACT, { id: cell }).length;
}
