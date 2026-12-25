/* Écran « Personnes » de la nouvelle interface (démo neuve : python -m tools.demo --connections 3).
   Ajout, connexion réservée, appareil donné, déplacé puis repris, réglages communs, lecture en direct, téléphone, aucune erreur JavaScript. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const { chromium } = createRequire(import.meta.url)('playwright');
const B = (process.argv[2] || 'http://127.0.0.1:7778').replace(/\/$/, '');
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: B }).catch(() => {});
const p = await context.newPage();
p.setDefaultTimeout(8000);
const errors = [];
p.on('pageerror', (e) => errors.push(e.stack));
p.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
const api = (method, path, body) => p.evaluate(async ([m, u, b]) => {
  const r = await fetch(u, { method: m, headers: { 'X-Requested-With': 'XtreamM3ULocal', 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined });
  return r.json();
}, [method, path, body]);
const person = async (name) => (await api('GET', '/api/people')).people.find((x) => x.name === name);
const until = async (check, what) => { for (let i = 0; i < 40; i++) { if (await check()) return; await p.waitForTimeout(150); } assert.fail(what); };
const closed = () => p.waitForSelector('dialog', { state: 'hidden' });
const step = (s) => console.log('ok', s);

await p.goto(B);
await p.waitForSelector('#home-title');
for (const [name, slug] of [['Salon', 'salon'], ['Enfants', 'enfants']]) await api('POST', '/api/playlists', { name, slug, category_ids: ['1', '2'] });
for (const name of ['Sony', 'Fire TV']) await api('POST', '/api/devices', { name, playlist: 'salon' });
await p.goto(`${B}/#appareils`);                                      // ancien favori
await p.reload();
await p.waitForSelector('text=À qui sont ces appareils ?');
assert.equal(await p.locator('.who').count(), 0);

// nouvelle personne, nouvel appareil : ses codes sont affichés aussitôt
await p.click('text=Ajouter une personne');
await p.click('dialog >> text="Ajouter"');
await p.waitForSelector('text=Écris un prénom');
await p.fill('dialog input >> nth=0', 'Léa / été');
await p.selectOption('dialog select >> nth=0', '*');
await p.fill('dialog input[placeholder="TV Salon"]', 'TV Léa');
await p.click('dialog >> text="Ajouter"');
await p.waitForSelector('.connect .qr svg');
assert.equal(await p.locator('.fiche h1').textContent(), 'Léa / été');
await p.reload();                                                     // l'adresse de la fiche se recharge
await p.waitForSelector('.fiche');
step('personne ajoutée');

// connexion réservée, réglages communs
await p.click('.opt:has-text("Sa connexion réservée") input');
await until(async () => (await person('Léa / été')).reserved[0] === '1', 'réservation');
await p.waitForSelector('text=Il reste 2 connexions en secours');
await p.selectOption('.opt:has-text("Qualité") select', 'hd');
await p.selectOption('.opt:has-text("Sa playlist") select', 'enfants');
await p.click('.opt:has-text("Limiter les horaires") input');
await p.fill('dialog input >> nth=0', '00:00');
await p.fill('dialog input >> nth=1', '23:59');
await p.click('dialog >> text=Enregistrer');
await closed();
const device = async (name) => (await api('GET', '/api/devices')).devices.find((d) => d.name === name);
await until(async () => { const d = await device('TV Léa'); return d.quality_profile === 'hd' && d.playlist === 'enfants' && d.schedule_end === '23:59'; }, 'réglages communs');
await p.click('text=Ajouter un appareil');
await p.selectOption('dialog select >> nth=0', { label: 'Un nouvel appareil' });
await p.fill('dialog input[placeholder="TV Salon"]', 'Téléphone');
await p.click('dialog >> text="Ajouter"');
await p.waitForSelector('.connect .qr svg');
assert.deepEqual([(await device('Téléphone')).quality_profile, (await device('Téléphone')).schedule_end], ['hd', '23:59']);
await p.click('text=Envoyer ses codes');
const message = await p.locator('dialog textarea').inputValue();
assert(message.includes((await device('TV Léa')).password) && message.includes((await device('Téléphone')).password));
await p.click('dialog >> text="Fermer"');
step('connexion et réglages communs');

// donner un appareil à une nouvelle personne, puis à une autre
await p.click('[data-nav=personnes]');
await p.click('[aria-label="Donner Sony à quelqu’un"]');
await p.selectOption('dialog select', '*');
assert.equal(await p.locator('dialog input').inputValue(), 'Sony');
await p.fill('dialog input', 'Tom');
await p.click('dialog >> text="Donner"');
await p.waitForSelector('.who[data-person="Tom"]');
await p.click('[aria-label="Donner Fire TV à quelqu’un"]');
await p.selectOption('dialog select', 'Tom');
await p.click('dialog >> text="Donner"');
await until(async () => (await person('Tom')).devices.length === 2, 'appareil donné');
await p.waitForSelector('text=À qui sont ces appareils ?', { state: 'detached' });
await p.click('.who[data-person="Tom"] a');
await p.click('[aria-label="Réglages de Fire TV"]');
await p.click('text=N’est plus à Tom');
await until(async () => (await person('Tom')).devices.length === 1, 'appareil repris');
step('appareils donnés et repris');

// lecture (simulée : celles de la démo ne durent qu'un instant) : la carte s'allume sans recharger la page, puis « Arrêter »
await p.click('[data-nav=personnes]');
await p.waitForSelector('.who[data-person="Tom"] .tv:not(.on)');
const sony = await device('Sony');
const [channel] = (await api('GET', '/api/now?slug=salon')).channels;
let streams = [{ id: 7, kind: 'live', item_id: channel.id, channel: channel.name, logo: '', device: 'Sony', device_id: sony.id, device_ids: [sony.id], devices: ['Sony'], provider: '1', seconds: 90, switches: 0 }];
await p.route('**/api/streams', (r) => r.fulfill({ json: { streams } }));
await p.route('**/api/streams/7/stop', (r) => { streams = []; return r.fulfill({ json: { stopped: true } }); });
await p.waitForSelector(`.who[data-person="Tom"] .tv.on >> text=${channel.name}`, { timeout: 15000 });
await p.click('.who[data-person="Tom"] a');
await p.waitForSelector('.bigtv');
assert.equal(await p.locator('#person-status').textContent(), `Regarde ${channel.name}`);
await p.click('.bigtv >> text=Arrêter');
await p.waitForSelector('.bigtv', { state: 'detached', timeout: 15000 });
step('lecture visible en direct');

// pause, prénom, retrait
await p.click('.opt:has-text("Mettre en pause") input');
await until(async () => (await device('Sony')).paused, 'pause');
await p.click('[aria-label="Réglages de Tom"]');
await p.click('text=Changer le prénom');
await p.fill('dialog input', 'Zoé');
await p.click('dialog >> text=Enregistrer');
await p.waitForSelector('.fiche h1:has-text("Zoé")');
await p.setViewportSize({ width: 390, height: 844 });
for (const hash of ['#personnes', '#personne/Zo%C3%A9']) {
  await p.goto(`${B}/${hash}`);
  await p.waitForTimeout(400);
  assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `débordement ${hash}`);
}
await p.click('[aria-label="Réglages de Zoé"]');
await p.click('text=Retirer cette personne');
await p.click('.bad-main');
await p.waitForURL(/#personnes$/);
assert.equal(await person('Zoé'), undefined);
assert(await device('Sony'));
step('pause, prénom, retrait');
assert.deepEqual(errors, []);
await browser.close();
console.log('OK : écran Personnes');
