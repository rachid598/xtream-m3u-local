/* Vue 5.0. L'affichage commun n'est jamais une autorisation de lecture. */
'use strict';
window.XtreamFoyer = (ui) => {
  const { h, btn, icon, state, page, request, toast, openDialog, choices, logo, playbackPanel } = ui;
  let cfg = null, providerList = null;
  const div = (cls, ...nodes) => h('div', { class: cls }, nodes);
  const title = (t) => h('h2', { text: t });
  const bold = (t) => h('strong', { text: t });
  const sub = (t) => h('span', { class: 'fx-sub', text: t });
  const link = (href, text, cls = 'btn') => h('a', { href, text, class: cls });
  const badge = (t, tone = '') => h('span', { class: 'fx-tag ' + tone, text: t });
  const field = (t, input) => h('label', { class: 'field' }, t, input);
  const select = (list, value) => h('select', {}, choices(list, value));
  const card = (...nodes) => div('card fx-card', nodes);
  const row = (...nodes) => div('fx-row', nodes);
  const grow = (...nodes) => div('grow', nodes);
  const back = (href, t) => h('a', { class: 'back', href }, icon('back'), t);
  const head = (t, action, intro = '') => div('fx-title', div('head', h('h1', { text: t }), action), intro && sub(intro));
  const intro = (text) => div('fx-help', icon('key'), sub(text));
  const avatar = (name, i) => div('fx-avatar tone' + i % 6, [...name][0].toUpperCase());
  const source = (id) => state.sources.find((s) => s.id === String(id));
  const sourceName = (id) => source(id)?.name || 'Abonnement ' + id;
  const pretty = (id) => id ? 'N° ' + id + ' · ' + sourceName(id) : 'À choisir';
  const listOf = (d) => state.playlists.find((p) => p.slug === d?.playlist);
  const baseOwner = (d) => state.people.find((p) => p.devices.includes(d.id));
  const owner = (d) => cfg.labels[d.id] ?? baseOwner(d)?.name ?? '';
  const plan = (p, includeAvailable = false) => {
    if (!p) return [];
    const main = String(p.provider || '1');
    const others = p.failover && (p.mix || !p.provider)
      ? state.sources.filter((s) => s.id !== main && (s.mixable || (includeAvailable && p.mix &&
        p.dedupe && p.failover_any_category && cfg.individual.includes(Number(s.id))))).map((s) => s.id) : [];
    return [...(source(main) ? [main] : []), ...others];
  };
  function orderOf(d) {
    const list = listOf(d), allowed = plan(list), rule = cfg.routes[d.id];
    return rule && rule.playlist === d.playlist ? rule.order.filter((id) => plan(list, true).includes(id)) : allowed;
  }
  function groups() {
    const map = new Map();
    for (const d of state.devices) {
      const key = owner(d);
      if (!map.has(key)) map.set(key, []);
      map.get(key).push(d);
    }
    return [...map.entries()].sort(([a], [b]) => !a ? 1 : !b ? -1 : a.localeCompare(b, 'fr'));
  }
  async function load() {
    try { cfg = await request('/api/foyer'); }
    catch (e) { cfg = null; toast(e.message, true); }
  }
  async function save(changes, next, message) {
    const result = await request('/api/foyer', 'POST', { revision: cfg.revision, ...changes });
    await ui.loadBase();
    if (location.hash === next) ui.render(); else location.hash = next;
    toast(message);
    return result;
  }
  function approve(t, body, text, run) {
    let busy = false;
    const err = div('fx-error');
    err.setAttribute('role', 'alert');
    return openDialog(t, div('stack', body, err), [
      { text: 'Annuler', value: null },
      { text, kind: 'main', run: async () => {
        if (busy) return false;
        busy = true;
        const buttons = document.querySelectorAll('#dialog-foot button, #dialog-x');
        buttons.forEach((b) => { b.disabled = true; });
        err.textContent = 'Vérification en cours…';
        try { await run(); return true; }
        catch (e) { err.textContent = e.message; return false; }
        finally { busy = false; buttons.forEach((b) => { b.disabled = false; }); }
      } },
    ]);
  }
  const routeDetail = (order) => order.length ? div('fx-path', order.map((id, i) =>
    div('fx-node', div('fx-rank' + (i ? ' rescue' : ''), i || icon('tv')),
      grow(sub(i ? i + (i === 1 ? 'er secours' : 'e secours') : 'Principal'), bold(pretty(id)))))) : sub('Aucune source sélectionnée');
  const cover = (name, info, symbol = 'tv') => div('fx-cover', icon(symbol), h('h2', { text: name }), h('span', { text: info }));

  function streamCard(s, n) {
    const screens = state.devices.filter((d) => ui.streamsOf(d).includes(s));
    const who = [...new Set(screens.map(owner).filter(Boolean))].join(', ');
    const names = screens.map((d) => d.name).join(', ') || s.device || 'Lecteur local';
    const backup = s.playback?.version > 1;
    const connecting = s.playback?.pending || (s.kind === 'hls' && !s.playback?.version);
    const unconfirmed = ui.hlsUnconfirmed(s);
    const waiting = s.kind === 'live' && (s.idle >= 4 || s.delivery_wait >= 4);
    const status = connecting ? 'Connexion…' : s.no_backup ? 'Secours épuisés'
      : unconfirmed ? 'Lecture non confirmée' : waiting ? 'En attente' : backup ? 'Secours actif'
      : s.kind === 'hls' ? 'Vidéo envoyée' : 'En direct';
    const format = s.kind === 'live' ? 'MPEG-TS' : s.kind === 'hls' ? 'HLS' : 'À la demande';
    return card(row(avatar(who || names, n), grow(bold(who || names), sub(who ? names : format)),
      badge(status, connecting || waiting || backup || s.no_backup ? 'alt' : unconfirmed ? '' : 'good')),
    div('fx-program shade' + n % 3, logo(s.channel || s.label || '', s.logo, 'big'),
      grow(title(s.channel || s.label || s.item_id), h('span', { text: format + (s.kind === 'hls' ? ' · Session de ' : ' · ') + ui.duration(s.seconds) }))),
    s.playback ? playbackPanel(s) : sub(pretty(s.provider)),
    row(link('#reglages/historique', 'Journal', 'btn text'),
      ['live', 'hls'].includes(s.kind) ? btn('Changer de flux', ui.streamAction('/api/streams/' + s.id + '/switch', 'Changement demandé. Le lecteur doit se reconnecter.')) : null,
      btn('Arrêter', ui.streamAction('/api/streams/' + s.id + '/stop', 'Lecture arrêtée'), 'text bad')));
  }
  function live() {
    const box = document.getElementById('fx-direct');
    if (!box || !cfg) return;
    if (state.offline || !state.streams) {
      box.replaceChildren(card(title(state.offline ? 'Serveur hors ligne' : 'Consultation des lectures…'))); return;
    }
    const now = ui.playing();
    document.querySelector('.veille-bar')?.refresh?.(state.streams.watch);
    const last = state.streams.recent?.[0];
    const count = document.getElementById('fx-count');
    count.textContent = now.length ? now.length + (now.length > 1 ? ' sessions ouvertes' : ' session ouverte') : 'Aucune lecture en cours';
    const stats = div('fx-capacity', state.sources.map((s, i) => {
      const sample = state.streams.occupancy?.[s.id];
      const account = ui.accountOf(s.id);
      const stale = !sample || sample.stale || sample.used == null || !sample.checked_at
        || Date.now() / 1000 - sample.checked_at > 100;
      const here = now.filter((item) => String(item.provider) === s.id).length;
      const limit = Number(sample?.capacity || account?.max_connections);
      const busy = !stale && limit > 0 && sample.used >= limit;
      const gap = !stale && Number(sample.gap) > 0;
      return h('a', { class: 'fx-supply', href: '#attribution/' + s.id },
        row(div('fx-avatar tone' + i % 6, s.id), grow(bold(s.name))),
        row(sub('Serveur'), badge(here + (here > 1 ? ' lectures' : ' lecture'))),
        row(sub('Fournisseur'), badge(stale ? (sample?.status >= 400 ? 'HTTP ' + sample.status : 'Indisponible') : sample.used + ' / ' + (limit || '?'), busy || stale ? 'alt' : 'good')),
        sub(stale ? (sample?.checked_at ? 'Dernier relevé valide à ' + new Date(sample.checked_at * 1000).toLocaleTimeString('fr-FR') : 'En attente du compteur')
          : gap ? 'Écart au relevé · +' + sample.gap + ' à vérifier' : 'Relevé à ' + new Date(sample.checked_at * 1000).toLocaleTimeString('fr-FR')));
    }));
    const nodes = [now.length ? div('fx-grid', now.map(streamCard)) :
      div('fx-rest', icon('tv'), grow(title('Les écrans sont au repos'), sub('Les lectures et les changements de source apparaîtront ici.')))];
    if (last) nodes.push(div('fx-last', icon('clock'), grow(bold('Dernière lecture signalée · ' + (last.label || last.channel || 'Direct')),
      sub([last.device, ui.playbackText(last, true)].filter(Boolean).join(' · '))), link('#reglages/historique', 'Détails', 'btn text')));
    if (stats.childElementCount) nodes.push(div('fx-stack', row(title('Connexions'), link('#abonnements', 'Gérer', 'btn text')), stats));
    if (!box.contains(document.activeElement)) box.replaceChildren(...nodes);
    else box.addEventListener('focusout', () => setTimeout(live, 50), { once: true });
  }
  function home() {
    const shortcuts = [['ajouter', 'phone', 'Ajouter une personne', 'Playlist, TV et secours'], ['playlists', 'list', 'Mes groupes', 'Ranger les chaînes'],
      ['reglages/diagnostic', 'pulse', 'Diagnostic', 'Comprendre une coupure']];
    page(false, head('En direct', link('#reglages/historique', 'Journal des lectures')),
      h('div', { id: 'fx-count', class: 'fx-sub' }), h('div', { id: 'fx-direct', class: 'fx-stack' }),
      window.veilleBar?.(ui),
      div('fx-shortcuts', shortcuts.map(([where, mark, name, desc], i) =>
        h('a', { class: 'fx-short', href: '#' + where }, div('fx-avatar tone' + i, icon(mark)), grow(bold(name), sub(desc)), icon('next')))));
    live();
  }
  function personCard([name, ds], i) {
    const label = name || 'Appareils indépendants';
    return card(row(avatar(label, i), grow(title(label), sub(ds.length + (ds.length === 1 ? ' appareil' : ' appareils'))),
      name ? link('#ajouter/' + encodeURIComponent(name), '+ Appareil', 'btn text') : null),
    ds.map((d) => {
      const order = orderOf(d), list = listOf(d);
      const reserved = baseOwner(d)?.reserved || [];
      return div('fx-device',
        row(icon('tv'), grow(bold(d.name), sub(ui.deviceState(d))), btn('Options', () => ui.deviceMenu(d), 'text')),
        div('fx-meta', badge(list?.name || 'Sans playlist'), reserved.length ? badge('Place réservée · n° ' + reserved.join(', '), 'good') : null),
        div('fx-lines', sub('Principal'), bold(order.length ? pretty(order[0]) : 'Profil de la TV'),
          sub('Secours'), h('span', { text: order.length > 1 ? order.slice(1).map((id) => 'n° ' + id).join(' · ') : 'Même abonnement uniquement' })),
        row(btn('Codes TV', () => openDialog('Connecter ' + d.name, ui.connectPanel(d))),
          link('#ajouter/@' + d.id, name ? 'Gérer les accès' : 'Attribuer', 'btn text')));
    }));
  }
  function persons() {
    const rows = groups();
    page(false, head('Personnes', link('#ajouter', '+ Ajouter une personne', 'btn main'),
      'Chaque appareil garde sa playlist et ses propres sources.'),
    rows.length ? div('fx-grid', rows.map(personCard)) : card(title('Ajoute ta première personne'), sub('Tu pourras créer une TV ou rattacher un appareil existant.')));
  }
  function arrange(arg) {
    const edit = state.devices.find((d) => '@' + d.id === arg);
    const name = h('input', { type: 'text', value: edit ? owner(edit) : arg, maxlength: 40, placeholder: 'Prénom', autocomplete: 'off' });
    const suggestions = h('datalist', { id: 'fx-names' }, groups().filter(([n]) => n).map(([v]) => h('option', { value: v })));
    name.setAttribute('list', 'fx-names');
    const tv = select(edit ? [[edit.id, edit.name]] : [['new', 'Nouvelle TV'], ...state.devices.filter((d) => !owner(d)).map((d) => [d.id, d.name])], edit?.id || 'new');
    const tvLabel = h('input', { type: 'text', maxlength: 60, placeholder: 'Ex. TV du salon' });
    const tvField = field('Nom de la TV', tvLabel);
    const playlists = select([['', 'Choisir une playlist'], ...state.playlists.map((p) => [p.slug, p.name])], '');
    const primary = h('select');
    const backups = div('fx-options');
    const preview = div('fx-summary card');
    const currentTV = () => state.devices.find((d) => d.id === tv.value);
    const selected = () => state.playlists.find((p) => p.slug === playlists.value);
    let order = [], available = [], custom = false, original = false;
    const rowData = () => {
      const payload = { id: tv.value, name: name.value.trim(), playlist: playlists.value };
      if (!currentTV()) payload.tv = tvLabel.value.trim() || ('TV de ' + payload.name);
      if (custom !== original || custom && (!currentTV() || order.join() !== orderOf(currentTV()).join())) payload.order = custom ? order : null;
      return payload;
    };
    function summary() {
      const p = rowData();
      const valid = (p.name || edit) && (currentTV() || selected() && order.length) && (!custom || order.length);
      const info = (currentTV()?.name || p.tv) + ' · ' + (selected()?.name || 'Sans playlist');
      const action = btn('Vérifier la fiche', () => {
        const details = [bold(info), routeDetail(order), sub('Les autres appareils, listes et réservations restent inchangés.')];
        if (currentTV() && owner(currentTV()) !== p.name)
          details.unshift(bold((owner(currentTV()) || 'Sans attribution') + ' → ' + (p.name || 'Sans attribution')));
        approve('Vérifier la fiche', details, 'Enregistrer', () => save({ assign: [p] }, '#personnes', 'Fiche enregistrée'));
      }, 'main full', { disabled: !valid });
      preview.replaceChildren(cover(p.name || 'Nouvelle personne', info, 'phone'),
        div('fx-pad', routeDetail(order), sub(custom ? 'Ordre choisi pour le direct' : 'Règles de la playlist conservées'), action));
    }
    function rebuild() {
      const d = currentTV();
      tvField.hidden = Boolean(d); playlists.disabled = Boolean(d);
      if (d) playlists.replaceChildren(...choices([[d.playlist, listOf(d)?.name || 'Sans playlist']], d.playlist));
      else if (playlists.options.length < state.playlists.length + 1)
        playlists.replaceChildren(...choices([['', 'Choisir une playlist'], ...state.playlists.map((p) => [p.slug, p.name])], ''));
      available = plan(selected(), true);
      order = d ? orderOf(d) : plan(selected());
      custom = original = Boolean(d && cfg.routes[d.id]?.playlist === d.playlist);
      draw();
    }
    function draw() {
      primary.replaceChildren(...choices([...(order.length ? [] : [['', 'Aucune source']]), ...available.map((id) => [id, pretty(id)])], order[0] || ''));
      primary.disabled = available.length < 2 && order.length > 0;
      const candidates = [...order.slice(1), ...available.filter((id) => !order.includes(id))];
      backups.replaceChildren(...candidates.map((id) => {
        const at = order.indexOf(id);
        const box = h('input', { type: 'checkbox', checked: at > 0, onchange() {
          order = order.filter((x) => x !== id);
          if (box.checked) order.push(id);
          custom = true; draw();
        } });
        const move = (offset) => {
          [order[at], order[at + offset]] = [order[at + offset], order[at]];
          custom = true; draw();
        };
        return div('fx-option', h('label', {}, box, bold(pretty(id))),
          at > 0 ? badge('Secours ' + at, 'good') : null, at > 0 ? div('fx-move',
            ui.iconBtn('up', 'Avancer ' + sourceName(id), () => move(-1), { disabled: at === 1 }),
            ui.iconBtn('down', 'Reculer ' + sourceName(id), () => move(1), { disabled: at === order.length - 1 })) : null);
      }));
      if (!candidates.length) backups.append(sub(selected() ? 'Aucun autre abonnement éligible. Les versions de la même source restent disponibles si la playlist le permet.' : 'Sélectionne d’abord une playlist.'));
      if (custom) backups.append(btn('Reprendre les règles de la playlist', () => { order = plan(selected()); custom = false; draw(); }, 'text'));
      summary();
    }
    primary.onchange = () => { order = [primary.value, ...order.filter((id) => id !== primary.value)]; custom = true; draw(); };
    tv.onchange = rebuild; playlists.onchange = rebuild; name.oninput = summary; tvLabel.oninput = summary;
    page(false, back('#personnes', 'Personnes'), head(edit ? 'Gérer les accès' : arg ? 'Ajouter un appareil' : 'Ajouter une personne', null,
      'Choisis une playlist et les sources à essayer pour cette TV.'),
    div('fx-layout', card(suggestions, div('fx-fields', field('Prénom', name), field('Appareil', tv), tvField,
      field('Playlist', playlists), field('Abonnement principal', primary)),
      title('Secours autorisés'), sub('Coche les sources de secours et utilise les flèches pour les classer.'), backups,
      intro('Seules les versions autorisées par la playlist sont proposées. Le choix concerne le direct.')), preview));
    rebuild();
  }
  function subscriptions() {
    const box = div('fx-grid');
    page(false, head('Abonnements', link('#connexion', '+ Ajouter', 'btn main'),
      'Retrouve les appareils qui peuvent utiliser chaque abonnement.'), box,
      row(link('#reglages/abonnements', 'Réglages avancés et réservations'), link('#personnes', 'Voir les personnes', 'btn text')));
    const draw = () => {
      box.replaceChildren(...state.sources.map((s, i) => {
        const account = ui.accountOf(s.id);
        const info = providerList?.providers.find((x) => String(x.index) === s.id);
        const max = Number(account?.max_connections || info?.max_connections || 0);
        const cap = max ? max + (max > 1 ? ' connexions' : ' connexion') : 'Limite inconnue';
        const assigned = (role) => [...new Set(state.devices.filter((d) => {
          const order = orderOf(d);
          return role === 1 ? order[0] === s.id : order.slice(1).includes(s.id);
        }).map((d) => owner(d) || d.name))].join(', ') || 'Personne';
        const held = state.people.filter((p) => p.reserved.includes(s.id)).map((p) => {
          const dev = state.devices.find((d) => p.devices.includes(d.id));
          return dev ? owner(dev) || dev.name : p.name;
        });
        return card(row(avatar(String(s.id), i), grow(title(s.name), sub(cap + (account?.exp_date ? ' · fin le ' + ui.longDate(account.exp_date) : '')))),
          div('fx-lines', sub('Principal'), bold(assigned(1)), sub('Secours'), h('span', { text: assigned(2) }),
            sub('Réservations'), h('span', { text: held.join(', ') || 'Aucune' })),
          row(h('span', { class: 'fx-sub', text: account?.active_connections != null ? account.active_connections + ' chez le fournisseur' : '' }),
            link('#attribution/' + s.id, 'Gérer les accès', 'btn main')));
      }));
    };
    draw();
    request('/api/providers').then((r) => { providerList = r; if (box.isConnected) draw(); }).catch((e) => toast(e.message, true));
  }
  function attribution(id) {
    if (!source(id)) { subscriptions(); return; }
    const rows = new Map(state.devices.map((d) => [d.id, orderOf(d)]));
    const segments = div('fx-people');
    const summary = div('card fx-summary');
    const list = groups().flatMap(([name, ds]) => name ? [[name, ds]] : ds.map((d) => [d.name, [d]]));
    const expanded = new Set();
    function role(d) {
      const n = rows.get(d.id).indexOf(id);
      return n < 0 ? 0 : n === 0 ? 1 : 2;
    }
    function can(d, r) {
      const order = rows.get(d.id);
      if (!plan(listOf(d), true).includes(id)) return r === 0;
      if (r === 0) return role(d) !== 1 || order.length > 1;
      if (r === 2) return order.some((x) => x !== id);
      return true;
    }
    function change(ds, r) {
      for (const d of ds) {
        if (role(d) === r) continue;
        const rest = rows.get(d.id).filter((x) => x !== id);
        rows.set(d.id, r === 1 ? [id, ...rest] : r === 2 ? [...rest, id] : rest);
      }
      draw();
    }
    function controls(ds, text) {
      return h('div', { class: 'fx-roles', role: 'group', 'aria-label': text }, ['Aucun', 'Principal', 'Secours'].map((t, i) =>
        h('button', { type: 'button', text: t, disabled: !ds.every((d) => can(d, i)),
          'aria-pressed': String(ds.every((d) => role(d) === i)), onclick: () => change(ds, i) })));
    }
    function draw() {
      const changed = state.devices.filter((d) => orderOf(d).join() !== rows.get(d.id).join());
      segments.replaceChildren(...list.map(([name, ds], i) => {
        const open = expanded.has(i);
        const limited = ds.some((d) => !plan(listOf(d), true).includes(id));
        const text = limited ? 'Accès limité par la playlist' : ds.length > 1 ? ds.length + ' appareils' : listOf(ds[0])?.name || 'Sans playlist';
        return div('fx-person', div('fx-person-row', h('button', {
          class: 'fx-id', type: 'button', 'aria-expanded': String(open),
          onclick: () => { if (open) expanded.delete(i); else expanded.add(i); draw(); }
        }, avatar(name, i), grow(bold(name), sub(text)), icon(open ? 'down' : 'next')), controls(ds, name)),
        open ? ds.map((d) => div('fx-each', div('fx-person-row',
          grow(bold(d.name), sub(listOf(d)?.name || 'Sans playlist')), controls([d], d.name)),
          sub(plan(listOf(d), true).includes(id) ? 'Direct · ' + rows.get(d.id).map(pretty).join(' → ') : 'Abonnement non autorisé par cette liste.'))) : null);
      }));
      function recipients(r) {
        return list.filter(([, ds]) => ds.some((d) => role(d) === r)).map(([n, ds]) =>
          n + (ds.every((d) => role(d) === r) ? '' : ' (partiel)')).join(', ') || 'Personne';
      }
      function review() {
        const changes = changed.map((d) => ({ id: d.id, playlist: d.playlist, order: rows.get(d.id) }));
        approve('Avant et après', [changed.map((d) => div('fx-device', bold(d.name + ' · ' + listOf(d).name),
          sub('Avant · ' + orderOf(d).map(pretty).join(' → ')), sub('Après · ' + rows.get(d.id).map(pretty).join(' → ')))),
        sub('Toutes les chaînes du direct seront vérifiées avant enregistrement. Les réservations restent séparées.')],
        'Vérifier et appliquer', () => save({ assign: changes }, '#abonnements', 'Accès enregistrés'));
      }
      summary.replaceChildren(cover(sourceName(id), 'Abonnement n° ' + id, 'key'), div('fx-pad',
        row(icon('tv'), grow(bold('Principal'), sub(recipients(1)))),
        row(icon('pulse'), grow(bold('Secours'), sub(recipients(2)))),
        intro('Aucune playlist ni réservation ne sera déplacée.'),
        btn('Vérifier mes choix', review, 'main full', { disabled: !changed.length })));
    }
    page(false, back('#abonnements', 'Abonnements'), head('Qui peut utiliser cet abonnement ?', null,
      pretty(id) + ' · Ouvre une personne pour régler chaque TV séparément.'), div('fx-layout', div('fx-stack',
      card(row(title('Personnes'), link('#ajouter', '+ Ajouter une personne', 'btn text')), segments,
        intro('Un choix grisé protège une liste non autorisée ou sa dernière source.')),
      link('#reglages/abonnements', 'Réserver une connexion')), summary));
    draw();
  }
  function connect() {
    const input = (type = 'text') => h('input', { type, autocomplete: type === 'password' ? 'new-password' : 'off', spellcheck: 'false' });
    const f = { name: input(), url: input(), username: input(), password: input('password') };
    const error = div('fx-error');
    error.setAttribute('role', 'status');
    async function probe(ev) {
      const button = ev.currentTarget;
      const body = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v.value.trim()]));
      if (Object.values(body).some((v) => !v)) { error.textContent = 'Complète les quatre champs.'; return; }
      button.disabled = true;
      error.textContent = '';
      try {
        const test = await request('/api/providers/probe', 'POST', body);
        await approve('Connexion vérifiée', [title(body.name), sub(test.max_connections ? 'Limite · ' + test.max_connections : 'Limite inconnue'),
          sub('Cet abonnement sera ajouté sans modifier les playlists existantes. Tu pourras ensuite choisir les TV éligibles.')], 'Ajouter et attribuer', async () => {
          const result = await request('/api/providers', 'POST', { ...body, individual: true, mixable: false, aux: false });
          f.password.value = '';
          await ui.loadBase();
          location.hash = '#attribution/' + result.index;
        });
      } catch (e) { error.textContent = e.message; }
      finally { button.disabled = false; }
    }
    page(false, back('#abonnements', 'Abonnements'), head('Ajouter un abonnement'), div('fx-layout',
      card(title('Connexion au fournisseur'), div('fx-fields', field('Nom', f.name), field('Adresse du serveur', f.url), field('Utilisateur', f.username), field('Mot de passe', f.password)), error, btn('Tester la connexion', probe, 'main')),
      card(title('Puis les personnes'), sub('Les listes personnelles restent intactes. Les TV sans source compatible sont signalées.'), link('#reglages/abonnements', 'Réglages avancés', 'btn text'))));
  }
  function channels() {
    async function create() {
      if (state.profiles.length > 1) {
        const list = select(state.profiles.map((s) => [s.id, pretty(s.id)]), state.profile);
        if (!await openDialog('Nouvelle playlist', field('Abonnement principal', list), [{ text: 'Annuler', value: null }, { text: 'Continuer', kind: 'main', value: true }])) return;
        state.profile = list.value;
        ui.storage('xtream-m3u-profile', list.value);
      }
      await ui.newPlaylist();
    }
    const cards = ui.playlistCards(state.playlists);
    cards.querySelectorAll('.pl').forEach((el, i) => {
      const p = state.playlists[i];
      el.querySelector('.pl-body .row')?.append(btn('Mes groupes', () => {
        ui.storage('xtream-m3u-profile', String(p.provider || '1'));
        state.profile = String(p.provider || '1');
        location.hash = '#playlist/' + p.slug;
        window.addEventListener('hashchange', () => ui.selectTab('order'), { once: true });
      }, 'text'));
    });
    page(false, head('Chaînes', btn('+ Nouvelle playlist', create, 'main'), 'Toutes les playlists et leurs groupes personnels.'), cards);
    ui.loadCovers();
  }
  function preferences() {
    const theme = select([['', 'Comme l’appareil'], ['light', 'Clair'], ['dark', 'Sombre']], ui.storage('xtream-m3u-theme'));
    theme.onchange = () => { ui.storage('xtream-m3u-theme', theme.value); ui.applyTheme(); };
    page(true, head('Réglages', badge('Version ' + (state.status?.version || ''))),
      ui.settings.links(),
      card(title('Affichage'), field('Couleurs', theme), row(link('/?ui=2#accueil', 'Interface précédente'),
        btn(cfg.enabled ? 'Désactiver la vue foyer' : 'Activer la vue foyer', () => approve('Accueil de ce serveur',
          sub('Seule la présentation par défaut change. Les accès et les listes sont conservés.'),
          'Confirmer', async () => {
            await request('/api/foyer', 'POST', { revision: cfg.revision, enabled: !cfg.enabled });
            location.assign('/#accueil');
          }), 'text'))),
      card(title('Outils avancés'), row(link('#reglages/abonnements', 'Connexions et réservations'), link('/?ui=2#personnes', 'Fiches classiques'))));
  }
  function render(view, arg) {
    if (!cfg) {
      page(true, card(title('Configuration momentanément indisponible'), btn('Réessayer', () => location.reload())));
      return true;
    }
    if (view === 'reglages' && arg) return false;
    const views = { accueil: home, personnes: persons, personne: persons, ajouter: arrange,
      abonnements: subscriptions, attribution, connexion: connect, playlists: channels, reglages: preferences };
    if (!views[view]) return false;
    views[view](arg);
    return true;
  }
  return { load, render, live };
};
