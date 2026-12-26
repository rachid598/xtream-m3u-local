/* Personnes : qui regarde quoi, ses appareils, sa connexion et ses réglages. Chargé avant nouvelle.js, qui fournit ses outils. */
'use strict';

window.NouvellePersonnes = (ui) => {
  const { state, h, btn, icon, iconBtn, logo, request, attempt, toast, openDialog, closeDialog, confirmBox, askText, choices, plural, duration, hhmm, progress, page } = ui;
  const $ = (id) => document.getElementById(id);
  const link = (name) => `#personne/${encodeURIComponent(name)}`;
  const api = (name) => `/api/people/${encodeURIComponent(name)}`;
  const same = (a, b) => a.toLocaleLowerCase('fr') === b.toLocaleLowerCase('fr');
  const find = (name) => state.people.find((p) => same(p.name, name));
  const ownerOf = (id) => state.people.find((p) => p.devices.includes(id));
  const devicesOf = (p) => p.devices.map((id) => state.devices.find((d) => d.id === id)).filter(Boolean);
  const orphans = () => state.devices.filter((d) => !ownerOf(d.id));
  const color = (p) => ui.tintIn(state.people.map((x) => x.name), p.name);
  const avatar = (p, big = false) => h('span', { class: `av${big ? ' xl' : ''}`, 'aria-hidden': 'true', text: [...p.name][0].toLocaleUpperCase('fr') });
  const playlistOf = (d) => state.playlists.find((x) => x.slug === d.playlist);

  // ---------------------------------------------------------- connexions
  const maxOf = (provider) => Number(((state.status || {}).connections || {})[provider]) || 0;
  const holders = (provider) => state.people.filter((p) => p.reserved.includes(provider));
  /** Connexions qui restent pour les autres ; null si le nombre total n'est pas connu. */
  function spareOf(provider) {
    const max = maxOf(provider), held = holders(provider).length;
    return !max ? null : held > max ? max : max - held;
  }
  const sourceName = (id) => (state.sources.find((s) => s.id === String(id)) || {}).name || `Abonnement ${id}`;
  function streamsOf(p) {
    const seen = new Map();
    for (const d of devicesOf(p)) for (const s of ui.streamsOf(d)) if (!seen.has(s.id)) seen.set(s.id, { ...s, on: d });
    return [...seen.values()].sort((a, b) => a.seconds - b.seconds);
  }

  // --------------------------------------------------- programme en cours
  const guide = new Map();   // « playlist chaîne » → {time, at, now}
  async function loadGuide(streams) {
    if (!(state.status || {}).epg_enabled) return false;
    const wanted = {};
    for (const s of streams) {
      const key = `${s.on.playlist} ${s.item_id}`, known = guide.get(key);
      if (!s.on.playlist || !['live', 'hls'].includes(s.kind) || (known && Date.now() - known.time < 60000)) continue;
      guide.set(key, { ...(known || {}), time: Date.now() });
      (wanted[s.on.playlist] = wanted[s.on.playlist] || []).push(s.item_id);
    }
    await Promise.all(Object.entries(wanted).map(async ([slug, ids]) => {
      try {
        const data = await request(`/api/now?slug=${slug}&ids=${ids.join(',')}`);
        for (const c of data.channels) for (const id of ids) if ((c.ids || [c.id]).includes(id)) guide.set(`${slug} ${id}`, { time: Date.now(), at: data.at, now: c.now });
      } catch (_) { /* guide absent : la carte montre seulement la chaîne */ }
    }));
    return Object.keys(wanted).length > 0;
  }
  const airing = (s) => {
    const g = guide.get(`${s.on.playlist} ${s.item_id}`);
    return g && g.now && g.now.stop > Date.now() / 1000 ? g.now : null;
  };
  const bar = (now) => h('progress', { max: '100', value: String(progress(now, Date.now() / 1000)), 'aria-hidden': 'true' });

  function dayOf(ts) {
    const day = new Date(ts * 1000), today = new Date();
    const days = Math.round((new Date(today.toDateString()) - new Date(day.toDateString())) / 86400000);
    if (days <= 0) return 'Aujourd’hui';
    if (days === 1) return 'Hier';
    const text = day.toLocaleDateString('fr-FR', days < 7 ? { weekday: 'long' } : { day: 'numeric', month: 'long' });
    return text[0].toUpperCase() + text.slice(1);
  }
  /** Rien à l'écran : pourquoi, ou depuis quand. */
  function idleText(p) {
    const devices = devicesOf(p);
    if (!devices.length) return ['Aucun appareil', 'Ajoute sa TV ou son téléphone'];
    if (devices.every((d) => d.paused)) return ['En pause', 'Ne peut rien lancer'];
    if (devices.every((d) => d.paused || d.schedule_blocked)) return ['Hors horaire', `Autorisé de ${devices[0].schedule_start || '00:00'} à ${devices[0].schedule_end || '24:00'}`];
    const last = p.recent[0], end = last && last.started_at + last.seconds;
    return ['Écran éteint', last ? `${dayOf(end)} à ${hhmm(end)}` : 'Pas encore utilisé'];
  }

  // --------------------------------------------------------------- liste
  function screen(p) {
    const list = streamsOf(p), s = list[0];
    if (!s) {
      const [title, text] = idleText(p);
      return h('div', { class: 'tv', 'data-key': `${title} ${text}` }, h('div', { class: 'grow' }, h('strong', { text: title }), h('span', { text })));
    }
    const now = airing(s), name = s.channel || s.label || s.item_id;
    const more = list.length > 1 ? `, et ${plural(list.length - 1, 'autre écran', 'autres écrans')}` : '';
    const text = `${now ? `${now.title}, jusqu’à ${hhmm(now.stop)}` : `Sur ${s.on.name} depuis ${duration(s.seconds)}`}${more}`;
    return h('div', { class: 'tv on', 'data-key': `${s.id} ${name} ${text} ${now ? progress(now, Date.now() / 1000) : ''}` }, logo(name, s.logo, 'tvlogo'),
      h('div', { class: 'grow' }, h('strong', { text: name }), h('span', { text }), now ? bar(now) : null));
  }
  function playlistText(p) {
    const devices = devicesOf(p), slugs = new Set(devices.map((d) => d.playlist || ''));
    if (!devices.length) return 'Aucun appareil';
    if (slugs.size > 1) return plural(slugs.size, 'playlist', 'playlists');
    const list = playlistOf(devices[0]);
    return list ? `Playlist ${list.name}` : devices[0].playlist ? 'Playlist supprimée' : 'Tout le catalogue';
  }
  const deviceIcon = (d) => (/t[ée]l[ée]phone|iphone|phone|mobile|pixel|galaxy s|tablet|ipad/i.test(d.name) ? 'phone' : 'tv');
  function card(p) {
    return h('article', { class: `who ${color(p)}`, 'data-person': p.name },
      h('div', { class: 'who-top' }, h('a', { class: 'who-link', href: link(p.name) }, avatar(p), h('span', { class: 'grow' }, h('h3', { text: p.name }), h('span', { class: 'who-list', text: playlistText(p) }))),
        iconBtn('dots', `Réglages de ${p.name}`, () => menu(p))),
      screen(p),
      p.devices.length ? h('div', { class: 'devs' }, devicesOf(p).map((d) => h('span', { class: 'dev' }, icon(deviceIcon(d)), h('span', { text: d.name })))) : null);
  }
  function orphanRow(d) {
    const open = state.connect === d.id;
    return h('div', {}, ui.deviceRow(d, true, btn('Donner à quelqu’un', () => give(d), '', { 'aria-label': `Donner ${d.name} à quelqu’un` })), open ? ui.connectPanel(d) : null);
  }
  /** Personnes sans connexion réservée, par abonnement : ce qu'il leur reste, et si c'est libre maintenant. */
  function sharedSection(provider, people) {
    const several = new Set(state.people.map((p) => p.provider)).size > 1;
    const spare = spareOf(provider), held = holders(provider).length;
    const text = spare === null ? '' : !spare ? 'Toutes les connexions sont réservées : rien ne peut se lancer ici sur cet abonnement.'
      : spare === 1 ? 'Une seule connexion pour tous : un écran à la fois.' : `${spare} connexions pour tous : ${spare} écrans à la fois.`;
    const title = held ? 'Se partagent le secours' : 'Se partagent les connexions';
    return h('section', { class: 'sec' }, h('div', { class: 'sec-head' }, h('div', {}, h('h2', { text: several ? `${title}, ${sourceName(provider)}` : title }), text ? h('p', { class: 'muted', text }) : null),
      spare ? h('span', { class: 'badge', 'data-spare': provider }) : null), h('div', { class: 'duo shared' }, people.map(card)));
  }
  function showBadges() {
    for (const node of document.querySelectorAll('[data-spare]')) {
      const provider = node.dataset.spare, spare = spareOf(provider) || 0;
      const kept = new Set(holders(provider).flatMap((p) => p.devices));
      const used = ui.playing().filter((s) => String(s.provider) === provider && ![...(s.device_ids || []), s.device_id].some((id) => kept.has(id))).length;
      const free = Math.max(0, spare - used);
      node.textContent = !free ? 'Occupé' : spare === 1 ? 'Libre' : `${free} sur ${spare} libres`;
      node.classList.toggle('busy', !free);
    }
  }
  function render() {
    const people = state.people, held = people.filter((p) => p.reserved.length), shared = people.filter((p) => !p.reserved.length);
    const short = [...new Set(held.flatMap((p) => p.reserved))].filter((id) => maxOf(id) && holders(id).length > maxOf(id));
    const left = orphans();
    page(false, h('div', { class: 'head' }, h('h1', { text: 'Personnes' }), btn('Ajouter une personne', () => add(), 'main')),
      ...short.map((id) => h('p', { class: 'note', text: `${sourceName(id)} n’a plus que ${plural(maxOf(id), 'connexion', 'connexions')} pour ${holders(id).length} personnes : les connexions réservées sont suspendues. Retire une réservation pour les réactiver.` })),
      held.length ? h('section', { class: 'sec' }, h('div', { class: 'sec-head' }, h('div', {}, h('h2', { text: 'Ont leur connexion' }), h('p', { class: 'muted', text: 'Toujours libre pour chaque personne. Aucune autre ne peut la prendre.' }))),
        h('div', { class: 'duo' }, held.map(card))) : null,
      ...[...new Set(shared.map((p) => p.provider))].sort().map((id) => sharedSection(id, shared.filter((p) => p.provider === id))),
      left.length ? h('section', { class: 'sec', id: 'orphans' }, h('div', { class: 'sec-head' }, h('div', {}, h('h2', { text: 'À qui sont ces appareils ?' }),
        people.length ? null : h('p', { class: 'muted', text: 'Donne chaque appareil à une personne : tu verras qui regarde quoi, et tu pourras lui réserver une connexion.' }))),
      h('div', { class: 'card list' }, left.map(orphanRow))) : null,
      !people.length && !left.length ? h('div', { class: 'card' }, h('p', { class: 'empty', text: 'Ajoute la première personne : tu obtiendras les codes à saisir sur sa TV.' })) : null);
    refresh();
  }

  // --------------------------------------------------------- une personne
  /** Valeur commune à tous les appareils ; undefined si elle diffère. */
  function common(p, key) {
    const values = new Set(devicesOf(p).map((d) => d[key] || ''));
    return values.size > 1 ? undefined : [...values][0] || '';
  }
  const put = async (p, body, done) => {
    const ok = await attempt(() => request(api(p.name), 'PUT', body), done);
    await reload();
    return ok;
  };
  async function reload() {
    await Promise.all([ui.loadBase(), ui.pollStreams()]);
    if (['personnes', 'personne', 'accueil'].includes(ui.route().view)) ui.render();
  }
  const mixed = (value) => (value === undefined ? [h('option', { value: '*', text: 'Différent selon l’appareil', selected: true, disabled: true })] : []);
  function playlistChoices(value) {
    const option = (l) => h('option', { value: l.slug, text: l.name, selected: l.slug === value });
    const lists = [...state.playlists].sort((a, b) => a.name.localeCompare(b.name, 'fr'));
    const missing = value && !lists.some((l) => l.slug === value) ? [h('option', { value, text: 'Playlist supprimée', selected: true })] : [];
    const all = h('option', { value: '', text: 'Tout le catalogue', selected: value === '' });
    if (state.sources.length < 2) return [all, ...missing, ...lists.map(option)];
    return [...(value ? [] : [all]), ...missing, ...state.sources.map((s) => [s, lists.filter((l) => String(l.provider || '1') === s.id)]).filter(([, l]) => l.length)
      .map(([s, l]) => h('optgroup', { label: s.name }, l.map(option)))];
  }
  function reserveOption(p) {
    const max = maxOf(p.provider), on = p.reserved.length > 0, spare = spareOf(p.provider);
    if (max < 2 && !on) return null;
    const text = !on ? (spare ? `Partage ${plural(spare, 'connexion', 'connexions')} avec les autres.` : 'Aucune connexion ne lui reste : elles sont toutes réservées.')
      : `Toujours libre quand la TV s’allume. ${spare ? `Il reste ${plural(spare, 'connexion', 'connexions')} en secours.` : spare === 0 ? 'Il ne reste aucune connexion pour les autres.' : ''}`;
    const box = h('input', { type: 'checkbox', checked: on, disabled: !p.devices.length || (!on && !spare) });
    box.addEventListener('change', async () => {
      if (box.checked && !(await agree(p))) { box.checked = false; return; }
      put(p, { reserved: box.checked }, box.checked ? `Une connexion est réservée à ${p.name}` : `${p.name} partage les connexions avec les autres`);
    });
    return h('label', { class: 'opt' }, h('span', {}, h('strong', { text: 'Sa connexion réservée' }), h('small', { text })), box);
  }
  /** Réserver peut priver les autres : on le dit avant. */
  async function agree(p) {
    const kept = (state.reservations || {})[p.provider];
    if (kept && kept.count && !(await confirmBox('Remplacer la réservation actuelle ?', `${plural(kept.count, 'connexion est gardée', 'connexions sont gardées')} pour l’espace ${sourceName(kept.profile)}. Les connexions par personne remplacent ce réglage.`, 'Remplacer'))) return false;
    const others = state.devices.some((d) => !p.devices.includes(d.id) && !(ownerOf(d.id) || { reserved: [] }).reserved.length);
    if (spareOf(p.provider) === 1 && others) return confirmBox('Réserver la dernière connexion ?', 'Les appareils sans connexion réservée ne pourront plus rien lancer sur cet abonnement.', 'Réserver');
    return true;
  }
  function scheduleOption(p) {
    const start = common(p, 'schedule_start'), end = common(p, 'schedule_end');
    const differs = start === undefined || end === undefined, on = differs || Boolean(start || end);
    const box = h('input', { type: 'checkbox', checked: on, disabled: !p.devices.length });
    box.addEventListener('change', async () => {
      if (!box.checked) { put(p, { schedule_start: '', schedule_end: '' }, `${p.name} peut regarder à toute heure`); return; }
      if (!(await editSchedule(p, '08:00', '21:00'))) box.checked = false;
    });
    return [h('label', { class: 'opt' }, h('span', {}, h('strong', { text: 'Limiter les horaires' }),
      h('small', { text: differs ? 'Différent selon l’appareil.' : on ? `De ${start || '00:00'} à ${end || '24:00'}.` : 'Peut regarder à toute heure.' })), box),
    on ? h('div', { class: 'opt sub' }, btn('Changer les heures', () => editSchedule(p, start || '08:00', end || '21:00'))) : null];
  }
  async function editSchedule(p, start, end) {
    const from = h('input', { type: 'time', value: start, required: true }), to = h('input', { type: 'time', value: end, required: true });
    const ok = await openDialog(`Horaires de ${p.name}`, [h('div', { class: 'fields' }, h('label', { class: 'field' }, 'Autorisé à partir de', from), h('label', { class: 'field' }, 'Jusqu’à', to)),
      h('p', { class: 'muted small', text: 'En dehors de ces heures, ses écrans s’arrêtent et ne se relancent pas.' })], [{ text: 'Annuler', value: null }, { text: 'Enregistrer', kind: 'main', run: () => {
      if (from.value && to.value && from.value !== to.value) return true;
      toast('Choisis deux heures différentes', true);
      return false;
    } }]);
    return ok ? put(p, { schedule_start: from.value, schedule_end: to.value }, 'Horaires enregistrés') : false;
  }
  function side(p) {
    const none = !p.devices.length, list = common(p, 'playlist'), quality = common(p, 'quality_profile'), paused = devicesOf(p).some((d) => d.paused);
    const playlist = h('select', { disabled: none }, mixed(list), playlistChoices(list));
    playlist.addEventListener('change', () => put(p, { playlist: playlist.value }, 'Playlist changée. Actualise la playlist sur sa TV.'));
    const quality_ = h('select', { disabled: none }, mixed(quality), choices([['', 'La meilleure'], ['fhd', 'Pas de 4K'], ['hd', 'Économique']], quality));
    quality_.addEventListener('change', () => put(p, { quality_profile: quality_.value }, 'Qualité enregistrée'));
    const pause = h('input', { type: 'checkbox', checked: paused, disabled: none });
    pause.addEventListener('change', () => setPaused(p, pause.checked));
    const saved = state.playlists.find((l) => l.slug === list);
    const partners = saved && saved.mix ? state.sources.filter((s) => s.mixable && s.id !== String(saved.provider || '1')).map((s) => s.name) : [];
    const source = state.sources.length > 1 && saved ? `Abonnement ${sourceName(saved.provider || '1')}${partners.length ? `, complété par ${partners.join(' et ')}` : ''}.` : '';
    return h('div', { class: 'card list side' }, reserveOption(p),
      h('label', { class: 'opt col' }, h('span', {}, h('strong', { text: 'Sa playlist' }), source ? h('small', { text: source }) : null), playlist),
      h('label', { class: 'opt col' }, h('span', {}, h('strong', { text: 'Qualité' })), quality_), ...scheduleOption(p),
      h('label', { class: 'opt' }, h('span', {}, h('strong', { text: 'Mettre en pause' }), h('small', { text: paused ? 'Ne peut rien lancer.' : 'Coupe l’accès sans rien effacer.' })), pause));
  }
  const setPaused = (p, on) => put(p, { paused: on }, on ? `${p.name} est en pause` : `${p.name} peut de nouveau regarder`);

  let liveKey = '';
  function liveSection(p) {
    return streamsOf(p).map((s) => {
      const now = airing(s), name = s.channel || s.label || s.item_id;
      return h('section', { class: 'card bigtv' }, logo(name, s.logo, 'huge'), h('div', { class: 'grow' }, h('p', { class: 'onair small', text: `Sur ${s.on.name} depuis ${duration(s.seconds)}` }),
        h('h2', { text: name }), now ? h('p', { class: 'muted', text: `${now.title}, jusqu’à ${hhmm(now.stop)}` }) : null, now ? bar(now) : null,
        s.playback ? h('p', { class: 'small playback', text: ui.playbackText(s) }) : null,
        h('div', { class: 'row' }, ['live', 'hls'].includes(s.kind) ? btn('L’image est figée', ui.streamAction(`/api/streams/${s.id}/switch`, 'Changement demandé. Le lecteur doit se reconnecter.')) : null,
          btn('Arrêter', ui.streamAction(`/api/streams/${s.id}/stop`, 'Lecture arrêtée')))));
    });
  }
  function status(p) {
    const s = streamsOf(p)[0];
    if (s) return `Regarde ${s.channel || s.label || s.item_id}`;
    const [title, text] = idleText(p);
    return title === 'Écran éteint' && p.recent.length ? `Écran éteint, ${text.toLowerCase()}` : `${title}. ${text}`;
  }
  /** Dernières chaînes, une ligne par chaîne et par jour. */
  function recentRows(p) {
    const rows = new Map();
    for (const r of p.recent) {
      const day = dayOf(r.started_at), key = `${day} ${r.label}`;
      if (rows.has(key)) rows.get(key).seconds += r.seconds; else rows.set(key, { ...r, day });
    }
    return [...rows.values()].slice(0, 6).map((r) => h('div', { class: 'item' }, logo(r.label, r.logo), h('div', { class: 'grow' }, h('strong', { text: r.label })), h('span', { class: 'muted', text: `${r.day}, ${duration(r.seconds)}` })));
  }
  function renderOne(name) {
    const p = find(name);
    if (!p) { page(true, h('h1', { text: 'Personne introuvable' }), h('a', { class: 'btn', href: '#personnes', text: 'Voir les personnes' })); return; }
    const recent = recentRows(p), devices = devicesOf(p);
    page(false, h('a', { class: 'back', href: '#personnes' }, icon('back'), 'Personnes'),
      h('section', { class: `fiche ${color(p)}` }, avatar(p, true), h('div', { class: 'grow' }, h('h1', { text: p.name }), h('p', { id: 'person-status', text: status(p) })),
        h('div', { class: 'row' }, devices.length ? btn('Envoyer ses codes', () => sendCodes(p)) : null, iconBtn('dots', `Réglages de ${p.name}`, () => menu(p)))),
      h('div', { class: 'cols2' }, h('div', { class: 'stack' }, h('div', { class: 'stack', id: 'person-live', 'data-person': p.name }),
        h('section', { class: 'sec' }, h('div', { class: 'sec-head' }, h('h2', { text: 'Ses appareils' }), btn('Ajouter un appareil', () => addDevice(p), 'text')),
          h('div', { class: 'card list' }, devices.length ? devices.map((d) => h('div', {}, ui.deviceRow(d), state.connect === d.id ? ui.connectPanel(d) : null)) : h('p', { class: 'empty', text: 'Aucun appareil. Ajoute sa TV pour obtenir ses codes.' }))),
        recent.length ? h('section', { class: 'sec' }, h('h2', { text: 'Regardé récemment' }), h('div', { class: 'card list' }, recent)) : null), side(p)));
    liveKey = '';
    refresh();
  }

  // -------------------------------------------------------------- direct
  /** Met à jour seulement ce qui bouge (écrans allumés, badges), jamais les réglages en cours de modification. */
  function paint() {
    for (const node of document.querySelectorAll('.who[data-person]')) {
      const p = find(node.dataset.person), old = node.querySelector('.tv');
      if (!p || !old) continue;
      const next = screen(p);
      if (next.dataset.key !== old.dataset.key) old.replaceWith(next);
    }
    showBadges();
    const live = $('person-live'), p = live && find(live.dataset.person);
    if (!p) return;
    const list = streamsOf(p), key = JSON.stringify(list.map((s) => [s.id, s.channel || s.label, s.on.id, Math.floor(s.seconds / 60), s.switches, s.resumes, s.playback, (airing(s) || {}).title]));
    if (key !== liveKey) { liveKey = key; live.replaceChildren(...liveSection(p)); live.hidden = !list.length; }
    if ($('person-status').textContent !== status(p)) $('person-status').textContent = status(p);
  }
  let shown = new Set();
  async function refresh() {
    const ids = new Set(ui.playing().map((s) => s.id));
    const ended = [...shown].some((id) => !ids.has(id));
    shown = ids;
    // Une lecture vient de finir : elle est maintenant dans l'historique (« Écran éteint, aujourd'hui à… »).
    if (ended) { try { state.people = (await request('/api/people')).people; } catch (_) { /* prochain essai au prochain arrêt */ } }
    paint();
    if (await loadGuide(state.people.flatMap(streamsOf))) paint();
  }

  // ------------------------------------------------------------- actions
  async function menu(p) {
    const paused = devicesOf(p).some((d) => d.paused);
    const answer = await openDialog(p.name, h('div', { class: 'stack tight' },
      btn('Changer le prénom', () => closeDialog('rename'), 'full'),
      p.devices.length ? btn('Envoyer ses codes', () => closeDialog('codes'), 'full') : null,
      p.devices.length ? btn(paused ? 'Reprendre' : 'Mettre en pause', () => closeDialog('pause'), 'full') : null,
      btn('Retirer cette personne', () => closeDialog('delete'), 'full bad')));
    if (answer === 'rename') {
      const name = await askText('Changer le prénom', 'Prénom', p.name, 'Enregistrer');
      if (!name || name === p.name) return;
      if (await attempt(() => request(api(p.name), 'PUT', { name }), 'Prénom changé')) {
        await ui.loadBase();
        if (ui.route().view === 'personne') location.hash = link(name); else ui.render();
      }
    }
    if (answer === 'codes') sendCodes(p);
    if (answer === 'pause') setPaused(p, !paused);
    if (answer === 'delete' && await confirmBox(`Retirer ${p.name} ?`, p.devices.length ? `Ses appareils et leurs codes restent : ils iront dans « À qui sont ces appareils ? ».${p.reserved.length ? ' Sa connexion réservée redevient libre pour les autres.' : ''}` : 'Rien d’autre ne change.', 'Retirer', true)) {
      if (await attempt(() => request(api(p.name), 'DELETE'), `${p.name} ne figure plus dans la liste`)) {
        await ui.loadBase();
        if (ui.route().view === 'personne') location.hash = '#personnes'; else ui.render();
      }
    }
  }
  function sendCodes(p) {
    const devices = devicesOf(p);
    const text = [`Tes codes pour regarder la télé (application de type « Xtream Codes ») :`,
      ...devices.map((d) => [devices.length > 1 ? `\n${d.name}` : '', `Serveur : ${ui.deviceBase(d)}`, `Identifiant : ${d.username}`, `Mot de passe : ${d.password}`].filter(Boolean).join('\n'))].join('\n');
    const home = devices.filter((d) => !ui.isExternal(d)).map((d) => d.name);
    const area = h('textarea', { rows: String(Math.min(14, text.split('\n').length + 1)), 'aria-label': 'Message à envoyer' });
    area.value = text;
    const share = navigator.share ? [{ text: 'Partager', run: async () => { try { await navigator.share({ text: area.value }); } catch (_) { return false; } return true; } }] : [];
    openDialog(`Codes de ${p.name}`, [area, home.length ? h('p', { class: 'note', text: `${home.join(', ')} : ces codes ne marchent que chez toi. Pour l’extérieur, ouvre les réglages de l’appareil et change « Utilisé ».` }) : null,
      h('p', { class: 'muted small', text: 'Avec ces codes, on peut regarder à sa place : envoie-les seulement à cette personne.' })].filter(Boolean),
    [{ text: 'Fermer', value: null }, ...share, { text: 'Copier', kind: 'main', run: async () => { await ui.copy(area.value); return true; } }]);
  }
  const NEW = '*';
  /** Choix d'un appareil : un nouveau (nom et playlist) ou un appareil déjà créé et encore à personne. */
  function deviceFields(playlist) {
    const free = orphans();
    const pick = h('select', {}, choices([[NEW, 'Un nouvel appareil'], ...free.map((d) => [d.id, d.name])], NEW));
    const name = h('input', { type: 'text', maxlength: '60', placeholder: 'TV Salon' });
    const list = h('select', {}, playlistChoices(playlist));
    const label = (text, input) => h('label', { class: 'field' }, text, input);
    const fresh = [label('Nom de l’appareil', name), label('Playlist à regarder', list)];
    pick.addEventListener('change', () => fresh.forEach((n) => { n.hidden = pick.value !== NEW; }));
    return { nodes: [free.length ? label('Son appareil', pick) : null, ...fresh].filter(Boolean), pick, name, list };
  }
  /** Enregistre l'appareil choisi pour cette personne ; retourne son identifiant. */
  async function attach(person, f) {
    if (f.pick.value !== NEW) {
      await request(api(person.name), 'PUT', { devices: [...person.devices, f.pick.value] });
      return '';
    }
    return (await request('/api/devices', 'POST', { name: f.name.value.trim(), playlist: f.list.value, person: person.name })).id;
  }
  const defaultList = () => (state.playlists.find((l) => String(l.provider || '1') === state.profile) || state.playlists[0] || {}).slug || '';
  const missingName = (f) => {
    if (f.pick.value !== NEW || f.name.value.trim()) return false;
    toast('Donne un nom à l’appareil', true);
    f.name.focus();
    return true;
  };
  async function add() {
    const name = h('input', { type: 'text', maxlength: '40', placeholder: 'Léa', autocomplete: 'off', 'data-form-type': 'other', 'data-1p-ignore': '', 'data-lpignore': 'true' });
    const f = deviceFields(defaultList());
    let made = null, connect = '';
    const ok = await openDialog('Ajouter une personne', h('div', { class: 'fields' }, h('label', { class: 'field' }, 'Prénom', name), f.nodes), [{ text: 'Annuler', value: null },
      { text: 'Ajouter', kind: 'main', run: async () => {
        if (!made && !name.value.trim()) { toast('Écris un prénom', true); name.focus(); return false; }
        if (missingName(f)) return false;
        return attempt(async () => {
          made = made || await request('/api/people', 'POST', { name: name.value.trim() });
          connect = await attach(made, f);
        });
      } }]);
    if (!ok && !made) return;
    await ui.loadBase();
    if (connect) state.connect = connect;
    location.hash = link(made.name);
  }
  async function addDevice(p) {
    const f = deviceFields(common(p, 'playlist') || defaultList());
    let connect = '';
    if (!(await openDialog(`Nouvel appareil pour ${p.name}`, h('div', { class: 'fields' }, f.nodes), [{ text: 'Annuler', value: null },
      { text: 'Ajouter', kind: 'main', run: async () => (missingName(f) ? false : attempt(async () => { connect = await attach(p, f); })) }]))) return;
    if (connect) state.connect = connect;
    reload();
  }
  /** Donne un appareil à une personne, existante ou nouvelle. */
  async function give(d) {
    const from = ownerOf(d.id);
    const who = h('select', {}, choices([...state.people.filter((p) => p !== from).map((p) => [p.name, p.name]), [NEW, 'Une nouvelle personne']], NEW));
    if (who.options.length > 1) who.selectedIndex = 0;
    const name = h('input', { type: 'text', maxlength: '40', value: find(d.name) ? '' : d.name, autocomplete: 'off', 'data-form-type': 'other', 'data-1p-ignore': '', 'data-lpignore': 'true' });
    const label = h('label', { class: 'field' }, 'Prénom', name);
    const show = () => { label.hidden = who.value !== NEW; };
    who.addEventListener('change', show);
    show();
    const loses = from && from.reserved.length && from.devices.length === 1;
    let target = '';
    const ok = await openDialog(`À qui est ${d.name} ?`, h('div', { class: 'stack' }, h('div', { class: 'fields' }, who.options.length > 1 ? h('label', { class: 'field' }, 'Personne', who) : null, label),
      loses ? h('p', { class: 'note', text: `C’est le seul appareil de ${from.name} : sa connexion réservée redeviendra libre.` }) : null), [{ text: 'Annuler', value: null },
      { text: 'Donner', kind: 'main', run: async () => {
        const fresh = who.value === NEW;
        target = fresh ? name.value.trim() : who.value;
        if (!target) { toast('Écris un prénom', true); return false; }
        return attempt(() => (fresh ? request('/api/people', 'POST', { name: target, devices: [d.id] }) : request(api(target), 'PUT', { devices: [...find(target).devices, d.id] })), `${d.name} est à ${target}`);
      } }]);
    if (ok) reload();
  }
  async function takeBack(d) {
    const p = ownerOf(d.id);
    if (p) await put(p, { devices: p.devices.filter((id) => id !== d.id) }, `${d.name} n’est plus à ${p.name}`);
  }

  return { render, renderOne, refresh, reload, ownerOf, give, takeBack, link };
};
