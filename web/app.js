import { answerQuestion, changeFxRate, countFxReach, EXAMPLES, getFxCell, initEngine, loadGraph, sampleName } from './engine.js';
import { cellHeading, edgeKey, makeGraph } from './graph.js';

const find = (id) => document.getElementById(id);
const answerBody = find('answer');
const question = find('question');
const askButton = find('ask-button');
const exampleGroup = find('examples');
const announcement = find('announcement');
const drawer = find('query-drawer');
const fxInput = find('fx-value');
const fxApply = find('fx-apply');
const fxReach = find('fx-reach');
const filePicker = find('workbook-file');
const dropBox = find('drop-box');
const fileStatus = find('file-status');
const useSample = find('use-sample');
const useLarge = find('use-large');
const dialog = find('mcp-dialog');
const number = new Intl.NumberFormat('en-US');
const largeProfitQuestion = 'Where does Net operating profit (USD) · FY 2029 come from?';

const modes = {
  upstream: { title: 'Upstream trace', countLabel: 'upstream cell', hint: 'cells this formula depends on' },
  impact: { title: 'Downstream impact', countLabel: 'downstream cell', hint: 'cells that may change when this input changes' },
  audit: { title: 'Workbook audit', countLabel: 'audit finding' },
  lookup: { title: 'Cell lookup', countLabel: 'matching cell' },
};

let db;
let graph;
let cellsById;
let paintGraph;
let fx;
let fxId;
let answer;
let selected;
let selectedRule;
let pathList;
let cellData;
let pathMeta;
let sampleTransfer;
let importing = false;
let currentQuestion;

function el(tag, className, content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content != null) element.textContent = content;
  return element;
}

function localValue(cell) {
  const value = cell.display_value ?? cell.value;
  return value == null ? '—' : String(value);
}

function installGraph(nextDb, nextGraph, filename) {
  db?.free();
  db = nextDb;
  graph = nextGraph;
  cellsById = new Map(graph.cells.map((cell) => [cell.id, cell]));
  paintGraph = makeGraph(find('graph'), graph, (id) => {
    if (answer?.rows.some((row) => row.cell === id) || answer?.source?.cell === id) {
      selectCell(id, id === selected ? selectedRule : undefined);
    } else {
      ask(id);
    }
  });
  const graphMeta = `${graph.sheets.length} sheets · ${graph.cells.length} cells`;
  find('graph-meta').textContent = graphMeta;
  find('file-name').textContent = filename;
  find('file-name').title = filename;
  find('graph').scrollTo(0, 0);
  find('graph').tabIndex = 0;
  find('graph').setAttribute('aria-label', 'Scrollable dependency graph');
}

function showQueryLog(queries) {
  drawer.hidden = !queries.length;
  const list = queries.map(({ title, text, params }) => {
    const container = el('div');
    const cypher = el('pre');
    const parameters = params ? `\n\nParameters ${JSON.stringify(params)}` : '';
    cypher.append(el('code', '', text + parameters));
    container.append(el('h3', '', title), cypher);
    return container;
  });
  find('queries').replaceChildren(...list);
}

function findingEvidence(finding) {
  switch (finding.rule) {
    case 'a': return `${finding.formula} · neighbors ${finding.left} and ${finding.right}`;
    case 'b': return `${finding.formula} · literal ${finding.literals.join(', ')}`;
    case 'c': return `Value ${localValue(cellsById.get(finding.cell))}`;
    case 'd': return `Value ${localValue(cellsById.get(finding.cell))} · expected reference suggested by neighbors: ${finding.source}`;
  }
}

function defaultSelection(result) {
  const preferred = result.kind === 'upstream' ? fx?.cell : fxId ? 'Summary!D5' : 'Summary!N4';
  if (result.source) {
    const candidate = result.rows.find((row) => row.cell === preferred);
    const longest = result.rows.reduce((best, row) => !best || row.hops > best.hops ? row : best, null);
    return candidate?.cell ?? longest?.cell ?? result.source.cell;
  }
  return result.rows[0]?.cell;
}

function showAnswerError(message) {
  answer = null;
  const answerType = find('answer-type');
  answerType.textContent = '';
  answerType.classList.remove('term-hint');
  answerType.removeAttribute('title');
  answerBody.replaceChildren(el('p', '', message));
  answerBody.setAttribute('aria-busy', 'false');
  announcement.textContent = message;
  showQueryLog([]);
  if (paintGraph) {
    paintGraph({ description: 'Workbook cells. No answer path is selected.' });
    find('graph-selection').textContent = '';
  }
}

function renderAnswer(result) {
  answer = result;
  selected = defaultSelection(result);
  pathList = null;
  cellData = null;
  const mode = modes[result.kind];
  const answerType = find('answer-type');
  answerType.textContent = mode.title;
  answerType.classList.toggle('term-hint', Boolean(mode.hint));
  if (mode.hint) answerType.title = mode.hint;
  else answerType.removeAttribute('title');
  answerBody.replaceChildren();
  answerBody.setAttribute('aria-busy', 'false');
  showQueryLog(result.queries);

  if (result.message) {
    answerBody.append(el('p', '', result.message));
    announcement.textContent = result.message;
    selectCell();
    return;
  }

  const hero = el('div', 'hero-answer');
  const metrics = el('div', 'count-line');
  const countLabel = mode.countLabel + (result.count === 1 ? '' : 's');
  const countCaption = el('span', 'count-label', countLabel);
  if (mode.hint) {
    countCaption.classList.add('term-hint');
    countCaption.title = mode.hint;
  }
  metrics.append(el('strong', 'result-count', number.format(result.count)), countCaption);
  hero.append(metrics);
  if (result.source) {
    const context = el('p', 'secondary answer-context');
    const cell = cellsById.get(result.source.cell);
    const displayName = cellHeading(cell);
    const detail = result.source.formula ?? localValue(cell);
    context.append(`${displayName} · `, el('code', '', result.source.cell), ' · ', el('code', '', detail));
    hero.append(context);
  }
  answerBody.append(hero);
  announcement.textContent = `${result.count} ${countLabel}`;

  if (result.source) {
    const pathBar = el('div', 'path-bar');
    pathMeta = el('span', 'secondary');
    pathBar.append(el('h3', '', 'Selected dependency path'), pathMeta);
    pathList = el('ol', 'path-list');
    answerBody.append(pathBar, pathList);
  }

  if (result.kind === 'audit' && result.count) {
    const findings = el('ul', 'finding-list');
    for (const finding of result.rows) {
      const item = el('li');
      const button = el('button', 'finding-button');
      button.type = 'button';
      button.dataset.cell = finding.cell;
      button.dataset.rule = finding.rule;
      button.append(
        el('code', '', finding.cell),
        el('span', 'secondary', cellHeading(cellsById.get(finding.cell))),
        el('strong', '', finding.reason),
        el('span', 'secondary', findingEvidence(finding)),
      );
      button.addEventListener('click', () => selectCell(finding.cell, finding.rule));
      item.append(button);
      findings.append(item);
    }
    answerBody.append(findings);
  } else if (result.count) {
    const details = el('details', 'answer-list');
    details.open = result.kind === 'lookup';
    details.append(el('summary', '', result.kind === 'lookup' ? 'Matching cells' : `Explore all ${result.count} cells`));
    const grid = el('div', 'result-scroll cell-grid');
    for (const row of result.rows) {
      const button = el('button', 'cell-button', row.cell);
      button.type = 'button';
      button.dataset.cell = row.cell;
      button.title = cellHeading(cellsById.get(row.cell));
      button.addEventListener('click', () => selectCell(row.cell));
      grid.append(button);
    }
    details.append(grid);
    answerBody.append(details);
  } else {
    answerBody.append(el('p', 'secondary', result.source ? 'No other cells are reachable.' : 'No cells matched.'));
  }

  cellData = el('div', 'cell-data secondary');
  answerBody.append(cellData);
  selectCell(selected);
}

function selectCell(id, rule) {
  selected = id;
  const rows = answer?.rows ?? [];
  const row = rows.find((item) => item.cell === id && item.rule === rule)
    ?? rows.find((item) => item.cell === id);
  selectedRule = row?.rule;
  const cell = cellsById.get(id);
  const reached = new Set(rows.map((item) => item.cell));
  const strongEdges = new Set();
  const routeCells = new Set();
  const path = row?.path ?? (answer?.source ? [answer.source.cell] : []);
  for (const point of path) routeCells.add(point);
  if (answer?.source) reached.add(answer.source.cell);

  if (path.length > 1) {
    const directed = answer.kind === 'impact' ? [...path].reverse() : path;
    directed.slice(1).forEach((to, i) => strongEdges.add(edgeKey({ from: directed[i], to })));
  } else if (cell && !answer.source) {
    const neighbors = new Set([id, row?.left, row?.right]);
    for (const edge of graph.references) {
      if (answer.kind === 'audit' ? neighbors.has(edge.from) : edge.from === id || edge.to === id) {
        strongEdges.add(edgeKey(edge));
      }
    }
  }

  if (pathList) {
    const hops = path.length - 1;
    pathMeta.textContent = `${hops} ${hops === 1 ? 'link' : 'links'}`;
    pathList.replaceChildren(...path.map((point) => {
      const step = cellsById.get(point);
      const item = el('li', 'path-step');
      const name = el('span', 'step-name', cellHeading(step));
      if (step.is_input && step.value != null) name.append(el('span', 'secondary', ` · ${localValue(step)}`));
      item.append(name, el('code', 'step-address', point));
      return item;
    }));
  }

  if (cellData) {
    cellData.replaceChildren();
    if (cell) {
      const detail = cell.is_formula ? cell.formula ?? 'Unresolved formula' : localValue(cell);
      cellData.append(el('strong', 'cell-heading', cellHeading(cell)), el('code', '', detail));
      if (cell.is_formula) {
        const cacheMessage = cell.value == null ? 'No cached formula value' : `Cached value ${localValue(cell)}`;
        cellData.append(el('span', '', cacheMessage));
      }
      if (cell.trace_issues?.length) {
        cellData.append(el('span', '', `Unresolved references: ${cell.trace_issues.join('; ')}`));
      }
    }
  }

  const cellButtons = /** @type {NodeListOf<HTMLButtonElement>} */ (answerBody.querySelectorAll('[data-cell]'));
  for (const button of cellButtons) {
    button.setAttribute('aria-pressed', String(button.dataset.cell === id && button.dataset.rule === selectedRule));
  }
  find('graph-selection').textContent = cell ? `Selected ${cell.id}` : '';
  const description = path.length > 1 ? `Highlighted path: ${path.join(', ')}.`
    : cell ? `Selected ${cell.id}.` : 'No answer path is selected.';
  paintGraph({ reached, routeCells, strongEdges, focus: id, description });
}

function ask(text) {
  if (!db || !text.trim()) return;
  question.value = text;
  currentQuestion = text;
  try {
    const result = answerCurrentQuestion();
    renderAnswer(result);
    for (const button of exampleGroup.children) {
      button.setAttribute('aria-pressed', String(button.dataset.kind === result.kind));
    }
  } catch (error) {
    showAnswerError(error.message);
  }
}

function answerCurrentQuestion() {
  const text = fxId && currentQuestion === largeProfitQuestion ? 'upstream Summary!D5' : currentQuestion;
  return answerQuestion(db, text, fxId);
}

function refreshFxTool() {
  fx = getFxCell(db, fxId);
  fxInput.disabled = fxApply.disabled = !fx || typeof fx.value !== 'number';
  fxInput.value = fxInput.disabled ? '' : fx.value;
  find('fx-address').textContent = fx?.cell ?? '';
  find('fx-label').textContent = fxId ? 'FX rate EUR' : 'FX rate';
  fxReach.textContent = fx ? `${countFxReach(db, fx.cell)} cells may change when FX rate changes`
    : 'No unique FX rate input found.';
}

find('ask-form').addEventListener('submit', (event) => {
  event.preventDefault();
  ask(question.value);
});
for (const { question: example, kind } of EXAMPLES) {
  const button = el('button', 'outline-button', example);
  button.type = 'button';
  button.dataset.kind = kind;
  button.disabled = true;
  button.setAttribute('aria-pressed', 'false');
  button.addEventListener('click', () => ask(button.textContent));
  exampleGroup.append(button);
}
find('fx-form').addEventListener('submit', (event) => {
  event.preventDefault();
  if (!fx || !Number.isFinite(fxInput.valueAsNumber)) return;
  try {
    const value = fxInput.valueAsNumber;
    changeFxRate(db, fx.cell, value);
    const cell = cellsById.get(fx.cell);
    cell.value = value;
    delete cell.display_value;
    refreshFxTool();
    if (answer) {
      const activeCell = selected;
      const activeRule = selectedRule;
      renderAnswer(answerCurrentQuestion());
      if (activeCell === answer.source?.cell || answer.rows.some(({ cell }) => cell === activeCell)) {
        selectCell(activeCell, activeRule);
      }
    }
  } catch (error) {
    fxReach.textContent = error.message;
  }
});

find('mcp-button').addEventListener('click', () => dialog.showModal());

async function useFile(file) {
  if (!file || importing || !sampleTransfer) return;
  setImporting(true);
  fileStatus.textContent = 'Reading workbook locally…';
  try {
    const [{ readXlsx }, { graphFromWorkbook }] = await Promise.all([
      import('./xlsx-reader.js'),
      import('./workbook-graph.js'),
    ]);
    const nextGraph = graphFromWorkbook(await readXlsx(file));
    const nextDb = loadGraph({ graph: nextGraph, load_cypher: sampleTransfer.load_cypher });
    installGraph(nextDb, nextGraph, file.name);
    setExampleContext(null);
    refreshFxTool();
    const firstFormula = nextGraph.cells.find((cell) => cell.is_formula);
    const firstCell = firstFormula ?? nextGraph.cells[0];
    if (firstCell) ask(firstFormula ? `upstream ${firstCell.id}` : firstCell.id);
    else showAnswerError('This workbook has no populated cells.');
    const formulas = nextGraph.cells.filter(({ is_formula }) => is_formula);
    const unresolved = formulas.filter(({ trace_issues }) => trace_issues.length).length;
    const coverage = unresolved
      ? ` ${unresolved} of ${formulas.length} formulas have unresolved references. Counts may be incomplete.`
      : ` ${formulas.length} formulas parsed without unresolved references.`;
    fileStatus.textContent = 'Loaded locally.' + coverage;
    useSample.hidden = false;
    useLarge.hidden = false;
  } catch (error) {
    fileStatus.textContent = error.message;
  } finally {
    setImporting(false);
  }
}

function setImporting(active) {
  importing = active;
  filePicker.disabled = useSample.disabled = useLarge.disabled = active;
}

function setExampleContext(fxCell) {
  fxId = fxCell;
  exampleGroup.firstElementChild.textContent = fxId ? largeProfitQuestion : EXAMPLES[0].question;
}

function showSample(transfer, filename, initialQuestion, fxCell) {
  installGraph(loadGraph(transfer), structuredClone(transfer.graph), filename);
  setExampleContext(fxCell);
  refreshFxTool();
  ask(initialQuestion);
}

useSample.addEventListener('click', () => {
  fileStatus.textContent = 'Sample workbook loaded.';
  showSample(sampleTransfer, sampleName, EXAMPLES[0].question, null);
  useSample.hidden = true;
  useLarge.hidden = false;
});

useLarge.addEventListener('click', async () => {
  const started = performance.now();
  setImporting(true);
  fileStatus.textContent = 'Loading the large sample…';
  try {
    const response = await fetch(new URL('./large_export.json', import.meta.url));
    if (!response.ok) throw new Error(`Could not load the large sample (HTTP ${response.status}).`);
    const transfer = await response.json();
    showSample(transfer, 'large_plan.xlsx', largeProfitQuestion, 'Assumptions!B5');
    if (!answer?.source) throw new Error('The first trace did not complete.');
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const seconds = ((performance.now() - started) / 1000).toFixed(2);
    const formulas = transfer.graph.cells.filter((cell) => cell.is_formula).length;
    fileStatus.textContent = `${number.format(formulas)} formulas. First answer in ${seconds} s, including graph load.`;
    useSample.hidden = false;
    useLarge.hidden = true;
  } catch (error) {
    fileStatus.textContent = error.message;
  } finally {
    setImporting(false);
  }
});

filePicker.addEventListener('change', () => {
  useFile(filePicker.files[0]);
  filePicker.value = '';
});
dropBox.addEventListener('dragover', (event) => {
  if (!event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  dropBox.classList.add('is-dragging');
});
dropBox.addEventListener('dragleave', () => dropBox.classList.remove('is-dragging'));
dropBox.addEventListener('drop', (event) => {
  event.preventDefault();
  dropBox.classList.remove('is-dragging');
  useFile(event.dataTransfer.files[0]);
});

async function start() {
  const transferUrl = new URL('./graph_export.json', import.meta.url);
  const [response] = await Promise.all([fetch(transferUrl), initEngine()]);
  if (!response.ok) throw new Error(`Could not load the sample workbook graph (HTTP ${response.status}).`);
  sampleTransfer = await response.json();
  showSample(sampleTransfer, sampleName, EXAMPLES[0].question, null);
  for (const button of exampleGroup.children) button.disabled = false;
  askButton.disabled = filePicker.disabled = useLarge.disabled = false;
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (answer) performance.mark('workbooktrace:first-answer-rendered');
  }));
}

start().catch((error) => showAnswerError(error.message));
