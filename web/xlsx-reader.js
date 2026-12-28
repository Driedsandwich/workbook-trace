// Read the ZIP/XML parts needed for a local spreadsheet dependency graph.
const MAX_FILE = 12 * 1024 * 1024;
const MAX_PARTS_TOTAL = 8 * 1024 * 1024;
const MILLIS_PER_DAY = 86_400_000;
const decoder = new TextDecoder();
const utf8 = new TextDecoder('utf-8', { fatal: true });
const parser = new DOMParser();

function zipDirectory(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const u16 = (i) => view.getUint16(i, true);
  const u32 = (i) => view.getUint32(i, true);
  let end = bytes.length - 22;
  const limit = Math.max(0, end - 65535);
  while (end >= limit && (u32(end) !== 0x06054b50 || end + 22 + u16(end + 20) !== bytes.length)) end--;
  if (end < limit) throw new Error('This file is not an .xlsx ZIP archive.');
  const count = u16(end + 10);
  const directorySize = u32(end + 12);
  let cursor = u32(end + 16);
  if (count > 1000 || u16(end + 4) || u16(end + 6) || u16(end + 8) !== count || cursor + directorySize > end) {
    throw new Error('This ZIP directory is too large or uses an unsupported format.');
  }

  const parts = new Map();
  for (let i = 0; i < count; i++) {
    if (cursor + 46 > end || u32(cursor) !== 0x02014b50) throw new Error('Invalid spreadsheet ZIP directory.');
    const nameLength = u16(cursor + 28);
    const next = cursor + 46 + nameLength + u16(cursor + 30) + u16(cursor + 32);
    if (next > end) throw new Error('Invalid spreadsheet ZIP part.');
    const name = decoder.decode(bytes.subarray(cursor + 46, cursor + 46 + nameLength));
    if (parts.has(name)) throw new Error('Duplicate spreadsheet ZIP part.');
    parts.set(name, {
      flags: u16(cursor + 8), method: u16(cursor + 10), compressed: u32(cursor + 20),
      size: u32(cursor + 24), offset: u32(cursor + 42),
    });
    cursor = next;
  }

  let requestedBytes = 0;
  return async (name, optional = false) => {
    const part = parts.get(name);
    if (optional && (!part || requestedBytes + part.size > MAX_PARTS_TOTAL)) return null;
    if (!part) throw new Error(`Missing workbook part: ${name}.`);
    requestedBytes += part.size;
    if (requestedBytes > MAX_PARTS_TOTAL) throw new Error('Workbook XML exceeds the 8 MiB import limit.');
    const { offset, compressed, flags, method, size } = part;
    if (flags & 1) throw new Error('Encrypted workbook parts are unsupported.');
    if (offset + 30 > bytes.length || u32(offset) !== 0x04034b50) throw new Error('Invalid local ZIP header.');
    const start = offset + 30 + u16(offset + 26) + u16(offset + 28);
    if (start + compressed > bytes.length) throw new Error('Truncated workbook part.');
    const body = bytes.subarray(start, start + compressed);

    if (method === 0 && body.length === size) return body;
    if (method !== 8) throw new Error('This workbook uses an unsupported ZIP compression format.');
    let stream;
    try {
      stream = new DecompressionStream('deflate-raw');
    } catch {
      throw new Error('This browser does not support local .xlsx decompression.');
    }
    const reader = new Blob([body]).stream().pipeThrough(stream).getReader();
    const result = new Uint8Array(size);
    let position = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (position + value.byteLength > size) throw new Error('Invalid workbook part size.');
        result.set(value, position);
        position += value.byteLength;
      }
    } finally {
      await reader.cancel();
    }
    if (position !== size) throw new Error('Incomplete workbook part.');
    return result;
  };
}

function parseXML(bytes, rootName) {
  if (bytes[0] === 0xff || bytes[0] === 0xfe) throw new Error('Workbook XML must use UTF-8.');
  const xml = utf8.decode(bytes);
  if (/<!DOCTYPE|<!ENTITY/i.test(xml)) throw new Error('XML document types and entities are unsupported.');
  const node = parser.parseFromString(xml, 'application/xml').documentElement;
  if (node.localName !== rootName || node.getElementsByTagNameNS('*', 'parsererror').length) {
    throw new Error(`Invalid workbook XML (${rootName}).`);
  }
  return node;
}

function children(node, name) {
  return node ? Array.from(node.children).filter((child) => child.localName === name) : [];
}

function child(node, name) {
  return children(node, name)[0];
}

function partPath(target) {
  const path = target.startsWith('/') ? [] : ['xl'];
  for (const segment of target.split('/')) {
    if (segment === '..') {
      if (!path.length) throw new Error('Invalid workbook part path.');
      path.pop();
    } else if (segment && segment !== '.') {
      path.push(segment);
    }
  }
  return path.join('/');
}

function readRelationships(root) {
  return new Map(children(root, 'Relationship').flatMap((node) => {
    const target = node.getAttribute('Target');
    if (!target || node.getAttribute('TargetMode') === 'External') return [];
    return [[node.getAttribute('Id'), {
      path: partPath(target), type: node.getAttribute('Type')?.split('/').at(-1),
    }]];
  }));
}

function readString(node) {
  if (!node) return '';
  return children(node, 't').concat(children(node, 'r').flatMap((run) => children(run, 't')))
    .map((piece) => piece.textContent).join('');
}

function numberFormatSections(id, code = '') {
  if ((id >= 14 && id <= 17) || id === 22) return ['date'];
  if ((id >= 18 && id <= 21) || id === 45 || id === 47) return ['time'];
  if (id === 46) return ['duration'];

  const sections = code.replace(/"[^"]*"|\\.|[_*]./g, '').split(';').slice(0, 3);
  // Conditional formats do not use the usual positive, negative and zero sections.
  if (sections.some((section) => /\[[<>=]/.test(section))) return [];
  return sections.map((section) => {
    if (/\[(?:hh?|mm?|ss?)\]/i.test(section)) return 'duration';
    const format = section.replace(/\[[^\]]*\]|AM\/PM|A\/P|\bGeneral\b/gi, '');
    if (/[dy]|m{3}|g+e/i.test(format) || (/m/i.test(format) && !/[hs]/i.test(format))) return 'date';
    return /[hs]/i.test(format) ? 'time' : null;
  });
}

function readNumberFormats(styles) {
  const codes = new Map(children(child(styles, 'numFmts'), 'numFmt').map((format) => [
    Number(format.getAttribute('numFmtId')), format.getAttribute('formatCode') ?? '',
  ]));
  return children(child(styles, 'cellXfs'), 'xf').map((style) => {
    const id = Number(style.getAttribute('numFmtId'));
    return numberFormatSections(id, codes.get(id));
  });
}

function clockText(millis) {
  return new Date(millis).toISOString().slice(11, -1).replace(/\.000$/, '');
}

function formattedSerial(number, format, date1904) {
  const millis = Math.round(number * MILLIS_PER_DAY);
  if (!Number.isSafeInteger(millis)) return null;
  if (format === 'duration') {
    const elapsed = Math.abs(millis);
    const hours = String(Math.floor(elapsed / 3_600_000)).padStart(2, '0');
    return (millis < 0 ? '-' : '') + hours + clockText(elapsed % MILLIS_PER_DAY).slice(2);
  }
  if (number < 0) return null;
  const day = Math.floor(millis / MILLIS_PER_DAY);
  const clock = clockText(millis - day * MILLIS_PER_DAY);
  if (format === 'time') return clock;

  // Excel includes the fictitious 1900-02-29 in its 1900 date system.
  if (!date1904 && day === 60) return `1900-02-29T${clock}`;
  const epoch = date1904 ? Date.UTC(1904, 0, 1) : Date.UTC(1899, 11, 31);
  const date = new Date(epoch + (day - (!date1904 && day > 60 ? 1 : 0)) * MILLIS_PER_DAY);
  return !Number.isFinite(date.getTime()) || date.getUTCFullYear() > 9999 ? null : `${date.toISOString().split('T')[0]}T${clock}`;
}

function cellValue(node, strings) {
  const type = node.getAttribute('t');
  if (type === 'inlineStr') {
    const inline = child(node, 'is');
    return inline ? readString(inline) : null;
  }
  const raw = child(node, 'v')?.textContent;
  if (raw == null || raw === '') return null;
  if (type === 's') {
    if (!/^\d+$/.test(raw) || !(Number(raw) in strings)) throw new Error('Invalid shared string reference.');
    return strings[Number(raw)];
  }
  if (type === 'b') return raw === '1';
  if (type === 'str' || type === 'e' || type === 'd') return raw;
  const number = Number(raw);
  if (!Number.isFinite(number)) throw new Error('Invalid spreadsheet number.');
  return number;
}

function formatSavedValue(node, number, formats, date1904) {
  if (typeof number !== 'number') return null;
  const sections = formats[Number(node.getAttribute('s'))] ?? [];
  const index = number === 0 && sections.length > 2 ? 2 : number < 0 && sections.length > 1 ? 1 : 0;
  const format = sections[index];
  return format ? formattedSerial(number, format, date1904) : null;
}

function readSheet(root, strings, formats, date1904) {
  const byRow = children(child(root, 'sheetData'), 'row');
  return byRow.flatMap((row) => children(row, 'c').flatMap((cell) => {
    const formulaNode = child(cell, 'f');
    const value = cellValue(cell, strings);
    if (!formulaNode && value == null) return [];
    const formulaType = formulaNode?.getAttribute('t');
    const displayValue = formatSavedValue(cell, value, formats, date1904);
    return [{
      ref: (cell.getAttribute('r') ?? '').toUpperCase(),
      value,
      valueType: cell.getAttribute('t'),
      ...(displayValue == null ? {} : { displayValue }),
      isFormula: Boolean(formulaNode),
      formula: formulaNode?.textContent ? '=' + formulaNode.textContent : null,
      formulaIssue: formulaType && formulaType !== 'normal' && !formulaNode.textContent
        ? `unsupported ${formulaType} formula`
        : ['array', 'dataTable'].includes(formulaType) ? `unsupported ${formulaType} formula semantics` : null,
    }];
  }));
}

export async function readXlsx(file) {
  if (!/\.xlsx$/i.test(file.name)) throw new Error('Choose an .xlsx workbook.');
  if (file.size > MAX_FILE) throw new Error('Choose an .xlsx file of 12 MiB or less.');
  const readPart = zipDirectory(new Uint8Array(await file.arrayBuffer()));
  const xml = async (name, rootName) => parseXML(await readPart(name), rootName);

  const workbook = await xml('xl/workbook.xml', 'workbook');
  const relationships = readRelationships(await xml('xl/_rels/workbook.xml.rels', 'Relationships'));
  const sheetNodes = children(child(workbook, 'sheets'), 'sheet');
  if (!sheetNodes.length || sheetNodes.length > 8) throw new Error('Choose a workbook with 1 to 8 worksheets.');

  const stringsPart = [...relationships.values()].find(({ type }) => type === 'sharedStrings');
  const strings = stringsPart ? children(await xml(stringsPart.path, 'sst'), 'si').map(readString) : [];
  const sheetParts = [];
  for (const node of sheetNodes) {
    const name = node.getAttribute('name');
    const id = [...node.attributes].find((attribute) => attribute.localName === 'id')?.value;
    const rel = relationships.get(id);
    if (!name || rel?.type !== 'worksheet') throw new Error('This workbook contains an unsupported sheet type.');
    sheetParts.push({ name, root: await xml(rel.path, 'worksheet') });
  }

  // Read optional styles after the required worksheet parts have used their share of the limit.
  const stylesPart = [...relationships.values()].find(({ type }) => type === 'styles');
  let formats = [];
  if (stylesPart) {
    try {
      const styles = await readPart(stylesPart.path, true);
      if (styles) formats = readNumberFormats(parseXML(styles, 'styleSheet'));
    } catch {
      // An unreadable styles part does not prevent tracing saved cells and formulas.
    }
  }
  const date1904 = ['1', 'true'].includes(child(workbook, 'workbookPr')?.getAttribute('date1904'));
  const sheets = sheetParts.map(({ name, root }) => ({ name, cells: readSheet(root, strings, formats, date1904) }));
  const names = children(child(workbook, 'definedNames'), 'definedName').map((node) => {
    const scopeIndex = node.getAttribute('localSheetId');
    const scope = scopeIndex == null ? null : sheets[Number(scopeIndex)]?.name;
    return { name: node.getAttribute('name'), scope, definition: node.textContent };
  }).filter(({ name, scope }) => name && scope !== undefined);
  return { sheets, names };
}
