import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { answerQuestion, EXAMPLES, execute, initEngine, loadGraph } from './engine.js';

const local = (path) => new URL(path, import.meta.url);
const readJson = async (path) => JSON.parse(await readFile(local(path), 'utf8'));
const [transfer, expected, bytes] = await Promise.all([
  readJson('./graph_export.json'),
  readJson('./verification/sample_expected.json'),
  readFile(local('./vendor/relate/relate_bg.wasm')),
]);

await initEngine(bytes);
const db = loadGraph(transfer);
try {
  const counts = Object.fromEntries(
    ['nodes', 'relationships'].map((key) => [key, execute(db, transfer.counts_cypher[key])[0].count]),
  );
  assert.deepEqual(counts, { nodes: 223, relationships: 503 });
  console.log(`Graph reload: ${counts.nodes} nodes, ${counts.relationships} relationships`);

  const [upstream, impact, audit] = EXAMPLES.map(({ question }) => answerQuestion(db, question));
  for (const [answer, key, count] of [[upstream, 'Q1', 151], [impact, 'Q2', 46]]) {
    assert.equal(answer.count, count);
    assert.deepEqual(answer.source, expected[key].source);
    assert.deepEqual(answer.rows, expected[key].cells);
    assert.ok(answer.queries.at(-1).text.includes('shortestPath'));
    console.log(`${key}: ${count} ${answer.kind === 'impact' ? 'downstream' : 'upstream'} cells; all rows and paths match`);
  }
  assert.equal(audit.count, 4);
  const findings = Object.fromEntries(Object.keys(expected.audit).map((rule) => [
    rule, audit.rows.filter((row) => row.rule === rule).map(({ rule, reason, ...row }) => row),
  ]));
  assert.deepEqual(findings, expected.audit);
  console.log('Q3: 4 audit findings; all four rows match');

  for (const term of ['FX rate', 'assumptions!b2', 'FX_Rate']) {
    assert.deepEqual(answerQuestion(db, term).rows.map(({ cell }) => cell), ['Assumptions!B2']);
  }
  assert.equal(answerQuestion(db, 'Profit').count, 13);
  assert.ok(answerQuestion(db, 'Jan').rows.some(({ cell }) => cell === 'Summary!B1'));
  assert.equal(answerQuestion(db, 'no such workbook heading').count, 0);
  console.log('Lookup: exact cell, defined name, row and column headings, and no-match cases pass');
} finally {
  db.free();
}

try {
  const native = await (await import('./vendor/relate/relate.js')).RelateDb.open('data/sample_plan.rl');
  native.free();
  console.log('Quirk probe: WASM opens native .rl paths');
} catch (error) {
  assert.match(String(error), /OPFS open requires an opfs:\/\/name URI/);
  console.log(`Quirk probe: WASM rejects native .rl paths (${error})`);
}

const largeBytes = await readFile(local('./large_export.json'), 'utf8');
assert.ok(Buffer.byteLength(largeBytes) < 8_000_000);
const large = JSON.parse(largeBytes);
assert.equal(large.graph.cells.filter(({ is_formula }) => is_formula).length, 7357);
const largeDb = loadGraph(large);
try {
  const result = answerQuestion(largeDb, 'upstream Summary!D5', 'Assumptions!B5');
  assert.equal(result.source.cell, 'Summary!D5');
  assert.ok(result.rows.find((row) => row.cell === 'Assumptions!B5').path.length > 1);
  console.log(`Large graph: 7,357 formulas; ${result.count.toLocaleString('en-US')} upstream cells from Summary!D5`);
} finally {
  largeDb.free();
}
