/* Contrôle silencieux du serveur. Aucun lien de lecture, ni code d'appareil dans ce panneau. */
'use strict';
window.veilleBar = ({h, btn, state, request, openDialog, toast}) => {
  const box = h('div', {class:'veille-bar'});
  const api = '/api/veille';
  const time = at => new Date(at * 1000).toLocaleTimeString('fr-FR');
  const short = v => v == null ? 'Mesure en cours' : (v > 0 ? '+' : '') + v + ' ms';
  const status = h('span', {class:'small muted'});
  const button = btn('Surveillance silencieuse', show);
  box.append(status, button);
  function paint(value) {
    status.textContent = value?.running ? [value.channel, value.status, value.provider && 'Abonnement ' + value.provider,
      value.elapsed && Math.floor(value.elapsed / 60) + ' / ' + value.minutes + ' min'].filter(Boolean).join(' · ')
      : value?.ended ? 'Dernier contrôle · ' + value.channel + ' · ' + value.status : 'Tester une chaîne sans diffuser le son';
    button.textContent = value?.running ? 'Suivre la surveillance' : 'Surveillance silencieuse';
  }
  paint(state.streams?.watch);
  box.refresh = paint;
  async function show() {
    const body = h('div', {class:'stack veille-body'});
    const warning = h('p', {class:'small', role:'alert'});
    const dialog = openDialog('Surveillance silencieuse', [body, warning]);
    let timer, debounce, sequence = 0;
    dialog.then(() => { clearTimeout(timer); clearTimeout(debounce); sequence++; });
    const text = v => h('p', {class:'small muted', text:v});
    const field = (label, node) => h('label', {class:'field'}, label, node);
    const option = (id, label) => h('option', {value:id, text:label});
    const fail = err => { warning.textContent = err.message; };
    const metric = (label, n) => h('div', {}, h('strong', {text:n}), h('span', {class:'small muted', text:label}));
    async function act(data, ctrl) {
      ctrl.disabled = true;
      warning.textContent = '';
      try {
        const value = await request(api, 'POST', data);
        if (body.isConnected) draw(value);
        paint(value);
      } catch (e) { fail(e); }
      finally { ctrl.disabled = false; }
    }
    function setup() {
      const devices = state.devices.filter(d => d.playlist && !d.paused && !d.schedule_blocked);
      if (!devices.length) return body.replaceChildren(text('Associe une playlist à un appareil disponible pour lancer une veille.'));
      const device = h('select', {}, option('', 'Choisir un appareil'), devices.map(d => option(d.id, d.name)));
      const search = h('input', {type:'search', placeholder:'Nom de la chaîne', autocomplete:'off'});
      const channels = h('select', {disabled:true});
      const minutes = h('select', {}, [5,15,30,60].map(n => option(String(n), n + ' min')));
      const start = btn('Démarrer la veille', () => act({action:'start', device:device.value, sid:channels.value, minutes:Number(minutes.value)}, start), 'main', {disabled:true});
      function update() {
        const id = ++sequence;
        clearTimeout(debounce);
        start.disabled = channels.disabled = true;
        channels.replaceChildren(option('', device.value ? 'Recherche…' : 'Choisis d’abord un appareil'));
        warning.textContent = '';
        if (!device.value) return;
        debounce = setTimeout(async () => {
          try {
            const params = new URLSearchParams({device:device.value, q:search.value.trim()});
            const data = await request(api + '?' + params);
            if (id !== sequence || !body.isConnected) return;
            channels.replaceChildren(option('', data.channels.length ? 'Choisir la version' : 'Aucune chaîne trouvée'),
              ...data.channels.map(c => option(c.id, c.name + ' · Abo. ' + c.provider + ' · ' + c.id)));
            channels.disabled = !data.channels.length;
          } catch (e) { if (id === sequence) fail(e); }
        }, 240);
      }
      device.onchange = search.oninput = update;
      channels.onchange = () => { start.disabled = !channels.value; };
      update();
      body.replaceChildren(text('Le serveur utilise une place sur l’abonnement et s’arrête si une TV démarre. Tu peux fermer cette fenêtre pendant le test.'),
        field('Appareil et droits de lecture',device), field('Chercher dans sa playlist',search), field('Chaîne et version',channels),
        field('Durée',minutes),text('Le serveur respecte les secours de cet appareil. Si le compteur est indisponible, il attend jusqu’à cinq minutes avant de renoncer.'), start);
    }
    async function refresh() {
      try {
        const value = await request(api);
        if (!body.isConnected) return;
        paint(value);
        draw(value);
      } catch (e) { fail(e); if (body.isConnected) timer = setTimeout(refresh, 5000); }
    }
    function draw(v) {
      clearTimeout(timer);
      if (!v.available) return body.replaceChildren(text('Le décodeur FFmpeg est indisponible sur ce serveur.'));
      if (!v.running && !v.ended) return setup();
      const a = v.analysis;
      const label = v.running ? 'Arrêter la veille' : 'Nouveau contrôle';
      const action = btn(label, () => v.running ? act({action:'stop'}, action) : setup(), v.running ? 'bad' : 'main');
      const report = btn('Télécharger le bilan', () => {
        const link = h('a', {download:'surveillance-' + (v.started || v.ended) + '.json'});
        link.href = URL.createObjectURL(new Blob([JSON.stringify(v, null, 2)], {type:'application/json'}));
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      });
      const heading = [v.device, v.provider && 'Abonnement ' + v.provider, v.source].filter(Boolean).join(' · ');
      const line = [v.status, v.started && time(v.started), v.ended && time(v.ended)].filter(Boolean).join(' · ');
      body.replaceChildren(h('strong',{text:v.channel}),text(heading),text(line),
        h('progress', {max:String(v.minutes * 60), value:String(Math.min(v.minutes * 60, v.elapsed || 0)), 'aria-label':'Avancement'}),
        h('div', {class:'veille-metrics'}, metric('Fragments', v.segments), metric('Bascules', v.switches),
          metric('Images fixes', v.stills), metric('Silences', v.silences), metric('Avertissements', v.errors),
          metric('Évolution A/V', short(a?.drift_ms))),
        text(a?.state === 'actif' ? (a.fixed && a.quiet ? 'Image fixe et silence en cours' : a.drift ? 'Dérive durable détectée' : a.av ? 'Image et son décodés sur la source actuelle' : 'Décodage en cours')
          : a ? 'Décodeur · ' + a.state : 'En attente du flux'),
        text('Alertes combinées · ' + (v.combined || 0) + ' · Le relais cherche un secours après 5 s de gel avec silence, ou deux épisodes distincts de 1 s de chevauchement en 30 s.'),
        text('Un plan fixe de 2 s ou un silence de 0,3 s est compté séparément. Les horloges ne mesurent pas le décalage sur la TV.'),
        h('div', {class:'row'}, action, report),
        h('div', {class:'veille-log'}, [...v.events].reverse().map(e => h('div', {}, h('time', {text:time(e.at)}), h('span', {text:e.text})))));
      if (v.running) timer = setTimeout(refresh, 3500);
    }
    await refresh();
  }
  return box;
};
