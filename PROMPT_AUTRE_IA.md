# Consigne de reprise pour une autre IA

Reprends **Xtream M3U Local** en lisant la [passation à jour](PASSATION_IA.md), la [feuille de route](FEUILLE_DE_ROUTE.md) et le [journal des versions jusqu’à la 5.0.6](https://github.com/rachid598/xtream-m3u-local/blob/v5.0.6/CHANGELOG.md). Le bilan date du 27 décembre 2026. Vérifie la branche, le commit et la version réellement installée avant de conclure.

La base publiée de ce bilan est [v5.0.6](https://github.com/rachid598/xtream-m3u-local/tree/v5.0.6). La branche par défaut utilise encore le programme 4.3.2. L’[aperçu HLS](https://github.com/rachid598/xtream-m3u-local/tree/codex/apercu-video-hls) sert à tester l’affichage. Il ne constitue pas une version installée.

La priorité est d’expliquer ce que le serveur observe entre la réception du flux et la TV. Reproduis le cas d’une liste HLS active sans nouvel envoi vidéo avec le faux fournisseur. Vérifie le premier fragment, les requêtes partielles, le cache, la pause, la reprise et la bascule. Ne présente jamais un compteur, une liste ou des octets transmis comme la preuve que quelqu’un voit et entend le programme.

Protège les playlists personnelles, les occurrences dans plusieurs groupes, l’ordre, les identifiants permanents, les réservations et les secours autorisés de chaque écran. Conserve une seule image pour les deux types d’installation et des données indépendantes. Teste aussi une configuration simple. Les données de démonstration doivent rester fictives.

Pour les prochaines décisions, distingue constat, hypothèse, test local, publication et installation. Explique en français simple le résultat, les limites et le moyen de revenir en arrière. Un document de reprise ne vaut pas autorisation de changer un serveur, de lancer une lecture réelle ou de publier une nouvelle version.
