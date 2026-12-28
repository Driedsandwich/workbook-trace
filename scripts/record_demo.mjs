import assert from 'node:assert/strict';
import { createReadStream } from 'node:fs';
import { mkdir, rename, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { dirname, extname, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = fileURLToPath(new URL('..', import.meta.url));
const web = resolve(root, 'web');
const mount = '/workbook-trace/';
const check = process.argv.includes('--check');
const screenshot = process.argv.find((arg) => arg.startsWith('--screenshot='))?.split('=').slice(1).join('=');
const out = resolve(process.env.WORKBOOKTRACE_RECORD_DIR ?? 'demo-recording');
const types = {
  '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript',
  '.json': 'application/json', '.wasm': 'application/wasm',
};

const server = createServer(async (request, response) => {
  try {
    const relative = decodeURIComponent(new URL(request.url, 'http://127.0.0.1').pathname);
    const path = resolve(web, relative.slice(mount.length) || 'index.html');
    if (!relative.startsWith(mount) || !path.startsWith(web + sep) || !(await stat(path)).isFile()) {
      response.writeHead(404).end();
      return;
    }
    response.writeHead(200, { 'Content-Type': types[extname(path)] ?? 'application/octet-stream' });
    createReadStream(path).pipe(response);
  } catch {
    response.writeHead(404).end();
  }
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const url = `http://127.0.0.1:${server.address().port}${mount}`;
const size = { width: 1920, height: 1080 };
const issues = [];
let browser;
try {
  browser = await chromium.launch({ executablePath: process.env.WORKBOOKTRACE_CHROMIUM });
  if (!check) await mkdir(out, { recursive: true });
  const context = await browser.newContext(check
    ? { viewport: { width: 960, height: 900 }, timezoneId: 'Pacific/Honolulu' }
    : { viewport: size, recordVideo: { dir: out, size } });
  await context.route('**/*', (route) => {
    if (route.request().url().startsWith(url)) return route.continue();
    issues.push('Unexpected off-page request');
    return route.abort();
  });
  const page = await context.newPage();
  page.on('pageerror', (error) => issues.push(error.message));
  page.on('response', (response) => {
    if (!response.ok()) issues.push(`HTTP ${response.status()} for a demo asset`);
  });
  const wait = async (text, selector) => {
    const element = page.locator(selector).filter({ hasText: text });
    await element.first().waitFor();
  };
  const pause = async (ms) => { if (!check) await page.waitForTimeout(ms); };
  const step = async (number, label) => {
    await pause(number === '01' ? 2500 : 4000);
    if (!check) await page.screenshot({ path: join(out, `${number}-${label}.png`) });
    console.log(`${number} ${label}`);
  };

  await page.goto(url);
  await wait('151', '.result-count');
  await page.locator('#workbook-file').setInputFiles(join(root, 'engine/sample_plan.xlsx'));
  await wait('146 formulas parsed', '#file-status');
  await step('01', 'load-sample');

  await page.getByRole('button', { name: 'Where does Profit JPY · Annual come from?' }).click();
  await wait('151', '.result-count');
  await wait('Assumptions!B2', '.path-list');
  assert.ok(await page.locator('.route-line').count());
  await step('02', 'upstream-profit');
  if (screenshot) {
    await mkdir(dirname(screenshot), { recursive: true });
    await page.screenshot({ path: screenshot });
  }

  await page.getByRole('button', { name: 'What changes if FX rate moves?' }).click();
  await wait('46', '.result-count');
  await wait('Summary!N4', '.path-list');
  await page.locator('#fx-value').fill('155');
  await pause(800);
  await page.locator('#fx-apply').click();
  await wait('155', '.path-list');
  await step('03', 'fx-impact');

  await page.getByRole('button', { name: 'Which formulas look unusual?' }).click();
  await wait('4', '.result-count');
  assert.equal(await page.locator('.finding-button').count(), 4);
  await step('04', 'audit');

  await page.locator('#mcp-button').click();
  await page.locator('#mcp-dialog').waitFor();
  await step('05', 'mcp');
  await page.getByRole('button', { name: 'Close MCP settings' }).click();

  await page.locator('.evaluation').evaluate((element, smooth) =>
    element.scrollIntoView({ behavior: smooth ? 'smooth' : 'instant', block: 'end' }), !check);
  await wait('360/360', '#eval-totals');
  assert.equal(await page.locator('#eval-chart rect').count(), 12);
  assert.equal(await page.locator('#eval-costs tr').count(), 3);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), check ? 960 : 1920);
  await step('06', 'two-model-results');

  if (check) {
    // The fixtures use numeric date styles and a saved formula result in both date systems.
    for (const [epoch, expected] of [
      ['1900', [
        ['A2', '2024-02-29T00:00:00'],
        ['B1', '1900-02-28T00:00:00'],
        ['B2', '1900-02-29T00:00:00'],
        ['B3', '1900-03-01T00:00:00'],
        ['C1', '23:59:59.500'],
        ['C2', '36:30:00'],
        ['C3', '-0.5'],
        ['D1', '-42'],
        ['E1', '2020-05-09T00:00:00'],
        ['F1', '5'],
        ['G1', '-1'],
      ]],
      ['1904', [['D1', '1904-01-01T00:00:00']]],
    ]) {
      await page.locator('#workbook-file').setInputFiles(join(root, 'tests/fixtures', `saved_dates_${epoch}.xlsx`));
      await wait('1 formulas parsed', '#file-status');
      for (const [ref, value] of [['A1', 'Cached value 2024-03-01T00:00:00.500'], ...expected]) {
        await page.locator('#question').fill(`Dates!${ref}`);
        await page.locator('#ask-button').click();
        const field = ref === 'A1' ? '.cell-data span' : '.cell-data code';
        assert.equal(await page.locator(field).textContent(), value, `${epoch} system, Dates!${ref}`);
      }
    }
    console.log('Saved dates and formula caches pass in both Excel date systems.');

    await page.getByRole('button', { name: 'Load large sample' }).click();
    await wait('5,663', '.result-count');
    const status = page.locator('#file-status');
    await wait('7,357 formulas. First answer in', '#file-status');
    console.log(await status.textContent());
    await page.getByRole('button', { name: 'Load sample', exact: true }).click();
    await wait('151', '.result-count');
    console.log('960 px layout, subpath assets, sample restore and local-only requests pass.');

    // The workbook has 400 empty inline cells, a stored empty string, and a merged range.
    const previousStatus = await status.textContent();
    await page.locator('#workbook-file').setInputFiles(join(root, 'tests/fixtures/empty_cells.xlsx'));
    await page.waitForFunction((previous) => {
      const message = document.querySelector('#file-status').textContent;
      return message !== previous && message !== 'Reading workbook locally…';
    }, previousStatus);
    assert.match(await status.textContent(), /^Loaded locally\./);
    assert.equal(await page.locator('.result-count').textContent(), '6');
    await page.getByText('Explore all 6 cells').click();
    for (const [ref, heading, value] of [
      ['B2', 'B2', '0'],
      ['C2', 'Blank cell', '—'],
      ['D2', 'Blank cell', '—'],
      ['B3', 'Blank cell', '—'],
      ['B4', 'B4', ''],
      ['B5', 'Blank cell', '—'],
    ]) {
      await page.getByRole('button', { name: `Inputs!${ref}`, exact: true }).click();
      assert.equal(await page.locator('.cell-heading').textContent(), heading, ref);
      assert.equal(await page.locator('.cell-data code').textContent(), value, ref);
    }
    console.log('Empty inline cells and merged-range precedents pass.');
  }
  assert.deepEqual(issues, []);
  const raw = page.video();
  await context.close();
  if (raw) {
    await rename(await raw.path(), join(out, 'workbooktrace.webm'));
    console.log('1920 × 1080 video and six numbered screenshots saved.');
  }
} finally {
  await browser?.close();
  await new Promise((done) => server.close(done));
}
