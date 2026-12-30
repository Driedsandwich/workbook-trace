import assert from 'node:assert/strict';
import test from 'node:test';
import { graphFromWorkbook } from '../web/workbook-graph.js';

test('spaces around a range colon keep all cells on the qualified sheet', () => {
  const sheet = "Owner's 表!";
  const expected = ['B4', 'B5', 'C4', 'C5', 'D4', 'D5'].map((ref) => `${sheet}!${ref}`);
  for (const operator of [' : ', ': ', ' :']) {
    const formula = `=MAX('Owner''s 表!'!D$5${operator}$B4)`;
    const graph = graphFromWorkbook({
      sheets: [
        { name: 'Calc', cells: [{ ref: 'E1', isFormula: true, formula, value: null }] },
        { name: sheet, cells: [] },
      ],
      names: [],
    });
    assert.deepEqual(graph.references.map(({ to }) => to), expected, formula);
    assert.deepEqual(graph.cells.find(({ id }) => id === 'Calc!E1').trace_issues, []);
  }
});
