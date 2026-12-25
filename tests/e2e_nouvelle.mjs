// Test navigateur de la nouvelle interface (static/nouvelle.*).
//
// Usage :
//   python -m tools.demo --data /tmp/demo-nouvelle --port 8777 --web-port 8778 &
//   node tests/e2e_nouvelle.mjs http://127.0.0.1:8778
//
// Scénario : bascule depuis l'interface complète, playlist créée puis modifiée, champs avancés conservés,
// ordre, options, appareils et adresses, programme, tous les réglages sans quitter la nouvelle interface, retour à l'ancienne, aucune erreur JavaScript.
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
// nouvelle interface par défaut ; l'ancienne ouverte par son adresse propose d'y revenir
await p.goto(B+'/'); await p.waitForSelector('#home-title');
await p.goto(B+'/?ui=1'); await p.waitForSelector('#ui-bar',{state:'visible'});
await p.goto(B+'/?ui=1#systeme'); await p.reload(); await p.click('#ui-new');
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
await p.click('[data-nav=accueil]');
await p.click('text=Ajouter un appareil');
await p.fill('dialog input','TV Test');
await p.keyboard.press('Enter');
await p.waitForSelector('.connect .qr svg'); assert(p.url().endsWith('#personnes'));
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
// tous les réglages restent dans la nouvelle interface
const same=async(where)=>assert(await p.evaluate(()=>!!document.querySelector('script[src$="nouvelle.js"]')),'ancienne interface ouverte depuis '+where);
await p.goto(B+'/#reglages');
const screens=await p.locator('main a[href^="#reglages/"]').evaluateAll(a=>a.map(x=>x.getAttribute('href')));
assert.equal(screens.length,7);
for (const href of screens) {
  await p.goto(B+'/#reglages');
  await p.click(`main a[href="${href}"]`);
  await p.waitForFunction(()=>document.querySelector('#settings-box') && !/^Chargement/.test(document.querySelector('#settings-box').textContent));
  assert.equal(await p.locator('#settings-box > .note.bad').count(),0,href);
  await same(href);
  await p.click('.back');
}
step('sept écrans de réglages');
// abonnement : ajouté, codes visibles, secours, supprimé
const codes=await api('GET','/api/providers/1/credentials');
const at=(await api('GET','/api/providers')).providers.find(x=>x.index===1);
await p.goto(B+'/#reglages/abonnements');
await p.click('text=Ajouter un abonnement');
const f=p.locator('dialog input');
await f.nth(0).fill('Deuxième'); await f.nth(1).fill('http://localhost:'+at.host.split(':').pop()); await f.nth(2).fill(codes.username); await f.nth(3).fill('mauvais');
await p.click('dialog >> text="Ajouter"'); await p.waitForSelector('.toast.bad'); assert(await p.isVisible('dialog[open]'));
await f.nth(3).fill(codes.password);
await p.selectOption('dialog select >> nth=0','aux');
await p.click('dialog >> text="Ajouter"');
if (await p.locator('dialog >> text=clique encore').waitFor({timeout:2500}).then(()=>true,()=>false)) await p.click('dialog >> text="Ajouter"');
await p.waitForSelector('[aria-label="Modifier Deuxième"]');
await p.click('[aria-label="Voir les codes de Deuxième"]'); await p.waitForSelector(`dialog code:text-is("${codes.password}")`); await p.click('#dialog-x');
assert.equal((await api('GET','/api/providers')).providers[1].aux,true);
await p.click('[aria-label="Supprimer Deuxième"]'); await p.click('.bad-main');
await p.waitForSelector('[aria-label="Modifier Deuxième"]',{state:'detached'});
assert.equal((await api('GET','/api/providers')).providers.length,1);
step('abonnement ajouté puis supprimé');
// Telegram : réponses simulées (aucun envoi réel)
const tg={available:true,connected:false,enabled:true,events:{},pairing:{status:'waiting',deep_link:'https://t.me/x?start=1',qr_svg:'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><path d="M0 0h1v1z"/></svg>',expires_in:600}};
let paired=false, sent=null;
await p.route('**/api/alerts**',async(r)=>{const q=r.request();
  if(q.method()==='PUT'){sent=q.postDataJSON();return r.fulfill({json:{...tg,connected:true,chat_label:'Moi',enabled:sent.enabled,events:sent.events}});}
  if(q.url().endsWith('/pair')){assert.equal(q.postDataJSON().bot_token,'1:abc');return r.fulfill({json:tg});}
  if(q.url().endsWith('/disconnect')){paired=false;return r.fulfill({json:{...tg,pairing:null}});}
  return r.fulfill({json:paired?{...tg,connected:true,chat_label:'Moi'}:{...tg,pairing:null}});});
await p.goto(B+'/#reglages/alertes');
await p.fill('#settings-box input','1:abc'); await p.click('text=Afficher le QR code'); await p.waitForSelector('.qr svg');
paired=true; await p.waitForSelector('text=Connecté à Moi');
await p.click('label:has-text("Résumé de la semaine")'); await p.waitForFunction(()=>/Enregistré/.test(document.querySelector('#toasts').textContent));
assert.equal(sent.events.weekly,true); assert.equal(sent.events.expiry,true);
await p.click('label:has-text("Chaîne instable")'); await p.waitForTimeout(300); assert.deepEqual([sent.events.weekly,sent.events.unstable,sent.enabled],[true,false,true]);
await p.click('text="Déconnecter"'); await p.click('.bad-main'); await p.waitForSelector('text=Afficher le QR code');
await p.unroute('**/api/alerts**'); step('alertes Telegram');
// accès et guides
await p.goto(B+'/#reglages/acces');
await p.fill('[aria-label="Adresse publique à ajouter"]','tv.exemple.fr'); await p.keyboard.press('Enter');
await p.click('[aria-label="Retirer https://tv.exemple.fr"]'); await p.waitForSelector('text=Aucune adresse.');
assert.deepEqual((await api('GET','/api/settings')).public_hosts,[]);
await p.click('label:has-text("Tailscale compte")'); await p.click('dialog >> text="Annuler"');
await p.waitForTimeout(150); assert.equal(await p.locator('label:has-text("Tailscale compte") input').isChecked(),false);
await p.goto(B+'/#reglages/guides');
await p.fill('#settings-box input','https://exemple.fr/guide.xml'); await p.click('text="Ajouter"'); await p.click('[aria-label^="Retirer https"]'); await p.waitForSelector('text=Aucun guide ajouté');
step('accès et guides');
// sauvegarde : faite, puis restaurée après une suppression
await p.goto(B+'/#reglages/sauvegardes'); await p.click('text=Faire une copie maintenant'); await p.waitForSelector('[aria-label^="Revenir à la copie"]');
const names0=(await api('GET','/api/playlists')).map(x=>x.slug).sort();
await api('DELETE','/api/playlists/salon');
await api('POST','/api/people',{name:'Ana'});
await p.goto(B+'/#reglages'); await p.goto(B+'/#reglages/sauvegardes');
const copies=(await api('GET','/api/backups')).backups; const full=copies.findIndex(x=>x.playlists===names0.length);
await p.locator('[aria-label^="Revenir à la copie"]').nth(full).click();
await p.waitForSelector('dialog >> text=disparaît'); await p.click('dialog >> text=Choisir quoi reprendre');
await p.waitForSelector('dialog >> text=ajouté'); await p.click('dialog >> text="Annuler"');
await p.locator('[aria-label^="Revenir à la copie"]').nth(full).click();
await p.waitForSelector('dialog >> text=revient'); await p.click('dialog >> text="Revenir à cette copie"');
await p.waitForSelector('dialog',{state:'hidden'}); await p.waitForSelector('text=Avant un retour en arrière');
assert(!(await api('GET','/api/people')).people.some(x=>x.name==='Ana'));
assert.deepEqual((await api('GET','/api/playlists')).map(x=>x.slug).sort(),names0);
step('copie complète et retour en arrière');
// groupes, chaîne réglée à la main, numéros, règle, programme
await p.goto(B+'/#accueil'); await p.reload(); await p.waitForSelector('#home-title'); await p.goto(B+'/#playlist/salon');
await p.click('#tab-order'); await p.click('text=Groupes tout prêts'); await p.click('dialog .link-row:has(strong:text-is("TNT"))');
await p.waitForSelector('.order strong:text-is("TNT")');
if (await p.locator('[aria-label="Ajouter les chaînes de TNT"]').count()) { await p.click('[aria-label="Ajouter les chaînes de TNT"]'); }
await p.waitForFunction(()=>/Mon groupe, \d/.test(document.querySelector('.order .item').textContent));
await p.click('text=Créer un groupe'); await p.fill('dialog input','Mes chaînes'); await p.keyboard.press('Enter');
await p.waitForSelector('dialog textarea'); await p.fill('dialog textarea','Canal+, 7: Arte'); await p.click('dialog >> text=Appliquer');
await p.waitForSelector('.order strong:text-is("Mes chaînes")');
await p.click('#tab-live'); await p.locator('#ed-list >> text=Détail').first().click(); await p.locator('.chans .icon').nth(3).click();
await p.fill('dialog input[type=text] >> nth=0','Ma chaîne à moi'); await p.click('dialog >> text=Favori'); await p.selectOption('dialog select','mes-chaines');
await p.click('dialog >> text=Changer'); await p.waitForSelector('dialog .found .link-row'); await p.locator('dialog .found .link-row').first().click();
await p.click('dialog >> text=Appliquer');
await p.click('#tab-order'); await p.waitForSelector('text=rangée dans Mes chaînes'); await p.waitForTimeout(700);
await p.click('text=Numéroter les chaînes'); await p.waitForSelector('text=Enlever les numéros');
await p.click('#tab-options'); await p.fill('[aria-label="Texte à trouver"]','FR'); await p.waitForSelector('text=/catégories? trouvée/'); await p.click('text=Ajouter la règle');
await p.click('label:has-text("Changer de version")'); await p.click('label:has-text("Éviter un moment")');
await p.click('#save-ok'); await p.waitForSelector('#savebar',{state:'hidden'});
s=(await api('GET','/api/playlists')).find(x=>x.slug==='salon');
assert.deepEqual(s.custom_groups.map(g=>g.id),['tnt','mes-chaines']); assert.deepEqual(s.group_order.slice(0,2),['g:mes-chaines','g:tnt']);
assert.deepEqual(s.custom_groups[1].patterns,['Canal+','7: Arte']);
const own=Object.keys(s.item_groups)[0]; assert.equal(s.item_names[own],'Ma chaîne à moi'); assert.deepEqual(s.favorites,[own]); assert(s.item_xmltv[own]||s.item_epg[own]);
assert(Object.keys(s.item_numbers).length>1); assert.deepEqual(s.rules,[{kind:'live',match:'prefix',value:'FR'}]); assert(s.failover&&s.dedupe&&s.adaptive_failover);
step('groupes, réglage d’une chaîne, numéros, règle');
await p.click('#tab-guide'); await p.waitForSelector('text=chaînes ont un programme TV'); await p.click('text=Voir le programme des chaînes de mes groupes'); await p.waitForSelector('text=Programme des chaînes de mes groupes'); step('programme de la playlist');
await p.click('#tab-order'); await p.click('[aria-label="Modifier TNT"]'); await p.click('dialog >> text="Supprimer"'); await p.click('.bad-main'); await p.waitForSelector('.order strong:text-is("TNT")',{state:'detached'});
await p.click('#save-ok'); await p.waitForSelector('#savebar',{state:'hidden'});
await p.goto(B+'/#reglages/diagnostic'); await p.click('text=Lancer la vérification'); await p.waitForSelector('#settings-box [role=status]',{timeout:60000}); await same('diagnostic'); step('diagnostic');
await p.goto(B+'/#reglages');
await p.click('text=Revenir à l’ancienne');
await p.waitForSelector('#ui-new',{state:'visible'});
await p.goto(B+'/');
assert(!(await p.content()).includes('nouvelle.js'));
assert(await p.isHidden('#ui-bar'));
step('retour ancienne interface');
await p.goto(B+'/#systeme'); await p.reload(); await p.click('#ui-new'); await p.waitForSelector('#home-title');
await p.reload(); await p.waitForSelector('#home-title');
step('et de nouveau la nouvelle');
assert.deepEqual(errs.filter((e)=>!/status of 400/.test(e)), []);  // 400 : mauvais mot de passe essayé plus haut
await b.close();
console.log('OK : nouvelle interface');
