#!/usr/bin/env node
// Ouvre une page carrières dans Chromium sans interface et enregistre ce que la
// page charge elle-même : réponses JSON (avec la requête qui les a produites) et
// liens présents dans la page une fois affichée. Sortie : JSON sur stdout.
//
//   node learn/capture.js <url> [timeout_s]
//
// Sert uniquement à lire des pages publiques : aucune tentative de contourner
// un blocage (les sites qui refusent les robots n'arrivent jamais jusqu'ici).
const { chromium } = require('playwright');

const url = process.argv[2];
const timeoutMs = (parseInt(process.argv[3] || '45', 10)) * 1000;
const MAX_BODY = 3_000_000;
const KEEP_HEADERS = /^(content-type|accept|x-[\w-]+|csrf[\w-]*|ocp-apim-subscription-key|api-key|apikey)$/i;
const DROP_HEADERS = /^(x-client-data|x-requested-with|x-browser-[\w-]+)$/i;

(async () => {
  const launch = {};
  if (process.env.HTTPS_PROXY) launch.proxy = { server: process.env.HTTPS_PROXY };
  const browser = await chromium.launch(launch);
  const page = await browser.newPage();
  const responses = [];
  page.on('response', async (r) => {
    try {
      const req = r.request();
      if (!['xhr', 'fetch', 'document', 'script', 'other'].includes(req.resourceType())) return;
      const ct = (r.headers()['content-type'] || '').toLowerCase();
      if (!ct.includes('json') && !ct.includes('javascript') && !ct.includes('text/plain')) return;
      const text = await r.text();
      if (text.length > MAX_BODY) return;
      let body;
      try { body = JSON.parse(text); } catch (e) { return; }
      const headers = {};
      for (const [k, v] of Object.entries(req.headers())) {
        if (KEEP_HEADERS.test(k) && !DROP_HEADERS.test(k)) headers[k] = v;
      }
      responses.push({ url: r.url(), method: req.method(), status: r.status(),
                       headers, post_data: req.postData() || null, body });
    } catch (e) { /* réponse illisible : ignorée */ }
  });

  let error = null;
  try {
    await page.goto(url, { waitUntil: 'networkidle', timeout: timeoutMs });
  } catch (e) {
    error = e.message.split('\n')[0];
  }
  try {
    // contenus chargés au défilement
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForTimeout(2500);
  } catch (e) { /* page fermée ou bloquée */ }

  let links = [];
  let finalUrl = url;
  try {
    finalUrl = page.url();
    links = await page.$$eval('a[href]', as => [...new Set(as.map(a => a.href))].slice(0, 3000));
  } catch (e) { /* ignore */ }
  await browser.close();
  process.stdout.write(JSON.stringify({ url, final_url: finalUrl, error, links, responses }));
})().catch(e => {
  process.stdout.write(JSON.stringify({ url, error: String(e), links: [], responses: [] }));
});
