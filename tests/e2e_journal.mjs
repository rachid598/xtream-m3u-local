// Démo locale et relevés simulés, sans aucun lecteur réel.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const base = process.argv[2] || 'http://127.0.0.1:8778';
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 360, height: 800 } });
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const now = Math.floor(Date.now() / 1000);
  const sample = { at: now * 1000, checked_at: now, provider: 1, local: 1, used: 3, capacity: 3, gap: 2, stale: 0 };
  const stream = { id: 1, device: 'Écran test', provider: '1', item_id: '42', kind: 'live',
    label: 'Chaîne test HD', seconds: 45, switches: 0, resumes: 0,
    playback: { version: 1, total: 2, provider: '1', source: 'Test HD' } };
  const data = { available: true, events: [
    { at: now * 1000, kind: 'refused', status: 403, layer: 'upstream', mode: 'hls', source: 43, session: 8 },
    { at: now * 1000, kind: 'segment', layer: 'upstream', mode: 'hls', bytes: 4200 }],
    samples: [sample] };
  await page.route('**/api/streams', route => route.fulfill({ json: { streams: [stream], occupancy: { 1: sample } } }));
  await page.route('**/api/lecture?profile=1*', route => route.fulfill({ json: data }));
  await page.goto(base);
  const panel = page.locator('#home-now');
  await panel.getByText('2 connexions non identifiées').waitFor();
  assert.match(await panel.innerText(), /MPEG-TS/);
  assert.match(await page.locator('#home-counter').innerText(), /Fournisseur 3\/3/);
  await page.getByText('Journal de lecture', { exact: true }).click();
  const dialog = page.locator('#dialog');
  await dialog.getByText(/HTTP 403/).waitFor();
  assert.match(await dialog.innerText(), /Écart de 2/);
  assert.doesNotMatch(await dialog.innerText(), /Fragment transmis/);
  await dialog.getByRole('checkbox').check();
  await dialog.getByText('Fragment transmis').waitFor();
  assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  const download = page.waitForEvent('download');
  await dialog.getByText('Exporter le journal').click();
  const file = await download;
  assert.equal(JSON.parse(await readFile(await file.path(), 'utf8')).events[0].status, 403);
  sample.stale = 1;
  stream.kind = 'hls';
  stream.playback.segment_waiting = true;
  stream.playback.segment_at = now - 36;
  stream.playback.analysis = { state: 'inactif', drift_ms: -12 };
  await page.keyboard.press('Escape');
  await page.getByText(/Compteur indisponible/).waitFor();
  assert.doesNotMatch(await panel.innerText(), /non identifiée|libre/);
  assert.match(await panel.innerText(), /HLS/);
  assert.match(await panel.innerText(), /redemandé la liste HLS/);
  const lastVideo = await page.evaluate(t => new Date(t * 1000).toLocaleTimeString('fr-FR'), now - 36);
  assert.ok((await panel.innerText()).includes('Dernier envoi vidéo détecté à ' + lastVideo));
  assert.doesNotMatch(await panel.innerText(), /Évolution A\/V|Direct repris/);
  assert.equal(await page.locator('#home-title').innerText(), 'Lecture non confirmée');
  await page.goto(base + '/?ui=5#accueil');
  const card = page.locator('#fx-direct .fx-card').filter({ hasText: 'Chaîne test HD' });
  const badge = card.locator('.fx-tag');
  await card.getByText('Lecture non confirmée', { exact: true }).waitFor();
  assert.ok((await card.innerText()).includes(lastVideo));
  assert.doesNotMatch(await card.innerText(), /En attente|Évolution A\/V|En direct/);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  if (process.argv[3]) await card.screenshot({path: process.argv[3]});
  stream.playback.segment_waiting = false;
  stream.playback.segment_at = 0;
  await page.reload();
  await card.getByText(/Aucun envoi vidéo détecté/).waitFor();
  assert.equal(await badge.innerText(), 'Lecture non confirmée');
  stream.playback.segment_at = Math.floor(Date.now() / 1000);
  await page.reload();
  await card.getByText('Vidéo envoyée', { exact: true }).waitFor();
  assert.doesNotMatch(await card.innerText(), /non confirmée|Évolution A\/V|Reprise confirmée/);
  stream.playback.version = 2;
  stream.switches = 1;
  stream.playback.analysis = { state: 'actif', av: true, last: stream.playback.segment_at, drift_ms: 4 };
  await page.reload();
  await card.getByText(/Reprise confirmée/).waitFor();
  assert.equal(await badge.innerText(), 'Secours actif');
  assert.match(await card.innerText(), /Évolution A\/V · 4 ms/);
  assert.deepEqual(errors, []);
  console.log('Compteurs, diagnostic mobile, export et panne de compteur OK');
} finally { await browser.close(); }
