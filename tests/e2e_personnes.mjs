/* Une connexion par personne, dans la nouvelle interface (démo : python -m tools.demo --connections 3, données neuves).
   Attribution, appareil déplacé d'une personne à l'autre, retour au secours, téléphone, aucune erreur JavaScript. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const { chromium } = createRequire(import.meta.url)('playwright');
const B = process.argv[2] || 'http://127.0.0.1:7778';
const shots = process.argv[3] || '';
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
await context.addCookies([{ name: 'xtream-m3u-ui', value: '2', url: B }]);
const p = await context.newPage();
p.setDefaultTimeout(8000);
const errors = [];
p.on('pageerror', (e) => errors.push(e.stack));
p.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
const api = (method, path, body) => p.evaluate(async ([m, u, b]) => {
  const r = await fetch(u, { method: m, headers: { 'X-Requested-With': 'XtreamM3ULocal', 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined });
  return r.json();
}, [method, path, body]);
const seats = async () => (await api('GET', '/api/providers')).providers[0].seats;
const shot = async (name) => { if (shots) await p.screenshot({ path: `${shots}/${name}.png` }); };
const open = async () => { await p.locator('[aria-label^="Modifier"]').first().click(); await p.waitForSelector('text=Partage des connexions'); };
const save = async () => { await p.click('dialog >> text="Enregistrer"'); await p.waitForSelector('dialog', { state: 'hidden' }); };
const seat = (n) => p.locator('fieldset.seat').nth(n - 1);

await p.goto(B);
await p.waitForSelector('#home-title');
const ids = {};
for (const name of ['TV Salon', 'Téléphone Léa', 'TV Chambre', 'Tablette']) ids[name] = (await api('POST', '/api/devices', { name, playlist: '' })).id;
await p.reload();
await p.waitForSelector('#home-title');
await p.goto(`${B}/#reglages/abonnements`);
await open();
assert.equal(await p.locator('.seat:visible').count(), 0);
await p.selectOption('dialog select:has(option[value="people"])', 'people');
await p.waitForSelector('text=Connexions 1 à 3 : secours');
await p.click('text=Donner à une personne');
await p.click('dialog >> text="Enregistrer"');                       // sans prénom : refusé, la fenêtre reste ouverte
await p.waitForSelector('text=Écris le prénom de chaque personne');
await seat(1).locator('input[type=text]').fill('Léa');
await seat(1).locator('text=TV Salon').click();
await seat(1).locator('text=Téléphone Léa').click();
await p.click('text=Donner à une personne');
await seat(2).locator('input[type=text]').fill('Tom');
await seat(2).locator('text=TV Chambre').click();
await seat(2).locator('text=TV Salon').click();                       // un appareil n'est qu'à une personne
assert.equal(await seat(1).locator('label:has-text("TV Salon") input').isChecked(), false);
await seat(1).locator('text=TV Salon').click();
assert.equal(await seat(2).locator('label:has-text("TV Salon") input').isChecked(), false);
assert.equal(await seat(1).locator('input[type=text]').inputValue(), 'Léa');
await p.waitForSelector('text=Connexion 3 : secours');
await shot('personnes-ordinateur');
await save();
assert.deepEqual((await seats()).map((x) => [x.name, x.devices.sort()]),
  [['Léa', [ids['TV Salon'], ids['Téléphone Léa']].sort()], ['Tom', [ids['TV Chambre']]]]);
await p.waitForSelector('text=une pour Léa, une pour Tom, 1 en secours');

await p.setViewportSize({ width: 390, height: 844 });
await open();
assert.equal(await seat(2).locator('input[type=text]').inputValue(), 'Tom');
await shot('personnes-telephone');
assert(await p.evaluate(() => { const d = document.querySelector('dialog'); return d.scrollWidth <= d.clientWidth + 1; }), 'débordement');
await p.click('[aria-label="Remettre la connexion 2 en secours"]');
await p.waitForSelector('text=Connexions 2 et 3 : secours');
await save();
assert.deepEqual((await seats()).map((x) => x.name), ['Léa']);
await open();
await p.selectOption('dialog select:has(option[value="people"])', 'space');
await save();
const row = (await api('GET', '/api/providers')).providers[0];
assert.deepEqual([row.seats, row.reservation], [[], { profile: '1', count: 1 }]);
await open();
await p.selectOption('dialog select:has(option[value="people"])', 'all');
await save();
assert.equal((await api('GET', '/api/providers')).providers[0].reservation, null);
assert.deepEqual(errors.filter((e) => !/status of 400/.test(e)), []);
await browser.close();
console.log('OK : une connexion par personne');
