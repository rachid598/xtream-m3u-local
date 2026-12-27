/* Journal local. Le navigateur interroge uniquement l'interface d'administration. */
'use strict';
window.lectureJournal = ({ h, btn, openDialog, request, toast, profile, name }) => {
  const box = h('div', { class: 'journal stack' });
  const url = '/api/lecture?profile=' + encodeURIComponent(profile);
  const stamp = at => new Date(at).toLocaleString('fr-FR', {
    day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit'
  });
  const labels = {
    still: 'Image presque immobile', motion: 'Retour du mouvement', silence: 'Passage silencieux',
    sound: 'Retour du son', drift: 'Dérive audio et vidéo durable', 'drift-end': 'Horloges stabilisées',
    decoded: 'Image et son décodés sur le serveur',
    'av-freeze': 'Image fixe et silence simultanés pendant au moins 5 s',
    'av-repeat': 'Deux gels avec silence en 30 s',
    'av-hold': 'Nouvelle alerte combinée · délai entre deux essais de secours',
    start: 'Ouverture', stop: 'Fin de lecture', replaced: 'Lecture remplacée', expired: 'Session HLS inactive',
    limit: 'Limite locale atteinte', cooldown: 'Nouvel essai différé', denied: 'Source non autorisée',
    manifest: 'Liste HLS reçue', variant: 'Variante HLS reçue', segment: 'Fragment transmis', 'segment-cache': 'Fragment en cache',
    'segment-gap': 'Liste rechargée sans nouveau fragment transmis', 'segment-return': 'Fragments à nouveau transmis',
    'hls-stuck': 'Liste HLS figée', 'seg-fail': 'Fragments manquants', 'seg-loop': 'Fragments répétés',
    'client-closed': 'Connexion au lecteur fermée', open: 'Flux ouvert', refused: 'Requête refusée',
    network: 'Erreur de liaison', invalid: 'Réponse invalide', retry: 'Nouvel essai', switch: 'Bascule',
    attempt: 'Essai de source', received: 'Données reçues', 'av-progress': 'Audio et vidéo en progression',
    lag: 'Envoi au lecteur ralenti', stalled: 'Flux sans réponse', ended: 'Fin du flux reçu', failed: 'Échec de lecture',
    busy: 'Refus ou limitation', 'no-video': 'Image absente', 'no-audio': 'Son absent', 'audio-shift': 'Son décalé',
    'audio-gaps': 'Coupures répétées de la piste audio',
    'video-gaps': 'Ruptures répétées de la piste vidéo',
    'video-gap': 'Saut d’horloge vidéo', 'video-loss': 'Paquets vidéo manquants',
    'video-loop': 'Séquence vidéo en boucle', 'video-slate': 'Image fixe envoyée en accéléré',
    'no-backup': 'Toutes les autres versions autorisées sont écartées',
    pts: 'Image figée', null: 'Paquets vides', 'low-bitrate': 'Débit insuffisant', slow: 'Débit en baisse',
    manual: 'Bascule demandée', full: 'Secours indisponible', internal: 'Erreur du serveur'
  };
  const layers = { upstream: 'Côté fournisseur', downstream: 'Vers le lecteur', server: 'Serveur', playback: 'Lecture' };
  const normal = new Set(['open', 'manifest', 'variant', 'segment', 'segment-cache', 'received', 'start', 'stop', 'expired', 'replaced']);
  function eventNode(e) {
    const hint = e.status === 403 ? 'Accès refusé, cause non précisée' : e.status === 429 ? 'Trop de requêtes' : '';
    const format = e.mode === 'hls' ? 'HLS' : e.mode === 'live' ? 'MPEG-TS' : '';
    const details = [layers[e.layer], format, e.session && 'Lecture ' + e.session,
      e.source && (e.previous ? e.previous + ' → ' + e.source : 'Source ' + e.source),
      e.ms != null && e.ms + ' ms', e.send_ms > 0 && 'Envoi au lecteur en ' + e.send_ms + ' ms',
      e.gap_ms && (e.gap_ms < 1000 ? e.gap_ms + ' ms' : (e.gap_ms / 1000).toLocaleString('fr-FR') + ' s'), hint].filter(Boolean);
    return h('div', { class: 'log-row' }, h('time', { text: stamp(e.at) }),
      h('div', {}, h('strong', { text: (labels[e.kind] || e.kind) + (e.status ? ' · HTTP ' + e.status : '') }),
        h('div', { class: 'muted small', text: details.join(' · ') })));
  }
  function display(data) {
    if (!data.available) {
      box.replaceChildren(h('p', { class: 'note', text: 'Journal indisponible. Vérifie le stockage du serveur. La diffusion reste indépendante.' }));
      return;
    }
    const samples = data.samples;
    const list = h('div', { class: 'log-list' });
    const check = h('input', { type: 'checkbox' });
    function update() {
      const events = data.events.filter(e => check.checked || !normal.has(e.kind));
      list.replaceChildren(...events.slice(0, 100).map(eventNode));
      if (!events.length) list.append(h('p', { class: 'muted', text: 'Aucun événement à afficher dans les dernières traces.' }));
    }
    check.addEventListener('change', update);
    update();
    const changes = samples.filter((r, i) => !i || ['used', 'local', 'capacity', 'stale', 'status'].some(k => r[k] !== samples[i-1][k]));
    box.replaceChildren(
      h('p', { class: 'muted small', text: 'Le fournisseur indique un total sans identifier les écrans. Un écart peut venir du zapping, du mode HLS ou d’une lecture directe.' }),
      data.dropped ? h('p', { class: 'note', text: data.dropped + ' événements perdus depuis le démarrage.' }) : null,
      h('div', {}, h('h3', { text: 'Occupation au moment du relevé' }),
        !samples.length ? h('p', { class: 'muted', text: 'Premier relevé en attente.' }) :
          h('div', { class: 'log-list usage' }, changes.slice(0, 100).map(r =>
            h('div', { class: 'log-row' }, h('time', { text: stamp(r.at) }),
              h('div', {}, h('strong', { text: r.stale ? 'Compteur indisponible' + (r.status ? ' · HTTP ' + r.status : '')
                : 'Fournisseur ' + r.used + '/' + (r.capacity || '?') + ' · Serveur ' + r.local }),
              r.gap ? h('div', { class: 'small difference', text: 'Écart de ' + r.gap + (r.gap > 1 ? ' connexions' : ' connexion') }) : null)))),
        h('small', { class: 'muted', text: 'Dernier relevé et changements récents. Actualisation du compteur chaque minute.' })),
      h('div', {}, h('h3', { text: 'Événements récents' }),
        h('label', { class: 'row small' }, check, 'Inclure les transferts et les ouvertures'), list),
      h('p', { class: 'muted small', text: 'Conservation locale jusqu’à 7 jours. L’export contient les mesures et jusqu’à 10 000 événements récents sans adresse, nom ni code d’accès.' }));
  }
  async function load() {
    box.replaceChildren(h('p', { text: 'Lecture du journal…' }));
    try { display(await request(url)); } catch (e) { box.textContent = e.message; }
    return false;
  }
  async function download() {
    try {
      const data = await request(url + '&detail=1');
      if (!data.available) throw new Error('Journal indisponible');
      const href = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: 'application/json' }));
      h('a', { href, download: 'lecture-abonnement-' + profile + '-' + Date.now() + '.json' }).click();
      setTimeout(() => URL.revokeObjectURL(href), 30000);
    } catch (e) { toast(e.message, true); }
    return false;
  }
  openDialog('Journal · ' + name, box, [
    { text: 'Actualiser', left: true, run: load }, { text: 'Exporter le journal', run: download }, { text: 'Fermer', kind: 'main' }
  ]);
  load();
};
