/* Xtream M3U Local — nouvelle interface (aucune dépendance externe).
   Même serveur et mêmes données que l'ancienne interface (index.html / app.js). Tous les écrans sont ici : seul le bouton
   « Revenir à l'ancienne interface » en sort. Compléments : nouvelle-playlist.js, nouvelle-personnes.js et nouvelle-reglages.js. */
'use strict';

(() => {
  const $ = (id) => document.getElementById(id);
  const PAGE = 100;
  const collator = new Intl.Collator('fr', { sensitivity: 'base', numeric: true });
  const ICONS = {
    tv: '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8"/>',
    phone: '<rect x="7" y="3" width="10" height="18" rx="2.5"/><path d="M11 18h2"/>',
    list: '<path d="M4 6h16M4 12h16M4 18h10"/>',
    dots: '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    up: '<path d="M6 14l6-6 6 6"/>',
    down: '<path d="M6 10l6 6 6-6"/>',
    top: '<path d="M6 5h12M6 16l6-6 6 6"/>',
    pen: '<path d="M4 20l1-4L16 5l3 3L8 19z"/>',
    search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
    next: '<path d="M9 6l6 6-6 6"/>',
    back: '<path d="M15 6l-6 6 6 6"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l8-8M16 7l3 3"/>',
    bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 21h4"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/>',
    guide: '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M4 10h16M8 3v4M16 3v4"/>',
    save: '<path d="M4 8h16v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM3 4h18v4H3zM10 12h4"/>',
    pulse: '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    drop: '<path d="M12 3c4 5 6 7.5 6 11a6 6 0 0 1-12 0c0-3.5 2-6 6-11z"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
  };
  const KINDS = {
    live: { prefix: '', fields: ['category_ids', 'included_stream_ids', 'excluded_stream_ids'], one: 'chaîne', many: 'chaînes', tab: 'Chaînes', find: 'Chercher une chaîne ou une catégorie' },
    vod: { prefix: 'vod:', fields: ['vod_category_ids', 'included_vod_ids', 'excluded_vod_ids'], one: 'film', many: 'films', tab: 'Films', find: 'Chercher un film ou une catégorie' },
    series: { prefix: 'series:', fields: ['series_category_ids', 'included_series_ids', 'excluded_series_ids'], one: 'série', many: 'séries', tab: 'Séries', find: 'Chercher une série ou une catégorie' },
  };

  const state = {
    status: null, accounts: null, account: null, profile: '1', profiles: [], sources: [],
    playlists: [], devices: [], people: [], reservations: {}, streams: null, offline: false,
    cat: {},            // {live|vod|series: {scope, cats, byCat, byId, items}}
    draft: null,        // playlist en cours de modification
    original: '',       // sa version enregistrée (JSON)
    slug: null,         // null = nouvelle playlist
    tab: 'live', group: '', query: '', open: '', limit: PAGE,
    preview: null,      // rendu calculé par le serveur (compteurs, groupes)
    connect: '', app: 'tivimate',
    covers: {},         // {playlist: [logos]}
    airing: null,       // programmes en cours, pour l'accueil
  };

  // --------------------------------------------------------------- outils
  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (key in node && typeof value !== 'string') node[key] = value;
      else node.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat(3)) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.innerHTML = ICONS[name];  // tracés constants ci-dessus, jamais de donnée extérieure
    return svg;
  }
  const btn = (text, onclick, kind = '', props = {}) => h('button', { type: 'button', class: `btn ${kind}`.trim(), text, onclick, ...props });
  const iconBtn = (name, label, onclick, props = {}) => h('button', { type: 'button', class: 'icon', 'aria-label': label, title: label, onclick, ...props }, icon(name));
  // Couleurs de la mire : chaque playlist, appareil ou chaîne sans logo garde toujours la sienne.
  function tint(text) {
    let n = 7;
    for (const ch of String(text)) n = (n * 31 + ch.codePointAt(0)) >>> 0;
    return `c${n % 7}`;
  }
  /** Pareil dans une liste, en évitant que deux voisins aient la même couleur. */
  function tintIn(keys, key) {
    const used = new Set();
    for (const k of keys) {
      let n = Number(tint(k).slice(1));
      if (used.size < 7) while (used.has(n)) n = (n + 1) % 7;
      used.add(n);
      if (k === key) return `c${n}`;
    }
    return tint(key);
  }
  const listTint = (p) => tintIn(state.playlists.map((x) => x.slug), p.slug || p.name);
  const tile = (name, seed) => h('span', { class: `tile ${tint(seed)}` }, icon(name));
  /** Logo d'une chaîne (ou affiche) ; ses initiales sur sa couleur tant que l'image manque. */
  function logo(name, url, kind = '') {
    const words = String(name).replace(/^[A-Z]{2,4}\s*[:|]\s*/, '').split(/[^\p{L}\p{N}+]+/u).filter(Boolean);
    const box = h('span', { class: `logo ${tint(name)} ${kind}`, 'aria-hidden': 'true', text: (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || '').slice(0, 2)).toUpperCase() });
    if (/^(https?:\/\/|\/logo\/)/.test(url || '')) {
      const img = h('img', { alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' });
      img.addEventListener('load', () => box.classList.add('has'));
      img.addEventListener('error', () => (name ? img : box).remove());
      img.src = url;
      box.append(img);
    }
    return box;
  }
  const nf = (n) => Number(n || 0).toLocaleString('fr-FR');
  const plural = (n, one, many) => `${nf(n)} ${n > 1 ? many : one}`;
  function debounce(fn, wait) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), wait); }; }
  function storage(key, value) {
    try {
      if (value === undefined) return localStorage.getItem(key) || '';
      if (value) localStorage.setItem(key, value); else localStorage.removeItem(key);
    } catch (_) { /* navigation privée */ }
    return '';
  }
  function duration(sec) {
    const hh = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60);
    return hh ? `${hh} h ${String(mm).padStart(2, '0')}` : mm ? `${mm} min` : 'quelques secondes';
  }
  const hhmm = (ts) => new Date(ts * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
  const longDate = (ts) => new Date(ts * 1000).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' });

  async function request(path, method = 'GET', body) {
    const options = { method, headers: { Accept: 'application/json', 'X-Requested-With': 'XtreamM3ULocal' }, credentials: 'same-origin' };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    let response;
    try { response = await fetch(path, options); } catch (_) { throw new Error('Serveur injoignable : vérifie que le conteneur est démarré.'); }
    let data = null;
    try { data = await response.json(); } catch (_) { /* réponse non JSON */ }
    if (!response.ok) throw new Error((data && data.error) || `Erreur HTTP ${response.status}`);
    return data;
  }
  function toast(message, bad = false) {
    const node = h('div', { class: `toast${bad ? ' bad' : ''}`, role: 'status', text: message });
    $('toasts').append(node);
    setTimeout(() => node.remove(), bad ? 6000 : 3000);
  }
  /** Lance une action du serveur ; l'erreur éventuelle est affichée. Retourne vrai si elle a réussi. */
  async function attempt(fn, done) {
    try { await fn(); if (done) toast(done); return true; } catch (error) { toast(error.message, true); return false; }
  }
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); } catch (_) {
      // Page en http:// : presse-papiers moderne indisponible. Dans une fenêtre ouverte, le champ doit y être placé.
      const area = h('textarea', { 'aria-hidden': 'true', readonly: true });
      area.value = text;
      ($('dialog').open ? $('dialog') : document.body).append(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (__) { /* refusé */ }
      area.remove();
      if (!ok) { toast(`Copie impossible ici. Adresse : ${text}`, true); return; }
    }
    toast('Copié');
  }

  // -------------------------------------------------------------- fenêtre
  /** Fenêtre unique. ``actions`` : [{text, kind, left, run}] ; run() qui retourne false garde la fenêtre ouverte. */
  let dialogDone = null;
  function openDialog(title, body, actions = []) {
    const dialog = $('dialog');
    if (dialog.open) closeDialog(null);
    $('dialog-title').textContent = title;
    $('dialog-body').replaceChildren(...[body].flat());
    $('dialog-foot').hidden = !actions.length;
    $('dialog-foot').replaceChildren(...actions.map((a) => h('button', {
      type: a.kind === 'main' ? 'submit' : 'button', class: `btn ${a.kind || ''}${a.left ? ' left' : ''}`, text: a.text,
      onclick: async (event) => {
        event.preventDefault();
        const result = a.run ? await a.run() : a.value;
        if (result !== false) closeDialog(result === undefined ? true : result);
      },
    })));
    dialog.showModal();
    // Petite question : on peut taper et valider tout de suite (le navigateur choisirait sinon la croix).
    const fields = $('dialog-body').querySelectorAll('input, select');
    if (fields.length && fields.length < 3) { fields[0].focus(); if (fields[0].select) fields[0].select(); }
    return new Promise((resolve) => { dialogDone = resolve; });
  }
  function closeDialog(value) {
    const done = dialogDone;
    dialogDone = null;
    if ($('dialog').open) $('dialog').close();
    if (done) done(value);
  }
  const confirmBox = (title, text, ok, bad = false) => openDialog(title, h('p', { text }),
    [{ text: 'Annuler', value: null }, { text: ok, kind: bad ? 'main bad-main' : 'main', run: () => true }]);
  async function askText(title, label, value, ok) {
    const input = h('input', { type: 'text', value, maxlength: '100' });
    return openDialog(title, h('label', { class: 'field' }, label, input),
      [{ text: 'Annuler', value: null }, { text: ok, kind: 'main', run: () => input.value.trim() || false }]);
  }

  // -------------------------------------------------------------- espaces
  const multi = () => state.sources.length > 1;
  const inSpace = (p) => !multi() || String(p.provider || '1') === state.profile;
  const spacePlaylists = () => state.playlists.filter(inSpace).sort((a, b) => collator.compare(a.name, b.name));
  const mixPartners = () => state.sources.filter((s) => s.mixable && s.id !== state.profile);
  const isMixed = (p) => multi() && Boolean(p.mix || !p.provider);
  const spaceQuery = () => (multi() ? `?profile=${encodeURIComponent(state.profile)}` : '');
  function spaceDevices() {
    if (state.profiles.length < 2) return state.devices;
    return state.devices.filter((d) => {
      const p = state.playlists.find((x) => x.slug === d.playlist);
      return p ? inSpace(p) : String(d.profile || '1') === state.profile;
    });
  }

  // ------------------------------------------------------------- adresses
  const hostName = () => (location.hostname.includes(':') && !location.hostname.startsWith('[') ? `[${location.hostname}]` : location.hostname);
  const lanBase = () => `http://${hostName()}:${(state.status && state.status.playlist_port) || 7777}`;
  const publicBases = () => ((state.status && state.status.public_addresses) || []).map((a) => a.url.replace(/\/$/, ''));
  const isExternal = (d) => d.links === 'external' || String(d.links || '').startsWith('https://');
  function deviceBase(d) {
    if (!isExternal(d)) return lanBase();
    return (publicBases().includes(d.links) ? d.links : publicBases()[0]) || lanBase();
  }
  function playlistUrl(slug) {
    const s = state.status || {};
    const base = s.public_base_url ? s.public_base_url.replace(/\/$/, '') : lanBase();
    return `${base}/p/${slug}.m3u${s.access_token ? `?token=${encodeURIComponent(s.access_token)}` : ''}`;
  }
  const guideUrl = (slug) => playlistUrl(slug).replace('.m3u', '.xml');
  function copyPlaylist(p) {
    if (state.status && state.status.token_required && !state.status.access_token) {
      toast('Un code est exigé : prends plutôt le lien dans Personnes, avec « Connecter » sur l’appareil', true);
      return;
    }
    copy(playlistUrl(p.slug));
  }

  // ------------------------------------------------------------ catalogue
  const NON_ASCII = /[^\x00-\x7f]/;
  const SMALL = {
    'ᴀ': 'A', 'ʙ': 'B', 'ᴄ': 'C', 'ᴅ': 'D', 'ᴇ': 'E', 'ꜰ': 'F', 'ɢ': 'G', 'ʜ': 'H', 'ɪ': 'I', 'ᴊ': 'J', 'ᴋ': 'K', 'ʟ': 'L', 'ᴍ': 'M',
    'ɴ': 'N', 'ᴏ': 'O', 'ᴘ': 'P', 'ǫ': 'Q', 'ʀ': 'R', 'ꜱ': 'S', 'ᴛ': 'T', 'ᴜ': 'U', 'ᴠ': 'V', 'ᴡ': 'W', 'ʏ': 'Y', 'ᴢ': 'Z', 'ᶦ': 'i',
  };
  const SMALL_RE = new RegExp(`[${Object.keys(SMALL).join('')}]`, 'g');
  /** « ᴿᴬᵂ », « ⁴ᴷ », « ꜰʜᴅ » → lettres ordinaires. */
  const plain = (text) => (NON_ASCII.test(text) ? text.replace(SMALL_RE, (c) => SMALL[c])
    .replace(/[\u02b0-\u02ff\u1d2c-\u1d6a\u1d78\u1d9b-\u1dbf\u2070-\u209f\u2c7c\u2c7d\u00b2\u00b3\u00b9]/g, (c) => c.normalize('NFKD')) : text);
  const norm = (text) => {
    const s = plain(String(text || ''));
    return (NON_ASCII.test(s) ? s.normalize('NFKD').replace(/[\u0300-\u036f]/g, '') : s).toLowerCase();
  };
  const squash = (text) => norm(text).split(/\s+/).filter(Boolean).join(' ');
  const tidy = (text) => plain(text).replace(/[◉●★☆▶►•♦♣✦▼▲☼⚽✟\ufe0f]+/g, ' ').replace(/\s+/g, ' ').trim();

  // Pays d'une catégorie, d'après son début (« FR| SPORT », « FRANCE HD », « BELGIQUE NL »…).
  const WORDS = [
    ['Malte', /^ma\W+malta/], ['Taïwan', /^tn\W+taiwan/], ['Bosnie', /^bh\W+bosnia|^bosni/], ['Monténégro', /^cg\W+montenegro/],
    ['France', /^(fr|fra|france|french)\b/], ['Belgique', /^(be|bel|belgi\w*)\b/], ['Suisse', /^(ch|suisse|swiss|switzerland)\b/],
    ['Canada', /^(ca|canada|quebec)\b/], ['Maroc', /^(ma|maroc|morocco)\b/], ['Algérie', /^(dz|algeri\w*)\b/], ['Tunisie', /^(tn|tunisi\w*)\b/],
    ['Monde arabe', /^(ar|arab\w*|osn|mbc|shahid|quran|egypt\w*|liban|lebanon|cartoon ar)\b/], ['Afrique', /^(af|afr|afri\w*)\b/],
    ['Royaume-Uni', /^(uk|gb|united kingdom|england)\b/], ['États-Unis', /^(us|usa)\b/], ['Espagne', /^(es|spain|espan\w*)\b/],
    ['Italie', /^(it|ital\w*)\b/], ['Allemagne', /^(de|german\w*|allemagne)\b/], ['Portugal', /^(pt|portugal)\b/], ['Pays-Bas', /^(nl|nether\w*|holland)\b/],
    ['Turquie', /^(tr|tur\w*)\b/], ['Pologne', /^(pl|pol\w*)\b/], ['Grèce', /^(gr|greece|grece)\b/], ['Suède', /^(se|sweden|suede)\b/],
    ['Norvège', /^(no|norway|norvege)\b/], ['Danemark', /^(dk|denmark|danemark)\b/], ['Finlande', /^(fi|finland\w*)\b/], ['Irlande', /^(ie|ireland)\b/],
    ['Autriche', /^(at|austria|autriche)\b/], ['Brésil', /^(br|brazil|bresil)\b/], ['Mexique', /^(mx|mexico|mexique)\b/], ['Australie', /^(au|australi\w*)\b/],
    ['Amérique latine', /^(la|latin\w*|argentin\w*)\b/], ['Israël', /^(il|israel)\b/], ['Roumanie', /^(ro|roman\w*|roumanie)\b/],
    ['Bulgarie', /^(bg|bulgari\w*)\b/], ['Albanie', /^(al|albani\w*)\b/], ['Russie', /^(ru|russi\w*)\b/], ['Inde', /^(in|india|inde)\b/],
    ['Tchéquie', /^(cz|czech)\b/], ['Hongrie', /^(hu|hungary)\b/], ['Croatie', /^(hr|croati\w*)\b/], ['Ex-Yougoslavie', /^(exyu|ex-yu)\b/],
    ['Serbie', /^(sr|rs|serbi\w*)\b/], ['4K et 8K', /^(4k|8k|uhd)\b/],
  ];
  const FIRST = ['France', 'Belgique', 'Suisse', 'Canada', 'Maroc', 'Algérie', 'Tunisie', 'Monde arabe', 'Afrique', '4K et 8K'];
  const OTHERS = 'Autres';
  function countryOf(name) {
    const text = norm(name).replace(/^[^a-z0-9]+/, '');
    const found = WORDS.find(([, re]) => re.test(text));
    return found ? found[0] : OTHERS;
  }
  /** Nom de catégorie sans le code pays déjà indiqué à gauche. */
  function shortName(name, group) {
    const text = tidy(name);
    if (group === OTHERS) return text || name;
    return text.replace(/^[\s|\[(]*[A-Za-z0-9]{2,4}\s*[|:\]]\s*/, '').replace(/^[|:\-\s]+|[|:\-\s]+$/g, '') || text || name;
  }

  const cache = (() => {
    let db = null;
    const open = () => {
      if (typeof indexedDB === 'undefined') return Promise.resolve(null);
      db = db || new Promise((resolve) => {
        try {
          const req = indexedDB.open('xtream-m3u-catalog-v2', 1);  // partagé avec l'ancienne interface
          req.onupgradeneeded = () => req.result.createObjectStore('catalogs');
          req.onsuccess = () => resolve(req.result);
          req.onerror = () => resolve(null);
        } catch (_) { resolve(null); }
      });
      return db;
    };
    const run = async (mode, fn) => {
      const base = await open();
      if (!base) return null;
      return new Promise((resolve) => {
        try {
          const req = fn(base.transaction('catalogs', mode).objectStore('catalogs'));
          req.onsuccess = () => resolve(req.result ?? null);
          req.onerror = () => resolve(null);
        } catch (_) { resolve(null); }
      });
    };
    return { get: (key) => run('readonly', (s) => s.get(key)), put: (key, value) => run('readwrite', (s) => s.put(value, key)) };
  })();

  const scopeOf = (p) => (multi() ? [state.profile, ...(p && isMixed(p) ? mixPartners().map((s) => s.id) : [])].sort().join(',') : '');

  const loading = {};
  /** Catalogue d'un type pour la playlist ouverte ; requêtes simultanées partagées. */
  function loadCatalog(kind, scope = scopeOf(state.draft), force = false) {
    const key = scope ? `${kind}|${scope}` : kind;
    const have = state.cat[kind];
    if (!force && have && have.scope === scope) return Promise.resolve(have);
    if (loading[key]) return loading[key];
    loading[key] = (async () => {
      const cached = force ? null : await cache.get(key);
      const headers = { Accept: 'application/json', 'X-Requested-With': 'XtreamM3ULocal' };
      if (cached && cached.etag) headers['If-None-Match'] = cached.etag;
      let response;
      try {
        response = await fetch(`/api/catalog?kind=${kind}${scope ? `&providers=${scope}` : ''}${force ? '&refresh=1' : ''}`, { headers, credentials: 'same-origin' });
      } catch (_) { throw new Error('Serveur injoignable : vérifie que le conteneur est démarré.'); }
      let data;
      if (response.status === 304 && cached) data = cached.catalog;
      else {
        try { data = await response.json(); } catch (_) { data = null; }
        if (!response.ok || !data) throw new Error((data && data.error) || `Erreur HTTP ${response.status}`);
        const etag = response.headers.get('ETag');
        if (etag) cache.put(key, { etag, catalog: data, savedAt: Date.now() });
      }
      state.cat[kind] = prepare(kind, data, scope);
      return state.cat[kind];
    })().finally(() => { delete loading[key]; });
    return loading[key];
  }
  function prepare(kind, data, scope) {
    const byCat = new Map(), byId = new Map();
    for (const c of data.channels) {
      byId.set(c.stream_id, c);
      for (const id of c.category_ids) {
        if (!byCat.has(id)) byCat.set(id, []);
        byCat.get(id).push(c);
      }
    }
    const cats = data.categories.filter((c) => c.count).map((c) => {
      const group = countryOf(c.name);
      return { id: c.category_id, name: c.name, group, label: shortName(c.name, group), count: c.count, provider: c.profile || '1', search: norm(c.name) };
    });
    return { kind, scope, cats, byCat, byId, items: data.channels, updated: data.updated_at };
  }

  // ------------------------------------------- sélection de la playlist
  // Mêmes règles que le serveur : catégories cochées ou visées par une règle, moins les exclusions, plus les ajouts.
  function ruleMatches(name, rule) {
    const n = squash(name), v = squash(rule.value);
    return rule.match === 'prefix' ? n.startsWith(v) : rule.match === 'exact' ? n === v : n.includes(v);
  }
  let selection = null;
  /** Vue de travail de la sélection du type ``kind`` (recalculée après chaque modification). */
  function sel(kind) {
    if (!selection) selection = {};
    if (!selection[kind]) {
      const [cats, inc, exc] = KINDS[kind].fields.map((f) => new Set(state.draft[f] || []));
      const rules = (state.draft.rules || []).filter((r) => r.kind === kind);
      const ruled = new Set(rules.length && state.cat[kind] ? state.cat[kind].cats.filter((c) => rules.some((r) => ruleMatches(c.name, r))).map((c) => c.id) : []);
      selection[kind] = { cats, inc, exc, ruled, on: (id) => cats.has(id) || ruled.has(id) };
    }
    return selection[kind];
  }
  function commit(kind) {
    const s = sel(kind);
    KINDS[kind].fields.forEach((f, i) => { state.draft[f] = [...[s.cats, s.inc, s.exc][i]]; });
    changed();
  }
  const itemOn = (s, c) => !s.exc.has(c.stream_id) && (s.inc.has(c.stream_id) || c.category_ids.some(s.on));
  function setItem(kind, c, on) {
    const s = sel(kind), id = c.stream_id, inCat = c.category_ids.some(s.on);
    s.inc.delete(id);
    s.exc.delete(id);
    if (on && !inCat) s.inc.add(id);
    if (!on && inCat) s.exc.add(id);
    commit(kind);
  }
  /** Cocher = toute la catégorie ; décocher = plus rien de cette catégorie (sauf ce qu'une autre catégorie cochée apporte). */
  function setCategory(kind, id, on) {
    const s = sel(kind);
    if (on) s.cats.add(id); else s.cats.delete(id);
    for (const c of (state.cat[kind] && state.cat[kind].byCat.get(id)) || []) {
      s.inc.delete(c.stream_id);
      if (on || !c.category_ids.some(s.on)) s.exc.delete(c.stream_id);
    }
    commit(kind);
  }
  function kept(kind, id) {
    const s = sel(kind);
    if (!s.on(id) && !s.inc.size) return 0;
    let n = 0;
    for (const c of state.cat[kind].byCat.get(id) || []) if (itemOn(s, c)) n += 1;
    return n;
  }

  const isDirty = () => Boolean(state.draft) && JSON.stringify(state.draft) !== state.original;
  function changed() {
    selection = null;
    state.preview = null;
    $('savebar').hidden = !isDirty();
    refreshPreview();
  }
  let previewTicket = 0;
  const refreshPreview = debounce(async () => {
    if (!state.draft) return;
    const ticket = ++previewTicket;
    const shape = (p) => JSON.stringify(((p && p.groups) || []).map((g) => [g.id, g.name, g.total]));
    const before = state.preview && shape(state.preview);
    try {
      const data = await request('/api/playlists/preview', 'POST', payload());
      if (ticket !== previewTicket || !state.draft) return;
      state.preview = data;
    } catch (error) {
      if (ticket !== previewTicket || !state.draft) return;
      state.preview = { error: error.message, counts: {}, groups: [] };
    }
    if (route().view === 'playlist') { renderPane(); if (state.tab === 'order' && shape(state.preview) !== before) renderEditorBody(); }
  }, 350);

  function payload() {
    const data = { ...state.draft };
    for (const kind of Object.keys(KINDS)) {
      const cat = state.cat[kind];
      if (!cat) continue;
      const s = sel(kind), field = KINDS[kind].fields[2];
      // Exclusions devenues inutiles (catégorie décochée) : oubliées, comme dans l'ancienne interface.
      data[field] = (data[field] || []).filter((id) => { const c = cat.byId.get(id); return !c || c.category_ids.some(s.on); });
    }
    return data;
  }

  function slugFor(name) {
    const base = norm(name).replace(/[^a-z0-9_-]+/g, '-').replace(/^[-_]+|-+$/g, '').slice(0, 55) || 'playlist';
    const taken = new Set(state.playlists.map((p) => p.slug));
    let slug = base;
    for (let i = 2; taken.has(slug); i += 1) slug = `${base}-${i}`;
    return slug;
  }

  async function saveDraft() {
    if (!state.draft) return false;
    if (!state.draft.name.trim()) { toast('Donne un nom à la playlist', true); return false; }
    $('save-ok').disabled = true;
    try {
      const creating = state.slug === null;
      const saved = creating ? await request('/api/playlists', 'POST', { ...payload(), slug: slugFor(state.draft.name) })
        : await request(`/api/playlists/${encodeURIComponent(state.slug)}`, 'PUT', payload());
      state.playlists = await request('/api/playlists');
      setDraft(state.playlists.find((p) => p.slug === saved.slug) || saved);
      toast(`« ${saved.name} » est enregistrée`);
      state.airing = null;
      loadCovers();
      if (creating) history.replaceState(null, '', `#playlist/${saved.slug}`);
      render();
      return true;
    } catch (error) { toast(error.message, true); return false; } finally { $('save-ok').disabled = false; }
  }
  function setDraft(p) {
    state.slug = p && p.slug ? p.slug : null;
    state.draft = p ? structuredClone(p) : null;
    state.original = state.draft ? JSON.stringify(state.draft) : '';
    selection = null;
    state.preview = null;
    $('savebar').hidden = true;
    if (state.draft) refreshPreview();
  }
  const emptyPlaylist = (name) => ({ name, provider: multi() ? state.profile : '', live_format: 'ts', catchup: true, hq_logos: true,
    group_epg_external: true, uhd: 'backup', category_ids: [], included_stream_ids: [], excluded_stream_ids: [], rules: [] });

  /** Avant de quitter une playlist modifiée. Retourne vrai si on peut partir. */
  async function mayLeave() {
    if (!isDirty()) return true;
    const answer = await openDialog('Enregistrer tes modifications ?', h('p', { text: `« ${state.draft.name} » a été modifiée.` }), [
      { text: 'Ne pas enregistrer', left: true, value: 'drop' }, { text: 'Rester ici', value: null }, { text: 'Enregistrer', kind: 'main', value: 'save' }]);
    if (answer === 'save') return saveDraft();
    if (answer !== 'drop') return false;
    setDraft(null);
    return true;
  }

  // ------------------------------------------------------------- données
  async function loadBase() {
    if (foyer) await foyer.load();
    const [status, playlists, devices, people] = await Promise.allSettled([request('/api/status'), request('/api/playlists'), request('/api/devices'), request('/api/people')]);
    if (status.status === 'fulfilled') {
      // Le nombre de connexions ne vient qu'avec loadAccounts : gardé jusque-là.
      state.status = { connections: (state.status || {}).connections, ...status.value };
      state.sources = state.status.sources || [];
      state.profiles = state.status.profiles || [];
      const wanted = storage('xtream-m3u-profile');
      state.profile = state.profiles.some((p) => p.id === wanted) ? wanted : '1';
    }
    state.offline = status.status !== 'fulfilled';
    if (playlists.status === 'fulfilled') state.playlists = playlists.value;
    if (devices.status === 'fulfilled') state.devices = devices.value.devices;
    if (people.status === 'fulfilled') { state.people = people.value.people; state.reservations = people.value.reservations; }
    for (const result of [playlists, devices, people]) if (result.status === 'rejected' && !state.offline) toast(result.reason.message, true);
    showSpaces();
    $('space-select').replaceChildren(...state.profiles.map((p) => h('option', { value: p.id, text: p.name, selected: p.id === state.profile })));
  }
  /** « Personnes » montre tout le monde : le choix de l'espace n'y sert à rien. */
  function showSpaces() { $('space').hidden = Boolean(foyer) || state.profiles.length < 2 || VIEWS[route().view] === 'personnes'; }
  async function loadAccounts() {
    try {
      const status = await request('/api/status?account=1');
      state.status = status;
      state.account = status.account;
      state.accounts = status.providers || [{ index: 1, name: (state.sources[0] || {}).name || 'Mon abonnement', account: status.account }];
    } catch (_) { state.accounts = []; }
  }
  const accountOf = (id) => ((state.accounts || []).find((a) => String(a.index) === String(id)) || {}).account;
  async function reloadDevices() {
    await loadBase();
    render();
  }

  let streamTimer = null;
  async function pollStreams() {
    clearTimeout(streamTimer);
    if (!document.hidden && ['accueil', 'personnes', 'personne'].includes(route().view)) {
      let next = null;
      try { next = await request('/api/streams'); state.offline = false; } catch (_) { state.offline = true; }
      state.streams = next;
      // Ne pas redessiner sous les doigts : seules les zones « en direct » sont mises à jour.
      if (route().view === 'accueil' && $('home-title')) {
        renderHomeStatus(); renderNow();
        document.querySelector('.veille-bar')?.refresh?.(next?.watch);
      }
      if (foyer) foyer.live();
      else if (VIEWS[route().view] === 'personnes') people.refresh();
      for (const d of state.devices) { const node = $(`dev-state-${d.id}`); if (node) showDeviceState(node, d); }
    }
    streamTimer = setTimeout(pollStreams, 5000);
  }
  /** Lectures en cours (un flux HLS sans demande depuis 20 s est fini). */
  const playing = () => ((state.streams && state.streams.streams) || []).filter((s) => !(s.kind === 'hls' && s.idle > 20));
  const usesAccount = (s) => !multi() || String(s.provider) === state.profile;
  const visibleHere = (s) => usesAccount(s) || String(s.consumer_profile || s.profile) === state.profile
    || (s.consumer_profiles || []).includes(state.profile);
  const playingHere = () => playing().filter(visibleHere);
  function streamsOf(d) {
    return playing().filter((s) => {
      if (Array.isArray(s.device_ids) && s.device_ids.length) return s.device_ids.includes(d.id);
      return s.device_id ? s.device_id === d.id : s.device === d.name;
    });
  }
  function showDeviceState(node, d) {
    node.textContent = deviceState(d);
    node.className = d.paused || d.schedule_blocked ? 'off' : streamsOf(d).length ? 'live' : '';
  }
  function deviceState(d) {
    if (d.paused) return 'En pause';
    if (d.schedule_blocked) return `Hors horaire autorisé (${d.schedule_start} à ${d.schedule_end})`;
    const live = streamsOf(d);
    if (live.length) return `Regarde ${live[live.length - 1].channel || live[live.length - 1].label}`;
    if (!d.last_seen) return 'Pas vu depuis le démarrage du serveur';
    const day = new Date(d.last_seen * 1000), today = new Date();
    const same = day.toDateString() === today.toDateString();
    return `Vu ${same ? 'aujourd’hui' : `le ${day.toLocaleDateString('fr-FR', { day: 'numeric', month: 'long' })}`} à ${hhmm(d.last_seen)}`;
  }

  // -------------------------------------------------------------- écrans
  const VIEWS = { accueil: 'accueil', playlists: 'playlists', playlist: 'playlists', personnes: 'personnes', personne: 'personnes', programme: 'accueil', reglages: 'reglages' };
  function route() {
    let text = location.hash.slice(1);
    try { text = decodeURIComponent(text); } catch (_) { /* adresse abîmée : prise telle quelle */ }
    const [first, ...rest] = text.split('/');
    const view = first === 'appareils' ? 'personnes' : first;   // ancien favori : les appareils sont chez les personnes
    return { view: VIEWS[view] ? view : 'accueil', arg: rest.join('/') };
  }
  function page(narrow, ...nodes) {
    $('main').className = narrow ? 'narrow' : '';
    $('main').replaceChildren(...nodes.flat().filter(Boolean));
  }
  function render() {
    const { view, arg } = route();
    document.querySelectorAll('[data-nav]').forEach((a) => {
      if (a.dataset.nav === VIEWS[view]) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    showSpaces();
    if (foyer && foyer.render(view, arg)) return;
    ({ accueil: renderHome, playlists: renderPlaylists, playlist: () => renderEditor(arg), personnes: people.render, personne: () => people.renderOne(arg), programme: () => renderGuide(arg), reglages: () => renderSettings(arg) })[view]();
  }
  /** Petite apparition, seulement en changeant d'écran (jamais quand un écran se met à jour). */
  function enter() {
    $('main').classList.remove('enter');
    requestAnimationFrame(() => $('main').classList.add('enter'));
  }
  let current = location.hash;
  async function onRoute() {
    if (location.hash === current) return;
    const target = location.hash;
    if (isDirty() && !(route().view === 'playlist' && route().arg === (state.slug || 'nouvelle'))) {
      history.replaceState(null, '', current || '#accueil');
      if (!(await mayLeave())) return;
      history.replaceState(null, '', target);
    }
    current = location.hash;
    if (route().view !== 'playlist') setDraft(null);
    state.query = '';
    state.open = '';
    render();
    enter();
    window.scrollTo(0, 0);
    $('main').focus({ preventScroll: true });
    pollStreams();
  }

  // Accueil
  function occupancy() {
    const sample = state.streams?.occupancy?.[state.profile];
    const a = accountOf(state.profile);
    const stale = state.offline || !sample || sample.stale || sample.used == null || !sample.checked_at
      || Date.now() / 1000 - sample.checked_at > 100;
    const max = Number(sample?.capacity ?? a?.max_connections) || 0;
    const local = playing().filter(usesAccount).length;
    return { sample, stale, max, local, gap: stale ? 0 : sample.gap || 0 };
  }
  // La durée de la session inclut aussi les rechargements de la liste sans vidéo.
  const hlsUnconfirmed = (s) => s.kind === 'hls' && s.playback?.version > 0
    && !s.playback.pending && (s.playback.segment_waiting || !s.playback.segment_at);
  function health() {
    if (state.offline) return ['Le serveur ne répond pas', 'Vérifie que le conteneur est démarré. Nouvel essai toutes les 5 secondes.'];
    const s = state.status || {};
    const a = accountOf(state.profile);
    if (state.accounts === null) return ['Bonjour', 'Vérification de l’abonnement…'];
    if (!a) return ['Abonnement injoignable', 'Le fournisseur n’a pas répondu. Tes playlists enregistrées restent disponibles.'];
    const now = Date.now() / 1000;
    if (a.status && a.status !== 'Active') return ['Abonnement inactif', `Le fournisseur indique : ${a.status}.`];
    if (a.exp_date && a.exp_date < now) return ['Ton abonnement a expiré', `Il s’est terminé le ${longDate(a.exp_date)} : les chaînes ne se lanceront plus.`];
    const { gap, stale, sample } = occupancy();
    const parts = [a.exp_date ? `Abonnement valable jusqu’au ${longDate(a.exp_date)}.` : 'Abonnement actif.'];
    if (a.exp_date && a.exp_date - now < 14 * 86400) return ['Ton abonnement expire bientôt', parts.join(' ')];
    if (s.catalog_error && !s.catalog_updated_at) return ['Chaînes indisponibles', s.catalog_error];
    const active = playingHere();
    const remote = active.filter((r) => !usesAccount(r)).length;
    if (remote) parts.push(`${plural(remote, 'écran', 'écrans')} sur un autre abonnement.`);
    if (active.some((r) => r.playback?.pending && (r.playback.attempts || r.playback.version))) return ['Reprise en cours', parts.join(' ')];
    if (active.some((r) => r.playback && !r.playback.version)) return ['Connexion en cours', parts.join(' ')];
    if (active.some(hlsUnconfirmed)) return ['Lecture non confirmée', 'La liste HLS a été reçue. Consulte le dernier envoi vidéo sur la fiche du lecteur.'];
    if (active.some((r) => r.playback?.av_verified && (r.switches || r.resumes))) return ['Direct repris', parts.join(' ')];
    if (active.some((r) => r.playback?.version > 1 || r.switches)) return ['Sur une autre source', parts.join(' ')];
    if (active.some((r) => r.playback && r.resumes)) return ['Flux reçu', parts.join(' ')];
    if (stale && sample) return ['Compteur à vérifier', parts.join(' ')];
    if (gap) return ['Écart de connexions', parts.join(' ')];
    if (!active.length && lastIncident()) return ['Dernier incident', parts.join(' ')];
    return ['Tout fonctionne', parts.join(' ')];
  }
  function renderHomeStatus() {
    const [title, text] = health();
    const calm = ['Tout fonctionne', 'Bonjour', 'Connexion en cours', 'Sur une autre source', 'Flux reçu', 'Direct repris', 'Dernier incident'].includes(title);
    $('home-hero').classList.toggle('alarm', !calm);
    if ($('home-title').textContent !== title) $('home-title').textContent = title;
    if ($('home-text').textContent !== text) $('home-text').textContent = text;
  }
  const streamAction = (path, done) => async (event) => {
    event.target.disabled = true;
    await attempt(async () => {
      const result = await request(path, 'POST');
      if (result && result.has_backups === false) toast('Cette chaîne n’a pas d’autre version : la TV va réessayer la même', true);
      else toast(done);
    });
    pollStreams();
  };
  const lastIncident = () => (state.streams?.recent || []).find(visibleHere);
  const accountName = (id) => !id ? '' : state.sources.find((a) => String(a.id) === String(id))?.name || `Abonnement ${id}`;
  const sourceLine = (id, name) => [accountName(id), name].filter(Boolean).join(' · ');
  /** Le serveur voit les données reçues. Seul le lecteur sait si une image s'affiche. */
  function playbackPanel(s) {
    const p = s.playback, hls = s.kind === 'hls';
    const recovering = p.pending && (p.version || p.attempts);
    const changed = s.switches || s.resumes;
    const blocked = !hls && s.delivery_wait >= 4;
    const waiting = !hls && (s.idle >= 4 || blocked || s.no_backup);
    const analysis = p.analysis;
    const unconfirmed = hlsUnconfirmed(s);
    const fresh = analysis?.state === 'actif' && Date.now() / 1000 - analysis.last < 18;
    const decoded = fresh && analysis.av;
    const both = decoded && analysis.fixed && analysis.quiet;
    const combined = ['av-freeze', 'av-repeat'].includes(p.reason);
    const verified = p.version && !p.pending && !unconfirmed && !waiting && !both && !s.no_backup && (decoded || (p.av_verified && !hls));
    const videoTime = hls && p.version && !p.pending && (p.segment_at
      ? 'Dernier envoi vidéo détecté à ' + new Date(p.segment_at * 1000).toLocaleTimeString('fr-FR')
      : 'Aucun envoi vidéo détecté sur cette source.');
    const status = recovering ? 'Reprise en cours…' : !p.version ? 'Connexion en cours…'
      : combined && s.no_backup ? 'Image fixe et silence · aucun secours autorisé disponible'
      : unconfirmed ? videoTime
      : both ? 'Image fixe et silence en cours · vérification'
      : verified && decoded ? (changed ? 'Reprise confirmée · image et son décodés' : 'Image et son décodés')
      : hls && p.segment_at ? 'Fragments HLS transmis · image et son à vérifier'
      : hls ? 'Liste HLS reçue · lecture non vérifiée'
      : blocked ? 'Envoi au lecteur en attente depuis ' + s.delivery_wait + ' s · Vérifier la pause ou le réseau de la TV'
      : s.no_backup ? 'Vidéo répétée · aucun autre secours autorisé disponible'
      : waiting ? 'Aucune donnée transmise depuis ' + s.idle + ' s'
      : verified ? (changed ? 'Direct repris · audio et vidéo reçus' : 'Audio et vidéo reçus')
      : changed ? 'Flux reçu · reprise à vérifier' : 'Flux reçu';
    const current = sourceLine(p.provider, p.source);
    const target = sourceLine(p.target_provider, p.target);
    return h('div', { class: `small playback${verified ? ' verified' : recovering ? ' waiting' : ''}`, role: 'status' },
      h('strong', { text: status }),
      videoTime && status !== videoTime ? h('span', { text: videoTime }) : null,
      unconfirmed ? h('span', { text: (p.segment_waiting ? 'Le lecteur a redemandé la liste HLS.' : 'Liste HLS reçue.')
        + ' Seul le lecteur peut confirmer si l’image défile ou si la TV est en pause.' }) : null,
      p.watch ? h('span', { text: 'Surveillance silencieuse · priorité aux TV' }) : null,
      analysis && !unconfirmed ? h('span', {text: [
        analysis.state !== 'actif' ? 'Analyse · ' + analysis.state : '',
        analysis.fixed ? 'Image fixe possible' : analysis.stills ? 'Images fixes · ' + analysis.stills : '',
        analysis.quiet ? 'Passage silencieux' : analysis.silences ? 'Silences · ' + analysis.silences : '',
        fresh && analysis.drift_ms != null ? (analysis.drift ? 'Dérive durable' : 'Évolution A/V') + ' · ' + analysis.drift_ms + ' ms' : ''
      ].filter(Boolean).join('  ·  ')}) : null,
      current ? h('span', { text: (recovering ? 'Dernier flux · ' : p.version > 1 ? 'Secours · ' : '') + current }) : null,
      recovering && target ? h('span', { text: `Essai · ${target}` }) : null,
      p.previous && !recovering ? h('span', { text: `Avant · ${sourceLine(p.previous_provider, p.previous)}` }) : null,
      h('span', { text: playbackText(s, false, true) }));
  }
  function playbackText(s, history = false, compact = false) {
    const p = s.playback;
    if (!p) return s.switches ? plural(s.switches, 'changement signalé', 'changements signalés') : '';
    const hls = s.kind === 'hls';
    const details = [];
    if (!compact && !p.version) details.push(history ? (hls ? 'Aucune liste HLS reçue' : 'Aucune donnée reçue') : 'Connexion en cours…');
    if (p.total === 1) details.push('Aucune autre version prévue');
    else if (p.version) details.push(`${hls ? 'Liste HLS' : 'Version'} ${p.version} sur ${p.total}`);
    if (!compact && p.provider) details.push(sourceLine(p.provider, p.source));
    if (!compact && p.previous) details.push(`Avant · ${sourceLine(p.previous_provider, p.previous)}`);
    if (s.switches) {
      const what = hls ? plural(s.switches, 'changement de liste HLS', 'changements de liste HLS')
        : plural(s.switches, 'changement de flux', 'changements de flux');
      details.push(p.changed_at ? `${what} · dernier à ${hhmm(p.changed_at)}` : what);
    }
    if (s.resumes && (history || !s.switches)) details.push(plural(s.resumes, 'reprise du direct', 'reprises du direct'));
    if (p.attempts && (history || !s.switches)) details.push(plural(p.attempts, 'essai de secours', 'essais de secours'));
    const cause = { 'no-audio': 'Son absent', 'audio-shift': 'Son décalé', 'no-video': 'Image absente',
      'audio-gaps': 'Coupures audio répétées',
      'video-gaps': 'Coupures vidéo répétées',
      'av-freeze': 'Image fixe et silence simultanés pendant au moins 5 s',
      'av-repeat': 'Deux gels avec silence en 30 s',
      'video-loop': 'Séquence vidéo en boucle', 'video-slate': 'Image fixe envoyée en accéléré',
      pts: 'Image figée', null: 'Paquets vides', 'low-bitrate': 'Débit insuffisant', slow: 'Débit en baisse',
      ended: 'Fin du flux reçu', failed: 'Erreur de lecture', stalled: 'Flux sans réponse',
      busy: 'Abonnement occupé', full: 'Plus de place', manual: 'Changement demandé à la main',
      'seg-loop': 'Vidéo répétée', 'seg-fail': 'Fragments manquants', 'hls-stuck': 'Liste HLS figée' }[p.reason];
    if (cause) details.push(`Motif · ${cause}`);
    if (p.av_verified && p.resumed_at && !p.pending && !compact) details.push(`Audio et vidéo reçus à ${hhmm(p.resumed_at)}`);
    if (history && hls && p.version) details.push(p.segment_at ? 'Fragments transmis · lecture à vérifier' : 'Lecture des segments non vérifiée');
    if (history && p.pending && p.version && !p.reconnect) details.push('Dernier essai sans reprise confirmée');
    if (p.reconnect) details.push('Reconnexion du lecteur nécessaire');
    return details.join(' · ');
  }
  let nowKey = '';
  /** Les connexions de l'abonnement, comme de petits écrans : allumés avec leur chaîne, ou éteints et libres. */
  function renderNow(force = false) {
    const list = playingHere();
    const { sample, stale, max, local, gap } = occupancy();
    const free = stale ? 0 : Math.max(0, max - Math.max(sample.used, local + gap));
    const clock = sample?.checked_at ? new Date(sample.checked_at * 1000).toLocaleTimeString('fr-FR') : '';
    const count = stale ? 'Compteur indisponible' + (sample?.status >= 400 ? ' · HTTP ' + sample.status : '') : `Fournisseur ${sample.used}/${max || '?'}`;
    const lines = [state.offline ? 'Serveur hors ligne' : `Serveur · ${plural(local, 'lecture', 'lectures')}`, count,
      clock ? (stale ? 'Dernier relevé valide à ' : 'Relevé à ') + clock : 'En attente du relevé'];
    $('home-counter').textContent = lines.join('  ·  ');
    const seats = state.people.filter((p) => p.reserved.includes(state.profile));
    const recent = lastIncident();
    const key = JSON.stringify([list.map((s) => [s.id, s.channel || s.label, s.device, Math.floor(s.seconds / 60), s.switches, s.resumes, s.playback]), free, gap, sample?.local, stale, seats, recent]);
    if (!force && key === nowKey) return;
    nowKey = key;
    // Connexion donnée à une personne qui ne regarde rien : on dit à qui elle est gardée.
    const watching = new Set(list.flatMap((s) => (Array.isArray(s.device_ids) && s.device_ids.length ? s.device_ids : [s.device_id])));
    const waiting = seats.length <= max ? seats.filter((x) => !x.devices.some((id) => watching.has(id))).map((x) => x.name) : [];
    const off = (title, text) => h('div', { class: 'screen off' }, icon('tv'), h('div', {}, h('strong', { text: title }), h('span', { class: 'small', text })));
    const idle = free > 4 ? [off(`${nf(free)} connexions libres`, 'Pour tes autres écrans')]
      : Array.from({ length: free }, (_, i) => (waiting[i] ? off(waiting[i], 'Connexion libre')
        : off(seats.length && seats.length <= max ? 'Secours' : 'Écran libre',
          multi() ? `Connexion disponible sur ${accountName(state.profile)}` : 'Personne ne regarde')));
    $('home-now').replaceChildren(...list.map((s) => h('section', { class: 'screen on' }, h('div', { class: 'screen-top' }, logo(s.channel || s.label || '', s.logo, 'big'),
      h('div', { class: 'grow' },
        h('p', { class: 'onair small', text: (Array.isArray(s.devices) && s.devices.length ? s.devices.join(', ') : s.device) || `Appareil ${s.client}` }),
        h('h3', { text: s.channel || s.label || s.item_id }),
        h('p', { class: 'small', text: [s.kind === 'hls' ? 'HLS' : s.kind === 'live' ? 'MPEG-TS' : '', `Depuis ${duration(s.seconds)}`].filter(Boolean).join(' · ') }))),
      s.playback ? playbackPanel(s) : null,
      h('div', { class: 'row' },
        s.kind === 'live' || s.kind === 'hls' ? btn('Changer de flux', streamAction(`/api/streams/${s.id}/switch`, 'Changement demandé. Le lecteur doit se reconnecter.')) : null,
        btn('Arrêter', streamAction(`/api/streams/${s.id}/stop`, 'Lecture arrêtée'), 'main')))),
    ...(gap ? [off(plural(gap, 'connexion non identifiée', 'connexions non identifiées'),
      `Au relevé, ${plural(sample.local, 'lecture locale', 'lectures locales')}. Un écart peut être temporaire.`)] : []), ...idle);
    $('home-now').hidden = !$('home-now').children.length;
    const notice = $('home-incident');
    notice.hidden = !recent;
    if (recent) notice.replaceChildren(
      h('strong', { text: `Lecture terminée à ${hhmm(recent.started_at + recent.seconds)} · ${recent.label}` }),
      h('span', { text: [recent.device, playbackText(recent, true)].filter(Boolean).join(' · ') }),
      h('a', { href: '#reglages/historique', text: 'Voir l’historique' }));
  }
  /** « À la télé en ce moment » : les premières chaînes d'une playlist dont le programme est connu. */
  async function loadAiring() {
    const lists = spacePlaylists();
    const slug = (lists.find((p) => p.slug === storage('xtream-m3u-guide')) || lists[0] || {}).slug;
    if (!slug || !(state.status || {}).epg_enabled) return;
    if (!state.airing || state.airing.slug !== slug || Date.now() - state.airing.time > 120000) {
      try { state.airing = { ...(await request(`/api/now?slug=${slug}&airing=12`)), slug, time: Date.now() }; } catch (_) { return; }
    }
    const box = $('home-airing'), { at, channels } = state.airing;
    if (!box || state.airing.slug !== slug || !channels.length) return;
    box.replaceChildren(h('div', { class: 'sec-head' }, h('h2', { text: 'À la télé en ce moment' }), h('a', { class: 'btn text', href: `#programme/${slug}`, text: 'Tout voir', 'aria-label': 'Voir tout le programme' })),
      h('ul', { class: 'shelf', tabindex: '0', 'aria-label': 'Émissions en cours' }, channels.map((c) => h('li', { class: 'air' }, logo(c.name, c.logo, 'wide'),
        h('span', { class: 'small muted', text: tidy(c.name) || c.name }), h('strong', { text: c.now.title }),
        h('progress', { max: '100', value: String(progress(c.now, at)), 'aria-hidden': 'true' }), h('span', { class: 'small muted', text: `Jusqu’à ${hhmm(c.now.stop)}` })))));
    box.hidden = false;
  }
  const progress = (p, at) => Math.round(100 * Math.min(1, Math.max(0, (at - p.start) / Math.max(1, p.stop - p.start))));
  function renderHome() {
    const lists = spacePlaylists(), devices = spaceDevices();
    page(false,
      h('section', { class: 'hero', id: 'home-hero' }, h('div', { class: 'hero-top' }, h('div', {}, h('h1', { id: 'home-title' }), h('p', { id: 'home-text' }))),
        h('div', { class: 'counter-row' }, h('span', { id: 'home-counter' }),
          btn('Journal de lecture', () => window.lectureJournal({ h, btn, openDialog, request, toast, profile: state.profile, name: accountName(state.profile) }))),
        h('div', { class: 'screens', id: 'home-now', hidden: true }),
        h('div', { class: 'small playback', id: 'home-incident', hidden: true })),
      window.veilleBar?.({h, btn, state, request, openDialog, toast}),
      h('section', { class: 'sec', id: 'home-airing', hidden: true }),
      h('section', { class: 'sec' }, h('div', { class: 'sec-head' }, h('h2', { text: 'Mes playlists' }), btn('Nouvelle playlist', newPlaylist, 'text')), playlistCards(lists)),
      h('section', { class: 'sec' }, h('div', { class: 'sec-head' }, h('h2', { text: 'Mes appareils' }), btn('Ajouter un appareil', addDevice, 'text')),
        devices.length ? h('div', { class: 'tiles' }, devices.map((d) => deviceRow(d))) : h('div', { class: 'card' }, h('p', { class: 'empty', text: 'Aucun appareil. Ajoute ta TV pour obtenir ses codes.' }))));
    renderHomeStatus();
    renderNow(true);
    loadAiring();
  }

  // Playlists
  function contentOf(p) {
    const n = Object.values(KINDS).map((k) => (p[k.fields[0]] || []).length + (p.rules || []).filter((r) => KINDS[r.kind] === k).length);
    const parts = [];
    const cats = n.reduce((a, b) => a + b, 0);
    if (cats) parts.push(plural(cats, 'catégorie', 'catégories'));
    const added = Object.values(KINDS).reduce((a, k) => a + (p[k.fields[1]] || []).length, 0);
    if (added) parts.push(plural(added, 'ajout à l’unité', 'ajouts à l’unité'));
    return parts.join(' et ') || 'Vide pour le moment';
  }
  const coverLogos = (slug) => (state.covers[slug] || []).map((url) => logo('', url));
  async function loadCovers() {
    try { state.covers = await request('/api/covers'); } catch (_) { return; }
    document.querySelectorAll('[data-cover]').forEach((node) => node.replaceChildren(...coverLogos(node.dataset.cover)));
  }
  function playlistCard(p) {
    const users = state.devices.filter((d) => d.playlist === p.slug).map((d) => d.name);
    return h('article', { class: `pl ${listTint(p)}` },
      h('a', { class: 'cover', href: `#playlist/${p.slug}` }, h('strong', { text: p.name }), h('span', { class: 'logos', 'data-cover': p.slug, 'aria-hidden': 'true' }, coverLogos(p.slug))),
      h('div', { class: 'pl-body' }, h('p', { text: contentOf(p) }), h('p', { class: 'muted small', text: users.length ? `Sur ${users.join(', ')}` : 'Sur aucun appareil pour l’instant' }),
        h('div', { class: 'row' }, h('a', { class: 'btn', href: `#playlist/${p.slug}`, text: 'Modifier', 'aria-label': `Modifier ${p.name}` }),
          btn('Copier le lien', () => copyPlaylist(p), 'text', { 'aria-label': `Copier le lien de ${p.name}` }))));
  }
  const playlistCards = (lists) => (lists.length ? h('div', { class: 'tiles' }, lists.map(playlistCard))
    : h('div', { class: 'card' }, h('p', { class: 'empty', text: 'Aucune playlist. Crée la première pour choisir tes chaînes.' })));
  function renderPlaylists() {
    const lists = spacePlaylists();
    page(false, h('div', { class: 'head' }, h('h1', { text: 'Playlists' }), btn('Nouvelle playlist', newPlaylist, 'main')), playlistCards(lists));
  }
  async function newPlaylist() {
    const name = await askText('Nouvelle playlist', 'Nom', lists0() ? 'Salon' : '', 'Continuer');
    if (!name) return;
    setDraft(emptyPlaylist(name));
    state.original = '';  // rien n'est encore enregistré
    $('savebar').hidden = false;
    state.tab = 'live';
    state.group = '';
    if (location.hash !== '#playlist/nouvelle') { current = '#playlist/nouvelle'; location.hash = current; }
    render();
    window.scrollTo(0, 0);
  }
  const lists0 = () => !state.playlists.some((p) => p.slug === 'salon');

  // Éditeur
  const TABS = [['live', 'Chaînes'], ['vod', 'Films'], ['series', 'Séries'], ['order', 'Ordre'], ['options', 'Options'], ['guide', 'Programme']];
  function renderEditor(slug) {
    if (slug === 'nouvelle' ? !state.draft || state.slug !== null : state.slug !== slug || !state.draft) {
      const p = state.playlists.find((x) => x.slug === slug);
      if (!p) { page(true, h('h1', { text: 'Playlist introuvable' }), h('a', { class: 'btn', href: '#playlists', text: 'Voir mes playlists' })); return; }
      if (!inSpace(p) && state.profiles.some((x) => x.id === String(p.provider || '1'))) { storage('xtream-m3u-profile', String(p.provider || '1')); location.reload(); return; }
      setDraft(p);
      state.tab = 'live';
      state.group = '';
    }
    page(false,
      h('div', { class: `head pl-head ${listTint(state.draft)}` }, h('h1', { id: 'pl-name', text: state.draft.name }),
        h('div', { class: 'row' }, btn('Voir comme sur la TV', showTv), iconBtn('dots', 'Renommer, dupliquer ou supprimer', playlistMenu))),
      h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Parties de la playlist' }, TABS.map(([id, label]) => h('button', {
        type: 'button', role: 'tab', id: `tab-${id}`, 'aria-selected': String(id === state.tab), 'aria-controls': 'ed-body', tabindex: id === state.tab ? '0' : '-1', text: label,
        onclick: () => selectTab(id), onkeydown: tabKeys }))),
      h('div', { id: 'ed-body', role: 'tabpanel', 'aria-labelledby': `tab-${state.tab}` }));
    renderEditorBody();
  }
  function selectTab(id, focus = false) {
    state.tab = id;
    state.group = '';
    state.query = '';
    state.open = '';
    for (const [other] of TABS) {
      $(`tab-${other}`).setAttribute('aria-selected', String(other === id));
      $(`tab-${other}`).tabIndex = other === id ? 0 : -1;
    }
    $('ed-body').setAttribute('aria-labelledby', `tab-${id}`);
    if (focus) $(`tab-${id}`).focus();
    renderEditorBody();
  }
  function tabKeys(event) {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const i = TABS.findIndex(([id]) => id === state.tab);
    selectTab(TABS[(i + step + TABS.length) % TABS.length][0], true);
  }
  function renderEditorBody() {
    const body = $('ed-body');
    if (!body) return;
    if (state.tab === 'options') return void body.replaceChildren(lists.optionsView());
    if (state.tab === 'order') return void body.replaceChildren(lists.orderView());
    if (state.tab === 'guide') return void body.replaceChildren(lists.guideView());
    const kind = state.tab, cat = state.cat[kind];
    if (!cat || cat.scope !== scopeOf(state.draft)) {
      body.replaceChildren(h('p', { class: 'muted loading', text: `Chargement des ${KINDS[kind].many}…` }));
      loadCatalog(kind).then(() => { selection = null; if (state.draft && state.tab === kind && route().view === 'playlist') renderEditorBody(); })
        .catch((error) => { if (state.tab === kind && $('ed-body')) $('ed-body').replaceChildren(h('div', { class: 'stack' }, h('p', { class: 'note bad', text: `Liste indisponible : ${error.message}` }), btn('Réessayer', renderEditorBody))); });
      return;
    }
    if (!cat.cats.length) return void body.replaceChildren(h('p', { class: 'muted', text: `Ton abonnement ne contient aucun${kind === 'vod' ? '' : 'e'} ${KINDS[kind].one}.` }));
    const groups = countries(cat);
    if (!groups.some((g) => g.name === state.group)) state.group = (groups.find((g) => countOn(kind, g.name)) || groups[0]).name;
    const search = h('input', { type: 'search', id: 'ed-search', placeholder: KINDS[kind].find, 'aria-label': KINDS[kind].find, value: state.query, autocomplete: 'off' });
    search.addEventListener('input', debounce(() => { if (!search.isConnected) return; state.query = search.value.trim(); state.limit = PAGE; renderResults(); }, 180));
    const rail = groups.length > 1;
    body.replaceChildren(h('div', { class: `editor${rail ? '' : ' no-rail'}` },
      rail ? h('nav', { class: 'rail', id: 'ed-rail', 'aria-label': 'Pays' }) : null,
      h('div', { class: 'stack' },
        rail ? h('label', { class: 'rail-select' }, 'Pays', h('select', { id: 'ed-group', onchange: (e) => pickGroup(e.target.value) })) : null,
        h('div', { class: 'search' }, icon('search'), search), h('div', { id: 'ed-list' })),
      h('aside', { class: 'card pad pane', id: 'ed-pane', 'aria-label': 'Dans ta playlist' })));
    renderRail();
    renderResults();
    renderPane();
  }
  function countries(cat) {
    if (!cat.groups) {
      const n = new Map();
      for (const c of cat.cats) n.set(c.group, (n.get(c.group) || 0) + 1);
      const rank = (g) => (g === OTHERS ? 1e6 : FIRST.includes(g) ? FIRST.indexOf(g) : 1e3 - n.get(g));
      cat.groups = [...n.keys()].sort((a, b) => rank(a) - rank(b) || collator.compare(a, b)).map((name) => ({ name, n: n.get(name) }));
    }
    return cat.groups;
  }
  const countOn = (kind, group) => { const s = sel(kind); return state.cat[kind].cats.filter((c) => c.group === group && s.on(c.id)).length; };
  function pickGroup(name) {
    state.group = name;
    state.open = '';
    state.query = '';
    $('ed-search').value = '';
    renderRail();
    renderResults();
  }
  function renderRail() {
    if (!$('ed-rail')) return;
    const kind = state.tab, groups = countries(state.cat[kind]);
    const badge = (g) => { const n = countOn(kind, g.name); return n ? `${n} sur ${g.n}` : ''; };
    const top = $('ed-rail').scrollTop, focused = document.activeElement && document.activeElement.dataset.group;
    $('ed-rail').replaceChildren(...groups.map((g) => h('button', { type: 'button', 'data-group': g.name, 'aria-pressed': String(!state.query && g.name === state.group), onclick: () => pickGroup(g.name) },
      h('span', { text: g.name }), h('span', { class: 'small', text: badge(g) }))));
    $('ed-rail').scrollTop = top;
    if (focused) [...$('ed-rail').children].find((b) => b.dataset.group === focused)?.focus({ preventScroll: true });
    $('ed-group').replaceChildren(...groups.map((g) => h('option', { value: g.name, text: badge(g) ? `${g.name} (${badge(g)})` : g.name, selected: g.name === state.group })));
  }
  function renderResults() {
    const kind = state.tab, cat = state.cat[kind], K = KINDS[kind];
    renderRail();
    if (state.query.length < 2) {
      $('ed-list').replaceChildren(h('div', { class: 'card list' }, cat.cats.filter((c) => c.group === state.group).map((c) => categoryRow(kind, c))));
      return;
    }
    const terms = norm(state.query).split(/\s+/).filter(Boolean);
    const cats = cat.cats.filter((c) => terms.every((t) => c.search.includes(t)));
    const items = [];
    let total = 0;
    for (const c of cat.items) {
      if (c._s === undefined) c._s = norm(c.name);
      if (!terms.every((t) => c._s.includes(t))) continue;
      total += 1;
      if (items.length < state.limit) items.push(c);
    }
    const names = new Map(cat.cats.map((c) => [c.id, c]));
    $('ed-list').replaceChildren(h('div', { class: 'stack' },
      cats.length ? h('section', { class: 'sec' }, h('h2', { text: plural(cats.length, 'catégorie', 'catégories') }), h('div', { class: 'card list' }, cats.slice(0, 40).map((c) => categoryRow(kind, c, true)))) : null,
      total ? h('section', { class: 'sec' }, h('h2', { text: plural(total, K.one, K.many) }), h('div', { class: 'card list' },
        items.map((c) => itemRow(kind, c, names.get(c.category_id))),
        total > items.length ? h('div', { class: 'more' }, btn(`Voir la suite (${nf(total - items.length)})`, () => { state.limit += PAGE; renderResults(); }, 'text')) : null)) : null,
      !cats.length && !total ? h('p', { class: 'muted', text: 'Rien ne correspond à ta recherche.' }) : null));
  }
  function afterToggle() { renderRail(); renderPane(); }
  function itemLabel(kind, c, category) {
    const box = h('input', { type: 'checkbox', checked: itemOn(sel(kind), c) });
    box.addEventListener('change', () => { setItem(kind, c, box.checked); afterToggle(); refreshCategory(kind, c.category_ids); });
    return h('label', {}, box, logo(tidy(c.name) || c.name, c.logo_hq || c.logo, kind === 'live' ? '' : 'poster'), h('span', { class: category ? 'name' : 'grow' }, tidy(c.name) || c.name, category ? h('small', { text: tidy(category.name) }) : null));
  }
  const itemRow = (kind, c, category) => h('div', { class: 'cat' }, itemLabel(kind, c, category), iconBtn('pen', `Régler ${tidy(c.name) || c.name}`, () => lists.itemDialog(kind, c)));
  /** Met à jour la case et le compteur d'une catégorie affichée sans redessiner la liste (le focus reste en place). */
  function refreshCategory(kind, ids) {
    for (const id of ids) document.querySelectorAll(`[data-cat="${CSS.escape(id)}"]`).forEach((node) => node._sync && node._sync());
  }
  /** Quelques logos de la catégorie : on la reconnaît d'un coup d'œil. */
  function strip(id) {
    const urls = [...new Set((state.cat.live.byCat.get(id) || []).slice(0, 12).map((c) => c.logo_hq || c.logo).filter(Boolean))].slice(0, 4);
    return h('span', { class: 'strip', 'aria-hidden': 'true' }, urls.map((url) => logo('', url)));
  }
  function categoryRow(kind, c, full = false) {
    const K = KINDS[kind];
    const box = h('input', { type: 'checkbox' });
    const count = h('span', { class: 'count' });
    const ruled = h('small', { text: 'Ajoutée par une règle', hidden: true });
    const name = full ? tidy(c.name) : c.label;
    const source = multi() && c.provider !== state.profile ? (state.sources.find((s) => s.id === c.provider) || {}).name : '';
    const more = h('button', { type: 'button', class: 'btn text', text: 'Détail', 'aria-label': `Détail de ${name}`, 'aria-expanded': 'false' });
    const holder = h('div', { class: 'chans', hidden: true });
    const node = h('div', { 'data-cat': c.id },
      h('div', { class: 'cat' }, h('label', { title: c.name }, box, h('span', { class: 'name' }, name, source ? h('small', { text: source }) : null, ruled), kind === 'live' ? strip(c.id) : null, count), more), holder);
    node._sync = () => {
      const s = sel(kind), n = kept(kind, c.id);
      box.checked = s.on(c.id) && n > 0;
      box.indeterminate = n > 0 && n < c.count;
      box.disabled = s.ruled.has(c.id);
      count.textContent = `${n && n < c.count ? `${nf(n)} sur ` : ''}${plural(c.count, K.one, K.many)}`;
      ruled.hidden = !s.ruled.has(c.id);
    };
    let limit = PAGE;
    const fill = () => {
      const all = state.cat[kind].byCat.get(c.id) || [];
      holder.replaceChildren(...all.slice(0, limit).map((item) => itemRow(kind, item)));
      if (all.length > limit) holder.append(h('div', { class: 'more' }, btn(`Voir la suite (${nf(all.length - limit)})`, () => { limit += PAGE; fill(); }, 'text')));
    };
    box.addEventListener('change', () => { setCategory(kind, c.id, box.checked); node._sync(); afterToggle(); if (!holder.hidden) fill(); });
    const toggle = (open) => {
      holder.hidden = !open;
      more.setAttribute('aria-expanded', String(open));
      more.textContent = open ? 'Fermer' : 'Détail';
      if (open) fill(); else holder.replaceChildren();
      if (open) state.open = c.id; else if (state.open === c.id) state.open = '';
    };
    more.addEventListener('click', () => toggle(holder.hidden));
    node._sync();
    if (state.open === c.id) toggle(true);
    return node;
  }
  function totals(counts) {
    const parts = Object.entries(KINDS).filter(([k]) => counts[k]).map(([k, K]) => plural(counts[k], K.one, K.many));
    return parts.join(', ') || 'Vide pour le moment';
  }
  function renderPane() {
    const pane = $('ed-pane');
    if (!pane) return;
    const kind = state.tab, cat = state.cat[kind], K = KINDS[kind], s = sel(kind);
    const on = cat.cats.filter((c) => s.on(c.id));
    const shown = pane.dataset.all === '1' ? on : on.slice(0, 10);
    pane.replaceChildren(...[h('div', { class: `pane-top ${listTint(state.draft)}` }, h('h2', { text: 'Dans ta playlist' }),
      h('div', { role: 'status', text: state.preview ? (state.preview.error || totals(state.preview.counts)) : 'Calcul…' })),
    on.length || s.inc.size ? h('ul', {}, shown.map((c) => h('li', {}, h('span', { text: tidy(c.name) }),
      s.ruled.has(c.id) ? null : iconBtn('x', `Retirer ${tidy(c.name)}`, () => { setCategory(kind, c.id, false); renderResults(); renderPane(); }))),
    s.inc.size ? h('li', {}, h('span', { text: `${plural(s.inc.size, `${K.one} ajouté${kind === 'vod' ? '' : 'e'}`, `${K.many} ajouté${kind === 'vod' ? '' : 'e'}s`)} à l’unité` })) : null)
      : h('p', { class: 'muted', text: 'Coche une catégorie pour commencer.' }),
    on.length > shown.length ? btn(`Voir les ${nf(on.length)} catégories`, () => { pane.dataset.all = '1'; renderPane(); }, 'text') : null].filter(Boolean));
  }

  async function playlistMenu() {
    const saved = state.slug !== null;
    const answer = await openDialog(state.draft.name, h('div', { class: 'stack' },
      btn('Renommer', () => closeDialog('rename'), 'full'),
      saved ? btn('Dupliquer', () => closeDialog('copy'), 'full') : null,
      saved ? btn('Copier le lien', () => closeDialog('link'), 'full') : null,
      saved ? btn('Supprimer', () => closeDialog('delete'), 'full bad') : null));
    if (answer === 'rename') {
      const name = await askText('Renommer la playlist', 'Nom', state.draft.name, 'Renommer');
      if (name) { state.draft.name = name; $('pl-name').textContent = name; changed(); }
    }
    if (answer === 'link') copyPlaylist({ slug: state.slug });
    if (answer === 'copy') {
      const name = await askText('Dupliquer la playlist', 'Nom de la copie', `${state.draft.name} (copie)`, 'Dupliquer');
      if (!name) return;
      const data = { ...payload(), name, slug: slugFor(name) };
      if (!(await mayLeave())) return;
      if (await attempt(async () => { await request('/api/playlists', 'POST', data); state.playlists = await request('/api/playlists'); }, `« ${name} » est créée`)) location.hash = `#playlist/${data.slug}`;
    }
    if (answer === 'delete') {
      const slug = state.slug, users = state.devices.filter((d) => d.playlist === slug).map((d) => d.name);
      const text = users.length ? `${users.join(', ')} ${users.length > 1 ? 'l’utilisent' : 'l’utilise'} et n’aura plus de chaînes.` : 'Son lien ne fonctionnera plus.';
      if (!(await confirmBox(`Supprimer « ${state.draft.name} » ?`, text, 'Supprimer', true))) return;
      if (await attempt(async () => { await request(`/api/playlists/${encodeURIComponent(slug)}`, 'DELETE'); state.playlists = await request('/api/playlists'); }, 'Playlist supprimée')) {
        setDraft(null);
        location.hash = '#playlists';
      }
    }
  }

  async function showTv() {
    const box = h('div', {}, h('p', { class: 'muted', text: 'Calcul du résultat…' }));
    openDialog('Comme sur la TV', box);
    const draft = payload();
    await renderTv(box, draft);
  }

  async function renderTv(box, draft, filter = '') {
    box.replaceChildren(h('p', { class: 'muted', text: 'Calcul des sources autorisées…' }));
    let data;
    try { data = await request('/api/playlists/preview', 'POST', { ...draft, preview_sources: true, preview_coverage: filter }); } catch (error) { box.replaceChildren(h('p', { class: 'note bad', text: error.message }), btn('Réessayer', () => renderTv(box, draft, filter))); return; }
    if (!data.groups.length && !filter) { box.replaceChildren(h('p', { class: 'muted', text: 'La playlist est vide.' })); return; }
    const c = data.coverage;
    const toggle = (key, title) => btn(`${title} (${nf(c[key])})`, () => renderTv(box, draft, key),
      filter === key ? 'primary' : '', { disabled: !c[key] || filter === key, 'aria-pressed': String(filter === key) });
    const partners = isMixed(draft) ? mixPartners().map(s => s.name) : [];
    const accounts = [accountName(draft.provider || '1'), ...partners].filter(Boolean).join(' · ');
    function tvChannel(it) {
      if (!it.sources) return h('span', { text: it.name });
      const count = it.sources.length - 1;
      return h('details', { class: 'tv-sources' },
        h('summary', {}, h('span', { text: it.name }), h('span', { class: 'muted small', text: count ? plural(count, 'secours', 'secours') : 'Aucun secours' })),
        it.sources.map((v, i) => {
          const wait = it.cooldown?.[i];
          return h('p', { class: 'small', text: `${i ? 'Secours ' + i : 'Prévue'} · ${sourceLine(v.provider, v.name)}${wait ? ' · écartée pour ' + Math.ceil(wait / 60) + ' min' : ''}` });
        }));
    }
    box.replaceChildren(...(c?.total ? [
      h('strong', { text: `${nf(c.total - c.missing)} sur ${nf(c.total)} avec secours${c.custom ? ' dans les groupes perso' : ' en direct'}` }),
      h('p', { class: 'muted small', text: `${accounts ? 'Abonnements autorisés · ' + accounts + '. ' : ''}${draft.failover_any_category ? 'Les catégories non cochées de ces abonnements peuvent aussi dépanner.' : 'Secours du même groupe uniquement.'}` }),
      h('div', { class: 'row' }, toggle('missing', 'Sans secours'), toggle('same', 'Même abonnement'), toggle('other', 'Autre abonnement'),
        filter ? btn('Toute la playlist', () => renderTv(box, draft), 'text') : null),
      h('p', { class: 'muted small', text: 'Une chaîne dans deux groupes compte deux fois. Ouvre une chaîne pour voir les sources prévues. La disponibilité se vérifie en lecture.' }),
    ] : data.counts.live ? [h('p', { class: 'small', text: 'Changement automatique désactivé.' })] : []),
      h('p', { class: 'muted', text: filter ? `${plural(data.matches, 'résultat', 'résultats')}` : `${totals(data.counts)} dans ${plural(data.groups.length, 'groupe', 'groupes')}` }),
      ...data.groups.map((g, i) => h('details', { class: 'tv', open: i === 0 }, h('summary', {}, h('span', { text: g.name }), h('span', { class: 'muted small', text: nf(g.total) })),
        h('ul', {}, g.items.map((it) => h('li', {}, h('span', { class: 'num', text: it.num ? String(it.num) : '' }), tvChannel(it))),
          g.total > g.items.length ? h('li', { class: 'muted', text: `et ${nf(g.total - g.items.length)} de plus` }) : null))));
  }

  // Appareils
  function deviceRow(d, withPlaylist = false, extra = null) {
    const p = state.playlists.find((x) => x.slug === d.playlist);
    const list = p ? `Playlist ${p.name}` : d.playlist ? 'Playlist supprimée' : 'Tout le catalogue';
    const now = h('span', { id: `dev-state-${d.id}` });
    showDeviceState(now, d);
    return h('div', { class: 'item' }, h('span', { class: `tile ${tintIn(state.devices.map((x) => x.id), d.id)}` }, icon('tv')),
      h('div', { class: 'grow' }, h('strong', { text: d.name }), h('span', { class: 'muted small' }, withPlaylist ? h('span', { class: 'block', text: list }) : null, now)),
      h('div', { class: 'row' },
        d.paused ? btn('Reprendre', () => pauseDevice(d, false), '', { 'aria-label': `Reprendre ${d.name}` })
          : route().view !== 'accueil' && state.connect === d.id ? btn('Fermer', () => { state.connect = ''; render(); }, 'text')
            : btn('Connecter', () => { state.connect = d.id; if (route().view !== 'accueil') render(); else location.hash = placeOf(d); }, extra ? 'text' : '', { 'aria-label': `Connecter ${d.name}` }),
        extra,
        iconBtn('dots', `Réglages de ${d.name}`, () => deviceMenu(d))));
  }
  /** Écran où se trouve un appareil : la fiche de sa personne, ou la liste s'il n'est encore à personne. */
  const placeOf = (d) => { const p = people.ownerOf(d.id); return p ? people.link(p.name) : '#personnes'; };
  async function pauseDevice(d, paused) {
    await attempt(() => request(`/api/devices/${d.id}`, 'PUT', { paused }), paused ? `${d.name} est en pause` : `${d.name} peut de nouveau regarder`);
    reloadDevices();
  }
  const APPS = {
    tivimate: { name: 'TiviMate', text: 'Dans TiviMate : Ajouter une playlist, puis « Xtream Codes ».', mode: 'xtream' },
    smarters: { name: 'IPTV Smarters', text: 'Dans IPTV Smarters : « Se connecter avec Xtream Codes ».', mode: 'xtream' },
    vlc: { name: 'VLC', text: 'Dans VLC : « Ouvrir un flux réseau », puis colle cette adresse.', mode: 'm3u' },
    plex: { name: 'Plex ou Jellyfin', text: 'Ajoute un tuner HDHomeRun avec cette adresse. Pour Plex, indique aussi l’adresse IP de ton serveur Plex dans les réglages de cet appareil.', mode: 'hdhr' },
    other: { name: 'Autre', text: 'Ton application demande soit une adresse M3U, soit trois codes Xtream.', mode: 'all' },
  };
  function qrNode(box, text) {
    const svg = new DOMParser().parseFromString(text || '', 'image/svg+xml').documentElement;
    if (svg && svg.nodeName.toLowerCase() === 'svg') box.replaceChildren(document.importNode(svg, true));
    else box.textContent = 'QR code indisponible';
  }
  function connectPanel(d) {
    const base = deviceBase(d), qs = new URLSearchParams({ username: d.username, password: d.password });
    const m3u = d.playlist ? `${base}/p/${d.playlist}.m3u?token=${encodeURIComponent(d.password)}` : `${base}/get.php?${qs}&type=m3u_plus&output=ts`;
    const epg = d.playlist ? `${base}/p/${d.playlist}.xml?token=${encodeURIComponent(d.password)}` : `${base}/xmltv.php?${qs}`;
    const hdhr = `${base}/hdhr/${d.username}/${d.password}`;
    const cred = (label, value, secret = false) => {
      const code = h('code', { text: secret ? '••••••••' : value });
      return h('div', { class: 'cred' }, h('span', { text: label }), code,
        secret ? btn('Voir', (e) => { const hidden = code.textContent !== value; code.textContent = hidden ? value : '••••••••'; e.target.textContent = hidden ? 'Cacher' : 'Voir'; }, 'text') : null,
        btn('Copier', () => copy(value), 'text', { 'aria-label': `Copier : ${label}` }));
    };
    const xtream = [cred('Serveur', base), cred('Identifiant', d.username), cred('Mot de passe', d.password, true)];
    const app = APPS[state.app] || APPS.tivimate;
    const rows = { xtream, m3u: [cred('Adresse', m3u)], hdhr: [cred('Tuner', hdhr), cred('Guide', `${hdhr}/guide.xml`)], all: [cred('Playlist M3U', m3u), cred('Guide', epg), ...xtream] }[app.mode];
    const qr = h('div', { class: 'qr small', text: 'QR code…' });
    if (app.mode !== 'hdhr') {
      request(`/api/devices/${encodeURIComponent(d.id)}/qr?mode=${app.mode === 'xtream' ? 'xtream' : 'm3u'}`).then((data) => {
        qrNode(qr, data.qr_svg);
      }).catch(() => { qr.textContent = 'QR code indisponible'; });
    }
    return h('div', { class: 'connect' },
      h('div', { class: 'sec' }, h('h3', { text: 'Quelle application utilises-tu ?' }),
        h('div', { class: 'chips' }, Object.entries(APPS).map(([id, a]) => h('button', { type: 'button', class: 'btn', 'aria-pressed': String(APPS[state.app] === a), text: a.name, onclick: () => { state.app = id; storage('xtream-m3u-app', id); render(); } })))),
      isExternal(d) && !publicBases().length ? h('p', { class: 'note', text: 'Cet appareil est réglé pour l’extérieur, mais le serveur n’a pas d’adresse publique : ces codes ne marchent qu’à la maison.' }) : null,
      h('div', { class: 'connect-in' }, h('div', { class: 'creds' }, h('p', { text: app.text }), rows), app.mode === 'hdhr' ? null : qr));
  }
  const playlistOptions = (value) => [
    ...(state.profiles.length < 2 || !value ? [h('option', { value: '', text: state.profiles.length < 2 ? 'Tout le catalogue' : 'Tout le catalogue de cet espace', selected: !value })] : []),
    ...spacePlaylists().map((p) => h('option', { value: p.slug, text: p.name, selected: p.slug === value })),
    ...(value && !spacePlaylists().some((p) => p.slug === value) ? [h('option', { value, text: `${(state.playlists.find((p) => p.slug === value) || {}).name || `${value} (supprimée)`}`, selected: true })] : [])];
  const choices = (list, value) => list.map(([v, text]) => h('option', { value: v, text, selected: String(v) === String(value) }));
  async function addDevice() {
    if (!spacePlaylists().length && state.profiles.length > 1) { toast('Crée d’abord une playlist dans cet espace', true); return; }
    const first = spacePlaylists()[0];
    const name = h('input', { type: 'text', maxlength: '60', placeholder: 'TV Salon' });
    const playlist = h('select', {}, playlistOptions(first ? first.slug : ''));
    const person = h('select', {}, choices([['', 'Personne pour l’instant'], ...state.people.map((p) => [p.name, p.name])], ''));
    let created = null;
    const ok = await openDialog('Ajouter un appareil', h('div', { class: 'fields' }, h('label', { class: 'field' }, 'Nom', name), h('label', { class: 'field' }, 'Playlist à regarder', playlist),
      state.people.length ? h('label', { class: 'field' }, 'Pour qui', person) : null), [
      { text: 'Annuler', value: null },
      { text: 'Ajouter', kind: 'main', run: async () => {
        if (!name.value.trim()) { toast('Donne un nom à l’appareil', true); name.focus(); return false; }
        return attempt(async () => { created = await request('/api/devices', 'POST', { name: name.value.trim(), playlist: playlist.value, profile: multi() ? state.profile : '', person: person.value }); });
      } }]);
    if (!ok || !created) return;
    state.connect = created.id;
    await reloadDevices();
    location.hash = placeOf(created);
  }
  async function deviceMenu(d) {
    const owner = !foyer && people.ownerOf(d.id);
    const f = {
      name: h('input', { type: 'text', value: d.name, maxlength: '60' }),
      playlist: h('select', {}, foyer && d.playlist
        ? choices(state.playlists.map((p) => [p.slug, p.name]).concat(state.playlists.some((p) => p.slug === d.playlist) ? [] : [[d.playlist, 'Liste retirée']]), d.playlist)
        : playlistOptions(d.playlist || '')),
      max_connections: h('select', {}, choices([[0, 'Selon l’abonnement'], [1, '1 écran'], [2, '2 écrans'], [3, '3 écrans'], [4, '4 écrans'], ...(Number(d.max_connections) > 4 ? [[d.max_connections, `${d.max_connections} écrans`]] : [])], d.max_connections || 0)),
      priority: h('select', {}, choices([['high', 'Haute : jamais coupée'], ['normal', 'Normale'], ['low', 'Basse : laisse sa place']], d.priority || 'normal')),
      preferred_format: h('select', {}, choices([['', 'Choix du lecteur'], ['ts', 'MPEG-TS en priorité']], d.preferred_format || '')),
      quality_profile: h('select', {}, choices([['', 'Automatique'], ['fhd', 'Pas de 4K'], ['hd', 'Économique']], d.quality_profile || '')),
      links: h('select', {}, choices([['lan', 'À la maison'], ...(publicBases().length ? publicBases().map((u) => [u, `Dehors : ${u.replace('https://', '')}`]) : [['external', 'Dehors']])], d.links === 'external' ? publicBases()[0] || 'external' : d.links || 'lan')),
      ip: h('input', { type: 'text', value: d.ip || '', maxlength: '45', placeholder: '192.168.1.20', spellcheck: 'false', autocomplete: 'off' }),
      schedule_start: h('input', { type: 'time', value: d.schedule_start || '' }),
      schedule_end: h('input', { type: 'time', value: d.schedule_end || '' }),
    };
    const field = (label, key) => h('label', { class: 'field' }, label, f[key]);
    const answer = await openDialog(d.name, h('div', { class: 'stack' },
      h('div', { class: 'row' }, owner ? btn('Donner à quelqu’un d’autre', () => closeDialog('give')) : null, owner ? btn(`N’est plus à ${owner.name}`, () => closeDialog('free')) : null, btn(d.paused ? 'Reprendre' : 'Mettre en pause', () => closeDialog('pause')), btn('Changer le mot de passe', () => closeDialog('code'))),
      h('div', { class: 'fields' }, field('Nom', 'name'), field('Playlist', 'playlist'), field('Écrans en même temps', 'max_connections'), field('Priorité', 'priority'),
        field('Qualité', 'quality_profile'), field('Direct Xtream', 'preferred_format'), field('Utilisé', 'links'), field('Adresse IP (pour Plex)', 'ip'), field('Autorisé à partir de', 'schedule_start'), field('Jusqu’à', 'schedule_end')),
      h('p', { class: 'muted small', text: 'La préférence prend effet à la prochaine actualisation du compte Xtream. Si le lecteur impose le HLS, choisis MPEG-TS dans ses réglages. La playlist M3U reste inchangée.' }),
      h('p', { class: 'muted small', text: 'Laisse les deux heures vides pour autoriser toute la journée.' })), [
      { text: 'Supprimer', kind: 'bad', left: true, value: 'delete' }, { text: 'Annuler', value: null },
      { text: 'Enregistrer', kind: 'main', run: async () => {
        const body = {};
        for (const [key, input] of Object.entries(f)) {
          const value = key === 'max_connections' ? Number(input.value) : input.value.trim();
          if (String(value) !== String(d[key] ?? (key === 'max_connections' ? 0 : ''))) body[key] = value;
        }
        if (!Object.keys(body).length) return 'same';
        return (await attempt(() => request(`/api/devices/${d.id}`, 'PUT', body), 'Appareil enregistré')) ? 'saved' : false;
      } }]);
    if (answer === 'saved') reloadDevices();
    if (answer === 'pause') pauseDevice(d, !d.paused);
    if (answer === 'give') people.give(d);
    if (answer === 'free') people.takeBack(d);
    if (answer === 'code' && await confirmBox('Changer le mot de passe ?', `L’ancien ne marchera plus : il faudra saisir le nouveau sur ${d.name}.`, 'Changer')) {
      if (await attempt(() => request(`/api/devices/${d.id}`, 'PUT', { regenerate: true }), 'Nouveau mot de passe créé')) { state.connect = d.id; reloadDevices(); }
    }
    if (answer === 'delete' && await confirmBox(`Supprimer ${d.name} ?`, 'Cet appareil perdra tout de suite l’accès aux chaînes.', 'Supprimer', true)) {
      await attempt(() => request(`/api/devices/${d.id}`, 'DELETE'), 'Appareil supprimé');
      reloadDevices();
    }
  }

  // Programme TV
  let guideTicket = 0;
  function renderGuide(slug) {
    const lists = spacePlaylists();
    const chosen = (lists.find((p) => p.slug === slug) || lists.find((p) => p.slug === storage('xtream-m3u-guide')) || lists[0] || {}).slug;
    if (!chosen) { page(true, h('h1', { text: 'À la télé en ce moment' }), h('p', { class: 'muted', text: 'Crée d’abord une playlist.' })); return; }
    const box = h('div', { class: 'card list' }, h('p', { class: 'empty', text: 'Chargement du programme…' }));
    const search = h('input', { type: 'search', placeholder: 'Chercher une émission (7 jours)', 'aria-label': 'Chercher une émission' });
    const load = async () => {
      const ticket = ++guideTicket, q = search.value.trim();
      const params = new URLSearchParams({ slug: select.value });
      if (q) params.set('q', q);
      storage('xtream-m3u-guide', select.value);
      let rows;
      try {
        const data = await request(`/api/now?${params}`);
        const line = (c, p) => h('div', { class: 'prog' }, h('div', { class: 'prog-ch' }, logo(c.name, c.logo), h('strong', { text: c.name })), h('div', {}, p ? [`${hhmm(p.start)} `, h('strong', { text: p.title })] : h('span', { class: 'muted', text: 'Pas de programme connu' }),
          q ? h('div', { class: 'muted small', text: new Date(c.start * 1000).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }) }) : null,
          !q && p ? h('progress', { max: '100', value: String(progress(p, data.at)), 'aria-hidden': 'true' }) : null,
          !q && c.next ? h('div', { class: 'muted small', text: `Ensuite à ${hhmm(c.next.start)} : ${c.next.title}` }) : null));
        rows = q ? data.results.map((r) => line(r, r)) : data.channels.map((c) => line(c, c.now));
        if (!rows.length) rows = [h('p', { class: 'empty', text: q ? 'Aucune émission trouvée.' : 'Aucune chaîne dans cette playlist.' })];
        if (!q && data.total > data.channels.length) rows.push(h('p', { class: 'empty', text: `Les ${data.channels.length} premières chaînes sur ${nf(data.total)}.` }));
      } catch (error) { rows = [h('p', { class: 'empty', text: error.message })]; }
      if (ticket === guideTicket) box.replaceChildren(...rows);
    };
    const select = h('select', { 'aria-label': 'Playlist', onchange: load }, lists.map((p) => h('option', { value: p.slug, text: p.name, selected: p.slug === chosen })));
    search.addEventListener('input', debounce(load, 350));
    page(true, h('div', { class: 'head' }, h('h1', { text: 'À la télé en ce moment' }), select), h('div', { class: 'search' }, icon('search'), search), box);
    load();
  }

  // Réglages
  function renderSettings(section) {
    if (section && settings.has(section)) { settings.render(section); return; }
    const theme = storage('xtream-m3u-theme');
    const accounts = state.accounts;
    page(true, h('h1', { text: 'Réglages' }),
      h('section', { class: 'sec' }, h('h2', { text: 'Abonnements' }), h('div', { class: 'card list', id: 'accounts' },
        accounts === null ? h('p', { class: 'empty', text: 'Vérification…' }) : accounts.length ? accounts.map((p) => {
          const a = p.account;
          const text = !a ? 'Le fournisseur n’a pas répondu' : [a.status === 'Active' || !a.status ? 'Actif' : `État : ${a.status}`, a.exp_date ? `jusqu’au ${longDate(a.exp_date)}` : '', Number(a.max_connections) ? plural(Number(a.max_connections), 'connexion', 'connexions') : ''].filter(Boolean).join(', ');
          return h('div', { class: 'item' }, tile('key', p.name), h('div', { class: 'grow' }, h('strong', { text: p.name }), h('span', { class: 'muted small', text })));
        }) : h('p', { class: 'empty', text: 'Abonnements indisponibles pour le moment.' })),
      h('div', { class: 'row' }, h('a', { class: 'btn', href: '#reglages/abonnements', text: 'Gérer les abonnements' }), btn('Mettre à jour la liste des chaînes', async (e) => {
        e.target.disabled = true;
        e.target.textContent = 'Mise à jour…';
        await attempt(() => loadCatalog('live', scopeOf(null), true), 'Liste des chaînes à jour');
        render();
      }))),
      h('section', { class: 'sec' }, h('h2', { text: 'Affichage' }), h('div', { class: 'card list' },
        h('label', { class: 'opt' }, h('span', { class: 'tile c1' }, icon('drop')), h('span', {}, h('strong', { text: 'Couleurs' })), h('select', { onchange: (e) => { storage('xtream-m3u-theme', e.target.value); applyTheme(); } }, choices([['', 'Comme l’appareil'], ['light', 'Clair'], ['dark', 'Sombre']], theme))),
        h('div', { class: 'item' }, h('span', { class: 'tile c6' }, icon('back')), h('div', { class: 'grow' }, h('strong', { text: 'Ancienne interface' }), h('span', { class: 'muted small', text: 'Tes playlists et tes appareils restent les mêmes.' })), btn('Revenir à l’ancienne interface', leaveNew)))),
      h('section', { class: 'sec' }, h('h2', { text: 'Autres réglages' }), settings.links()),
      h('p', { class: 'muted small', text: state.status ? `Version ${state.status.version}` : '' }));
  }
  function leaveNew() {
    document.cookie = 'xtream-m3u-ui=1; path=/; max-age=31536000; samesite=strict';
    history.replaceState(null, '', '/#systeme');
    location.reload();  // changer seulement « #… » ne rechargerait pas la page
  }

  function applyTheme() {
    const mode = storage('xtream-m3u-theme');
    if (mode === 'light' || mode === 'dark') document.documentElement.dataset.theme = mode;
    else delete document.documentElement.dataset.theme;
  }

  /** Après un changement d'abonnement : espaces, comptes et catalogues relus. */
  async function afterProviders() {
    state.cat = {};
    await loadBase();
    await loadAccounts();
  }
  const tools = { state, KINDS, h, btn, icon, iconBtn, request, attempt, toast, copy, openDialog, closeDialog, confirmBox, askText, choices, plural, nf, norm, tidy, debounce, duration, longDate,
    changed, payload, loadCatalog, redraw: renderEditorBody, ruleMatches, multi, mixPartners, isMixed, spaceQuery, guideUrl, page, qrNode, accountOf, loadBase, afterProviders,
    logo, tintIn, hhmm, progress, playing, streamsOf, streamAction, playbackText, deviceRow, connectPanel, deviceBase, isExternal, route, render, pollStreams };
  const lists = window.NouvellePlaylist(tools);
  const settings = window.NouvelleReglages(tools);
  const people = window.NouvellePersonnes(tools);
  const foyer = window.XtreamFoyer ? window.XtreamFoyer({
    ...tools, settings, playbackPanel, hlsUnconfirmed, playlistCards, newPlaylist, deviceMenu, deviceState, lastIncident,
    loadAccounts, storage, applyTheme, selectTab, loadCovers,
  }) : null;
  if (foyer) Object.assign(VIEWS, { abonnements: 'abonnements', ajouter: 'personnes', attribution: 'abonnements', connexion: 'abonnements' });

  // ----------------------------------------------------------- démarrage
  $('dialog-x').addEventListener('click', () => closeDialog(null));
  $('dialog').addEventListener('close', () => { if (!$('dialog').open) closeDialog(null); });  // Échap ; pas si une autre fenêtre a suivi
  $('dialog-form').addEventListener('submit', (event) => event.preventDefault());
  $('save-ok').addEventListener('click', saveDraft);
  $('save-cancel').addEventListener('click', async () => {
    if (state.slug === null) {
      if (!(await confirmBox('Abandonner cette playlist ?', 'Elle n’a pas encore été enregistrée.', 'Abandonner', true))) return;
      setDraft(null);
      location.hash = '#playlists';
      return;
    }
    if (!(await confirmBox('Annuler les modifications ?', 'La playlist revient à sa dernière version enregistrée.', 'Tout annuler', true))) return;
    setDraft(JSON.parse(state.original));
    render();
  });
  $('space-select').addEventListener('change', async (event) => {
    const id = event.target.value;
    if (!(await mayLeave())) { event.target.value = state.profile; return; }
    storage('xtream-m3u-profile', id);
    setDraft(null);
    location.hash = '#accueil';
    location.reload();
  });
  window.addEventListener('hashchange', onRoute);
  window.addEventListener('beforeunload', (event) => { if (isDirty()) event.preventDefault(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) pollStreams(); });

  applyTheme();
  state.app = APPS[storage('xtream-m3u-app')] ? storage('xtream-m3u-app') : 'tivimate';
  loadBase().then(() => {
    if (route().view === 'playlist' && route().arg === 'nouvelle') history.replaceState(null, '', '#playlists');
    current = location.hash;
    render();
    enter();
    pollStreams();
    loadCovers();
    // Les chaînes sont chargées d'avance : l'écran de choix s'ouvre sans attendre.
    if (!state.offline) loadCatalog('live', scopeOf(state.draft)).catch(() => {});
    loadAccounts().then(() => {
      if (foyer) { foyer.live(); if (route().view === 'abonnements' && !$('dialog').open) render(); return; }
      if (['accueil', 'reglages', 'personnes', 'personne'].includes(route().view) && !$('dialog').open) { if (route().view === 'accueil') { renderHomeStatus(); renderNow(); } else if (!route().arg || route().view === 'personne') render(); }
    });
  });
})();
