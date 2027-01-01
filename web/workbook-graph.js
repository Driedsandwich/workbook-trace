const A1 = /(\$?)([A-Z]{1,3})(\$?)([1-9]\d{0,6})/i;
const AREA = new RegExp(`^${A1.source}(?::${A1.source})?$`, 'i');
const TOKEN = /(?<space>\s+)|(?<text>"(?:[^"]|"")*")|(?<number>(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?(?=$|[\s()+*/^&=<>%,;{}-]))|(?<punct><>|<=|>=|[()+*/^&=<>%,;{}-])|(?<operand>(?:'(?:[^']|'')*'|\[[^\]]*\]|[^\s()+*/^&=<>%,;{}"'\[\]-])+)/gy;
const sortText = (a, b) => a < b ? -1 : a > b ? 1 : 0;
const cellId = (sheet, ref) => `${sheet}!${ref}`;
const nameKey = (scope, name) => JSON.stringify([scope, name.toLowerCase()]);
const MAX_CELLS = 400;
const MAX_EDGES = 2000;

function colIndex(letters) {
  return [...letters.toUpperCase()].reduce((index, col) => index * 26 + col.charCodeAt(0) - 64, 0);
}

function colLetters(index) {
  let result = '';
  for (let col = index; col > 0; col = Math.floor((col - 1) / 26)) {
    result = String.fromCharCode(65 + (col - 1) % 26) + result;
  }
  return result;
}

function splitReference(value) {
  const split = value.lastIndexOf('!');
  if (split === -1) return [null, value];
  const sheet = value.slice(0, split);
  return [sheet.startsWith("'") && sheet.endsWith("'") ? sheet.slice(1, -1).replaceAll("''", "'") : sheet,
    value.slice(split + 1)];
}

function expand(sheet, coords) {
  const match = AREA.exec(coords);
  if (!match) throw new Error(`unsupported reference: ${coords}`);
  const [, , firstCol, , firstRow, , lastCol = firstCol, , lastRow = firstRow] = match;
  const [loCol, hiCol] = [colIndex(firstCol), colIndex(lastCol)].sort((a, b) => a - b);
  const [loRow, hiRow] = [Number(firstRow), Number(lastRow)].sort((a, b) => a - b);
  if (hiCol > 16384 || hiRow > 1048576) throw new Error(`invalid range: ${coords}`);
  if ((hiCol - loCol + 1) * (hiRow - loRow + 1) > 10000) throw new Error(`range exceeds 10,000 cells: ${coords}`);
  const targets = [];
  for (let row = loRow; row <= hiRow; row++) {
    for (let col = loCol; col <= hiCol; col++) targets.push(cellId(sheet, colLetters(col) + row));
  }
  return targets;
}

function normalizeReference(reference, row, col) {
  const [sheet, coords] = splitReference(reference);
  if (!AREA.test(coords)) return reference.toLowerCase();
  const relative = coords.replace(new RegExp(A1.source, 'gi'), (_, fixedCol, letters, fixedRow, digits) => {
    const x = colIndex(letters);
    return `C${fixedCol ? '$' + x : '[' + (x - col) + ']'}R${fixedRow ? '$' + digits : '[' + (Number(digits) - row) + ']'}`;
  });
  return sheet == null ? relative : `${sheet.toLowerCase()}!${relative}`;
}

function tokens(text) {
  TOKEN.lastIndex = 0;
  const result = [];
  while (TOKEN.lastIndex < text.length) {
    const match = TOKEN.exec(text);
    if (!match) throw new Error('unsupported formula token');
    const type = Object.keys(match.groups).find((key) => match.groups[key] !== undefined);
    result.push({ type, value: match[0] });
  }
  return result;
}

function joinSpacedRanges(parts) {
  const result = [];
  for (let i = 0; i < parts.length; i++) {
    const part = parts[i];
    let { value } = part;
    let end = i;
    if (part.type === 'operand') {
      while (parts[end + 1]?.type === 'space' && parts[end + 2]?.type === 'operand') {
        const right = parts[end + 2].value;
        if (!value.endsWith(':') && !right.startsWith(':')) break;
        value += right;
        end += 2;
      }
      if (end > i) {
        const [sheet, area] = splitReference(value);
        if (area.includes(':') && AREA.test(area) && !/[:\[]/.test(sheet ?? '')) {
          part.value = value;
          i = end;
        }
      }
    }
    result.push(part);
  }
  return result;
}

function inspectFormula(cell, sheetNames, names, formulaIssue) {
  const { formula, sheet, row, col } = cell;
  const references = new Set();
  const usedNames = new Set();
  const issues = new Set(formulaIssue ? [formulaIssue] : []);
  const parts = [];
  const literals = [];
  if (!formula) issues.add('missing formula text');

  let partsIn;
  try {
    partsIn = joinSpacedRanges(tokens((formula ?? '').slice(1)));
  } catch (error) {
    issues.add(error.message);
    partsIn = [];
  }

  const groups = [];
  let operandBefore = false;
  for (let i = 0; i < partsIn.length; i++) {
    const { type, value } = partsIn[i];
    let part;
    if (type === 'space') {
      if (parts.at(-1)?.[1] === 'RANGE' && partsIn[i + 1]?.type === 'operand' && partsIn[i + 2]?.value !== '(') {
        issues.add('unsupported range intersection');
      }
      continue;
    }
    if (type === 'operand' && partsIn[i + 1]?.value === '(') {
      const upper = value.toUpperCase();
      const functionName = upper.split('.').at(-1);
      if (['INDIRECT', 'OFFSET'].includes(functionName)) issues.add(`dynamic reference: ${functionName}`);
      groups.push('FUNC');
      i++;
      part = ['FUNC', 'OPEN', upper + '('];
    } else if (type === 'operand' && /^#(REF!|NULL!|DIV\/0!|VALUE!|NAME\?|NUM!|N\/A)$/i.test(value)) {
      if (value.toUpperCase() === '#REF!') issues.add('broken reference: #REF!');
      part = ['OPERAND', 'ERROR', value];
    } else if (type === 'operand' && /^(TRUE|FALSE)$/i.test(value)) {
      part = ['OPERAND', 'LOGICAL', value];
    } else if (type === 'operand') {
      const [qualifier, coords] = splitReference(value);
      try {
        if (/\[[^\]]+\][^!]*!/.test(value)) throw new Error(`external workbook: ${value}`);
        const targetSheet = qualifier == null ? sheet : sheetNames.get(qualifier.toLowerCase());
        if (!targetSheet) throw new Error(`unresolved or 3D sheet: ${qualifier}`);
        const named = names.get(nameKey(targetSheet, coords)) ?? names.get(nameKey(null, coords));
        if (named) {
          usedNames.add(named.id);
          named.targets.forEach((id) => references.add(id));
          named.issues.forEach((issue) => issues.add(issue));
        } else {
          expand(targetSheet, coords).forEach((id) => references.add(id));
        }
      } catch (error) {
        issues.add(error.message);
      }
      part = ['OPERAND', 'RANGE', normalizeReference(value, row, col)];
    } else if (type === 'number' || type === 'text') {
      if (type === 'number') literals.push(value);
      part = ['OPERAND', type === 'number' ? 'NUMBER' : 'TEXT', value];
    } else if (value === '(' || value === '{') {
      const group = value === '(' ? 'PAREN' : 'ARRAY';
      groups.push(group);
      part = [group, 'OPEN', value];
    } else if (value === ')' || value === '}') {
      const group = groups.pop();
      if (!group || (value === '}') !== (group === 'ARRAY')) issues.add('unbalanced formula delimiters');
      part = [group ?? 'PAREN', 'CLOSE', value];
    } else if (value === ',' || value === ';') {
      part = ['SEP', value === ',' ? 'ARG' : 'ROW', value];
    } else {
      const operator = value === '%' ? 'POSTFIX' : !operandBefore && ['+', '-'].includes(value) ? 'PREFIX' : 'INFIX';
      part = ['OPERATOR-' + operator, '', value];
    }
    parts.push(part);
    operandBefore = part[0] === 'OPERAND' || part[1] === 'CLOSE' || part[0] === 'OPERATOR-POSTFIX';
  }
  if (groups.length) issues.add('unbalanced formula delimiters');

  return {
    references: [...references].sort(sortText),
    usedNames: [...usedNames].sort(sortText),
    literals,
    trace_issues: [...issues].sort(sortText),
    formula_shape: parts.length ? JSON.stringify(parts) : null,
    direct_ref: parts.length === 1 && parts[0][1] === 'RANGE' && references.size === 1 && !issues.size,
  };
}

function resolveNames(definitions, sheetNames) {
  if (definitions.length > 100) throw new Error('The prototype supports up to 100 defined names.');
  const names = new Map();
  for (const { name, scope, definition } of definitions) {
    const id = cellId(scope ?? '', name);
    const targets = new Set();
    const issues = [];
    try {
      const parts = tokens(definition).filter(({ type }) => type !== 'space');
      if (!parts.length || parts.some(({ type, value }, i) => i % 2 ? value !== ',' : type !== 'operand')) {
        throw new Error(`unsupported defined name: ${definition}`);
      }
      for (const { value } of parts.filter((_, index) => index % 2 === 0)) {
        const [qualifier, coord] = splitReference(value);
        const sheet = qualifier == null ? scope : sheetNames.get(qualifier.toLowerCase());
        if (!sheet) throw new Error(`unresolved named-range sheet: ${qualifier ?? value}`);
        expand(sheet, coord).forEach((target) => targets.add(target));
        if (targets.size > MAX_CELLS) throw new Error(`defined name exceeds ${MAX_CELLS} cells`);
      }
    } catch (error) {
      targets.clear();
      issues.push(error.message);
    }
    names.set(nameKey(scope, name), { id, name, scope, definition, issues, targets: [...targets].sort(sortText) });
  }
  return names;
}

function coordinates(sheet, ref) {
  const match = A1.exec(ref);
  if (!match || match[0] !== ref || ref.includes('$')) throw new Error(`Invalid worksheet cell address: ${ref}`);
  const row = Number(match[4]);
  const col = colIndex(match[2]);
  if (row > 1048576 || col > 16384) throw new Error(`Invalid worksheet cell address: ${ref}`);
  return { id: cellId(sheet, ref), sheet, ref, row, col };
}

export function graphFromWorkbook(workbook) {
  const cells = new Map();
  const references = [];
  const uses = [];
  const sheets = workbook.sheets.map(({ name }) => ({ name }));
  const sheetNames = new Map(sheets.map(({ name }) => [name.toLowerCase(), name]));
  if (sheetNames.size !== sheets.length) throw new Error('Worksheet names must be unique.');
  const named = resolveNames(workbook.names, sheetNames);
  const needed = new Set();
  const addNeeded = (target) => {
    needed.add(target);
    if (needed.size > MAX_CELLS) throw new Error(`This workbook exceeds the ${MAX_CELLS}-cell prototype limit.`);
  };
  for (const name of named.values()) name.targets.forEach(addNeeded);

  for (const { name: sheet, cells: raw } of workbook.sheets) {
    if (cells.size + raw.length > MAX_CELLS) throw new Error(`This workbook exceeds the ${MAX_CELLS}-cell prototype limit.`);
    const source = raw.map((cell) => ({ ...cell, ...coordinates(sheet, cell.ref) }))
      .sort((a, b) => a.row - b.row || a.col - b.col);
    const byRef = new Map(source.map((cell) => [cell.ref, cell]));
    if (byRef.size !== source.length) throw new Error('Duplicate cell address in a worksheet.');
    for (const item of source) {
      const { id, ref, row, col, value, valueType, displayValue, isFormula, formula, formulaIssue } = item;
      const heading = byRef.get('A' + row);
      const label = col > 1 && row > 1 && !heading?.isFormula && typeof heading?.value === 'string' && heading.valueType !== 'e'
        ? heading.value : null;
      const period = label ? byRef.get(colLetters(col) + '1') : null;
      const isInput = sheet.toLowerCase() === 'assumptions' && label != null && !isFormula
        && (typeof value !== 'string' || valueType === 'd');
      const cell = {
        id, sheet, ref, row, col, value, formula, label, period: period?.value ?? null, is_formula: isFormula, is_input: isInput,
        is_blank: false, literals: [], trace_issues: [], formula_shape: null, direct_ref: false,
      };
      if (displayValue != null) cell.display_value = displayValue;
      if (period?.displayValue != null) cell.display_period = period.displayValue;
      if (isFormula) {
        const { references: targets, usedNames, ...properties } = inspectFormula(cell, sheetNames, named, formulaIssue);
        Object.assign(cell, properties);
        for (const target of targets) {
          addNeeded(target);
          references.push({ from: id, to: target });
          if (references.length > MAX_EDGES) throw new Error(`This workbook exceeds the ${MAX_EDGES}-reference prototype limit.`);
        }
        for (const name of usedNames) uses.push({ from: id, to: name });
      }
      cells.set(id, cell);
    }
  }

  for (const target of [...needed].sort(sortText)) {
    if (cells.has(target)) continue;
    if (cells.size >= MAX_CELLS) throw new Error(`This workbook exceeds the ${MAX_CELLS}-cell prototype limit.`);
    const split = target.lastIndexOf('!');
    const data = coordinates(target.slice(0, split), target.slice(split + 1));
    cells.set(target, {
      ...data, value: null, label: null, period: null, formula: null, is_formula: false, is_input: false,
      is_blank: true, literals: [], trace_issues: [], formula_shape: null, direct_ref: false,
    });
  }

  const records = [...cells.values()];
  const names = [...named.values()];
  return {
    sheets, cells: records, names: names.map(({ targets, ...name }) => name), references, uses,
    contains: records.map((cell) => ({ from: cell.sheet, to: cell.id })),
    resolves: names.flatMap((name) => name.targets.map((cell) => ({ from: name.id, to: cell }))),
  };
}
