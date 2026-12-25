// Test navigateur de la nouvelle interface (static/nouvelle.*).
//
// Usage :
//   python -m tools.demo --data /tmp/demo-nouvelle --port 8777 --web-port 8778 &
//   node tests/e2e_nouvelle.mjs http://127.0.0.1:8778
//
// Scénario : bascule depuis l'interface complète, playlist créée puis modifiée, champs avancés conservés,
// ordre, options, appareils et adresses, programme, retour à l'ancienne interface, aucune erreur JavaScript.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = (() => {
  try { return require('@playwright/test'); } catch (_) { return require('playwright'); }
})();
const B = (process.argv[2] || 'http://127.0.0.1:8778').replace(/\/$/, '');
const b=await chromium.launch(); const c=await b.newContext({viewport:{width:1366,height:900}});
const p=await c.newPage(); p.setDefaultTimeout(8000);
const errs=[]; p.on('pageerror',e=>errs.push(String(e))); p.on('console',m=>{if(m.type()==='error')errs.push(m.text())});
const H={'X-Requested-With':'XtreamM3ULocal','Content-Type':'application/json'};
const api=async(m,u,d)=>{const r=await c.request.fetch(B+u,{method:m,headers:H,data:d&&JSON.stringify(d)}); const t=await r.text(); assert(r.ok(),m+u+t); return t?JSON.parse(t):null;};
const step=(s)=>console.log('ok',s);
for (const s of ['salon','avance','avance-copie']) await c.request.fetch(B+'/api/playlists/'+s,{method:'DELETE',headers:H});
// nouvelle interface par le bouton
await p.goto(B+'/');
assert(!(await p.content()).includes('nouvelle.js'));
await p.goto(B+'/#systeme');
await p.reload();
await p.click('#ui-new');
await p.waitForSelector('#home-title');
step('bascule');
// nouvelle playlist
await p.click('text=Nouvelle playlist'); await p.fill('dialog input','Salon'); await p.keyboard.press('Enter'); await p.waitForSelector('.cat');
const first=p.locator('#ed-list [data-cat]').first(); const n=parseInt((await first.locator('.count').textContent()).replace(/\D/g,''));
await first.locator('input').click();
await p.waitForFunction((x)=>new RegExp('^'+x+' cha').test(document.querySelector('#ed-pane [role=status]').textContent),n);
step('coche = '+n);
await first.locator('text=Détail').click(); await first.locator('.chans input').first().click();
await p.waitForFunction((x)=>new RegExp('^'+x+' cha').test(document.querySelector('#ed-pane [role=status]').textContent),n-1);
assert.match(await first.locator('.count').textContent(), new RegExp(`^${n-1} sur ${n}`));
step('retire une chaine');
await p.fill('#ed-search','premium');
await p.waitForSelector('#ed-list h2');
const other=p.locator('#ed-list .cat label').last();
await other.locator('input').click();
await p.click('#save-ok'); await p.waitForSelector('.toast'); await p.waitForSelector('#savebar',{state:'hidden'});
let s=(await api('GET','/api/playlists')).find(x=>x.slug==='salon');
assert.equal(s.category_ids.length,1);
assert.equal(s.excluded_stream_ids.length,1);
assert.equal(s.included_stream_ids.length,1);
assert.equal(s.uhd,'backup');
assert(p.url().endsWith('#playlist/salon'));
step('enregistree');
// champs avances conserves
const cat=(await api('GET','/api/catalog?kind=live'));
const ids=cat.categories.filter(x=>x.count).slice(0,3).map(x=>x.category_id);
const [a1,a2]=cat.channels.map(x=>x.stream_id);
const adv={name:'Avancé',slug:'avance',category_ids:ids,included_stream_ids:[],excluded_stream_ids:[],rules:[{kind:'live',match:'contains',value:'Musique'}],custom_groups:[{id:'g1',name:'Mes chaînes',kind:'live',items:[a1,a2]}],item_names:{[a1]:'Ma Une'},favorites:[a2]};
await api('POST','/api/playlists',adv);
const before=(await api('GET','/api/playlists')).find(x=>x.slug==='avance');
await p.goto(B+'/#accueil');
await p.reload();
await p.goto(B+'/#playlist/avance');
await p.waitForSelector('#tab-order');
await p.click('#tab-order');
await p.waitForSelector('.order .item');
const names=await p.locator('.order strong').allTextContents();
await p.locator('[data-act=down]').first().click();
const names2=await p.locator('.order strong').allTextContents();
assert.equal(names2[1],names[0]);
assert(await p.evaluate(()=>document.activeElement.dataset.act==='down'));
await p.click('#tab-options'); await p.click('text=Noms courts'); await p.click('#save-ok'); await p.waitForSelector('#savebar',{state:'hidden'});
const after=(await api('GET','/api/playlists')).find(x=>x.slug==='avance');
const diff=Object.keys({...before,...after}).filter(k=>JSON.stringify(before[k])!==JSON.stringify(after[k]));
assert(diff.every(k=>['clean_names','group_order','updated_at'].includes(k)));
await p.click('text=Voir comme sur la TV'); await p.waitForSelector('details.tv li'); await p.click('#dialog-x'); step('ordre, options, apercu TV');
// regle = case bloquee
await p.click('#tab-live'); await p.fill('#ed-search','musique'); await p.waitForSelector('[data-cat] input:disabled'); step('regle visible');
// quitter sans enregistrer
await p.click('#tab-options');
await p.click('text=Une seule fois');
await p.click('[data-nav=accueil]');
await p.waitForSelector('dialog[open]');
await p.click('text=Rester ici');
assert(p.url().endsWith('#playlist/avance'));
await p.click('[data-nav=accueil]');
await p.click('text=Ne pas enregistrer');
await p.waitForSelector('#home-title');
assert(p.url().endsWith('#accueil'));
step('garde modifications');
// dupliquer, supprimer
await p.goto(B+'/#playlist/avance');
await p.click('[aria-label^=Renommer]');
await p.click('text=Dupliquer');
await p.waitForSelector('dialog input');
await p.keyboard.press('Enter');
await p.waitForURL(/avance-copie$/);
await p.click('[aria-label^="Renommer, "]');
await p.click('text=Supprimer');
await p.click('.bad-main');
await p.waitForURL(/#playlists$/);
assert(!(await api('GET','/api/playlists')).some(x=>x.slug==='avance-copie'));
step('dupliquer/supprimer');
// appareil
await p.click('[data-nav=appareils]');
await p.click('text=Ajouter un appareil');
await p.fill('dialog input','TV Test');
await p.keyboard.press('Enter');
await p.waitForSelector('.connect .qr svg');
for (const app of ['VLC','Plex ou Jellyfin','Autre']) { await p.click(`.chips >> text=${app}`); }
await p.click('.chips >> text=VLC');
const m3u=await p.locator('.cred code').first().textContent();
const r=await c.request.get(m3u);
assert.equal(r.status(),200);
assert.match(await r.text(),/#EXTM3U/);
step('adresse VLC valide');
await p.click('.chips >> text=Plex');
const hd=await p.locator('.cred code').first().textContent();
assert.equal((await c.request.get(hd+'/discover.json')).status(),200);
step('adresse Plex valide');
await p.click('[aria-label="Réglages de TV Test"]');
await p.selectOption('dialog select >> nth=1','1');
await p.fill('dialog input[type=time] >> nth=0','08:00');
await p.fill('dialog input[type=time] >> nth=1','21:00');
await p.click('dialog >> text=Enregistrer');
await p.waitForSelector('dialog',{state:'hidden'});
let d=(await api('GET','/api/devices')).devices.find(x=>x.name==='TV Test');
assert.equal(d.max_connections,1);
assert.equal(d.schedule_end,'21:00');
await p.click('[aria-label="Réglages de TV Test"]');
await p.click('text=Mettre en pause');
await p.click('text=Reprendre');
await p.waitForSelector('[aria-label="Connecter TV Test"], .connect');
const old=d.password;
await p.click('[aria-label="Réglages de TV Test"]');
await p.click('text=Changer le mot de passe');
await p.click('dialog >> text=Changer >> nth=-1');
await p.waitForTimeout(500); d=(await api('GET','/api/devices')).devices.find(x=>x.name==='TV Test');
assert.notEqual(d.password,old);
await p.click('[aria-label="Réglages de TV Test"]');
await p.click('dialog >> text=Supprimer');
await p.click('.bad-main');
await p.waitForTimeout(500);
assert(!(await api('GET','/api/devices')).devices.some(x=>x.name==='TV Test'));
step('appareil complet');
// programme, theme, liens
await p.goto(B+'/#programme'); await p.waitForSelector('.prog'); step('programme');
await p.goto(B+'/#reglages');
await p.selectOption('main select','dark');
assert.equal(await p.evaluate(()=>document.documentElement.dataset.theme),'dark');
await p.selectOption('main select','');
await p.click('text=Mettre à jour la liste'); await p.waitForSelector('.toast');
await p.click('text=Alertes Telegram');
await p.waitForSelector('#ui-back');
await p.waitForTimeout(500);
assert.match(await p.evaluate(()=>[...document.querySelectorAll('[aria-selected=true]')].map(x=>x.textContent).join('|')), /Alertes/);
await p.click('#ui-back'); await p.waitForSelector('#home-title');
await p.goto(B+'/?ui=1&p=avance&s=organize'); await p.waitForTimeout(700); assert.equal(await p.inputValue('#name'),'Avancé');
await p.goto(B+'/#reglages');
await p.click('text=Revenir à l’ancienne');
await p.waitForSelector('#ui-new',{state:'visible'});
await p.goto(B+'/');
assert(!(await p.content()).includes('nouvelle.js'));
step('retour ancienne interface');
assert.deepEqual(errs, []);
await b.close();
console.log('OK : nouvelle interface');
