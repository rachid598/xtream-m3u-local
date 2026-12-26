/* Nouvelle interface : onglets Ordre, Options et Programme d'une playlist, et réglages d'une chaîne.
   Chargé avant nouvelle.js, qui fournit les outils communs (``ui``). */
'use strict';

window.NouvellePlaylist = (ui) => {
  const { state, KINDS, h, btn, icon, iconBtn, request, attempt, toast, copy, openDialog, closeDialog, confirmBox, askText, choices,
    plural, nf, norm, tidy, debounce, changed, payload, loadCatalog, redraw } = ui;
  const CUSTOM = 'g:', KEEP = '-';
  const muted = (text) => h('p', { class: 'muted', text });
  const field = (label, input, hint) => h('label', { class: 'field' }, label, input, hint ? h('span', { class: 'hint', text: hint }) : null);
  const groups = () => state.draft.custom_groups || [];
  const setMap = (key, id, value) => {
    const map = { ...(state.draft[key] || {}) };
    if (value) map[id] = value; else delete map[id];
    state.draft[key] = map;
  };
  /** Après une modification : garde l'aperçu affiché (le serveur le recalcule) et le focus sur ``label``. */
  function update(label = '') {
    const shown = state.preview;
    changed();
    state.preview = shown;
    redraw();
    if (label) [...document.querySelectorAll('#ed-body button')].find((b) => b.getAttribute('aria-label') === label && !b.disabled)?.focus();
  }

  // ------------------------------------------------- éléments par leur clé
  const kindOf = (key) => (key.startsWith('vod:') ? 'vod' : key.startsWith('series:') ? 'series' : 'live');
  const bare = (key) => key.slice(KINDS[kindOf(key)].prefix.length);
  function itemOf(key) {
    const cat = state.cat[kindOf(key)];
    return cat ? cat.byId.get(bare(key)) : null;
  }
  function itemName(key) {
    const item = itemOf(key);
    return (state.draft.item_names || {})[key] || (item ? tidy(item.name) || item.name : `${KINDS[kindOf(key)].one} ${bare(key)}`);
  }
  const tried = new Set();
  /** Charge une seule fois les listes nécessaires pour afficher le nom de ces éléments. */
  function needNames(keys) {
    for (const kind of new Set(keys.map(kindOf))) {
      if (state.cat[kind] || tried.has(kind)) continue;
      tried.add(kind);
      loadCatalog(kind).then(() => { if (state.draft && state.tab === 'order') redraw(); }).catch(() => { /* le numéro reste affiché */ });
    }
  }
  const PARTS = ['item_names', 'item_numbers', 'item_logos', 'item_epg', 'item_xmltv', 'item_pinned', 'item_groups'];
  function changesOf(key) {
    const d = state.draft, get = (part) => (d[part] || {})[key];
    const group = get('item_groups');
    return [get('item_names') ? `s’appelle « ${get('item_names')} »` : '', get('item_numbers') ? `numéro ${get('item_numbers')}` : '', get('item_logos') ? 'autre logo' : '',
      get('item_epg') ? `programme de ${itemName(String(get('item_epg')))}` : '', get('item_xmltv') ? `programme ${get('item_xmltv')}` : '',
      get('item_pinned') ? `version choisie : ${itemName(String(get('item_pinned')))}` : '',
      group ? (group === KEEP ? 'reste dans son groupe d’origine' : `rangée dans ${(groups().find((g) => g.id === group) || {}).name || group}`) : ''].filter(Boolean).join(', ');
  }

  // ---------------------------------------------------- réglages d'une chaîne
  /** Recherche d'un programme TV : dans les guides, puis parmi les autres chaînes. ``pick({xmltv|channel, name})``. */
  function guideSearch(start, pick, self) {
    const input = h('input', { type: 'search', value: start, 'aria-label': 'Chercher un programme TV', placeholder: 'Nom de la chaîne dans le guide', autocomplete: 'off',
      onkeydown: (e) => { if (e.key === 'Enter') e.preventDefault(); } });
    const list = h('div', { class: 'card list found' });
    let ticket = 0;
    const row = (name, text, value) => h('button', { type: 'button', class: 'link-row', onclick: () => pick({ ...value, name }) }, h('span', { class: 'grow' }, h('strong', { text: name }), h('span', { class: 'muted small', text })));
    const run = async () => {
      const q = input.value.trim(), mine = ++ticket;
      if (q.length < 2) { list.replaceChildren(h('p', { class: 'empty', text: 'Tape au moins 2 lettres.' })); return; }
      let rows = [];
      try {
        const data = await request(`/api/epg/search?q=${encodeURIComponent(q)}`);
        rows = data.results.slice(0, 12).map((r) => row(r.name, `${r.source_label}, ${plural(r.programmes, 'programme', 'programmes')}`, { xmltv: r.id }));
      } catch (error) { rows = [h('p', { class: 'empty', text: error.message })]; }
      if (mine !== ticket) return;
      const terms = norm(q).split(/\s+/);
      const others = self && state.cat.live ? state.cat.live.items.filter((c) => c.epg && c.stream_id !== self && terms.every((t) => norm(c.name).includes(t))).slice(0, 8) : [];
      rows.push(...others.map((c) => row(tidy(c.name) || c.name, 'Même programme que cette chaîne', { channel: c.stream_id })));
      list.replaceChildren(...(rows.length ? rows : [h('p', { class: 'empty', text: 'Aucun programme à ce nom.' })]));
    };
    input.addEventListener('input', debounce(run, 250));
    run();
    return h('div', { class: 'sec' }, input, list);
  }
  const searchName = (name) => tidy(name).replace(/^[A-Z]{2,4}\s*[:|]\s*/i, '').replace(/\b(FHD|UHD|HD|SD|4K|HEVC|RAW)\b/g, '').trim();

  async function itemDialog(kind, c) {
    const d = state.draft, key = KINDS[kind].prefix + c.stream_id, live = kind === 'live';
    const get = (part) => (d[part] || {})[key] || '';
    const name = h('input', { type: 'text', maxlength: '100', value: get('item_names'), placeholder: tidy(c.name) || c.name });
    const number = h('input', { type: 'text', inputmode: 'numeric', maxlength: '5', value: String(get('item_numbers')), placeholder: 'automatique' });
    const logo = h('input', { type: 'text', inputmode: 'url', maxlength: '490', spellcheck: 'false', value: get('item_logos'), placeholder: 'https://…/logo.png' });
    const favorite = h('input', { type: 'checkbox', checked: (d.favorites || []).includes(key) });
    const group = h('select', {}, choices([['', 'Automatique, selon les noms de mes groupes'], [KEEP, 'Son groupe d’origine'], ...groups().map((g) => [g.id, g.name])], get('item_groups')));
    // Programme TV : un seul choix à la fois (guide ou autre chaîne).
    let guide = get('item_xmltv') ? { xmltv: get('item_xmltv'), name: get('item_xmltv') } : get('item_epg') ? { channel: String(get('item_epg')), name: itemName(String(get('item_epg'))) } : null;
    const guideBox = h('div', { class: 'sec' });
    const showGuide = (searching = false) => guideBox.replaceChildren(h('div', { class: 'row' }, h('span', { class: 'grow' }, guide ? guide.name : 'Automatique'),
      searching ? null : btn('Changer', () => showGuide(true), '', { 'aria-label': 'Changer le programme TV' }), guide ? btn('Automatique', () => { guide = null; showGuide(); }) : null),
    ...(searching ? [guideSearch(searchName(c.name), (found) => { guide = found; showGuide(); }, c.stream_id)] : []));
    showGuide();
    const ok = await openDialog(tidy(c.name) || c.name, h('div', { class: 'stack' },
      h('label', { class: 'opt flat' }, h('span', {}, h('strong', { text: 'Favori' }), h('small', { text: 'Affiché tout en haut de la playlist, en plus de son groupe.' })), favorite),
      h('div', { class: 'fields' }, field('Nom sur la TV', name), live ? field('Numéro', number) : null, live ? field('Groupe', group) : null, field('Adresse du logo', logo)),
      live && state.status && state.status.epg_enabled ? h('div', { class: 'field' }, 'Programme TV', guideBox) : null), [
      { text: 'Annuler', value: null },
      { text: 'Appliquer', kind: 'main', run: () => {
        const n = number.value.trim();
        if (n && !(/^\d{1,5}$/.test(n) && Number(n) > 0)) { toast('Le numéro va de 1 à 99999', true); return false; }
        if (logo.value.trim() && !/^https?:\/\/[^\s"'<>]{3,}$/.test(logo.value.trim())) { toast('Le logo doit être une adresse http ou https', true); return false; }
        return true;
      } }]);
    if (!ok || state.draft !== d) return;
    const text = name.value.trim();
    setMap('item_names', key, text && text !== c.name ? text : '');
    setMap('item_logos', key, logo.value.trim());
    if (favorite.checked !== (d.favorites || []).includes(key)) d.favorites = favorite.checked ? [...(d.favorites || []), key] : d.favorites.filter((k) => k !== key);
    if (live) {
      setMap('item_numbers', key, Number(number.value.trim()) || 0);
      setMap('item_groups', key, group.value);
      setMap('item_xmltv', key, guide && guide.xmltv);
      setMap('item_epg', key, guide && guide.channel);
    }
    changed();
    if (state.tab === 'order') redraw();
  }

  // --------------------------------------------------------------- groupes
  const splitNames = (text) => [...new Set(text.split(/[,;\n]+/).map((x) => x.trim().slice(0, 100)).filter(Boolean))].slice(0, 300);
  /** Ajoute un groupe perso en tête de la playlist et retourne son identifiant. */
  function insertGroup(data) {
    if (groups().length >= 50) { toast('50 groupes au maximum', true); return ''; }
    const base = norm(data.name).replace(/[^a-z0-9_-]+/g, '-').replace(/^[-_]+|[-_]+$/g, '').slice(0, 36) || 'groupe';
    let id = base;
    for (let n = 2; groups().some((g) => g.id === id); n += 1) id = `${base}-${n}`;
    const order = state.draft.group_order || [];
    const mine = [...order.filter((k) => k.startsWith(CUSTOM)), ...groups().map((g) => CUSTOM + g.id).filter((k) => !order.includes(k))];
    state.draft.custom_groups = [...groups(), { id, match: 'words', patterns: [], ...data }];
    state.draft.group_order = [CUSTOM + id, ...mine, ...order.filter((k) => !k.startsWith(CUSTOM))];
    return id;
  }
  const replaceGroup = (id, data) => { state.draft.custom_groups = groups().map((g) => (g.id === id ? { ...g, ...data } : g)); };
  /** Ajoute à la playlist les chaînes du catalogue qui manquent à ce groupe. Retourne leur nombre (-1 : échec). */
  async function complete(id) {
    const d = state.draft;
    try {
      const { add } = await request('/api/playlists/group-channels', 'POST', { ...payload(), group: id });
      if (state.draft !== d) return -1;
      if (add.length) d.included_stream_ids = [...new Set([...(d.included_stream_ids || []), ...add])];
      return add.length;
    } catch (error) { toast(error.message, true); return -1; }
  }
  const added = (n) => (n > 0 ? `${plural(n, 'chaîne ajoutée', 'chaînes ajoutées')} à la playlist` : 'Aucune chaîne à ajouter');

  async function editGroup(id) {
    const group = groups().find((g) => g.id === id);
    const name = h('input', { type: 'text', maxlength: '100', value: group.name });
    const match = h('select', {}, choices([['words', 'contient un de ces noms'], ['exact', 'est exactement un de ces noms']], group.match));
    const names = h('textarea', { rows: '7', spellcheck: 'false', placeholder: 'TF1\nFrance 2\nM6' });
    names.value = (group.patterns || []).join('\n');
    const manual = Object.values(state.draft.item_groups || {}).filter((g) => g === id).length;
    const answer = await openDialog(`Groupe ${group.name}`, h('div', { class: 'stack' }, field('Nom sur la TV', name), field('Y ranger les chaînes dont le nom', match),
      field('Noms des chaînes', names, 'Un par ligne. « 4: Canal+ » donne aussi le numéro 4 à la chaîne.'),
      muted(`${manual ? `${plural(manual, 'chaîne rangée', 'chaînes rangées')} à la main. ` : ''}Tu peux aussi ranger une chaîne à la main avec le crayon à côté de son nom.`)), [
      { text: 'Supprimer', kind: 'bad', left: true, value: 'delete' }, { text: 'Annuler', value: null },
      { text: 'Appliquer', kind: 'main', run: () => (name.value.trim() ? 'save' : (toast('Donne un nom au groupe', true), false)) }]);
    if (answer === 'save') {
      replaceGroup(id, { name: name.value.trim(), match: match.value, patterns: splitNames(names.value) });
      update();
    }
    if (answer === 'delete' && await confirmBox(`Supprimer le groupe ${group.name} ?`, 'Ses chaînes retournent dans leur groupe d’origine.', 'Supprimer', true)) {
      state.draft.custom_groups = groups().filter((g) => g.id !== id);
      state.draft.group_order = (state.draft.group_order || []).filter((k) => k !== CUSTOM + id);
      state.draft.item_groups = Object.fromEntries(Object.entries(state.draft.item_groups || {}).filter(([, g]) => g !== id));
      update();
    }
  }
  async function newGroup() {
    const name = await askText('Créer un groupe', 'Nom sur la TV', '', 'Continuer');
    if (!name) return;
    const same = groups().find((g) => norm(g.name) === norm(name));
    const id = same ? same.id : insertGroup({ name });
    if (!id) return;
    if (!same) update();
    editGroup(id);
  }
  let presets = null;
  async function readyGroups() {
    try { presets = presets || await request('/static/modeles.json'); } catch (error) { toast(error.message, true); return; }
    const preset = await openDialog('Groupes tout prêts', h('div', { class: 'card list' }, presets.map((p) => {
      const have = groups().some((g) => norm(g.name) === norm(p.name));
      return h('button', { type: 'button', class: 'link-row', onclick: () => closeDialog(p) }, h('span', { class: 'grow' }, h('strong', { text: p.name }), h('span', { class: 'muted small', text: `${p.hint}${have ? '. Déjà ajouté : sa liste sera remise à jour.' : ''}` })), icon('next'));
    })));
    if (!preset) return;
    const have = groups().find((g) => norm(g.name) === norm(preset.name));
    const data = { name: have ? have.name : preset.name, match: preset.match, patterns: [...preset.patterns], region: preset.region };
    const id = have ? have.id : insertGroup(data);
    if (!id) return;
    if (have) replaceGroup(id, data);
    // Groupes liés à un pays : leurs chaînes viennent de catégories éparpillées, elles sont ajoutées une par une.
    const n = preset.region ? await complete(id) : 0;
    update();
    toast(n > 0 ? `Groupe ${preset.name} : ${added(n)}` : `Groupe ${preset.name} ${have ? 'mis à jour' : 'ajouté en premier'}`);
  }

  async function numberAll() {
    const d = state.draft;
    if (Object.keys(d.item_numbers || {}).length && !(await confirmBox('Renuméroter les chaînes ?', 'Les numéros choisis avant seront remplacés.', 'Numéroter'))) return;
    await attempt(async () => {
      const { live_ids: ids } = await request('/api/playlists/preview', 'POST', { ...payload(), preview_live_ids: true });
      if (state.draft !== d) return;
      if (!ids.length) throw new Error('Aucune chaîne à numéroter');
      d.item_numbers = Object.fromEntries(ids.map((id, i) => [id, i + 1]));
      update();
      toast(`${plural(ids.length, 'chaîne numérotée', 'chaînes numérotées')} dans l’ordre de la TV`);
    });
  }

  function check(key, title, text, fallback = false, after = null) {
    const d = state.draft;
    return h('label', { class: 'opt' }, h('span', {}, h('strong', { text: title }), h('small', { text })),
      h('input', { type: 'checkbox', checked: d[key] === undefined ? fallback : Boolean(d[key]), onchange: (e) => { d[key] = e.target.checked; if (after) after(e.target.checked); else changed(); } }));
  }

  /** Onglet Ordre : groupes, favoris et chaînes réglées à la main. */
  function orderView() {
    if (!state.preview) return h('p', { class: 'muted loading', text: 'Calcul de l’ordre…' });
    if (state.preview.error) return h('p', { class: 'note bad', text: state.preview.error });
    const d = state.draft;
    const list = state.preview.groups.filter((g) => g.kind !== 'favorites' && (!g.custom || groups().some((x) => CUSTOM + x.id === g.id)))
      .map((g) => (g.custom ? { ...g, name: groups().find((x) => CUSTOM + x.id === g.id).name } : { ...g, name: (d.group_names || {})[g.id] || g.name }));
    // Un groupe perso encore vide n'est pas dans le résultat du serveur : il reste modifiable ici.
    for (const g of groups()) if (!list.some((x) => x.id === CUSTOM + g.id)) list.push({ id: CUSTOM + g.id, name: g.name, custom: true, total: 0 });
    const rank = new Map((d.group_order || []).map((id, i) => [id, i]));
    list.forEach((g, i) => { g.at = rank.has(g.id) ? rank.get(g.id) : 1e6 + i; });
    list.sort((a, b) => a.at - b.at);
    const move = (from, to, label) => {
      const ids = list.map((g) => g.id);
      ids.splice(to, 0, ids.splice(from, 1)[0]);
      // Les groupes connus mais absents en ce moment gardent leur place à la fin.
      d.group_order = [...ids, ...(d.group_order || []).filter((id) => !ids.includes(id))];
      update(label);
    };
    const rename = async (g) => {
      const name = await askText('Renommer le groupe', 'Nom affiché sur la TV', g.name, 'Renommer');
      if (name) { setMap('group_names', g.id, name); update(); }
    };
    const favorites = d.favorites || [];
    const custom = [...new Set(PARTS.flatMap((part) => Object.keys(d[part] || {})))];
    needNames([...favorites, ...custom]);
    const setFavorites = (next, label) => { d.favorites = next; update(label); };
    const swap = (i, label) => { const next = [...favorites]; [next[i - 1], next[i]] = [next[i], next[i - 1]]; setFavorites(next, label); };
    return h('div', { class: 'stack' },
      h('div', { class: 'head' }, muted('Les groupes apparaissent sur la TV dans cet ordre.'), h('div', { class: 'row' }, btn('Groupes tout prêts', readyGroups), btn('Créer un groupe', newGroup))),
      list.length ? h('div', { class: 'card list order' }, list.map((g, i) => h('div', { class: 'item' }, h('span', { class: 'pos', text: String(i + 1) }),
        h('div', { class: 'grow' }, h('strong', { text: tidy(g.name) || g.name }), h('span', { class: 'muted small', text: `${g.custom ? 'Mon groupe, ' : ''}${g.total ? plural(g.total, 'élément', 'éléments') : 'vide pour le moment'}` })),
        h('div', { class: 'row' },
          g.custom && !g.total ? btn('Ajouter ses chaînes', async (e) => { e.target.disabled = true; const n = await complete(g.id.slice(CUSTOM.length)); update(); if (n >= 0) toast(added(n), !n); }, '', { 'aria-label': `Ajouter les chaînes de ${g.name}` }) : null,
          iconBtn('pen', g.custom ? `Modifier ${g.name}` : `Renommer ${g.name}`, () => (g.custom ? editGroup(g.id.slice(CUSTOM.length)) : rename(g))),
          iconBtn('top', `Mettre ${g.name} en premier`, () => move(i, 0, `Descendre ${g.name}`), { disabled: i === 0, 'data-act': 'top' }),
          iconBtn('up', `Monter ${g.name}`, () => move(i, i - 1, i > 1 ? `Monter ${g.name}` : `Descendre ${g.name}`), { disabled: i === 0, 'data-act': 'up' }),
          iconBtn('down', `Descendre ${g.name}`, () => move(i, i + 1, i < list.length - 2 ? `Descendre ${g.name}` : `Monter ${g.name}`), { disabled: i === list.length - 1, 'data-act': 'down' })))))
        : h('p', { class: 'muted', text: 'Choisis d’abord des chaînes : leurs groupes apparaîtront ici.' }),
      h('div', { class: 'row' }, btn('Numéroter les chaînes', numberAll),
        Object.keys(d.item_numbers || {}).length ? btn('Enlever les numéros', () => { d.item_numbers = {}; update(); }) : null,
        (d.group_order || []).length || Object.keys(d.group_names || {}).length ? btn('Remettre l’ordre d’origine', async () => {
          if (await confirmBox('Remettre l’ordre d’origine ?', 'Les groupes du fournisseur reprennent leur place et leur nom. Tes propres groupes restent.', 'Remettre')) { d.group_order = []; d.group_names = {}; update(); }
        }) : null),
      groups().length ? h('div', { class: 'card list' },
        check('multi_groups', 'Une chaîne peut être dans plusieurs de mes groupes', 'Par exemple beIN Sports dans « OTT » et dans « Sport FR ».'),
        check('keep_in_original', 'La garder aussi dans son groupe d’origine', 'Sinon, elle le quitte pour aller dans ton groupe.')) : null,
      h('section', { class: 'sec' }, h('div', { class: 'sec-head' }, h('h2', { text: 'Favoris' }), favorites.length ? btn('Renommer ce groupe', async () => {
        const name = await askText('Groupe des favoris', 'Nom affiché sur la TV', d.favorites_name || '★ Favoris', 'Renommer');
        if (name) { d.favorites_name = name; changed(); }
      }, 'text') : null),
      favorites.length ? h('div', { class: 'card list order' }, favorites.map((key, i) => h('div', { class: 'item' }, h('div', { class: 'grow' }, h('strong', { text: itemName(key) })), h('div', { class: 'row' },
        iconBtn('up', `Monter ${itemName(key)}`, () => swap(i, i > 1 ? `Monter ${itemName(key)}` : ''), { disabled: i === 0 }),
        iconBtn('x', `Retirer ${itemName(key)} des favoris`, () => setFavorites(favorites.filter((k) => k !== key)))))))
        : muted('Aucun favori. Le crayon à côté d’une chaîne permet d’en ajouter.')),
      custom.length ? h('details', { class: 'fold', open: custom.length < 8 }, h('summary', { text: `Chaînes réglées à la main (${nf(custom.length)})` }),
        h('div', { class: 'card list' }, custom.slice(0, 300).map((key) => {
          const item = itemOf(key), title = item ? tidy(item.name) || item.name : itemName(key);
          return h('div', { class: 'item' }, h('div', { class: 'grow' }, h('strong', { text: title }), h('span', { class: 'muted small', text: changesOf(key) })), h('div', { class: 'row' },
            item ? iconBtn('pen', `Régler ${title}`, () => itemDialog(kindOf(key), item)) : null,
            iconBtn('x', `Annuler les réglages de ${title}`, () => { for (const part of PARTS) setMap(part, key, null); update(); })));
        }), custom.length > 300 ? h('p', { class: 'empty', text: `et ${nf(custom.length - 300)} de plus` }) : null)) : null);
  }

  // --------------------------------------------------------------- options
  const RULE_WORDS = { prefix: 'commence par', contains: 'contient', exact: 'est exactement' };
  function rulesView() {
    const d = state.draft, rules = d.rules || [];
    const kind = h('select', { 'aria-label': 'Type' }, choices(Object.entries(KINDS).map(([id, k]) => [id, k.tab]), 'live'));
    const match = h('select', { 'aria-label': 'Condition' }, choices(Object.entries(RULE_WORDS), 'prefix'));
    const value = h('input', { type: 'text', maxlength: '100', placeholder: 'FR|', 'aria-label': 'Texte à trouver', autocomplete: 'off' });
    const hint = h('p', { class: 'muted small', role: 'status' });
    let ticket = 0;
    const preview = debounce(async () => {
      const mine = ++ticket, rule = { kind: kind.value, match: match.value, value: value.value.trim() };
      if (!rule.value) { hint.textContent = ''; return; }
      try {
        const cat = await loadCatalog(rule.kind);
        if (mine !== ticket) return;
        const found = cat.cats.filter((c) => ui.ruleMatches(c.name, rule));
        hint.textContent = found.length ? `${plural(found.length, 'catégorie trouvée', 'catégories trouvées')} : ${found.slice(0, 5).map((c) => tidy(c.name)).join(', ')}${found.length > 5 ? '…' : ''}`
          : 'Aucune catégorie pour le moment. La règle servira si une nouvelle arrive.';
      } catch (error) { hint.textContent = error.message; }
    }, 200);
    for (const node of [kind, match, value]) node.addEventListener('input', preview);
    const add = (event) => {
      event.preventDefault();
      const rule = { kind: kind.value, match: match.value, value: value.value.trim() };
      if (!rule.value) { value.focus(); return; }
      if (rules.length >= 50) { toast('50 règles au maximum', true); return; }
      if (rules.some((r) => r.kind === rule.kind && r.match === rule.match && norm(r.value) === norm(rule.value))) { toast('Cette règle existe déjà', true); return; }
      d.rules = [...rules, rule];
      changed();
      redraw();
    };
    return h('section', { class: 'sec' }, h('h2', { text: 'Catégories ajoutées toutes seules' }), muted('Quand ton fournisseur ajoute une catégorie qui correspond, elle entre dans la playlist.'),
      rules.length ? h('div', { class: 'card list' }, rules.map((r) => h('div', { class: 'item' }, h('div', { class: 'grow' }, h('strong', { text: `${KINDS[r.kind].tab} : le nom ${RULE_WORDS[r.match]} «\u00a0${r.value}\u00a0»` })),
        iconBtn('x', `Supprimer la règle ${r.value}`, () => { d.rules = rules.filter((x) => x !== r); changed(); redraw(); })))) : null,
      h('form', { class: 'row rule', onsubmit: add }, kind, h('span', { text: 'dont le nom' }), match, h('span', { class: 'grow add' }, value), h('button', { type: 'submit', class: 'btn', text: 'Ajouter la règle' })), hint);
  }
  function optionsView() {
    const d = state.draft;
    const pick = (key, title, text, options, fallback) => h('label', { class: 'opt' }, h('span', {}, h('strong', { text: title }), h('small', { text })),
      h('select', { onchange: (e) => { d[key] = e.target.value; changed(); } }, choices(options, d[key] || fallback)));
    const partners = ui.mixPartners();
    const again = () => { changed(); redraw(); };
    return h('div', { class: 'stack' }, h('div', { class: 'card list' },
      check('clean_names', 'Noms courts', 'Affiche « TF1 » au lieu de « FR: TF1 FHD ».'),
      check('dedupe', 'Une seule fois chaque chaîne', 'Garde la meilleure version et cache les doublons.', false, (on) => { if (!on) d.failover = false; again(); }),
      check('failover', 'Changer de version si une chaîne coupe', 'Passe tout seul à une autre version de la même chaîne.', false, (on) => { if (on) d.dedupe = true; else d.failover_any_category = false; again(); }),
      d.failover ? check('failover_any_category', 'Chercher aussi dans les catégories non cochées', 'Seulement sur les abonnements autorisés pour cette playlist. Les chaînes exclues restent écartées.') : null,
      d.failover ? check('adaptive_failover', 'Éviter un moment les versions qui coupent', 'Une version instable est mise de côté de 30 minutes à 2 heures.') : null,
      ui.multi() && partners.length ? h('label', { class: 'opt' }, h('span', {}, h('strong', { text: 'Compléter avec mes autres abonnements' }), h('small', { text: `Ajoute les chaînes de ${partners.map((p) => p.name).join(', ')}.` })),
        h('input', { type: 'checkbox', checked: ui.isMixed(d), onchange: (e) => { d.provider = state.profile; d.mix = e.target.checked; changed(); } })) : null,
      check('hide_adult', 'Cacher les chaînes pour adultes', 'Les retire de la playlist, même si leur catégorie est cochée.'),
      check('hide_separators', 'Cacher les fausses chaînes', 'Retire les lignes du genre « ##### SPORT ##### ».'),
      pick('uhd', 'Versions 4K', 'Certaines TV les lisent mal.', [['backup', 'Seulement en secours'], ['normal', 'Comme les autres'], ['never', 'Jamais']], 'backup'),
      check('hq_logos', 'Beaux logos', 'Remplace ceux du fournisseur quand un meilleur existe.', true),
      check('catchup', 'Replay', 'Sur les chaînes qui le proposent.', true),
      pick('live_format', 'Format des chaînes', 'À changer seulement si ton application a du mal à lire.', [['ts', 'Normal (TS)'], ['hls', 'HLS']], 'ts')),
    rulesView());
  }

  // -------------------------------------------------------- programme TV
  function guideView() {
    if (!(state.status && state.status.epg_enabled)) return muted('Le programme TV est désactivé dans les réglages du conteneur.');
    if (state.slug === null) return muted('Enregistre d’abord la playlist : son programme TV se préparera ensuite.');
    const slug = state.slug, d = state.draft;
    const summary = h('div', { class: 'card pad sec' }, muted('Vérification du programme…'));
    const missing = h('div', { class: 'sec' });
    const mine = h('div', { class: 'sec' });
    let polls = 0, rows = [], suggestions = {}, all = false;
    /** Choisit le programme d'une chaîne (enregistré avec la playlist). */
    const choose = async (id, name, after) => {
      let found = null;
      const box = guideSearch(searchName(name), (value) => { found = value; closeDialog(true); }, id);
      await openDialog(`Programme de ${name}`, box);
      if (found && state.draft === d) { setMap('item_xmltv', id, found.xmltv); setMap('item_epg', id, found.channel); changed(); after(); }
    };
    const chosen = (id) => (d.item_xmltv || {})[id] || ((d.item_epg || {})[id] ? itemName(String(d.item_epg[id])) : '');
    const drop = (id, after) => { setMap('item_xmltv', id, null); setMap('item_epg', id, null); changed(); after(); };
    const line = (c, text, after, extra = []) => h('div', { class: 'item' }, h('div', { class: 'grow' }, h('strong', { text: tidy(c.name) || c.name }), h('span', { class: 'muted small', text: chosen(c.stream_id) ? `Programme choisi : ${chosen(c.stream_id)}` : text })),
      h('div', { class: 'row' }, chosen(c.stream_id) ? null : extra, btn('Choisir', () => choose(c.stream_id, tidy(c.name) || c.name, after), '', { 'aria-label': `Choisir le programme de ${c.name}` }),
        chosen(c.stream_id) ? btn('Automatique', () => drop(c.stream_id, after), '', { 'aria-label': `Programme automatique pour ${c.name}` }) : null));
    const showMissing = () => {
      if (!rows.length) { missing.replaceChildren(); return; }
      const shown = rows.slice(0, all ? 300 : 20);
      missing.replaceChildren(h('div', { class: 'sec-head' }, h('h2', { text: `${plural(rows.length, 'chaîne', 'chaînes')} sans programme` }), btn('Proposer des programmes', async (e) => {
        const button = e.target;
        button.disabled = true;
        button.textContent = 'Recherche…';
        await attempt(async () => {
          const data = await request(`/api/epg/suggest?slug=${encodeURIComponent(slug)}`);
          suggestions = Object.fromEntries(data.suggestions.map((s) => [s.stream_id, s.suggestions]));
          rows = [...rows.filter((r) => suggestions[r.stream_id]), ...rows.filter((r) => !suggestions[r.stream_id])];
          toast(data.suggestions.length ? `${plural(data.suggestions.length, 'chaîne a', 'chaînes ont')} une proposition` : 'Aucun programme au nom proche');
        });
        showMissing();
      })), h('div', { class: 'card list' }, shown.map((c) => line(c, 'Ton fournisseur n’en donne pas', showMissing, (suggestions[c.stream_id] || []).slice(0, 2).map((s) => btn(s.name, () => { setMap('item_xmltv', c.stream_id, s.id); changed(); showMissing(); }, '', { title: `${s.source}, ressemblance ${s.score} %` })))),
        rows.length > shown.length ? h('div', { class: 'more' }, all ? muted(`et ${nf(rows.length - shown.length)} de plus`) : btn(`Voir la suite (${nf(rows.length - shown.length)})`, () => { all = true; showMissing(); }, 'text')) : null));
    };
    const load = async () => {
      let data;
      try { data = await request(`/api/epg?slug=${encodeURIComponent(slug)}`); } catch (error) { if (summary.isConnected) summary.replaceChildren(h('p', { class: 'note bad', text: error.message })); return; }
      if (!summary.isConnected) return;
      const p = data.playlist, src = data.source || {};
      if (!p) { summary.replaceChildren(h('p', { class: 'note bad', text: data.error || 'Programme TV indisponible.' })); return; }
      const covered = p.xmltv + (p.external || 0) + p.api;
      summary.replaceChildren(h('p', { class: 'big', text: `${nf(covered)} sur ${nf(p.channels)}` }), h('p', { text: 'chaînes ont un programme TV.' }),
        h('progress', { class: 'bar', max: String(p.channels || 1), value: String(covered), 'aria-label': 'Chaînes avec un programme' }),
        p.pending ? muted(`${plural(p.pending, 'chaîne', 'chaînes')} en cours de recherche…`) : '',
        src.updated_at ? h('p', { class: 'muted small', text: `Mis à jour le ${new Date(src.updated_at * 1000).toLocaleString('fr-FR', { dateStyle: 'medium', timeStyle: 'short' })}.` }) : '',
        h('div', { class: 'row' }, btn('Mettre à jour maintenant', async (e) => {
          e.target.disabled = true;
          if (await attempt(() => request('/api/epg/refresh', 'POST', { slug }), 'Mise à jour lancée')) { polls = 0; setTimeout(load, 3000); }
        }), btn('Copier l’adresse du programme', () => copy(ui.guideUrl(slug)))));
      rows = p.missing;
      showMissing();
      if (p.pending && polls < 20) { polls += 1; setTimeout(() => { if (summary.isConnected) load(); }, 4000); }
    };
    const showMine = async () => {
      mine.replaceChildren(muted('Recherche des programmes…'));
      try {
        const data = await request(`/api/epg/groups?slug=${encodeURIComponent(slug)}`);
        const draw = () => mine.replaceChildren(h('h2', { text: 'Programme des chaînes de mes groupes' }), data.channels.length ? h('div', { class: 'card list' }, data.channels.slice(0, 500).map((c) => line(c, `${c.group} : ${c.source_label}${c.guide_name ? `, ${c.guide_name}` : ''}`, draw)))
          : muted('Aucune chaîne dans tes groupes. Tu peux en créer dans l’onglet Ordre.'));
        draw();
      } catch (error) { mine.replaceChildren(h('p', { class: 'note bad', text: error.message })); }
    };
    load();
    if (groups().length) mine.replaceChildren(h('div', { class: 'row' }, btn('Voir le programme des chaînes de mes groupes', showMine)));
    return h('div', { class: 'stack' }, summary,
      h('div', { class: 'card list' }, check('group_epg_external', 'Mes guides en premier', 'Pour les chaînes de tes groupes, tes guides ajoutés passent avant celui du fournisseur.', true),
        h('a', { class: 'link-row', href: '#reglages/guides' }, h('span', { class: 'grow' }, h('strong', { text: 'Ajouter un guide TV' }), h('span', { class: 'muted small', text: 'Dans les réglages' })), icon('next'))),
      missing, mine);
  }

  return { orderView, optionsView, guideView, itemDialog };
};
