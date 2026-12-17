// cdp_bridge.js - THIN CDP transport for the fallback router's browser
// leg. Vendored (not imported) from the Computer-Use GUI Agent bridge and
// trimmed to what a fetch fallback needs: launch / goto / eval / close.
//
// The Python side (fbrouter/browser_leg.py) owns every decision: what
// counts as content, whether the expected marker is present, when to
// retry. This process only:
//
//   - launches its OWN headless Chromium (own throwaway profile; it
//     NEVER connects to a signed-in headed Chromium on port 9222),
//   - navigates, evaluates JavaScript the router sends, closes.
//
// Protocol: NDJSON on stdin/stdout. One request per line:
//   {"id": 1, "cmd": "launch"|"goto"|"eval"|"close", "params": {...}}
// One reply per line:
//   {"id": 1, "ok": true, "result": {...}}
//   {"id": 1, "ok": false, "error": "..."}
// Diagnostics go to stderr, never stdout (stdout is the protocol).
//
// Puppeteer-core is loaded from FBRO_PUPPETEER_PATH, from NODE_PATH, or
// from the shared medium-puppeteer install (via FBRO_PUPPETEER_PATH,
// set by the Python side) - in that order.
'use strict';

const readline = require('readline');

function loadPuppeteer() {
  const candidates = [];
  if (process.env.FBRO_PUPPETEER_PATH) candidates.push(process.env.FBRO_PUPPETEER_PATH);
  if (process.env.GUIA_PUPPETEER_PATH) candidates.push(process.env.GUIA_PUPPETEER_PATH);
  candidates.push('puppeteer-core');
  let lastErr = null;
  for (const name of candidates) {
    try { return require(name); } catch (e) { lastErr = e; }
  }
  throw new Error('puppeteer-core not found (tried FBRO_PUPPETEER_PATH, '
    + 'NODE_PATH): ' + lastErr.message);
}

const puppeteer = loadPuppeteer();

let browser = null;
let page = null;

async function handle(cmd, params) {
  switch (cmd) {
    case 'launch': {
      if (browser) return { already: true };
      browser = await puppeteer.launch({
        executablePath: params.executable_path,
        headless: true,
        userDataDir: params.user_data_dir,
        defaultViewport: { width: params.width || 1280, height: params.height || 800 },
        args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
               '--hide-scrollbars', '--force-device-scale-factor=1'],
      });
      page = await browser.newPage();
      return { launched: true };
    }
    case 'goto': {
      // domcontentloaded + a short settle: pages that keep the network
      // busy would make networkidle2 time out, and the router judges
      // the rendered DOM, not network quiescence.
      await page.goto(params.url, { waitUntil: 'domcontentloaded', timeout: params.timeout || 30000 });
      await new Promise(r => setTimeout(r, 500));
      return { url: page.url(), title: await page.title() };
    }
    case 'eval': {
      const result = await page.evaluate((code, args) => {
        const value = new Function('return (' + code + ')')();
        return (typeof value === 'function') ? value(...args) : value;
      }, params.js, params.args || []);
      return result === undefined ? null : result;
    }
    case 'close': {
      if (browser) await browser.close().catch(() => {});
      browser = null; page = null;
      return { closed: true };
    }
    default:
      throw new Error('unknown bridge command: ' + cmd);
  }
}

const rl = readline.createInterface({ input: process.stdin, terminal: false });
rl.on('line', async (line) => {
  let req;
  try { req = JSON.parse(line); }
  catch (e) { return; } // ignore malformed lines
  try {
    const result = await handle(req.cmd, req.params || {});
    process.stdout.write(JSON.stringify({ id: req.id, ok: true, result }) + '\n');
  } catch (e) {
    console.error('bridge error on ' + req.cmd + ': ' + e.message);
    process.stdout.write(JSON.stringify(
      { id: req.id, ok: false, error: String(e && e.message || e) }) + '\n');
  }
  if (req.cmd === 'close') process.exit(0);
});
rl.on('close', () => process.exit(0));
