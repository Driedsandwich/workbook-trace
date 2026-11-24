// Read the ZIP/XML parts needed for a local spreadsheet dependency graph.
const MAX_FILE = 12 * 1024 * 1024;
const MAX_PARTS_TOTAL = 8 * 1024 * 1024;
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
  return async (name) => {
    const part = parts.get(name);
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

function cellValue(node, strings) {
  const type = node.getAttribute('t');
  if (type === 'inlineStr') return readString(child(node, 'is'));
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

function readSheet(root, strings) {
  const byRow = children(child(root, 'sheetData'), 'row');
  return byRow.flatMap((row) => children(row, 'c').flatMap((cell) => {
    const formulaNode = child(cell, 'f');
    const value = cellValue(cell, strings);
    if (!formulaNode && value == null) return [];
    const formulaType = formulaNode?.getAttribute('t');
    return [{
      ref: (cell.getAttribute('r') ?? '').toUpperCase(),
      value,
      valueType: cell.getAttribute('t'),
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
  const sheets = [];
  for (const node of sheetNodes) {
    const name = node.getAttribute('name');
    const id = [...node.attributes].find((attribute) => attribute.localName === 'id')?.value;
    const rel = relationships.get(id);
    if (!name || rel?.type !== 'worksheet') throw new Error('This workbook contains an unsupported sheet type.');
    const cells = readSheet(await xml(rel.path, 'worksheet'), strings);
    sheets.push({ name, cells });
  }
  const names = children(child(workbook, 'definedNames'), 'definedName').map((node) => {
    const scopeIndex = node.getAttribute('localSheetId');
    const scope = scopeIndex == null ? null : sheets[Number(scopeIndex)]?.name;
    return { name: node.getAttribute('name'), scope, definition: node.textContent };
  }).filter(({ name, scope }) => name && scope !== undefined);
  return { sheets, names };
}
