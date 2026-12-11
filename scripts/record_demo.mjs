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
    ? { viewport: { width: 960, height: 900 } }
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
    await page.getByRole('button', { name: 'Load large sample' }).click();
    await wait('5,663', '.result-count');
    const status = page.locator('#file-status');
    await wait('7,357 formulas. First answer in', '#file-status');
    console.log(await status.textContent());
    await page.getByRole('button', { name: 'Load sample', exact: true }).click();
    await wait('151', '.result-count');
    console.log('960 px layout, subpath assets, sample restore and local-only requests pass.');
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
