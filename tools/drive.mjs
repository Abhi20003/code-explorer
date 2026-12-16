// usage: node drive.mjs <html> <outprefix> '<json steps>'   step = {js, wheel, wait, shot}
// WIDTH=420 sets the window width; OFFLINE=1 blocks the network and reports anything that tried to load.
import {spawn} from 'node:child_process';
import {mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
const [html, out, stepsJson] = process.argv.slice(2);
const steps = JSON.parse(stepsJson);
const port = 9333 + Math.floor(Math.random() * 500);
const profile = mkdtempSync(join(tmpdir(), 'cdp-'));
const chrome = spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ['--headless=new', '--disable-gpu', `--remote-debugging-port=${port}`, '--window-size=1600,950',
   `--user-data-dir=${profile}`, ...(process.env.OFFLINE ? ['--host-resolver-rules=MAP * ~NOTFOUND'] : []), 'about:blank'], {stdio: 'ignore'});
const sleep = ms => new Promise(r => setTimeout(r, ms));
let ws;
for (let i = 0; i < 50 && !ws; i++) {
  await sleep(200);
  try { const t = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
        const pg = t.find(x => x.type === 'page'); if (pg) ws = new WebSocket(pg.webSocketDebuggerUrl); } catch {}
}
await new Promise(r => ws.onopen = r);
let id = 0; const pending = {}; const errors = [];
ws.onmessage = e => { const m = JSON.parse(e.data);
  if (m.id && pending[m.id]) { pending[m.id](m); delete pending[m.id]; }
  if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  if (m.method === 'Network.requestWillBeSent' && /^https?:/.test(m.params.request.url)) errors.push('network: ' + m.params.request.url);
  if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') errors.push(m.params.entry.text);
  if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push(m.params.args.map(a => a.value || a.description).join(' ')); };
const send = (method, params = {}) => new Promise(r => { const i = ++id; pending[i] = r; ws.send(JSON.stringify({id: i, method, params})); });
await send('Runtime.enable'); await send('Page.enable'); await send('Log.enable'); await send('Network.enable');
await send('Emulation.setDeviceMetricsOverride', {width: +(process.env.WIDTH || 1600), height: 950, deviceScaleFactor: 1, mobile: false});
await send('Runtime.evaluate', {expression: 'localStorage.seenTour=1'});
await send('Page.navigate', {url: html}); await sleep(1500);
for (const [n, st] of steps.entries()) {
  if (st.js) { const r = await send('Runtime.evaluate', {expression: st.js, returnByValue: true});
    if (r.result?.exceptionDetails) errors.push('step ' + n + ': ' + r.result.exceptionDetails.exception?.description);
    else if (r.result?.result?.value !== undefined) console.log('step', n, JSON.stringify(r.result.result.value)); }
  if (st.wheel) await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: st.wheel.x, y: st.wheel.y});
  if (st.wheel) for (let i = 0; i < (st.wheel.n || 1); i++) { await send('Input.dispatchMouseEvent', {type: 'mouseWheel', x: st.wheel.x, y: st.wheel.y, deltaX: 0, deltaY: st.wheel.dy}); await sleep(30); }
  await sleep(st.wait ?? 0);
  if (st.shot) { const r = await send('Page.captureScreenshot', {format: 'png'}); writeFileSync(`${out}_${st.shot}.png`, Buffer.from(r.result.data, 'base64')); }
}
console.log('errors:', errors.length ? errors : 'none');
const gone = new Promise(r => chrome.on('exit', r)); chrome.kill(); await gone;
rmSync(profile, {recursive: true, force: true, maxRetries: 5, retryDelay: 100}); process.exit(0);
