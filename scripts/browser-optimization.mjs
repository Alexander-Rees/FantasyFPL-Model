// Drives the unmodified hosted bundle in Chromium against the packaged app. Started by
// scripts/benchmark-optimization.sh with PHASES=browser. Local TLS stands in for the three public hosts.
// Needs CHROME=/path/to/chromium. Only the sign-in service is a stand-in. Accounts and players are synthetic.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import { tmpdir } from 'node:os';
import path from 'node:path';

const [port, keys, shots, device, synced] = process.argv.slice(2);
const token = process.env.OWNER_TOKEN;
const HOSTS = { page: 'ui.example', api: 'api.example.org', auth: 'project.example' };
process.chdir(new URL('../frontend/', import.meta.url).pathname);
const work = mkdtempSync(path.join(tmpdir(), 'fpl-browser-'));
mkdirSync(shots, { recursive: true });
Object.assign(process.env, { REACT_APP_API_BASE_URL: 'https://' + HOSTS.api, REACT_APP_SUPABASE_URL: 'https://' + HOSTS.auth,
  REACT_APP_SUPABASE_PUBLISHABLE_KEY: 'sb_publishable_fixture' });
const { build } = await import(new URL('../frontend/node_modules/vite/dist/node/index.js', import.meta.url));
await build({ mode: 'hosted', logLevel: 'error', build: { outDir: work + '/site' } });

const site = new Map([['/index.html', readFileSync(work + '/site/index.html')]]);
for (const asset of readdirSync(work + '/site/assets', { withFileTypes: true })) {
  if (asset.isFile()) site.set('/assets/' + asset.name, readFileSync(work + '/site/assets/' + asset.name));
}

const user = { id: '11111111-1111-4111-8111-111111111111', aud: 'authenticated', role: 'authenticated', email: 'owner@example.org' };
const requests = [];
const server = https.createServer({ key: readFileSync(keys + '/key.pem'), cert: readFileSync(keys + '/cert.pem') }, (request, response) => {
  const { host } = request.headers;
  requests.push(`${request.method} ${host}${request.url}`);
  if (host === HOSTS.api) {
    const upstream = http.request({ host: '127.0.0.1', port, method: request.method, path: request.url, headers: request.headers }, answer => {
      response.writeHead(answer.statusCode, answer.headers);
      answer.pipe(response);
    });
    upstream.on('error', () => response.writeHead(502).end());
    return request.pipe(upstream);
  }
  if (host === HOSTS.auth) {
    const headers = { 'Access-Control-Allow-Origin': 'https://' + HOSTS.page, 'Access-Control-Allow-Headers': '*, authorization',
      'Content-Type': 'application/json' };
    if (request.method === 'OPTIONS' || request.url.includes('/logout')) return response.writeHead(204, headers).end();
    return response.writeHead(200, headers).end(JSON.stringify(request.url.includes('/token') ? { access_token: token, token_type: 'bearer',
      expires_in: 3600, expires_at: Math.floor(Date.now() / 1000) + 3600, refresh_token: 'fixture', user } : user));
  }
  const file = site.has(request.url) ? request.url : '/index.html';
  const type = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.svg': 'image/svg+xml' }[path.extname(file)];
  response.writeHead(200, { 'Content-Type': type || 'application/octet-stream' }).end(site.get(file));
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));

const chrome = spawn(process.env.CHROME, ['--headless', '--remote-debugging-port=0', '--no-first-run', '--ignore-certificate-errors',
  `--host-resolver-rules=${Object.values(HOSTS).map(host => `MAP ${host}:443 127.0.0.1:${server.address().port}`).join(',')},MAP * ~NOTFOUND , EXCLUDE 127.0.0.1`,
  '--user-data-dir=' + work + '/profile', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
const endpoint = await new Promise((resolve, reject) => {
  let text = '';
  chrome.stderr.on('data', data => {
    text += data;
    const found = text.match(/ws:\/\/\S+/);
    if (found) resolve(found[0]);
  });
  chrome.on('exit', () => reject(new Error('Chromium stopped: ' + text)));
});

const socket = new WebSocket(endpoint);
await new Promise(resolve => socket.addEventListener('open', resolve));
let last = 0;
const waiting = new Map();
const problems = [];
socket.addEventListener('message', ({ data }) => {
  const { id, method, params, result, error } = JSON.parse(data);
  if (id) return error ? waiting.get(id).reject(new Error(error.message)) : waiting.get(id).resolve(result);
  if (method === 'Runtime.exceptionThrown') problems.push(params.exceptionDetails.exception?.description || params.exceptionDetails.text);
  if (method === 'Runtime.consoleAPICalled' && params.type === 'error') problems.push(JSON.stringify(params.args));
});
const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
  waiting.set(++last, { resolve, reject });
  socket.send(JSON.stringify({ id: last, method, params, sessionId }));
});

async function journey(name, width, height, mobile) {
  // A separate browser context has its own storage, like a new device.
  const { browserContextId } = await send('Target.createBrowserContext');
  const { targetId } = await send('Target.createTarget', { url: 'about:blank', browserContextId });
  const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
  const tab = (method, params) => send(method, params, sessionId);
  await tab('Page.enable');
  await tab('Runtime.enable');
  await tab('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile });
  const run = async code => {
    const { result, exceptionDetails } = await tab('Runtime.evaluate', { expression: `(() => { ${code} })()`, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description);
    return result.value;
  };
  const text = () => run('return document.body.innerText');
  const until = async (pattern, limit = 60000) => {
    const deadline = Date.now() + limit;
    while (Date.now() < deadline) {
      if (pattern.test(await text().catch(() => ''))) return;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    throw new Error(`${name}: never saw ${pattern}\n${await text()}`);
  };
  const invoke = async (fn, ...args) => {
    const { result } = await tab('Runtime.evaluate', { expression: 'document' });
    const { exceptionDetails } = await tab('Runtime.callFunctionOn', {
      objectId: result.objectId, functionDeclaration: fn.toString(), arguments: args.map(value => ({ value })),
    });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description);
  };
  const click = label => invoke(function (label) {
    const button = [...document.querySelectorAll('button')].find(b => b.offsetParent && b.innerText.trim() === label);
    if (!button || button.disabled) throw new Error('Cannot press ' + label);
    button.click();
  }, label);
  const fill = (id, value) => invoke(function (id, value) {
    const field = document.getElementById(id);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value').set.call(field, value);
    field.dispatchEvent(new Event(field.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }));
  }, id, value);
  const shot = async step => {
    const size = await run('return [document.documentElement.scrollWidth, innerWidth, document.documentElement.scrollHeight]');
    assert.ok(size[0] <= size[1], `${name} ${step} scrolls sideways: ${size}`);
    const { data } = await tab('Page.captureScreenshot', { captureBeyondViewport: true, clip: { x: 0, y: 0, width, height: size[2], scale: 1 } });
    writeFileSync(`${shots}/${name}-${step}.png`, Buffer.from(data, 'base64'));
  };

  await tab('Page.navigate', { url: `https://${HOSTS.page}/team` });
  await until(/Owner sign-in/);
  const fields = await run(`return [...document.querySelectorAll('input')].map(field => field.id)`);
  await fill(fields[0], 'owner@example.org');
  await fill(fields[1], 'fixture-password');
  await run(`document.querySelector('form').requestSubmit()`);
  await until(/15 saved picks/);
  await shot('1-squad');
  await click('Optimize Team');
  await until(/Bench in order/);
  // A synced squad has a bank and lineup to use. An older save has neither, and the page must say so.
  if (synced) {
    await until(/No transfer improves|Transfer Suggestions/);
    await fill('mode', 'LINEUP');
    await click('Optimize Team');
    await until(/Queued for|Calculating/);
    await until(/Current Lineup:[^]*Change:/i);
    assert.doesNotMatch(await text(), /Transfer Suggestions/);
  } else {
    await until(/current lineup is not saved/);
    assert.doesNotMatch(await text(), /Change:/i);
  }
  await shot('2-lineup');

  await fill('mode', 'TRANSFERS');
  await fill('maxTransfers', '2');
  if (synced) assert.equal(await run(`return document.getElementById('bank').value`), '1.5');
  else await fill('bank', '1.5');
  await click('Optimize Team');
  await until(/Queued for optimization|Calculating your lineup/);
  await shot('3-running');
  await tab('Page.reload');
  await until(/15 saved picks/);
  await click('Optimized Predictions');
  await until(/Transfer Suggestions/);
  const hidden = await run(`return [...document.querySelectorAll('.lineup-table td:last-child')].filter(cell => {
    const box = cell.getBoundingClientRect(); return cell.offsetParent && box.right > innerWidth; }).length`);
  assert.equal(hidden, 0, name + ' cuts off predicted points');
  await shot('4-transfers');

  await fill('mode', 'NEW_SQUAD');
  await click('Optimize Team');
  await until(/Queued for optimization|Calculating your lineup/);
  await click('Cancel');
  await until(/cancel/i);
  await until(/Try again/);
  await shot('5-cancelled');
  await fill('budget', '30');
  await click('Optimize Team');
  await until(/No (legal|valid)|cannot|can't|fits/i);
  await shot('6-infeasible');

  await fill('budget', '100');
  await click('Optimize Team');
  await until(/Queued for optimization|Calculating your lineup/);
  await click('Sign out');
  await until(/Owner sign-in/);
  const before = requests.length;
  await new Promise(resolve => setTimeout(resolve, 3000));
  assert.deepEqual(requests.slice(before).filter(line => line.includes(HOSTS.api)), [], name + ' kept polling after sign-out');
  await send('Target.disposeBrowserContext', { browserContextId });
  console.log(`${name}: sign-in, lineup, transfers after reload, cancel, infeasible and sign-out passed`);
}

try {
  await (device === 'mobile' ? journey('mobile', 390, 844, true) : journey('desktop', 1280, 900, false));
  const called = new Set(requests.map(line => line.split(' ')[1].split('/')[0]));
  assert.deepEqual([...called].sort(), Object.values(HOSTS).sort());
  assert.ok(requests.filter(line => line.includes(HOSTS.api)).every(line => line.includes('/api/v1/me/')));
  assert.deepEqual(problems, []);
} finally {
  const closed = new Promise(resolve => chrome.on('exit', resolve));
  chrome.kill();
  await closed;
  server.close();
  server.closeAllConnections();
  rmSync(work, { recursive: true, force: true });
}
