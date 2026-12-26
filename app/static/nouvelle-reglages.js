/* Nouvelle interface : écrans des Réglages (abonnements, alertes, accès, guides, sauvegardes, diagnostic, historique).
   Chargé avant nouvelle.js, qui fournit les outils communs (``ui``). */
'use strict';

window.NouvelleReglages = (ui) => {
  const { state, h, btn, icon, iconBtn, request, attempt, toast, openDialog, confirmBox, choices, plural, nf, duration, longDate, qrNode } = ui;
  const dateTime = (ts) => new Date(ts * 1000).toLocaleString('fr-FR', { dateStyle: 'medium', timeStyle: 'short' });
  const muted = (text) => h('p', { class: 'muted', text });
  const empty = (text) => h('p', { class: 'empty', text });
  const card = (...children) => h('div', { class: 'card list' }, ...children);
  const section = (title, ...children) => h('section', { class: 'sec' }, title ? h('h2', { text: title }) : null, ...children);
  const row = (title, text, ...actions) => h('div', { class: 'item' },
    h('div', { class: 'grow' }, h('strong', { text: title }), text ? h('span', { class: 'muted small', text }) : null),
    actions.some(Boolean) ? h('div', { class: 'row' }, actions) : null);
  const field = (label, input, hint) => h('label', { class: 'field' }, label, input, hint ? h('span', { class: 'hint', text: hint }) : null);
  /** Case à cocher enregistrée tout de suite ; elle revient à son état si le serveur refuse. */
  function toggle(title, text, checked, save, disabled = false) {
    const box = h('input', { type: 'checkbox', checked, disabled });
    box.addEventListener('change', async () => {
      box.disabled = true;
      if (!(await save(box.checked))) box.checked = !box.checked;
      box.disabled = false;
    });
    return h('label', { class: 'opt' }, h('span', {}, h('strong', { text: title }), text ? h('small', { text }) : null), box);
  }
  /** Bouton d'une action longue : désactivé et renommé pendant l'attente. */
  function slowBtn(text, busy, run, kind = '') {
    return btn(text, async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      button.textContent = busy;
      try { await run(); } finally { button.disabled = false; button.textContent = text; }
    }, kind);
  }
  function secretInput(props = {}) {
    const input = h('input', { type: 'password', autocomplete: 'new-password', maxlength: '200', ...props });
    const eye = btn('Voir', () => {
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      eye.textContent = show ? 'Cacher' : 'Voir';
    }, 'text');
    return { input, node: h('span', { class: 'secret' }, input, eye) };
  }
  const saveSettings = (values, done) => attempt(() => request('/api/settings', 'PUT', values), done);

  // ---------------------------------------------------------- abonnements
  async function subscriptions(box) {
    const data = await request('/api/providers');
    const reload = async () => { await ui.afterProviders(); if (box.isConnected) open('abonnements', box); };
    const nameOf = (id) => (data.providers.find((p) => String(p.index) === String(id)) || {}).name || `Abonnement ${id}`;

    const describe = (p) => {
      if (p.error) return p.error;
      const parts = [p.index === 1 ? 'Abonnement principal' : p.aux ? 'Secours seulement' : 'Espace séparé'];
      if (p.mixable && !p.aux) parts.push('peut compléter les autres');
      if (p.max_connections) parts.push(plural(p.max_connections, 'connexion', 'connexions'));
      const people = p.seats || [], left = p.max_connections - people.length;
      if (people.length && left < 0) parts.push('partage par personne arrêté car il a moins de connexions que de personnes');
      else if (people.length) parts.push(`une pour ${people.map((x) => x.name).join(', une pour ')}${left ? `, ${left} en secours` : ''}`);
      else if (p.reservation && p.reservation.count > 0) parts.push(`${p.reservation.count} gardée${p.reservation.count > 1 ? 's' : ''} pour ${nameOf(p.reservation.profile)}`);
      const account = ui.accountOf(p.index);
      if (account && account.exp_date) parts.push(`jusqu’au ${longDate(account.exp_date)}`);
      return `${parts.join(', ')}. ${p.host}`;
    };

    async function showCodes(p) {
      const lines = h('div', {}, muted('Chargement…'));
      openDialog(p.name, lines);
      try {
        const c = await request(`/api/providers/${p.index}/credentials`);
        lines.replaceChildren(...[['Utilisateur', c.username], ['Mot de passe', c.password]].map(([label, value]) => h('div', { class: 'cred' },
          h('span', { text: label }), h('code', { text: value }), btn('Copier', () => ui.copy(value), 'text', { 'aria-label': `Copier : ${label}` }))));
      } catch (error) { lines.replaceChildren(h('p', { class: 'note bad', text: error.message })); }
    }

    /** Ajout ou modification. Un abonnement de la configuration du conteneur ne change que de rôle et de répartition. */
    async function edit(p) {
      const fixed = Boolean(p && p.source === 'configuration');
      let max = p ? Number(p.max_connections || 0) : 0;
      let probed = '';
      const f = {
        name: h('input', { type: 'text', maxlength: '40', value: p ? p.name : '', placeholder: 'Ma sœur' }),
        url: h('input', { type: 'text', maxlength: '200', value: p ? p.url || '' : '', placeholder: 'http://serveur:8080', inputmode: 'url', spellcheck: 'false' }),
        user: h('input', { type: 'text', maxlength: '200', autocomplete: 'off', placeholder: p ? 'inchangé' : '' }),
        agent: h('input', { type: 'text', maxlength: '200', autocomplete: 'off', value: p ? p.user_agent || '' : '', placeholder: 'par défaut' }),
        role: h('select', {}, choices([['space', 'Son propre espace, séparé des autres'], ['mix', 'Son espace, et il peut compléter les autres playlists'],
          ...(p && p.index === 1 ? [] : [['aux', 'Secours seulement, sans espace à lui']])], p ? (p.aux ? 'aux' : p.mixable ? 'mix' : 'space') : 'space')),
      };
      const pass = secretInput({ placeholder: p ? 'inchangé' : '' });
      const split = h('div', { class: 'stack', hidden: true });
      const who = h('select', {}), count = h('select', {});
      const people = ((p && p.seats) || []).map((x) => ({ name: x.name, devices: new Set(x.devices) }));
      const how = h('select', {}, choices([['all', 'Partagées entre tous'], ['people', 'Une par personne'], ['space', 'Gardées pour un espace']],
        people.length ? 'people' : p && p.reservation ? 'space' : 'all'));
      const seats = h('div', { class: 'stack' });
      const forSpace = h('div', { class: 'fields' }, field('Connexions gardées', count, 'Toujours libres pour l’espace choisi.'), field('Pour l’espace', who));
      split.append(field('Partage des connexions', how), seats, forSpace);
      const lastOnes = (from) => (from === max ? `Connexion ${max}` : from === max - 1 ? `Connexions ${from} et ${max}` : `Connexions ${from} à ${max}`);
      /** Une personne par connexion : son prénom et ses appareils. Un appareil n'est qu'à une seule personne.
          Les attributs data-* du prénom disent aux gestionnaires de mots de passe de ne pas ouvrir leur fenêtre dessus. */
      function drawSeats(focus) {
        const names = people.map((person, i) => {
          const name = h('input', { type: 'text', maxlength: '40', value: person.name, placeholder: 'Prénom', autocomplete: 'off', 'data-form-type': 'other', 'data-1p-ignore': '', 'data-lpignore': 'true', 'aria-label': `Prénom pour la connexion ${i + 1}` });
          name.addEventListener('input', () => { person.name = name.value; });
          return name;
        });
        const boxes = new Map();
        seats.replaceChildren(...people.map((person, i) => h('fieldset', { class: 'seat' }, h('legend', { text: `Connexion ${i + 1}` }),
          h('div', { class: 'seat-name' }, names[i], iconBtn('x', `Remettre la connexion ${i + 1} en secours`, () => { people.splice(i, 1); drawSeats(); })),
          state.devices.length ? h('div', { class: 'picks' }, state.devices.map((d) => {
            const box = h('input', { type: 'checkbox', checked: person.devices.has(d.id) });
            boxes.set(`${i} ${d.id}`, box);
            box.addEventListener('change', () => {
              if (!box.checked) { person.devices.delete(d.id); return; }
              people.forEach((other, k) => { if (other !== person && other.devices.delete(d.id)) boxes.get(`${k} ${d.id}`).checked = false; });
              person.devices.add(d.id);
            });
            return h('label', { class: 'pick' }, box, h('span', { text: d.name }));
          })) : muted('Aucun appareil. Ajoute d’abord ses appareils dans « Personnes ».'))),
        people.length < max ? h('div', { class: 'seat' }, h('strong', { text: `${lastOnes(people.length + 1)} : secours` }),
          h('span', { class: 'muted small', text: 'Pour les appareils que tu n’as pas cochés et pour dépanner tes autres abonnements.' }),
          h('div', {}, btn('Donner à une personne', () => { people.push({ name: '', devices: new Set() }); drawSeats(people.length - 1); }))) : null,
        h('p', { class: 'muted small', text: 'Chaque personne a sa connexion, et une seule : si elle allume un deuxième écran, il remplace le premier. Personne d’autre ne peut la prendre.' }));
        if (focus !== undefined) names[focus].focus();
      }
      const showHow = () => {
        seats.hidden = how.value !== 'people';
        forSpace.hidden = how.value !== 'space';
        if (how.value === 'people') drawSeats();
        if (how.value === 'space' && !Number(count.value)) count.value = '1';
      };
      how.addEventListener('change', showHow);
      const refreshSplit = (wanted, forWho) => {
        split.hidden = max < 2;
        if (split.hidden) return;
        const aux = f.role.value === 'aux';
        const self = p ? String(p.index) : 'self';
        const spaces = [...(aux ? [] : [[self, `${f.name.value.trim() || 'Cet abonnement'} (celui-ci)`]]),
          ...data.providers.filter((x) => !x.error && String(x.index) !== self && (x.index === 1 || !x.aux)).map((x) => [String(x.index), x.name])];
        const previous = forWho || who.value;
        who.replaceChildren(...choices(spaces, spaces.some(([v]) => v === previous) ? previous : (spaces[0] || ['1'])[0]));
        const keep = Math.min(max, wanted === undefined ? Number(count.value || 0) : wanted);
        count.replaceChildren(...choices(Array.from({ length: max + 1 }, (_, k) => [k, k ? `${k} sur ${max}` : 'Aucune : tout est partagé']), keep));
        showHow();
      };
      f.role.addEventListener('change', () => refreshSplit());
      if (p) refreshSplit(p.reservation ? Number(p.reservation.count) : 0, p.reservation ? String(p.reservation.profile) : '');
      if (p && !fixed) request(`/api/providers/${p.index}/credentials`).then((c) => { if (!f.user.value) f.user.value = c.username; if (!pass.input.value) pass.input.value = c.password; }).catch(() => { /* vide = inchangé */ });

      const settings = () => {
        const mode = split.hidden ? 'all' : how.value;
        const kept = mode === 'space' ? Number(count.value || 0) : 0;
        const given = mode === 'people' ? people.map((x) => ({ name: x.name.trim(), devices: [...x.devices] })) : [];
        const used = kept || given.length;
        const body = { aux: f.role.value === 'aux', mixable: f.role.value !== 'space' || (used > 0 && used < max),
          reservation: kept ? { profile: who.value, count: kept } : null };
        // Nombre de connexions inconnu pour l'instant : on ne touche pas au partage par personne déjà réglé.
        if (!split.hidden || !(p && p.seats && p.seats.length)) body.seats = given;
        return body;
      };
      const login = () => ({ url: f.url.value.trim(), username: f.user.value.trim(), password: pass.input.value, user_agent: f.agent.value.trim() });
      const hint = h('p', { class: 'muted small', role: 'status', text: fixed ? 'Son adresse et ses codes se changent dans les réglages du conteneur Docker.' : 'La connexion est testée avant l’enregistrement.' });
      const saved = await openDialog(p ? `Modifier ${p.name}` : 'Ajouter un abonnement', h('div', { class: 'stack' },
        fixed ? null : h('div', { class: 'fields' }, field('Nom', f.name), field('Adresse du serveur', f.url), field('Utilisateur', f.user), field('Mot de passe', pass.node)),
        field('Utilisation', f.role), split,
        fixed ? null : h('details', { class: 'fold' }, h('summary', { text: 'Réglage rare' }), field('User-Agent', f.agent, 'À remplir seulement si ton fournisseur le demande.')), hint), [
        { text: 'Annuler', value: null },
        { text: p ? 'Enregistrer' : 'Ajouter', kind: 'main', run: async () => {
          if (fixed) return attempt(() => request(`/api/providers/${p.index}/mix`, 'PUT', settings()), 'Abonnement enregistré');
          const body = login();
          if (!f.name.value.trim() || !body.url || (!p && (!body.username || !body.password))) { toast('Remplis le nom, l’adresse, l’utilisateur et le mot de passe', true); return false; }
          const before = hint.textContent;
          hint.textContent = 'Test de la connexion…';
          try {
            // À l'ajout : plusieurs connexions détectées → on propose d'abord leur répartition.
            if (!p && probed !== JSON.stringify(body)) {
              max = Number((await request('/api/providers/probe', 'POST', body)).max_connections || 0);
              probed = JSON.stringify(body);
              if (max > 1) {
                refreshSplit(0);
                hint.textContent = `La connexion marche : ${max} connexions en même temps. Choisis comment les partager, puis clique encore sur Ajouter.`;
                return false;
              }
            }
            await request(p ? `/api/providers/${p.index}` : '/api/providers', p ? 'PUT' : 'POST', { name: f.name.value.trim(), ...body, ...settings() });
            toast(p ? 'Abonnement enregistré' : 'Abonnement ajouté');
            return true;
          } catch (error) { hint.textContent = before; toast(error.message, true); return false; }
        } }]);
      if (saved) reload();
    }

    async function remove(p) {
      const used = state.playlists.filter((x) => String(x.provider) === String(p.index)).map((x) => x.name);
      if (!(await confirmBox(`Supprimer ${p.name} ?`, used.length ? `Ses playlists (${used.join(', ')}) restent enregistrées mais seront vides.` : 'Ses codes sont effacés du serveur.', 'Supprimer', true))) return;
      if (await attempt(() => request(`/api/providers/${p.index}`, 'DELETE'), 'Abonnement supprimé')) reload();
    }

    box.replaceChildren(card(data.providers.map((p) => row(p.name, describe(p),
      btn('Voir les codes', () => showCodes(p), '', { 'aria-label': `Voir les codes de ${p.name}` }),
      (p.source === 'configuration' ? data.mix_editable : data.editable) ? btn('Modifier', () => edit(p), '', { 'aria-label': `Modifier ${p.name}` }) : null,
      p.source !== 'configuration' && data.editable ? iconBtn('x', `Supprimer ${p.name}`, () => remove(p)) : null))),
    data.editable ? h('div', { class: 'row' }, btn('Ajouter un abonnement', () => edit(null), 'main')) : muted('Ici, un abonnement s’ajoute dans les réglages du conteneur Docker (XTREAM_URL_2…).'));
  }

  // ------------------------------------------------------ alertes Telegram
  const EVENTS = [
    ['expiry', 'Fin d’abonnement', '7 jours avant, 2 jours avant, puis le jour même.'],
    ['provider', 'Fournisseur qui bloque', 'Quand il refuse les connexions.'],
    ['unstable', 'Chaîne instable', 'Quand une chaîne change de version 5 fois pendant une lecture.'],
    ['tunnel', 'Accès à distance coupé', 'Quand le tunnel Cloudflare s’arrête.'],
    ['security', 'Adresse bloquée', 'Quand quelqu’un se trompe trop de fois de code.'],
    ['weekly', 'Résumé de la semaine', 'Chaque dimanche à 20 h.'],
  ];
  async function alerts(box, given) {
    const data = given || await request('/api/alerts');
    const show = (next) => { if (box.isConnected) alerts(box, next); };
    const act = (path, done, body) => attempt(async () => { show(await request(`/api/alerts/${path}`, 'POST', body)); }, done);
    if (data.connected) {
      const events = data.events || {};
      const on = (id) => (id === 'weekly' ? Boolean(events.weekly) : events[id] !== false);
      const save = (change) => attempt(async () => {
        const next = await request('/api/alerts', 'PUT', { enabled: data.enabled, events: Object.fromEntries(EVENTS.map(([id]) => [id, on(id)])), ...change(on) });
        Object.assign(data, next);
        Object.assign(events, next.events || {});
      }, 'Enregistré');
      box.replaceChildren(
        card(row(`Connecté à ${data.chat_label || 'Telegram'}`, data.last_sent_at ? `Dernière alerte le ${dateTime(data.last_sent_at)}` : 'Aucune alerte envoyée pour le moment'),
          toggle('Envoyer les alertes', 'Décoche pour tout mettre en pause.', Boolean(data.enabled), (value) => save(() => ({ enabled: value })))),
        ...(data.last_error ? [h('p', { class: 'note bad', text: `Le dernier envoi a échoué : ${data.last_error}` })] : []),
        section('Me prévenir pour', card(EVENTS.map(([id, title, text]) => toggle(title, text, on(id),
          (value) => save(() => ({ events: { ...Object.fromEntries(EVENTS.map(([e]) => [e, on(e)])), [id]: value } })))))),
        h('div', { class: 'row' }, btn('Envoyer un test', () => act('test', 'Message de test envoyé')), btn('Envoyer le résumé maintenant', () => act('weekly', 'Résumé envoyé')),
          btn('Déconnecter', async () => {
            if (await confirmBox('Déconnecter Telegram ?', 'Tu ne recevras plus d’alertes.', 'Déconnecter', true)) act('disconnect', 'Telegram déconnecté');
          }, 'bad')));
      return;
    }
    const pair = data.pairing;
    if (pair && pair.status === 'waiting') {
      const key = pair.deep_link || '';
      if (box.dataset.pair !== key) {
        box.dataset.pair = key;
        const qr = h('div', { class: 'qr' });
        qrNode(qr, pair.qr_svg);
        box.replaceChildren(h('div', { class: 'card pad connect-in' }, qr, h('div', { class: 'grow stack' },
          h('h2', { text: 'Scanne ce code avec ton téléphone' }), muted('Dans Telegram, appuie ensuite sur « Démarrer ». Cette page se met à jour toute seule.'),
          h('div', { class: 'row' }, h('a', { class: 'btn main', href: pair.deep_link || '#', target: '_blank', rel: 'noopener noreferrer', text: 'Ouvrir dans Telegram' }), btn('Annuler', () => act('cancel'))))));
      }
      setTimeout(async () => {
        if (!box.isConnected || box.dataset.pair !== key) return;
        try { show(await request('/api/alerts')); } catch (_) { show(data); }
      }, 2500);
      return;
    }
    delete box.dataset.pair;
    const token = secretInput({ maxlength: '120', placeholder: '123456789:AAH…', 'aria-label': 'Code du bot Telegram' });
    const chat = h('input', { type: 'text', maxlength: '25', inputmode: 'numeric', placeholder: '123456789' });
    const need = () => { if (token.input.value.trim()) return true; toast('Colle d’abord le code du bot', true); token.input.focus(); return false; };
    box.replaceChildren(
      ...(pair && pair.status === 'expired' ? [h('p', { class: 'note', text: 'Le code à scanner a expiré. Recommence l’étape 2.' })] : []),
      ...(pair && pair.status === 'error' ? [h('p', { class: 'note bad', text: pair.error || 'Telegram ne répond pas.' })] : []),
      h('div', { class: 'card pad stack' },
        h('ol', { class: 'steps' },
          h('li', {}, 'Dans Telegram, ouvre ', h('a', { class: 'link', href: 'https://t.me/BotFather', target: '_blank', rel: 'noopener noreferrer', text: '@BotFather' }), ', envoie « /newbot » et copie le code reçu.'),
          h('li', { text: 'Colle ce code ici, puis scanne le QR code qui s’affiche.' })),
        field('Code du bot', token.node, 'Gardé seulement sur ton serveur, jamais dans les sauvegardes.'),
        h('div', { class: 'row' }, slowBtn('Afficher le QR code', 'Préparation…', async () => { if (need()) await act('pair', '', { bot_token: token.input.value.trim() }); }, 'main')),
        h('details', { class: 'fold' }, h('summary', { text: 'Je connais déjà mon identifiant de discussion' }), h('div', { class: 'stack' }, field('Identifiant (chat_id)', chat),
          h('div', { class: 'row' }, btn('Connecter', () => { if (need() && chat.value.trim()) act('manual', 'Telegram connecté', { bot_token: token.input.value.trim(), chat_id: chat.value.trim() }); }))))));
  }

  // ---------------------------------------------------- accès à distance
  /** Liste d'adresses modifiable (domaines publics, guides). ``save(list)`` enregistre la nouvelle liste. */
  function addressList(items, { fixed = [], none, placeholder, label, editable, show = (x) => x, save }) {
    const input = h('input', { type: 'text', placeholder, 'aria-label': label, maxlength: '500', inputmode: 'url', spellcheck: 'false', autocomplete: 'off' });
    const add = async (event) => { event.preventDefault(); if (input.value.trim()) await save([...items, input.value.trim()]); };
    return h('div', { class: 'stack' }, card(
      fixed.map((x) => row(show(x), 'Ajoutée dans les réglages du conteneur')),
      items.map((x) => row(show(x), '', editable ? btn('Retirer', () => save(items.filter((y) => y !== x)), '', { 'aria-label': `Retirer ${show(x)}` }) : null)),
      items.length || fixed.length ? null : empty(none)),
    editable ? h('form', { class: 'row', onsubmit: add }, h('span', { class: 'grow add' }, input), h('button', { type: 'submit', class: 'btn', text: 'Ajouter' })) : null);
  }

  async function access(box) {
    const [settings, devices, blocked, tunnel] = await Promise.all([request('/api/settings'), request('/api/devices'),
      request('/api/security/blocked').catch(() => ({ blocked: [] })), request('/api/tunnel').catch(() => ({ managed: false }))]);
    const reload = () => { if (box.isConnected) open('acces', box); };
    const tunnelBox = h('div', { class: 'stack' });
    const rows = blocked.blocked || [];
    box.replaceChildren(
      section('À la maison', card(
        toggle('Demander un code sur le réseau de la maison', 'Chaque TV doit alors utiliser les codes de son appareil.', Boolean(devices.require_token), async (value) => {
          if (value && !devices.devices.length && !devices.access_token_env
            && !(await confirmBox('Aucun appareil', 'Sans appareil, plus aucune TV ne pourra lire tes playlists.', 'Activer', true))) return false;
          const ok = await attempt(() => request('/api/devices/settings', 'PUT', { require_token: value }), value ? 'Code obligatoire' : 'Code facultatif à la maison');
          if (ok) await ui.loadBase();
          return ok;
        }),
        toggle('Tailscale compte comme la maison', 'Tes appareils Tailscale ont le même accès que chez toi, sans code.', Boolean(settings.tailscale_local), async (value) => {
          if (value && !(await confirmBox('Tailscale compte comme la maison ?', 'Évite si tu as partagé ton réseau Tailscale avec d’autres personnes : elles auraient aussi accès à cette page.', 'Activer'))) return false;
          return saveSettings({ tailscale_local: value }, 'Enregistré');
        }, !settings.editable))),
      ...(tunnel.managed ? [section('Regarder hors de chez toi', tunnelBox)] : []),
      section('Mes adresses publiques', muted('Si tu utilises déjà un reverse proxy (Nginx Proxy Manager, Traefik, Caddy…).'),
        addressList(settings.public_hosts || [], { none: 'Aucune adresse.', placeholder: 'tv.mondomaine.fr', label: 'Adresse publique à ajouter', editable: settings.editable, show: (x) => `https://${x}`,
          save: async (list) => { if (await saveSettings({ public_hosts: list }, 'Adresses enregistrées')) { await ui.loadBase(); reload(); } } })),
      section('Adresses bloquées', muted('Après 10 mauvais codes, une adresse est bloquée 15 minutes.'),
        card(rows.length ? rows.map((r) => row(r.ip, `Encore ${duration(r.seconds)}`, btn('Débloquer', async () => { if (await attempt(() => request('/api/security/unblock', 'POST', { ip: r.ip }), 'Adresse débloquée')) reload(); })))
          : empty('Aucune adresse bloquée.'))));
    if (tunnel.managed) renderTunnel(tunnelBox, tunnel);
  }

  let pendingHost = '';  // adresse choisie, en attente de l'autorisation dans Cloudflare
  function renderTunnel(box, t) {
    const again = (next) => { if (box.isConnected) renderTunnel(box, next); };
    const act = (path, done, body) => attempt(async () => again(await request(`/api/tunnel/${path}`, 'POST', body)), done);
    const url = `https://${t.hostname}`;
    const ready = Boolean(t.tunnel_id && t.hostname);
    const parts = [];
    if (!t.available) parts.push(h('p', { class: 'note', text: 'L’outil Cloudflare manque dans cette installation : mets à jour l’image Docker.' }));
    else if (ready) {
      parts.push(card(row(url, t.connected ? 'Connecté. Mets cette adresse comme serveur dans TiviMate, avec les codes de l’appareil.' : !t.enabled ? 'Arrêté' : t.error ? `Déconnecté : ${t.error}` : 'Connexion en cours…',
        btn('Copier', () => ui.copy(url)), btn(t.enabled ? 'Arrêter' : 'Démarrer', () => act(t.enabled ? 'stop' : 'start')),
        btn('Supprimer', async () => { if (await confirmBox('Supprimer le tunnel ?', 'Les TV hors de chez toi n’auront plus accès.', 'Supprimer', true)) act('remove', 'Tunnel supprimé'); }, 'bad'))));
    } else if (t.login_pending && t.login_url) {
      parts.push(h('div', { class: 'card pad stack' }, h('p', { text: 'Connecte-toi à Cloudflare, choisis ton domaine, puis clique sur « Authorize ». La suite se fait toute seule.' }),
        h('div', { class: 'row' }, h('a', { class: 'btn main', href: t.login_url, target: '_blank', rel: 'noopener noreferrer', text: 'Ouvrir Cloudflare' }))));
    } else {
      const input = h('input', { type: 'text', maxlength: '253', placeholder: 'tv.mondomaine.fr', inputmode: 'url', spellcheck: 'false', 'aria-label': 'Adresse à créer', value: pendingHost });
      const connect = async (event) => {
        event.preventDefault();
        const host = input.value.trim().toLowerCase().replace(/^https?:\/\//, '').replace(/\/.*$/, '');
        if (!/^([a-z0-9-]+\.)+[a-z]{2,}$/.test(host)) { toast('Il faut une adresse comme tv.mondomaine.fr', true); return; }
        pendingHost = host;
        await attempt(async () => {
          const next = await request('/api/tunnel/login', 'POST');
          again(next);
        });
      };
      parts.push(h('div', { class: 'card pad stack' }, h('p', { text: 'Avec un domaine chez Cloudflare, tes TV peuvent se connecter de partout. Un code d’appareil est toujours demandé.' }),
        h('form', { class: 'row', onsubmit: connect }, h('span', { class: 'grow add' }, input), h('button', { type: 'submit', class: 'btn main', text: 'Connecter' })),
        muted('L’offre gratuite de Cloudflare n’est pas faite pour beaucoup de vidéo : pour un usage quotidien, préfère Tailscale.')));
    }
    if (t.login_error && !t.login_pending && !t.logged_in) parts.push(h('p', { class: 'note bad', text: t.login_error }));
    box.replaceChildren(...parts);
    const waiting = t.login_pending || (t.enabled && !t.connected && ready);
    if (t.logged_in && pendingHost && !t.tunnel_id) {
      // Autorisation donnée : création du tunnel et de l'adresse, sans autre clic.
      const hostname = pendingHost;
      pendingHost = '';
      box.append(h('p', { class: 'muted', role: 'status', text: `Création de https://${hostname}…` }));
      act('setup', 'Accès à distance prêt', { hostname }).then((ok) => { if (!ok) request('/api/tunnel').then(again).catch(() => {}); });
    } else if (waiting) {
      setTimeout(async () => { if (box.isConnected) { try { again(await request('/api/tunnel')); } catch (_) { again(t); } } }, 3000);
    }
  }

  async function guides(box) {
    const settings = await request('/api/settings');
    box.replaceChildren(muted('Le programme vient d’abord de ton fournisseur. Ces guides complètent les chaînes de tes groupes.'),
      addressList(settings.epg_sources || [], { fixed: settings.epg_env_sources || [], none: 'Aucun guide ajouté.', placeholder: 'https://…/guide.xml.gz', label: 'Adresse d’un guide XMLTV', editable: settings.editable,
        save: async (list) => { if (await saveSettings({ epg_sources: list }, 'Guides enregistrés, utilisés à la prochaine mise à jour') && box.isConnected) open('guides', box); } }));
  }

  // --------------------------------------------------------- sauvegardes
  async function backups(box) {
    const reload = () => { if (box.isConnected) open('sauvegardes', box); };
    const { backups: rows } = await request('/api/backups');
    const plan = h('div', { class: 'stack' });
    const file = h('input', { type: 'file', accept: 'application/json,.json', 'aria-label': 'Fichier de sauvegarde', onchange: async () => {
      if (!file.files[0]) return;
      try { restore({ backup: JSON.parse(await file.files[0].text()) }, file.files[0].name); } catch (_) { toast('Ce fichier n’est pas une sauvegarde', true); }
      file.value = '';
    } });
    const origin = (b) => ({ manual: 'Faite par toi', update: `Avant la mise à jour en ${b.version}`, 'pre-restore': 'Avant un retour en arrière' })[b.reason] || 'Automatique';
    box.replaceChildren(
      section('Revenir en arrière', muted('Une copie complète garde tes playlists, tes appareils, tes personnes et tes abonnements. Le serveur en fait une avant tes changements, au plus une par heure, et avant chaque mise à jour.'), card(rows.length ? rows.map((b) => {
        const when = b.created_at ? dateTime(b.created_at) : b.name;
        return row(when, `${origin(b)}. ${plural(b.playlists, 'playlist', 'playlists')}, ${plural(b.devices, 'appareil', 'appareils')}${b.complete ? '' : '. Copie d’avant la 4.1, sans les personnes ni les abonnements'}`,
          b.complete ? btn('Revenir à cette copie', () => goBack(b, when), '', { 'aria-label': `Revenir à la copie du ${when}` })
            : btn('Restaurer', () => restore({ name: b.name }, when, b.devices), '', { 'aria-label': `Restaurer la copie du ${when}` }),
          iconBtn('x', `Supprimer la copie du ${when}`, async () => {
            if (await confirmBox('Supprimer cette copie ?', when, 'Supprimer', true) && await attempt(() => request(`/api/backups/${encodeURIComponent(b.name)}`, 'DELETE'), 'Copie supprimée')) reload();
          }));
      }) : empty('Aucune copie pour le moment.')),
      h('div', { class: 'row' }, btn('Faire une copie maintenant', async () => { if (await attempt(() => request('/api/backups', 'POST'), 'Copie enregistrée')) reload(); }))),
      section('Fichier sur mon ordinateur', muted('Contient tes playlists, tes appareils et tes personnes, sans tes abonnements. À garder pour toi : les codes de tes TV sont dedans.'),
        h('div', { class: 'row' }, h('a', { class: 'btn', href: '/api/backup', download: '', text: 'Télécharger une sauvegarde' }), btn('Restaurer un fichier', () => file.click()), h('span', { hidden: true }, file))),
      section('Liste complète des chaînes', muted('Toutes les chaînes de tes abonnements, sans aucun code.'),
        h('div', { class: 'row' }, [['csv', 'Excel (CSV)'], ['json', 'JSON'], ['txt', 'Texte']].map(([format, text]) => h('a', { class: 'btn', href: `/api/catalog/channels-export?format=${format}`, download: '', text })))));

    /** Retour complet : montre ce qui va changer, puis remet tout comme sur la copie. */
    async function goBack(b, when) {
      let data;
      try { data = await request('/api/backups/restore', 'POST', { name: b.name, exact: true, dry_run: true }); } catch (error) { toast(error.message, true); return; }
      const words = { added: 'revient', updated: 'reprend ses anciens réglages', removed: 'disparaît' };
      const groups = [['Playlists', data.playlists], ['Appareils', data.devices], ['Personnes', data.people], ['Abonnements', data.providers]]
        .map(([title, list]) => [title, list.filter((x) => x.action !== 'kept')]).filter(([, list]) => list.length);
      const answer = await openDialog(`Revenir au ${when} ?`, h('div', { class: 'stack' },
        data.same ? h('p', { text: 'Rien n’a changé depuis cette copie.' })
          : groups.length ? h('div', { class: 'cols' }, groups.map(([title, list]) => h('section', { class: 'sec half' }, h('h3', { text: title }),
            h('ul', { class: 'plain' }, list.map((x) => h('li', {}, x.name, h('span', { class: `muted small${x.action === 'removed' ? ' warn' : ''}`, text: ` ${words[x.action]}` })))))))
            : h('p', { text: 'Seuls des réglages généraux changent.' }),
        data.token_changed ? h('p', { class: 'note', text: data.requires_token ? 'Un code sera demandé à toutes les TV.' : 'Le code ne sera plus obligatoire à la maison.' }) : null,
        data.same ? null : muted('Ce que tu as changé depuis sera perdu. Ton état actuel est d’abord copié : tu pourras y revenir. Telegram et le tunnel Cloudflare ne changent pas.')), [
        ...(data.same ? [] : [{ text: 'Choisir quoi reprendre', value: 'part', left: true }]),
        { text: data.same ? 'Fermer' : 'Annuler', value: null },
        ...(data.same ? [] : [{ text: 'Revenir à cette copie', kind: 'main', run: () => attempt(() => request('/api/backups/restore', 'POST', { name: b.name, exact: true, revision: data.revision }), 'Tout est revenu comme avant') }])]);
      if (answer === 'part') { restore({ name: b.name }, when, b.devices); return; }
      if (answer) { await ui.afterProviders(); reload(); }
    }

    /** Simule d'abord (rien n'est modifié), montre le résultat, puis applique la même demande avec sa révision. */
    async function restore(source, label, hasDevices = false) {
      const path = source.name ? '/api/backups/restore' : '/api/restore';
      const mode = h('select', {}, choices([['merge', 'Ajouter à mes playlists actuelles'], ['replace', 'Remplacer mes playlists actuelles']], source.name ? 'replace' : 'merge'));
      const devices = h('select', {}, choices([['keep', 'Garder mes appareils actuels'], ['merge', 'Ajouter ceux de la sauvegarde'], ['replace', 'Remplacer mes appareils et leurs codes']], hasDevices ? 'merge' : 'keep'));
      const withPeople = Boolean(source.backup && source.backup.sharing);
      const sharing = h('select', {}, choices([['keep', 'Garder mes personnes actuelles'], ['replace', 'Remplacer par celles de la sauvegarde']], 'keep'));
      let assignments = {}, ready = null, ticket = 0;
      const simulate = async () => {
        const mine = ++ticket;
        ready = null;
        plan.replaceChildren(muted('Calcul du résultat…'));
        const body = { ...source, mode: mode.value, device_mode: devices.value, sharing_mode: sharing.value, assignments };
        let data;
        try { data = await request(path, 'POST', { ...body, dry_run: true }); } catch (error) {
          if (mine === ticket) plan.replaceChildren(h('p', { class: 'note bad', text: error.message }));
          return;
        }
        if (mine !== ticket) return;
        const label2 = { added: 'ajouté', updated: 'modifié', removed: 'retiré', kept: 'identique' };
        const left = data.playlists.filter((p) => p.action !== 'removed');
        const lost = [...data.playlists, ...data.devices, ...(data.people || [])].filter((x) => x.action === 'removed').length;
        const notes = [];
        if (lost) notes.push(`${plural(lost, 'élément actuel sera retiré', 'éléments actuels seront retirés')}.`);
        if (data.conflicts.length) notes.push(`Déjà configurés, donc gardés tels quels : ${data.conflicts.join(', ')}.`);
        if (devices.value === 'replace') notes.push('Les TV dont le code change devront être reconnectées.');
        if (data.token_changed) notes.push(data.requires_token ? 'Un code sera demandé à toutes les TV.' : 'Le code ne sera plus obligatoire.');
        const orphans = [...new Set([...data.detached, ...Object.keys(assignments).map(Number)])];
        plan.replaceChildren(
          h('div', { class: 'cols' }, [['Playlists', data.playlists], ['Appareils', data.devices], ...(data.people ? [['Personnes', data.people]] : [])].map(([title, list]) => h('section', { class: 'sec half' }, h('h3', { text: title }),
            h('ul', { class: 'plain' }, list.length ? list.map((x) => h('li', {}, x.name, h('span', { class: `muted small${x.action === 'removed' ? ' warn' : ''}`, text: ` ${label2[x.action]}` }))) : h('li', { class: 'muted', text: 'Aucun' }))))),
          ...notes.map((text) => h('p', { class: 'note', text })),
          ...orphans.map((i) => field(`Playlist pour ${data.devices[i].name}`, h('select', { onchange: (e) => { assignments = { ...assignments }; if (e.target.value) assignments[i] = e.target.value; else delete assignments[i]; simulate(); } },
            choices([['', 'Choisir…'], ...left.map((p) => [p.slug, p.name])], assignments[i] || '')))));
        if (!data.detached.length) ready = { ...body, revision: data.revision };
      };
      for (const select of [mode, devices, sharing]) select.addEventListener('change', () => { assignments = {}; simulate(); });
      simulate();
      const done = await openDialog(`Restaurer « ${label} »`, h('div', { class: 'stack' }, h('div', { class: 'fields' }, field('Playlists', mode), field('Appareils', devices), withPeople ? field('Personnes et connexions', sharing) : null), plan,
        muted('Une copie de l’état actuel est faite avant de restaurer.')), [
        { text: 'Annuler', value: null },
        { text: 'Restaurer', kind: 'main', run: async () => {
          if (!ready) { toast('Choisis d’abord une playlist pour chaque appareil', true); return false; }
          return attempt(() => request(path, 'POST', ready), 'Restauration terminée');
        } }]);
      if (done) { await ui.loadBase(); reload(); }
    }
  }

  // --------------------------------------------------------- diagnostic
  async function diagnostic(box) {
    const [settings, audit, streams] = await Promise.all([request('/api/settings'), request('/api/audit').catch(() => null), request('/api/streams').catch(() => ({}))]);
    const results = h('div', { class: 'stack' });
    const report = h('div', { class: 'stack' });
    const WORDS = { ok: 'Bon', warn: 'À surveiller', error: 'Problème' };
    const run = async () => {
      results.replaceChildren(muted('Vérification en cours, jusqu’à une minute…'));
      try {
        const data = await request(`/api/diagnostic${ui.spaceQuery()}`, 'POST');
        const bad = data.results.filter((r) => r.status === 'error').length;
        results.replaceChildren(h('p', { class: bad ? 'note bad' : 'note good', role: 'status', text: bad ? `${plural(bad, 'problème trouvé', 'problèmes trouvés')}.` : 'Aucun problème trouvé.' }),
          card(data.results.map((r) => h('div', { class: 'item' }, h('div', { class: 'grow' }, h('strong', { text: r.label }), h('span', { class: 'muted small', text: r.detail })), h('span', { class: `state ${r.status}`, text: WORDS[r.status] || 'Ignoré' })))),
          h('div', { class: 'row' }, btn('Copier le rapport', () => ui.copy(data.results.map((r) => `[${r.status}] ${r.label} : ${r.detail}`).join('\n')))));
      } catch (error) { results.replaceChildren(h('p', { class: 'note bad', text: error.message })); }
    };
    const showAudit = (r) => {
      if (!r) { report.replaceChildren(muted('Aucun contrôle fait pour le moment.')); return; }
      const dead = r.dead || [];
      report.replaceChildren(muted(`Dernier contrôle le ${dateTime(r.checked_at)} : ${nf(r.ok)} sur ${nf(r.tested)} répondent.${r.stopped_reason ? ` ${r.stopped_reason}` : ''}`),
        ...(dead.length ? [card(dead.map((d) => row(d.name, `${d.group || 'Groupe'}, ${d.status}${d.backup_name ? `. Version de secours : ${d.backup_name}` : ''}`)))] : []));
    };
    showAudit(audit && audit.report);
    const m = state.status && state.status.runtime;
    const aside = Object.keys(streams.health_quarantined || {}).length;
    box.replaceChildren(
      section('Tout vérifier', muted('Teste ton abonnement, tes chaînes et le programme TV. Les tests de lecture sont sautés si quelqu’un regarde.'),
        h('div', { class: 'row' }, slowBtn('Lancer la vérification', 'Vérification…', run, 'main')), results),
      section('Mes groupes de chaînes', h('div', { class: 'row' }, slowBtn('Contrôler maintenant', 'Contrôle en cours…', () => attempt(async () => showAudit((await request('/api/audit/run', 'POST')).report)))), report,
        card(toggle('Contrôler la nuit', 'Une chaîne à la fois, seulement si personne ne regarde. Prévient sur Telegram.', Boolean(settings.nightly_probe), (v) => saveSettings({ nightly_probe: v }, 'Enregistré'), !settings.editable),
          aside ? row('Versions mises de côté', `${plural(aside, 'version instable est évitée', 'versions instables sont évitées')} pour le moment.`, btn('Les réessayer', async () => { if (await attempt(() => request('/api/streams/health/reset', 'POST', {}), 'Elles seront réessayées') && box.isConnected) open('diagnostic', box); })) : null)),
      section('Serveur', card(
        h('label', { class: 'opt' }, h('span', {}, h('strong', { text: 'Mise à jour de la liste des chaînes' })), h('select', { disabled: !settings.editable, onchange: (e) => saveSettings({ cache_hours: Number(e.target.value) }, 'Enregistré') },
          choices([[0, 'Réglage du conteneur'], [6, 'Toutes les 6 h'], [12, 'Toutes les 12 h'], [24, 'Une fois par jour'], [48, 'Tous les 2 jours'], [72, 'Tous les 3 jours']], settings.cache_hours || 0))),
        toggle('Garder les logos sur le serveur', 'Ils s’affichent plus vite sur la TV.', Boolean(settings.logo_proxy), (v) => saveSettings({ logo_proxy: v }, 'Enregistré'), !settings.editable)),
      m ? muted(`Démarré depuis ${duration(m.uptime_seconds || 0)}, ${nf(Math.round(m.ram_mb || 0))} Mo de mémoire utilisés.`) : null));
  }

  // --------------------------------------------------------- historique
  const filter = { provider: 'all', device: '', sort: 'seconds' };
  /** Ce qui s'est passé pendant une lecture : attente au démarrage, coupures du fournisseur, changements de version. */
  const hitches = (r) => [
    r.open_ms >= 3000 ? `premières données après ${nf(Math.round(r.open_ms / 1000))} s${r.refused ? ' (abonnement encore occupé)' : ''}` : '',
    !r.playback && r.resumes ? plural(r.resumes, 'reprise signalée', 'reprises signalées') : '',
    ui.playbackText(r, true)];
  async function history(box) {
    const params = new URLSearchParams({ provider: filter.provider, sort: filter.sort });
    if (filter.device) params.set('device', filter.device);
    const data = await request(`/api/history?${params}`);
    const providers = data.by_provider || [], devices = data.by_device || [];
    if (filter.device && !devices.some((d) => d.id === filter.device)) { filter.device = ''; return history(box); }
    const pick = (key, label, list) => h('select', { 'aria-label': label, onchange: (e) => { filter[key] = e.target.value; open('historique', box); } }, choices(list, filter[key]));
    const watched = (r) => [`${duration(r.seconds)}`, plural(r.count, 'fois', 'fois'), r.devices && r.devices.length && !filter.device ? r.devices.slice(0, 3).join(', ') : ''].filter(Boolean).join(', ');
    box.replaceChildren(
      h('div', { class: 'row' }, pick('device', 'Appareil', [['', 'Tous les appareils'], ...devices.map((d) => [d.id, d.label])]),
        providers.length > 1 || filter.provider !== 'all' ? pick('provider', 'Abonnement', [['all', 'Tous les abonnements'], ...providers.map((p) => [String(p.id), p.name])]) : null,
        pick('sort', 'Trier par', [['seconds', 'Les plus longues'], ['count', 'Les plus fréquentes'], ['recent', 'Les plus récentes']])),
      muted('Le classement compte les lectures d’au moins 20 secondes. Les anciennes données peuvent inclure des essais sans image.'),
      h('div', { class: 'cols' },
        section('Les plus regardées', card((data.top || []).length ? data.top.map((r) => row(r.label, watched(r))) : empty('Aucune lecture.'))),
        section('Changements signalés', card((data.unstable || []).length ? data.unstable.map((r) => row(r.label, plural(r.switches, 'changement', 'changements'))) : empty('Aucun changement enregistré.')))),
      section('Dernières lectures', card((data.entries || []).length ? data.entries.slice(0, 50).map((r) => row(r.label, [dateTime(r.started_at), r.kind === 'hls' ? 'HLS' : r.kind === 'live' ? 'MPEG-TS' : '', r.seconds < 60 ? `${r.seconds} s` : duration(r.seconds), r.device_label, r.backup && (!r.playback || r.playback.version) ? 'sur un abonnement de secours' : '', ...hitches(r)].filter(Boolean).join(', '))) : empty('Aucune lecture.'))),
      ...(data.total ? [h('div', { class: 'row' }, btn('Effacer cet historique', async () => {
        const some = filter.provider !== 'all' || filter.device;
        if (!(await confirmBox('Effacer l’historique ?', some ? 'Seules les lectures du filtre choisi sont effacées.' : 'Toutes les lectures sont effacées.', 'Effacer', true))) return;
        if (await attempt(() => request(`/api/history/clear?${params}`, 'POST'), 'Historique effacé')) open('historique', box);
      }, 'bad'))] : []));
  }

  const SCREENS = {
    abonnements: ['Abonnements', 'Ajouter, modifier, partager les connexions', subscriptions, 'key'],
    alertes: ['Alertes Telegram', 'Fin d’abonnement, pannes, résumé de la semaine', alerts, 'bell'],
    acces: ['Accès à distance', 'Regarder hors de chez toi, codes, adresses bloquées', access, 'globe'],
    guides: ['Guides TV', 'Ajouter des programmes en plus de ceux du fournisseur', guides, 'guide'],
    sauvegardes: ['Sauvegardes', 'Copier, revenir en arrière, exporter', backups, 'save'],
    diagnostic: ['Diagnostic', 'Vérifier que tout marche, mises à jour', diagnostic, 'pulse'],
    historique: ['Historique', 'Ce qui a été regardé depuis 30 jours', history, 'clock'],
  };
  function open(id, box) {
    return SCREENS[id][2](box).catch((error) => {
      if (box.isConnected) box.replaceChildren(h('p', { class: 'note bad', text: error.message }), h('div', { class: 'row' }, btn('Réessayer', () => open(id, box))));
    });
  }
  return {
    has: (id) => Object.hasOwn(SCREENS, id),
    links: () => h('div', { class: 'tiles' }, Object.entries(SCREENS).filter(([id]) => id !== 'abonnements').map(([id, [title, text, , mark]], i) => h('a', { class: 'link-row', href: `#reglages/${id}` },
      h('span', { class: `tile c${i}` }, icon(mark)), h('span', { class: 'grow' }, h('strong', { text: title }), h('span', { class: 'muted small', text })), icon('next')))),
    render(id) {
      const box = h('div', { class: 'stack wide', id: 'settings-box' }, muted('Chargement…'));
      ui.page(true, h('a', { class: 'back', href: '#reglages' }, icon('back'), 'Réglages'), h('h1', { text: SCREENS[id][0] }), box);
      open(id, box);
    },
  };
};
