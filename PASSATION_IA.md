# Reprendre Xtream M3U Local

**Point de reprise du 27 décembre 2026** · [Feuille de route](FEUILLE_DE_ROUTE.md) · [Consigne courte](PROMPT_AUTRE_IA.md) · [Exploitation sur Unraid](PROMPT_HERMES_UNRAID.md)

## Où reprendre

Deux installations indépendantes utilisent la même image `ghcr.io/rachid598/xtream-m3u-local:5.0.6`. L’une utilise la vue foyer avec plusieurs abonnements. L’autre garde l’interface précédente et un réglage plus simple. Les données, identifiants, catalogues et copies de sécurité restent locaux à chaque installation.

| Repère | Ce qu’on peut en déduire |
| --- | --- |
| [Code publié en 5.0.6](https://github.com/rachid598/xtream-m3u-local/tree/v5.0.6) · [historique détaillé](https://github.com/rachid598/xtream-m3u-local/blob/v5.0.6/CHANGELOG.md) | Base reproductible au commit `0016435`. Les deux contrôles GitHub Actions ont réussi ([premier passage](https://github.com/rachid598/xtream-m3u-local/actions/runs/52124608576), [second passage](https://github.com/rachid598/xtream-m3u-local/actions/runs/52124704189)). |
| Branche par défaut au moment du bilan | Elle contient encore le programme 4.3.2. La mise à jour des documents ne change ni cette version ni le canal Docker. Vérifier `app/__init__.py` avant tout travail. |
| [Plan initial de la 5.0](https://github.com/rachid598/xtream-m3u-local/blob/8a69ad5ce6f8377dc3eb26ed1b27dc46ddc70050/PLAN_5.0.md) | Les dessins expliquent le besoin. La réalisation conserve les deux présentations et les règles existantes. Certaines idées du plan initial restent des propositions. |

**Priorité actuelle** — Aider une personne à comprendre ce que le serveur sait pendant une lecture, sans couper une TV qui fonctionne. Le prochain diagnostic concerne une liste HLS qui avance encore longtemps après le dernier envoi vidéo détecté. Voir la [feuille de route et ses scénarios de test](FEUILLE_DE_ROUTE.md).

## Ce qui a changé

| Étape | Résultat |
| --- | --- |
| 4.1 – 4.2 | Copies complètes, simulation de restauration, reprise d’un direct TS compatible et estimation de la réserve de lecture pour tolérer les arrivées par rafales. |
| 4.2.1 | L’accueil distingue une tentative, un changement effectif et une reprise sur la même version. Il indique l’origine, la cible, le motif et les pistes reçues. Corrections du démarrage sans octet et de l’affichage mobile. |
| 4.3.0 | Les versions de secours partent des droits de la playlist et de l’appareil. À disponibilité comparable, un autre serveur passe avant un autre compte du même serveur. « Voir comme sur la TV » permet de vérifier les candidats. |
| 4.3.1 – 4.3.2 | Journal local par abonnement, compteurs fournisseur et serveur distincts, format réellement demandé, préférence TS par appareil, traitement du direct complet demandé avec une plage HTTP et surveillance des coupures de son. |
| 5.0.0 | Vue foyer facultative. Une personne peut avoir plusieurs TV et chaque TV garde sa playlist, son principal et ses secours. On peut attribuer les accès en partant de la personne ou de l’abonnement. |
| 5.0.1 – 5.0.2 | Ruptures vidéo répétées, boucles de séquences, contrôle de la reprise au retour du lecteur, réduction des confirmations répétitives, commande manuelle débloquée et indication des secours épuisés. |
| 5.0.3 | Les gros fragments HLS sont transmis en une requête. Le relais distingue fragment complet, interruption, saut d’horloge et vidéo qui se répète. |
| 5.0.4 | Surveillance silencieuse, FFmpeg dans l’image, détection plus rapide des listes figées, dérive audio/vidéo, relevés d’occupation décalés entre comptes. |
| 5.0.5 | Un gel et un silence doivent se recouvrir pendant 5 s ou former deux épisodes distincts d’au moins 1 s en 30 s pour ce motif de bascule. Les autres motifs restent indépendants. Délai de 60 s entre tentatives pour ce motif. |
| 5.0.6 | Les secours automatiques écartent les éditions de pays contradictoires avant la limite de huit versions. L’épinglage définit la référence. Un pays inconnu reste un cas à surveiller. |

## Règles à préserver

- **La TV est l’unité de contrôle.** Regrouper deux écrans sur une même fiche ne transfère ni playlist, ni place réservée, ni droit. Vérifier les exclusions, le mélange autorisé, la sélection individuelle, la capacité et les réservations, y compris à la reconnexion, en lecture partagée ou après un changement manuel.
- **Une même chaîne peut figurer dans plusieurs groupes.** Ajouter une occurrence à un groupe personnalisé doit préserver les autres occurrences, leur ordre, les numéros, les favoris, le guide et les versions épinglées. La recherche hors catégorie reste limitée aux sources éligibles de cet écran. Ne jamais emprunter la playlist d’une autre personne.
- **Les deux parcours se rejoignent.** Dans Personnes, choisir la TV, la playlist, le principal et les secours ensemble. Dans Abonnements, tester puis choisir les écrans. Un nouvel abonnement de la vue foyer ne doit ouvrir aucun accès implicite. Vérifier toute perte de couverture avant validation. Les choix du direct doivent laisser films et séries intacts.
- **Une seule image Docker.** Chaque installation conserve son volume `/data`, ses variables, ses accès et son interface. Les ports habituels sont 7777 pour les lecteurs et 7778 pour la gestion. Les liens M3U/XMLTV et les codes Xtream déjà saisis doivent rester valides.
- **Téléviseurs prioritaires.** Commencer par les mesures passives. La surveillance silencieuse utilise une connexion réelle et du débit. Elle cède la place à la TV. N’ouvrir aucun flux supplémentaire pour vérifier un simple libellé.
- **Confidentialité.** Garder en privé sauvegardes, catalogues, captures réelles, adresses, noms, codes, horaires de lecture et exports du journal. Les exemples et tests publics utilisent des données fictives. Les anciennes révisions Git peuvent conserver d’anciennes informations.

## Vérifications déjà réalisées

- Sur le premier échantillon de 65 entrées sans secours en 4.2.1, la 4.3.0 a trouvé 11 correspondances supplémentaires pour 7 chaînes distinctes. Les mêmes chaînes peuvent compter dans plusieurs groupes. C’est une mesure historique.
- Le passage des deux installations en 5.0.6 a été contrôlé séparément avec sauvegardes, simulations de restauration et comparaisons des configurations. La seconde installation a conservé la vue précédente. Un ancien appareil peut acquérir la valeur par défaut `links=lan` pendant la simulation. Vérifier le sens de cette différence avant toute écriture.
- Après sauvegarde, deux groupes personnalisés OTT sont passés de 87 à **142 chaînes chacun**. Les 55 ajouts ont tous au moins un secours, dont 53 sur un autre abonnement. Au total, 139 sur 142 ont un secours. Les trois autres restent visibles. Les 167 règles de nom incluent 25 règles sans résultat au moment du contrôle.
- Les exports des huit appareils de cette installation ont été relus. Les occurrences déjà présentes dans les autres groupes, leurs numéros et leurs ordres de secours ont été conservés, ainsi que les cinq autres playlists et les trois réservations. Le contrôle porte sur les exports. La disponibilité réelle des sources dépend du moment de la lecture.
- Deux observations HLS d’une heure ont isolé des pannes différentes. En 5.0.3, environ 30 s séparaient deux fragments, dont 1,58 s pour changer de source. En 5.0.4, le décodeur a retrouvé les deux pistes 1,82 s après le rejet d’une liste inutilisable. Ces mesures concernent deux incidents distincts. Elles ne mesurent ni le gain entre versions ni la durée d’un gel à l’écran.
- Un compteur fournisseur a parfois renvoyé HTTP 404 alors que les fragments continuaient à arriver. Une occupation supérieure au nombre de lectures locales ne permet pas d’identifier les autres connexions. Il faut relier chaque réponse à la bonne opération avant de conclure.

## Diagnostiquer une lecture

1. Relever le format de la session sur l’accueil. Les liens M3U peuvent viser le TS alors qu’un lecteur Xtream choisit HLS. Avec **Direct Xtream → MPEG-TS en priorité**, le serveur annonce TS en premier au prochain rafraîchissement du compte. Le lecteur garde le choix. Le réglage est réversible avec **Choix du lecteur**.
2. En HLS, distinguer demande de liste, séquence qui avance, envoi d’un fragment et décodage. La durée de session et le total d’octets incluent les listes. Un cache peut servir de la vidéo. Un arrêt des demandes de fragments peut être lié au lecteur. Il ne justifie à lui seul aucune bascule.
3. En TS continu, distinguer données entrantes, progression des horloges, incidents de pistes et lenteur d’écriture vers le lecteur. Une file pleine peut venir d’une pause, du réseau ou du lecteur. Une boucle peut transporter des octets et des dates nouvelles.
4. Corréler `boot`, `session`, `provider` et `source` dans le journal. Séparer `attempt`, `switch`, `segment`, `segment-cache`, `segment-gap`, `segment-return` et `decoded`. Contrôler les événements perdus ou tronqués. `at` est en millisecondes Unix, `checked_at` et `playback.segment_at` en secondes.
5. Le serveur peut décoder des pistes et observer une variation de leur écart. Cela ne démontre ni la synchronisation initiale des lèvres, ni la restitution par le téléviseur. Une observation périmée ne décrit plus la lecture en cours.

## Où intervenir dans la 5.0.6

| Domaine | Points d’entrée |
| --- | --- |
| Playlist, périmètre et correspondances | `app/builder.py`, `app/custom.py`, `app/secours.py`, `app/foyer.py`, `app/xtream_emu.py` |
| Relais TS et HLS, reprise et état de session | `app/server.py`, `app/streams.py`, `app/hls.py`, `app/hlsvideo.py`, `app/raccord.py` |
| Analyse et surveillance | `app/signalwatch.py`, `app/video.py`, `app/telemetry.py`, `app/veille.py` |
| Accueil, journal, personnes et groupes | `app/static/foyer.js`, `app/static/nouvelle.js`, `app/static/nouvelle-journal.js`, `app/static/nouvelle-playlist.js` |
| Sauvegarde et comparaison | `app/backups.py`, `app/restoration.py`, `app/rangement.py`, `app/web.py` |

### Avant de livrer

Sur la révision visée, utiliser Python 3.13, FFmpeg et le faux fournisseur local. Le serveur Python reste en bibliothèque standard, l’interface en HTML/CSS/JS sans framework, avec une politique CSP stricte.

```sh
python -m unittest discover -s tests -t . -v
for f in app/static/*.js; do node --check "$f" || exit 1; done
```

Lancer les scénarios `tests/e2e_*.mjs` avec Playwright contre `python -m tools.demo` en suivant les options indiquées par chaque scénario. Vérifier les deux interfaces sur téléphone et ordinateur. Les tests de navigateur sont distincts du workflow Docker. La campagne locale 5.0.6 a recensé 674 tests et 16 problèmes Windows déjà présents sur la référence. Les tests Linux de la version publiée ont réussi. Ne pas annoncer une validation Windows intégrale.

Pour toute évolution des listes, comparer à catalogue constant les sorties par TV et leurs candidats de secours. `rangement.snapshot()` contient des codes et doit rester en mémoire ou en lieu privé. `compare()` vérifie le contenu et l’ordre visibles. Compléter ce contrôle par une comparaison des droits, des routes, des réservations et des exports M3U. Une nouvelle playlist ou un nouvel appareil demande aussi une vérification explicite. Voir le [guide de déploiement et de retour arrière](PROMPT_HERMES_UNRAID.md).
