const SVG_NS = 'http://www.w3.org/2000/svg';
const SHEET_WIDTH = 328;
const GAP = 14;
const WIDTH = SHEET_WIDTH * 2 + GAP * 3;
const preferredOrder = ['Summary', 'Assumptions', 'Revenue', 'Costs'];

function svgNode(kind, attrs = {}, content) {
  const node = document.createElementNS(SVG_NS, kind);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (content != null) node.textContent = content;
  return node;
}

export const edgeKey = ({ from, to }) => JSON.stringify([from, to]);

export function cellHeading(cell) {
  if (cell.is_blank) return 'Blank cell';
  const headings = [cell.label, cell.display_period ?? cell.period].map((value) => String(value ?? '').trim()).filter(Boolean);
  if (headings.length) return [...new Set(headings)].join(' · ');
  const value = cell.display_value ?? cell.value;
  if ((cell.row === 1 || cell.col === 1) && !cell.is_formula && typeof value === 'string') {
    return value.trim() || cell.ref;
  }
  return cell.ref;
}

export function makeGraph(container, graph, onChooseCell) {
  const rank = (name) => {
    const index = preferredOrder.indexOf(name);
    return index === -1 ? preferredOrder.length : index;
  };
  const sheets = graph.sheets.map(({ name }) => name).sort((a, b) => rank(a) - rank(b));
  const cellsBySheet = new Map(sheets.map((name) => [name, []]));
  for (const cell of graph.cells) cellsBySheet.get(cell.sheet).push(cell);
  const positions = new Map();
  const svg = svgNode('svg', { role: 'img', 'aria-labelledby': 'graph-svg-title graph-svg-description' });
  const description = svgNode('desc', { id: 'graph-svg-description' });
  svg.append(svgNode('title', { id: 'graph-svg-title' }, 'Workbook cells grouped by sheet'), description);

  const marker = svgNode('marker', {
    id: 'dependency-arrow', viewBox: '0 0 10 10', refX: 9, refY: 5,
    markerWidth: 7, markerHeight: 7, markerUnits: 'userSpaceOnUse', orient: 'auto',
  });
  marker.append(svgNode('path', { d: 'M0 1L10 5L0 9z', fill: '#111' }));
  const defs = svgNode('defs');
  defs.append(marker);
  svg.append(defs);

  let y = GAP;
  const sheetBackgrounds = svgNode('g');
  const sheetHeadings = svgNode('g');
  const axes = svgNode('g');
  const axesTitle = svgNode('g');
  for (let i = 0; i < sheets.length; i += 2) {
    const rowSheets = sheets.slice(i, i + 2);
    const maxRows = Math.max(...rowSheets.map((name) => new Set(cellsBySheet.get(name).map((cell) => cell.row)).size), 6);
    const height = 55 + maxRows * 13;
    rowSheets.forEach((name, column) => {
      const x = GAP + column * (SHEET_WIDTH + GAP);
      const cells = cellsBySheet.get(name);
      const rows = [...new Set(cells.map((cell) => cell.row))].sort((a, b) => a - b);
      const cols = [...new Set(cells.map((cell) => cell.col))].sort((a, b) => a - b);
      const colStep = Math.min(21.7, (SHEET_WIDTH - 53) / Math.max(cols.length - 1, 1));
      sheetBackgrounds.append(svgNode('rect', { class: 'sheet-box', x, y, width: SHEET_WIDTH, height, rx: 8 }));
      sheetHeadings.append(svgNode('text', { class: 'sheet-title', x: x + 15, y: y + 22 },
        name.length > 22 ? name.slice(0, 21) + '…' : name));
      sheetHeadings.append(svgNode('text', {
        class: 'sheet-count', x: x + SHEET_WIDTH - 13, y: y + 22, 'text-anchor': 'end',
      }, `${cells.length} cells`));
      axes.append(svgNode('path', { class: 'sheet-axis', d: `M${x + 14} ${y + 31}h${SHEET_WIDTH - 28}` }));
      if (cols.length < 19) {
        cols.forEach((col, index) => {
          const letter = cells.find((cell) => cell.col === col).ref.replace(/\d+$/, '');
          axesTitle.append(svgNode('text', { class: 'axis-label', 'text-anchor': 'middle',
            x: x + 35 + index * colStep, y: y + 45 }, letter));
        });
      }
      rows.forEach((row, index) => {
        axesTitle.append(svgNode('text', { class: 'axis-label', 'text-anchor': 'end',
          x: x + 19, y: y + 55 + index * 13 + 2.5 }, row));
      });

      cells.forEach((cell) => positions.set(cell.id, {
        x: x + 35 + cols.indexOf(cell.col) * colStep,
        y: y + 55 + rows.indexOf(cell.row) * 13,
      }));
    });
    y += height + GAP;
  }
  svg.setAttribute('viewBox', `0 0 ${WIDTH} ${y}`);
  svg.append(sheetBackgrounds, axes, axesTitle);

  function route({ from, to }, shorten = 0) {
    const a = positions.get(from);
    const b = positions.get(to);
    if (a === b) {
      return `M ${a.x - 2} ${a.y - 2} c -14 -14 14 -14 5 0`;
    }
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const distance = Math.hypot(dx, dy);
    const portion = Math.max(0, distance - shorten) / distance;
    const bend = Math.min(14, distance * 0.14);
    const x = a.x + dx * portion;
    const y = a.y + dy * portion;
    return `M${a.x},${a.y} Q${a.x + dx * .48 - dy / distance * bend},${a.y + dy * .48 + dx / distance * bend} ${x},${y}`;
  }

  const backgroundEdges = svgNode('g', { class: 'background-edges' });
  const selectionEdges = svgNode('g', { class: 'selection-edges' });
  const nodes = svgNode('g');
  const edges = new Map();
  for (const edge of graph.references) {
    const line = svgNode('path', { d: route(edge) });
    backgroundEdges.append(line);
    edges.set(edgeKey(edge), { edge, line });
  }

  const nodeByCell = new Map();
  for (const cell of graph.cells) {
    const { x, y } = positions.get(cell.id);
    const group = svgNode('g', { class: 'graph-node' });
    const title = svgNode('title', {}, `${cell.id} · ${cellHeading(cell)}`);
    const dot = svgNode('circle', { class: 'cell-dot', cx: x, cy: y, r: 2.65 });
    const hit = svgNode('circle', { class: 'cell-hit', cx: x, cy: y, r: 6.3 });
    hit.addEventListener('click', () => onChooseCell(cell.id));
    group.append(title, dot, hit);
    nodes.append(group);
    nodeByCell.set(cell.id, group);
  }

  svg.append(backgroundEdges, selectionEdges, nodes, sheetHeadings);
  container.replaceChildren(svg);

  return ({ reached = new Set(), routeCells = new Set(), strongEdges = new Set(), focus, description: alt }) => {
    description.textContent = alt;
    for (const [id, node] of nodeByCell) {
      node.classList.toggle('reached', reached.has(id));
      node.classList.toggle('on-route', routeCells.has(id));
      node.classList.toggle('focus-cell', id === focus);
    }
    backgroundEdges.classList.toggle('has-selection', strongEdges.size > 0);
    for (const [key, { line }] of edges) line.classList.toggle('on-route', strongEdges.has(key));
    selectionEdges.replaceChildren();
    for (const key of strongEdges) {
      const edge = edges.get(key)?.edge;
      if (!edge) continue;
      const d = route(edge, 5);
      selectionEdges.append(
        svgNode('path', { d, class: 'route-halo' }),
        svgNode('path', { d, class: 'route-line', 'marker-end': 'url(#dependency-arrow)' }),
      );
    }
  };
}
