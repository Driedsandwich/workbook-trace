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

test('a labelled ISO date is an assumption input, and plain text is not', () => {
  const cell = (ref, value, valueType) => ({ ref, value, valueType, isFormula: false, formula: null });
  const graph = graphFromWorkbook({
    sheets: [{ name: 'Assumptions', cells: [
      cell('A2', 'Start', 's'), cell('B2', '2026-04-01', 'd'),
      cell('A3', 'Note', 's'), cell('B3', '2026-04-01', 's'),
      cell('A4', 'Serial', 's'), cell('B4', 46113, null),
    ] }],
    names: [],
  });
  const input = (ref) => graph.cells.find(({ id }) => id === `Assumptions!${ref}`).is_input;
  assert.deepEqual(['B2', 'B3', 'B4'].map(input), [true, false, true]);
});
