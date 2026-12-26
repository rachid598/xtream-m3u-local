// Démo locale. Lancer python -m tools.demo --profiles avant ce scénario.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
const { chromium } = createRequire(import.meta.url)('playwright');
const base = process.argv[2] || 'http://127.0.0.1:8778';
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const started = Math.floor(Date.now() / 1000) - 25;
  const stream = { id: 17, device: 'Écran test', provider: '1', consumer_profile: '1', item_id: '80', kind: 'live',
    label: 'Chaîne test HD', seconds: 25, started_at: started, switches: 0, resumes: 0,
    playback: { version: 1, total: 2, provider: '1', source: 'Test HD', attempts: 0, reason: '' } };
  const status = { streams: [stream], recent: [] };
  await page.route('**/api/streams', route => route.fulfill({ json: status }));
  await page.goto(base);
  const panel = page.locator('#home-now .playback');
  await panel.filter({ hasText: 'Version 1 sur 2' }).waitFor();
  stream.provider = '2';
  Object.assign(stream.playback, { pending: true, target: 'Test SD', target_provider: '2', attempts: 1, reason: 'no-audio' });
  await panel.filter({ hasText: 'Reprise en cours' }).waitFor();
  assert.match(await panel.innerText(), /Essai · Sœur · Test SD/);
  assert.doesNotMatch(await panel.innerText(), /Direct repris/);
  stream.switches = stream.resumes = 1;
  Object.assign(stream.playback, { version: 2, pending: false, provider: '2', source: 'Test SD',
    previous_provider: '1', previous: 'Test HD', changed_at: started + 11 });
  await panel.filter({ hasText: 'reprise à vérifier' }).waitFor();
  assert.doesNotMatch(await panel.innerText(), /Direct repris/);
  Object.assign(stream.playback, { av_verified: true, resumed_at: started + 12 });
  await panel.filter({ hasText: 'Direct repris' }).waitFor();
  assert.match(await panel.innerText(), /Secours · Sœur · Test SD/);
  assert.match(await panel.innerText(), /Avant · Moi · Test HD/);
  assert.match(await panel.innerText(), /Version 2 sur 2.*1 changement de flux.*Son absent/);
  assert.equal(await page.locator('#home-title').innerText(), 'Direct repris');
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  const space = page.locator('#space-select');
  await space.evaluate(el => el.add(new Option('Abonnement de secours avec un nom très long', 'test')));
  for (const width of [320, 390, 600]) {
    await page.setViewportSize({width, height: 844});
    assert.ok(await fits());
    assert.ok(await space.evaluate(el => el.getBoundingClientRect().right <= innerWidth));
  }
  await space.evaluate(el => el.options[el.options.length - 1].remove());
  await page.setViewportSize({width: 390, height: 844});
  assert.ok(await fits());
  if (process.argv[3]) await page.screenshot({path: process.argv[3]});
  status.streams = [];
  status.recent = [{ ...stream, profile: '1' }];
  await page.locator('#home-incident').filter({ hasText: 'Lecture terminée' }).waitFor();
  assert.ok(await fits());
  await page.route('**/api/history?*', route => route.fulfill({ json: { entries: [
    {...stream, playback: {...stream.playback, reconnect: true}},
    {...stream, label: 'Essai refusé', seconds: 0, switches: 0, resumes: 0, playback: {total: 2, version: 0, attempts: 2, reason: 'failed'}},
    {...stream, label: 'Ancienne session', playback: undefined, switches: 3, resumes: 0},
  ] } }));
  await page.goto(base + '/#reglages/historique');
  await page.getByText('Essai refusé').waitFor();
  const text = await page.locator('#settings-box').innerText();
  assert.match(text, /Reconnexion du lecteur nécessaire/);
  assert.match(text, /1 reprise du direct.*1 essai de secours/);
  assert.match(text, /Aucune donnée reçue · 2 essais de secours/);
  assert.match(text, /3 changements signalés/);
  assert.ok(await fits());
  const headers = { 'X-Requested-With': 'XtreamM3ULocal' };
  const catalog = await (await page.request.get(base + '/api/catalog?kind=live', {headers})).json();
  const categories = catalog.categories.filter(x => x.count).slice(0, 3).map(x => x.category_id);
  const slug = 'test-secours-' + Date.now();
  const res = await page.request.post(base + '/api/playlists', {headers, data: {
    name: 'Test secours', slug, category_ids: categories, dedupe: true, failover: true,
    failover_any_category: true, provider: '1', mix: true,
  }});
  assert.ok(res.ok());
  // La liste a été créée par l'API en dehors de l'éditeur. Recharger ses données.
  await page.goto('about:blank');
  await page.goto(base + '/#playlist/' + slug);
  await page.getByText('Voir comme sur la TV', {exact: true}).first().click();
  const tv = page.locator('details.tv[open] .tv-sources').first();
  await tv.locator('summary').click();
  assert.match(await tv.innerText(), /Prévue · Moi/);
  assert.ok(await fits());
  const filters = page.getByRole('button', {name: /^(Sans secours|Même abonnement|Autre abonnement) \([1-9]/});
  await filters.first().click();
  await page.getByRole('button', {name: 'Toute la playlist'}).waitFor();
  assert.ok(await fits());
  await page.getByRole('button', {name: 'Toute la playlist'}).click();
  await tv.waitFor();
  assert.ok(await fits());
  assert.deepEqual(errors, []);
  console.log('OK · changement en direct, historique ancien et nouveau, mobile 390 px');
} finally { await browser.close(); }
