# Changelog

Format inspiré de « Keep a Changelog ». Les versions suivent le versionnage sémantique.

## [5.0.6] — 2026-12-27

- Les secours automatiques écartent les éditions dont les pays se contredisent, avant la limite des huit versions. Le contrôle porte sur les doublons du groupe, les équivalences validées par le guide, la recherche élargie et les sources individuelles.
- Une version épinglée reste prioritaire et détermine l’édition des secours. Les noms personnalisés et les numéros n’interviennent pas dans cette comparaison.
- Le format des données, les groupes, les appareils et leurs autorisations restent inchangés. Certaines chaînes peuvent avoir moins de secours.

## [5.0.5] — 2026-12-27

- Le relais compare les périodes de gel et de silence sur les horloges du programme. Une coïncidence de 5 s ou deux coïncidences distinctes d’au moins 1 s en 30 s déclenchent la recherche d’un secours en HLS et MPEG-TS compatibles.
- Le choix respecte la playlist, les droits de chaque écran et les réservations. Une alerte combinée seule ne place pas la chaîne en quarantaine pour les autres utilisateurs. Les tentatives sur ce motif sont espacées d’une minute sur la lecture.
- L’accueil et le journal précisent le motif. La surveillance silencieuse conserve les alertes de la version précédente lors du changement de source.
- Aucun changement de format pour les listes, appareils ou affectations.

## [5.0.4] — 2026-12-27

- HLS repère plus vite une liste qui n’avance plus lorsque le lecteur la redemande et ne reçoit plus de nouveau fragment. Une pause du lecteur ou des requêtes groupées ne suffisent pas.
- En direct MPEG-TS en clair, un décodage local recherche les images fixes et les silences. Une variation durable de l’écart entre les horloges audio et vidéo est signalée à partir de 250 ms pendant 10 s. Ces indices seuls ne forcent pas de bascule.
- Les interrogations des compteurs sont décalées entre comptes. L’accueil distingue les lectures du serveur, le dernier relevé du fournisseur et les erreurs HTTP.
- La surveillance silencieuse suit une chaîne pendant 5, 15, 30 ou 60 minutes. Elle utilise la playlist et les secours de l’appareil choisi, refuse de démarrer pendant une lecture et cède sa place à une TV. Le dernier bilan peut être téléchargé.
- L’image Docker inclut FFmpeg. Les listes, les réservations et les autorisations existantes ne demandent aucune conversion.

## [5.0.3] — 2026-12-27

- HLS : les fragments de plus de 8 Mio sont transmis depuis la réponse en cours, y compris sans taille annoncée. La limite du cache reste inchangée. Un fragment incomplet ne confirme pas une reprise.
- Sur les fragments HLS MPEG-TS en clair avec une piste vidéo identifiée, le journal relève les sauts d’horloge d’au moins 480 ms dans le fragment. Deux ruptures en 20 s ou trois en 90 s, ou une séquence vidéo qui tourne en boucle, déclenchent la recherche d’un secours au prochain chargement de la liste. Une pause propre au lecteur reste invisible au serveur.
- Le choix reste limité au plan de chaque appareil. Les droits et la capacité sont vérifiés avant de changer de fournisseur. Un rechargement du lecteur conserve le secours actif. Aucun changement de configuration des playlists ou des comptes.

## [5.0.2] — 2026-12-26

- En MPEG-TS, le serveur repère les courtes séquences vidéo qui se répètent malgré des dates en progression. Il utilise un historique limité d’empreintes de paquets vidéo en mémoire. Un plan fixe en temps réel ne suffit pas à déclencher la détection d’une page d’attente accélérée.
- Quand toutes les autres versions autorisées sont écartées, l’accueil indique « Secours épuisés ». Le serveur évite de relancer indéfiniment la même boucle et conserve les droits de la playlist.
- L’accueil distingue une attente vers le lecteur d’une absence de données en entrée. La commande « Changer de flux » peut interrompre une écriture bloquée vers la TV. Le lecteur doit encore se reconnecter.
- L’arrivée du son et de la vidéo en blocs séparés ne produit plus une succession de confirmations de reprise.

## [5.0.1] — 2026-12-26

- En direct MPEG-TS, trois ruptures vidéo distinctes en douze secondes (pertes de paquets ou sauts d’horloge d’au moins 600 ms) peuvent déclencher un secours. Une anomalie isolée ne suffit pas. Le serveur ne voit pas les gels produits uniquement par le décodeur de la TV.
- Détection d’une dérive son/image d’au moins 750 ms pendant dix secondes après apprentissage d’un écart stable sur une piste audio et une piste vidéo identifiées.
- Une demande de changement manuel après une minute de lecture ne peut plus annuler sa propre mise à l’écart. La fermeture d’un autre lecteur ne l’efface pas non plus.
- L’accueil rattache la reconnexion à la version précédente, indique la cause et distingue les données reçues du retour des pistes audio et vidéo. Les lectures partielles signalent aussi les ralentissements d’envoi au lecteur dans le journal.
- Aucun changement de playlist, d’autorisation ou de configuration requis.

## [5.0.0] — 2026-12-26

- Vue foyer sur demande avec quatre rubriques, activité du direct et occupation par abonnement. Ouvrir `/?ui=5` puis Réglages pour la choisir sur ce serveur. `/?ui=2` reste disponible.
- Une personne peut regrouper plusieurs TV sans déplacer leurs listes ni leurs réservations. Les noms de la vue foyer sont distincts des titulaires des réservations classiques.
- Sources du direct sélectionnables par appareil depuis Personnes ou Abonnements. Une attribution vérifie que le catalogue conserve au moins une source pour chaque chaîne. Le choix du direct ne modifie ni les films ni les séries.
- Un nouvel abonnement ajouté dans la vue foyer ne complète aucune TV automatiquement. Les listes qui autorisent le mélange et les secours hors catégorie peuvent l'utiliser sur les TV explicitement choisies.
- Utiliser les copies complètes du serveur pour sauvegarder le classement et les règles. Revenir à la présentation précédente conserve les préférences de lecture. Pour annuler ces préférences, choisir « Reprendre les règles de la playlist » sur la TV concernée.

## [4.3.2] — 2026-12-26

- En direct MPEG-TS, une demande de flux complet `Range: bytes=0-` bénéficie aussi du tampon et de la reprise du direct lorsque le partage est actif. Les lectures partielles, les films et le HLS conservent leur traitement.
- Sur les directs surveillés, la continuité des paquets et des dates audio est vérifiée avant l’échantillonnage vidéo. Trois anomalies distinctes en douze secondes sur une piste audio unique déclenchent la recherche d’un secours éligible. Ce contrôle ne mesure pas le volume restitué par le téléviseur.
- Une reconnexion rapide du même lecteur sur une autre version autorisée indique la source précédente et compte une bascule après réception du flux. L’accueil attend la progression audio et vidéo pour annoncer la reprise.
- Le bouton « Changer de flux » permet de signaler aussi un son haché. Les listes, les groupes et les droits des appareils restent inchangés.

## [4.3.1] — 2026-12-26

### Stabilité et journal de lecture
- Relevé par abonnement chaque minute, partagé par tous les écrans. L’accueil distingue les lectures du serveur, le compteur fournisseur et l’écart non identifié au moment du relevé. Les erreurs et relevés anciens sont signalés. Le test d’abonnement lit le bon compteur.
- Journal local exportable par abonnement avec heures, états du serveur, refus HTTP, délais de transfert, changements de source et indices de reprise. Écriture en arrière-plan, taille et durée limitées. Aucune adresse, aucun nom ni code d’accès dans ce nouveau journal.
- HLS détecte les listes immobiles malgré le renouvellement des signatures. Une pause du lecteur sans nouveau fragment est signalée séparément. Les liens périmés et les anciennes versions ne peuvent plus alimenter une session hors quota. Les secours restent soumis à la playlist, aux exclusions et aux places autorisées.
- Format réel affiché pour le direct et dans l’historique. Préférence MPEG-TS facultative par appareil Xtream, sans modification des playlists ni des réglages existants.

## [4.3.0] — 2026-12-26

### Secours intelligents
- Avec la bascule activée, le serveur cherche une autre source dans le groupe ou, sur option, dans les autres catégories des abonnements autorisés. Il privilégie un autre serveur à disponibilité comparable, puis un autre abonnement. Les réservations et les exclusions restent prioritaires.
- Certaines variantes d’écriture peuvent fournir un secours si le guide de la cible confirme la chaîne et si l’édition correspond. Les groupes, numéros, favoris et identifiants visibles restent inchangés.
- Les lectures associées à un appareil recalculent leurs sources en TS, HLS et Xtream. Les anciennes adresses, la mémoire des bascules et le partage entre écrans ne peuvent plus ajouter une version hors de la sélection autorisée. Un code d’appareil invalide est refusé, même en local.
- « Voir comme sur la TV » affiche la couverture des groupes perso ou, à défaut, du direct. Filtres par type de secours et indication des versions temporairement écartées.
- Aucun changement du format de sauvegarde. Aucun test de flux en arrière-plan.

## [4.2.1] — 2026-12-26

### Suivi du direct
- L’accueil indique le nom de la version et l’abonnement utilisés, la tentative en cours, la source précédente et le motif. La lecture reste visible dans le profil qui l’a lancée quand un autre abonnement prend le relais.
- « Direct repris » indique que le serveur a reçu de nouveaux horodatages vidéo et de l’audio après la reprise MPEG-TS. Une liste HLS reçue est indiquée séparément. L’affichage sur la TV dépend du lecteur.
- Le dernier incident d’une lecture terminée reste visible dix minutes. L’historique distingue les essais, les changements de flux et les reprises sur la même version. Les anciens compteurs restent identifiés comme des signalements.
- Dans « Voir comme sur la TV », ouvrir une chaîne pour lire les sources prévues, y compris les secours du même abonnement.

### Corrections
- Adapter le sélecteur d’espace aux abonnements dont le nom dépasse la largeur d’un téléphone.
- Si le fournisseur répond avec succès mais ne donne aucun octet au démarrage, essayer le secours avant de déconnecter la TV.
- Conserver les paquets MPEG-TS fragmentés au démarrage et lors d’une reprise. Une réponse de longueur connue ne limite plus le direct récupérable à la première connexion.
- Plafonner l’attente apprise lors des silences du fournisseur en respectant les délais explicites plus longs.
- Vérifier la capacité et les réservations avant le secours d’une variante HLS. Fermer le fichier temporaire du guide après un échec réseau.
- Aucun changement de format des playlists, des appareils ou des personnes. Les liens des lecteurs restent valables.

## [4.2.0] — 2026-12-26

### Corrections : son, image et zapping
- **La TV n'est plus déconnectée quand le fournisseur coupe.** Avant, une coupure ou un changement de version fermait la connexion et la TV devait rouvrir la chaîne. Maintenant le serveur rouvre le flux et reprend exactement là où la TV en était, sans trou d'image ni de son si elle a encore quelque chose à jouer. Vaut aussi pour passer sur une version de secours au même format. Si la définition ou le son sont différents, la TV se reconnecte comme avant.
- **Des chaînes saines étaient coupées pour rien.** Beaucoup de fournisseurs envoient le direct par paquets de plusieurs secondes. Le silence entre deux paquets passait pour une panne au bout de 6 secondes. Le serveur regarde maintenant ce qu'il reste à jouer à la TV. La surveillance du son ajoutée en 3.47.2 pouvait se tromper de la même façon.
- **Plus de coupure pour revenir à la meilleure version** : elle est reprise à la prochaine ouverture de la chaîne.
- **Zapping raté quand le fournisseur libère tard sa connexion.** Au 4e essai vers la même adresse, une chaîne saine était déclarée en panne et remplacée par une autre version. Et un refus dû à notre propre zapping bloquait l'abonnement 30 secondes : c'est 3 maintenant.
- **Zapping lent et vidéo saccadée pendant la mise à jour des catalogues** : changer de chaîne n'attend plus la fin des calculs, surtout avec plusieurs abonnements, et la lecture d'un gros catalogue ne bloque plus la vidéo.
- Tampons réseau laissés au système : ils étaient plafonnés trop bas pour un fournisseur éloigné. Un deuxième écran sur la même chaîne démarre sur une image complète.
- Deux mises à jour simultanées du catalogue pouvaient se gêner (« Copie du catalogue live non enregistrée »).

### Nouveauté
- **Historique** : chaque lecture dit si l'image a tardé, combien de coupures du fournisseur ont été rattrapées et combien de fois la version a changé.

## [4.1.0] — 2026-12-25

### Nouveauté
- **Revenir en arrière** (nouvelle interface, Réglages → Sauvegardes) : chaque copie du serveur est maintenant complète. Elle garde aussi les personnes, le partage des connexions, les réglages et les abonnements ajoutés dans l'interface. « Revenir à cette copie » montre ce qui va changer, copie l'état actuel, puis remet tout d'un coup. Une coupure pendant l'opération ne laisse jamais un mélange. Telegram et le tunnel Cloudflare ne sont pas touchés.
- **Copie automatique avant chaque mise à jour**, faite au premier démarrage de la nouvelle version. Ces copies et celles que tu demandes ne sont plus chassées par les copies automatiques.
- Le fichier à télécharger contient aussi les personnes et le partage des connexions, à reprendre ou non lors d'une restauration.
- **Images numérotées** : chaque version publiée a son étiquette (`:4.1.0`), pour remettre une version précise sur Unraid.

### Correction
- Les copies automatiques étaient faites après un changement : une suppression par erreur pouvait n'avoir aucune copie juste avant. L'état est maintenant copié avant une série de changements (au plus une copie par heure), et aussi pour les personnes, les abonnements et les réglages.

## [4.0.0] — 2026-12-25

### Nouveauté
- **Écran « Personnes »** (nouvelle interface, à la place d'« Appareils »). Une carte par personne : ce que montre son écran avec le programme en cours, ou depuis quand il est éteint, sa playlist et ses appareils. Les personnes qui ont leur connexion sont en haut, celles qui se partagent le secours en dessous, avec « Libre » ou « Occupé ». Les appareils qui ne sont encore à personne restent en bas, avec « Donner à quelqu'un ».
- **Une page par personne** : connexion réservée en un interrupteur, playlist, qualité, horaires et pause, appliqués à tous ses appareils, y compris au prochain ajouté. On y change de version une chaîne figée, on arrête une lecture, on voit ce qui a été regardé récemment, et « Envoyer ses codes » prépare le message à partager.
- **Rien à convertir** : les personnes déjà saisies dans « Une par personne » apparaissent d'elles-mêmes, et ce réglage reste dans Réglages → Abonnements. Changer pour une playlist d'un autre abonnement déplace la connexion réservée avec la personne.
- API : `GET/POST /api/people`, `PUT/DELETE /api/people/<prénom>`, `person` à la création d'un appareil, `ids=` sur `/api/now`. L'historique retient l'identifiant de l'appareil : le renommer ne perd plus ses lectures.

## [3.47.2] — 2026-12-25

### Nouveauté
- **La bascule automatique surveille aussi le son.** Elle ne regardait que l'image. Si le son disparaît environ 10 secondes alors que l'image continue, ou si l'horloge du son s'écarte de plus de 5 secondes de celle de l'image, la chaîne passe à une autre version, comme pour une image figée. Demande l'option « Changer de version si une chaîne coupe » et au moins une version de secours. Un silence envoyé par la chaîne elle-même ne peut pas être détecté.

## [3.47.1] — 2026-12-25

### Correction
- **Son décalé, puis plus de son** : quand la TV lisait un peu moins vite que le fournisseur n'envoyait (Wi-Fi, tampon du lecteur plein), le serveur jetait des morceaux du flux, son compris. Plus rien n'est jeté : le serveur ralentit au rythme de la TV. Sur une chaîne partagée entre plusieurs écrans, un écran trop en retard (16 Mo) est déconnecté et se reconnecte, sans gêner les autres.
- **Coupure du fournisseur sur une chaîne sans version de secours** : le serveur recollait un nouveau flux à la suite de l'ancien, avec une autre horloge, ce qui pouvait décaler ou couper le son. Il ferme maintenant la connexion et le lecteur se reconnecte, comme pour les chaînes avec secours. `FAILOVER_MODE=splice` garde l'ancien comportement, pour un lecteur qui ne se reconnecte pas seul (VLC).
- Une TV lente ne fait plus passer une chaîne pour lente ou figée.

## [3.47.0] — 2026-12-25

### Changement
- **La nouvelle interface s'ouvre par défaut.** L'ancienne reste disponible : Réglages → « Revenir à l'ancienne interface ». Le choix est gardé par navigateur.
- **Nouvelle apparence**, claire et sombre, sur ordinateur et téléphone : logos des chaînes partout (accueil, playlists, choix des chaînes, programme), une couleur par playlist et par appareil, relief, interrupteurs dans les options, police Figtree embarquée (licence OFL, aucun appel extérieur).
- **Accueil** : chaque connexion de l'abonnement est un écran, allumé avec sa chaîne ou libre, avec le prénom de la personne à qui elle est donnée. Une rangée « À la télé en ce moment » montre les émissions en cours.

### Correction
- Partage des connexions : les gestionnaires de mots de passe (Dashlane, 1Password, LastPass) sont priés de ne plus ouvrir leur fenêtre par-dessus les appareils à cocher.

## [3.46.0] — 2026-12-25

### Nouveauté
- **Une connexion par personne** (nouvelle interface, Réglages → Abonnements → Modifier → Partage des connexions) : chaque connexion d'un abonnement peut être donnée à une personne, avec ses appareils ; les autres servent de secours. Le deuxième écran d'une personne remplace le premier, sans jamais prendre la connexion d'une autre personne ni le secours. Vaut aussi pour le secours automatique entre abonnements. Sans ce réglage, rien ne change.

## [3.45.0] — 2026-12-25

### Correction
- **La nouvelle interface ne renvoie plus vers l'ancienne** : huit boutons ouvraient encore l'ancienne interface, faute d'écran équivalent. Ces écrans existent maintenant dans la nouvelle, et seul « Revenir à l'ancienne interface » en sort.

### Nouveauté (nouvelle interface)
- **Réglages** : Abonnements (ajout, modification, codes, connexions gardées), Alertes Telegram, Accès à distance (code obligatoire, Tailscale, tunnel Cloudflare, adresses publiques et bloquées), Guides TV, Sauvegardes (copies, restauration avec aperçu, exports), Diagnostic et Historique.
- **Playlist, onglet Ordre** : groupes tout prêts (TNT, Bouquet Canal+, Maroc, Sport…) ou créés à la main, numérotation des chaînes, favoris, liste des chaînes réglées à la main. Un groupe encore vide peut recevoir ses chaînes en un clic.
- **Playlist, onglets Options et Programme** : règles automatiques, format, replay, logos, secours étendu ; chaînes sans programme TV et choix de leur guide.
- **Crayon à côté de chaque chaîne** : nom, numéro, logo, groupe, favori et programme TV au même endroit.
- **Appareil** : l'adresse IP demandée par Plex se règle aussi ici.

L'ancienne interface ne change pas.

## [3.44.0] — 2026-12-25

### Nouveauté
- **Nouvelle interface au choix** : **Réglages (Système) → « Nouvelle interface » → Essayer**. Elle est plus simple : quatre écrans (Accueil, Playlists, Appareils, Réglages), catégories rangées par pays, panneau « Dans ta playlist », codes et QR par application (TiviMate, IPTV Smarters, VLC, Plex / Jellyfin), thèmes clair et sombre. **L'interface actuelle reste celle par défaut**, et « Revenir à l'ancienne interface » y ramène à tout moment. Le choix est gardé dans chaque navigateur ; les playlists, les appareils et les liens sont les mêmes. Les fonctions avancées (abonnements, alertes, tunnel, sauvegardes, groupes personnels, règles, guide) s'ouvrent dans l'interface complète.

### Performances
- **Ouverture plus rapide avec un gros catalogue** : l'interface ne demande plus que les chaînes de l'espace ouvert (et des abonnements mélangés à ses playlists), le serveur prépare la liste d'avance dès que le catalogue est chargé, et sa construction est environ trois fois plus rapide. Aucune requête supplémentaire vers le fournisseur.

## [3.43.2] — 2026-12-25

### Corrections
- **Zapping bloqué 30 s sur un abonnement à une connexion** : quand le fournisseur met un moment à libérer la connexion que le serveur vient de fermer, il refuse la nouvelle chaîne (HTTP 429, 458 ou 509). Ce refus est maintenant réessayé pendant 8 s au plus (3 s si un autre abonnement peut prendre le relais) au lieu de bloquer aussitôt tout l'abonnement. Un abonnement utilisé par une autre application reste refusé immédiatement. Vaut pour MPEG-TS, HLS, films et épisodes.
- **Zapping pendant l'ouverture d'une chaîne lente** : la demande en cours est annulée tout de suite et ne garde plus la connexion du fournisseur. Corrige aussi une erreur `TypeError` dans les journaux.
- **Lecteur qui garde l'ancienne chaîne ouverte sans la lire** : elle est libérée en 0,3 s au lieu d'environ 4 s.

## [3.43.1] — 2026-12-25

### Corrections
- **Zapping instantané & fin des écrans noirs au changement de chaîne** : fermeture immédiate de la socket fournisseur (`SHUT_RDWR` + `close`) au zapping (débloque en < 1 ms une lecture figée au lieu d'attendre 1,5 à 6 s), et désactivation par défaut du délai de grâce (`LIVE_GRACE_SECONDS=0`) pour libérer la connexion fournisseur avant d'ouvrir la chaîne suivante.
- **Alignement MPEG-TS strict sur 188 octets** dans le tampon partagé `LiveHub` (`_consume_ts`) : plus aucun paquet TS coupé en fin de bloc (`65536 % 188 = 112` octets) pouvant désynchroniser le décodeur TV (freezes / écran noir) lors d'un partage ou d'une reprise.
- **Garde-fou anti-gel `TsFreezeDetector` durci** : ignore les flux remuxés sans vrai PTS (`PTS == 0`), scanne intégralement les blocs lors de grosses I-frames 4K/FHD, et relève le seuil par défaut à 20 s (`FAILOVER_FREEZE_SECONDS=20`) pour éviter toute coupure intempestive.

## [3.43.0] — 2026-12-24

### Nouveauté
- **Quota d’écrans par appareil** (`Écrans max simultanés` sur la fiche Appareil, ex. `1 écran max`) : empêche un appareil (ou ses identifiants partagés sur un 2ᵉ écran) de consommer plus que son quota, sans jamais couper un autre appareil ni la connexion de secours. La limite est aussi annoncée dans l’API Xtream (`max_connections`) et conservée lors des sauvegardes et restaurations simulées.

## [3.42.0] — 2026-12-22

### Nouveauté
- **Simuler une restauration** affiche les changements d’un fichier JSON ou d’un instantané avant toute écriture. Une simulation périmée ne peut pas écraser une modification plus récente.

### Corrections
- La fusion garde les appareils configurés et leurs codes. Une TV privée de playlist peut être réaffectée avant la confirmation.
- Les instantanés incomplets sont refusés. Une copie préalable est vérifiée et une restauration interrompue entre playlists et appareils est annulée, y compris au redémarrage.
- La dernière copie lisible de `playlists.json.bak` est préservée. La rotation trie correctement les sauvegardes créées dans la même seconde.
- L’aperçu TV recherche dans toute la sélection et charge la suite des grands groupes à la demande. Les favoris dédoublonnent les chaînes multigroupes en conservant les épisodes distincts.

## [3.36.4] — 2026-11-29

### Corrigé
- **Test des versions d'une chaîne (🧪)** : une version dont l'abonnement a déjà toutes ses connexions prises n'est plus testée (« ⏸ Non testée »). Avant, le test ouvrait une connexion de trop, ce qui pouvait faire couper la TV en cours par le fournisseur ou bloquer l'abonnement.
- Tests navigateur (`tests/e2e_browser.mjs`, `tests/e2e_profiles.mjs`) remis à jour pour la nouvelle interface (tiroirs repliés, ouverture sur le tableau de bord, sous-onglet Diagnostic) ; ils ne passaient plus depuis 3.36.0 (ils ne tournent pas dans la CI).

## [3.36.3] — 2026-11-28

### Amélioré
- Ouverture instantanée de l'interface : cache mémoire + `ETag`/`304` côté serveur, copie locale (IndexedDB) côté navigateur ; au redémarrage, la copie disque du catalogue reste valable pendant `CACHE_SECONDS` au lieu d'être rafraîchie aussitôt.

## [3.36.2] — 2026-11-28

### Amélioré
- **Remplacement d'un groupe modèle en 1 clic à la même place** (**Mes playlists → Mes groupes**, `app.js::createGroup`) :
  - Cliquer sur un bouton de modèle déjà présent (affiché **`↻ OTT`**, **`↻ Belgique`**, **`↻ Maroc`**…) remplace directement son contenu par la version à jour du modèle **sans changer sa position** dans la playlist ni perdre son identifiant ou les chaînes rangées à la main (`📁`), avec indication du delta (`+N`, `−M`). Plus besoin de supprimer puis recréer le groupe à la main.

## [3.36.1] — 2026-11-27

### Amélioré
- **Nettoyage automatique des noms (« Mode Décodeur »)** (`builder.clean_channel_name` & `app.js::cleanChannelName`) — calibré sur un export réel de 152 314 chaînes multi-abonnements :
  - Correction de `SP⚽RTS` → `SPORTS` (1 548 occurrences nettoyées) et conversion complète des petites capitales & exposants Unicode (`ꜰʜᴅ`, `ᴿᴬᵂ`, `ᴴᴰ`, `ᵁᴴᴰ`, `⁸ᴷ`, `³⁸⁴⁰ᵖ`, `⁽ᴮᴷ⁾`, `ᶜᶦᵗʸ`) — 49 152 occurrences nettoyées ; `quality()` reconnaît désormais aussi `ꜰʜᴅ`, `⁸ᴷ` et `³⁸⁴⁰ᵖ`.
  - Suppression des préfixes multiples ou doublonnés (`VIP:`, `SPO:`, `8K:`, `UHD:`, `F:`, `BE-VIP:`, `|4K| FR|`, `BE: BE VRT 1` → `VRT 1`), qualités collées ou avec slash (`1HD`, `2FHD`, `FHD/SD`, `UHD/4K`), mentions entre crochets/parenthèses (`(LIVE EVENT ONLY)`, `[MULTI-AUDIO]`, `(MULTI-LANGUES)`, `(BK)`, `(13)`, `(STZ)`), et symboles décoratifs (`✦`, `▼`, `▲`, `⚽`, `✟`).
- **Rapprochement des groupes, modèles et déduplication multi-abonnements** (`builder.py` & `app.js`) :
  - Alias canoniques partagés Python/JS (`Euro Sport` → `Eurosport`, `13.ème Rue` → `13ème Rue`, `Canal+ Cinéma(s)` → `Canal+ Cinéma`, `NatGeo` → `Nat Geo`, `Chasse & Pêche` → `Chasse et Pêche`, `Sciences & Vie` → `Science & Vie`, `Planète` → `Planète+`, `Infosport` → `Infosport+`, `Golf` → `Golf+`, `Automoto La Chaîne` → `Automoto`, `Equidia Live` → `Equidia`, `beIN Sports 01` → `beIN Sports 1`, `Telemaroc` → `Tele Maroc`…), augmentant le recouvrement FR inter-fournisseurs tout en gardant `|BEIN AR|` strictement isolé des groupes FR.
  - Correction de `regional_group_key()` sur les exposants `ᵁᴴᴰ` (qui scindaient en `u ...`), ajout des alias `Arrabiaa` → `Athaqafia` et `AD Sports N Premium` → `AD Sports Premium N`.
  - Enrichissement et recalibrage des modèles : **OTT** (exactement les 112 chaînes Généralistes → Canal+ → Cinéma → Canal Play → Séries → Divertissement → Découverte → Jeunesse jusqu'à *Pitchoun Kids Music*, sans flux `[VOD]`/Info/Sport), **Belgique** (56 chaînes francophones : RTBF, RTL, Be 1/Ciné/Séries, DAZN FR, Play Sports FR, VOO Sport World, régionales *Bouké / Canal Zoom / Qu4tre / Ma Télé / No Télé / Télé Sambre / Télé MB*, Radio Vision et Luxembourg *RTL Lux / Eldo TV / Chamber TV*, sans chaînes flamandes), **Francophonie** (Belgique+Luxembourg + Suisse romande *Blue Sport 1–10*, *My Sports 1–9*), **Sport FR**, **Sport AR**, **Bouquet Canal+** et **Maroc**.
- **Fiabilité & couverture du guide EPG** (`builder.py` & `epg.py`) :
  - Rejet des identifiants EPG bidons (`TS`, `0`, `N/A`…) et détection automatique des identifiants **empoisonnés** par le fournisseur (ex. `01tv.fr` attribué à 72 chaînes sans rapport dont beIN Sports 1–8, `100nltv.nl`, `27mediaset.it`, `1plus1.pt`, `ab3.be`, `13eme.rue.fr`) tout en préservant la vraie chaîne correspondante (`01TV`, `100% NL TV`, `AB3`) et tout choix manuel (`epg_manual`).
  - Héritage d'un identifiant EPG valide depuis les doublons fusionnés lors de `dedupe()` (ex. `Al Aoula Inter ᴴᴰ` récupère `AlAoula.ma` depuis la version SD).
  - Rapprochement externe amélioré : préférence au nom cohérent quand l'identifiant fournisseur ne correspond pas à la chaîne, indexation de secours sans suffixe `TV` (`Histoire` ↔ `Histoire TV`, `Museum` ↔ `Museum TV`), et ajout des variantes `2M National/Natioanl` et `Al Aoula Maroc` dans les guides Maroc par défaut.

## [3.36.0] — 2026-11-27

### Ajouté
- **Nouvelle interface moderne, épurée et réorganisée** :
  - **Barre de navigation latérale fixe** (`236 px` sur ordinateur, barre compacte sur mobile) avec badges de compteurs (*Mes playlists*, *Appareils*), bouton de bascule **Thème Sombre / Clair** (`☀ / ☾`) mémorisé localement, et *Catalogue brut* rangé discrètement dans la section *Système*.
  - **Nouvelle page d'accueil « Tableau de bord »** (`#tableau-de-bord`, ouverte automatiquement dès qu'une playlist existe) : 4 tuiles KPI en temps réel (*En direct*, *Abonnements*, *Appareils*, *Alertes Telegram*), *Lectures en cours*, *Abonnement actif*, et *Historique des lectures (30 jours)*.
  - **Formulaires repliables** (`+ Ajouter un appareil`, `+ Ajouter un abonnement`) pour garder les listes lisibles et aérées, et onglet **Réglages** réorganisé avec *Abonnements & Espaces* et *Alertes* en tête.
- **Historique des lectures (30 jours) filtrable et triable par abonnement et par personne / appareil** :
  - Filtres **Abonnement**, **Personne / Appareil** et **Trier par** (*Temps de visionnage*, *Nombre de lectures*, *Plus récentes*), synthèse cliquable **Par abonnement** et **Par personne / appareil**, étiquettes discrètes (`👤`, `🔑`, `🛡️ Secours`), bouton rapide **`🧪`** sur les chaînes à bascules, et effacement ciblé respectant le filtre actif.
- **Pause en 1 clic & QR code local par appareil** (**Appareils**) :
  - Bouton **`⏸️ Pause` / `▶ Reprendre`** sur chaque appareil : suspend immédiatement son accès (HTTP `403` sur M3U et Xtream) et coupe instantanément sa lecture en cours sans supprimer ni changer son mot de passe.
  - Bouton **`📱 QR`** : affiche un QR code SVG généré 100 % localement pour scanner l'URL M3U ou l'adresse serveur Xtream sur téléphone / TV.
- **Test comparatif des versions d'une chaîne & version préférée épinglée** (**Mes playlists → Chaînes** et **Tableau de bord**) :
  - Bouton **`🧪`** (`POST /api/channels/probe`) : teste séquentiellement jusqu'à 6 versions d'une chaîne (statut HTTP, latence en ms, abonnement source, éventuelle quarantaine).
  - Bouton **`📌 Épingler n° 1`** (`item_pinned`) : force ta version préférée en tête sans changer l'identifiant canonique (l'EPG, les favoris et TiviMate restent intacts).
- **Fiabilité adaptative temporaire (en option)** (`adaptive_failover`, sous **Options → Bascule automatique**) :
  - Met temporairement de côté (**30 min à 2 h max**) une version qui décroche plusieurs fois de suite, puis **revient automatiquement sur la HD** dès la fin de la quarantaine (jamais bloqué sur une version basse qualité). Bouton **↺ Réinitialiser la stabilité** (`POST /api/streams/health/reset`) disponible en 1 clic.
- **Alertes Telegram enrichies** (**Réglages → 🔔 Alertes**) :
  - Alerte **Chaîne instable** (si une chaîne bascule 5 fois ou plus pendant une lecture).
  - **Récapitulatif hebdomadaire** automatique chaque dimanche à 20 h (temps cumulé, répartition par personne, top chaînes, bascules et expirations) + bouton **`📊 Récap 7 j`** (`POST /api/alerts/weekly`) pour l'envoyer immédiatement à la demande.
- **Export brut des noms de chaînes de tous les abonnements** (**Réglages → 💾 Sauvegarde & Exports**, `GET /api/catalog/channels-export`) :
  - Exporte en **CSV** (UTF-8 Excel/Python), **JSON** ou **TXT** toutes les chaînes de tous les abonnements configurés (compte 1, 2, 3…) avec `provider_index`, `provider_name`, `category`, `name` brut, `clean_name` (Mode Décodeur), `epg_id` et `stream_id` — sans aucun identifiant, mot de passe ni URL privée. Idéal pour faire des rapprochements et affiner des regex de tri.

## [3.35.0] — 2026-11-27

### Ajouté
- **Alertes automatiques Telegram avec couplage par QR code local** (**Système → 🔔 Alertes**) :
  - Générateur de **QR code SVG 100 % local** en Python pur (`app/qrcode_svg.py`, norme ISO/IEC 18004, zéro dépendance externe, zéro appel tiers, compatible CSP stricte).
  - Connexion simplifiée en 3 étapes : coller le token `@BotFather`, scanner le QR code généré localement et appuyer sur **Démarrer** dans Telegram (`https://t.me/<bot>?start=<code>`) — le serveur détecte automatiquement le `chat_id` via `getUpdates`, enregistre `/data/alerts.json` en permissions `0600` (jamais exporté dans les sauvegardes, token masqué par `redact()`) et bascule l'interface sur **Connecté · Actif**. Connexion manuelle par `chat_id` également disponible en repli.
  - Notifications configurables événement par événement : **expiration d'abonnement** (paliers J-7, J-2 et expiré sur tous les abonnements, sans doublon), **blocage fournisseur** (`HTTP 429` / passage en mode prudent), **déconnexion inattendue du tunnel Cloudflare**, et **sécurité accès distant** (IP bloquée après trop d'essais), plus bouton **Envoyer un test**.
- **Nettoyage automatique des noms de chaînes (« Mode Décodeur »)** (`clean_names`, dans **Options** de chaque playlist, désactivé par défaut pour une rétrocompatibilité totale) :
  - Retire les préfixes pays/fournisseur (`FR:`, `AR:`, `[FR-VIP]`, `|BEIN FR|`), symboles décoratifs (`◉`, `●`, `★`, `▶`) et mentions techniques (`ᴴᴰ`, `ᴿᴬᵂ`, `FHD`, `4K`, `HEVC`, `50FPS`, `*LOCAL*`, `[BACKUP]`) tout en conservant les accents français (`Canal+ Cinéma`, `L'Équipe`, `RMC Découverte`).
  - Dans les groupes personnalisés exacts (« TNT », « Maroc », « OTT », « Canal+ »…), utilise automatiquement le libellé propre du motif (ex. `AR: 2M Natioanl ◉` → `2M`, `AR: ARRYADIA TNT ᴴᴰ *LOCAL*` → `Arryadia TNT`).
  - Les renommages manuels (`✎`) restent toujours prioritaires, et l'aperçu en direct dans l'éditeur reflète immédiatement l'option.
- **Guide XMLTV (`xmltv.php`) pour chaque abonnement (pas seulement le n° 1)** :
  - Les abonnements secondaires (`2..9`) disposent désormais de leur propre cache `xmltv.php` (`/data/epg-provider/<id>/`, téléchargé uniquement quand des chaînes de cet abonnement sont présentes dans une playlist).
  - Les playlists sur un espace membre secondaire ou en mode mélange fusionnent directement les programmes XMLTV de chaque abonnement concerné (avec repli automatique vers les guides externes et l'API Xtream), et la recherche manuelle (`/api/epg/search`) ainsi que l'actualisation couvrent tous les guides fournisseurs.

## [3.34.1] — 2026-11-26

### Modifié
- **Modèle de groupe « Maroc » enrichi (`region: "ar"`)** : ajout de toutes les variantes réelles de chaînes marocaines (`2M National` / `2M Natioanl`, `Arryadia Live`, `Arryadia 1/2/3`, `Arryadia TNT Local`, `Arryadia Olympics`, `Assadissa Moroc`, `Aflam 7`, `Tamazight Moroc`, `MBC 5`, `M24 Maroc`, `Medi 1 Maghreb TV`, `Medi 1 Arabic TV`, `Tele Moroc`, `Al Ons TV`, `TV5` arabe/marocaine sans faux positif FR/PH, `Omar Peche 24/7`) ainsi que les alias régionaux et EPG Open-EPG associés.
- **Mise à jour en un clic d'un modèle déjà présent** : cliquer sur un bouton de modèle (ex. `+ Maroc`) quand le groupe existe déjà dans la playlist complète désormais ce groupe avec les nouveaux noms du modèle et ajoute automatiquement les chaînes manquantes disponibles, sans perdre sa position ni tes réglages.

## [3.34.0] — 2026-11-26

### Ajouté
- **Répartition souple des connexions sur les abonnements multi-connexions** (`max_connections > 1`) :
  - Détection automatique dès le test ou l'ajout/modification d'un abonnement (`POST /api/providers/probe`) : si l'abonnement remonte plus d'1 connexion simultanée (ex. 3 connexions), l'interface propose de réserver `N` connexion(s) pour **l'espace membre de ton choix** (ex. `1` pour *Ma sœur*) et de dédier les autres (`2`) au **secours / mélange** des autres espaces (option masquée automatiquement pour les abonnements à 1 connexion).
  - **Garantie souple (Option B)** dans `StreamManager` : les connexions réservées restent toujours disponibles pour l'espace bénéficiaire (les autres espaces en mélange / débordement ne peuvent jamais dépasser le quota de secours ni couper une connexion réservée). Si les connexions de secours sont libres, l'espace bénéficiaire peut en emprunter une, et le secours la reprend proprement en cas de besoin tout en laissant la connexion garantie intacte.
  - Disponible aussi pour les abonnements de la configuration du conteneur (`XTREAM_URL*`) via le dialogue **Modifier** dans **Système → Abonnements & Espaces**.
  - Affichage du détail de la répartition dans la liste des abonnements et dans **Système → État & Diagnostic** (avec badge `🛡️ Secours` sur les lectures empruntant un autre abonnement).
  - 100 % rétrocompatible : aucun abonnement, playlist, appareil ou réglage existant n'est altéré.

## [3.33.1] — 2026-11-25

### Corrigé
- **Bascule automatique sur un direct partagé entre deux écrans** (mode « enchaînement ») : l'écran qui avait rejoint la chaîne était coupé quand elle se taisait ; il suit maintenant la bascule de l'autre écran (ou bascule lui-même si personne ne reprend), sans renvoyer d'en-têtes.
- **Retour à la meilleure version** : l'écran qui avait ouvert le secours n'est plus coupé quand un autre écran partage ce secours ; il retente la meilleure version avec sa propre connexion.

### Ajouté
- Tests des combinaisons : partage + bascule (modes reconnexion et enchaînement), partage + retour à la meilleure version, partage + chaîne dans plusieurs groupes (copie Xtream) (`tests/test_shared_failover.py`).

## [3.33.0] — 2026-11-24

### Ajouté
- **Partage local d'un flux direct MPEG-TS entre écrans (`LiveHub`)** : deux TV ou téléphones du foyer qui regardent exactement la même chaîne en direct (`/stream/<id>.ts` ou mode Xtream) partagent automatiquement **une seule connexion fournisseur** (`0` connexion supplémentaire, alignement sur frontière de paquet MPEG-TS `0x47`), avec passation de relais transparente si le premier écran quitte la chaîne avant le second (`SHARE_STREAMS=true` par défaut).
- **Débordement automatique multi-abonnements** : dans une playlist en mode « mélange & secours », si l'abonnement principal atteint sa limite de connexions ou renvoie « occupé » (`HTTP 429`, `458` ou `509`) et qu'une version de secours appartient à un second abonnement disponible, la lecture bascule immédiatement sur ce second abonnement au lieu d'échouer.
- **Distinction claire entre « Espace membre séparé » et « Complément / secours »** (Système → Abonnements & Espaces) : un abonnement supplémentaire peut être un espace isolé pour un proche (onglet dédié en haut, avec sa propre couleur d'accent) ou un abonnement de complément/secours discret (aucun onglet inutile en haut, proposé directement dans les playlists « mélange & secours »). Compatibilité totale avec tous les abonnements, playlists et appareils existants (`/data/providers.json`, `XTREAM_URL_2…`, `/data/playlists.json`, `/data/devices.json`, `/data/settings.json`).
- **Aperçu TV final instantané** (nouvel onglet `👁 Aperçu TV` de l'éditeur, `POST /api/playlists/preview`) : affiche le rendu exact tel que reçu par TiviMate / VLC (groupes, ordre, numéros de chaînes, logos HQ, nombre de secours `🔁`, bouton `▶`), même avant d'avoir enregistré la playlist.
- **Filtre « Masquer les contenus adultes (18+ / XXX) »** par playlist (`hide_adult`, dans Options) : écarte automatiquement les catégories et contenus adultes (drapeau `is_adult` du fournisseur, noms et catégories 18+/XXX) dans le direct, les films, les séries, les règles automatiques et les versions de secours.
- **Détection et nettoyage en un clic des ajouts manuels disparus** chez le fournisseur (Contenu → Ajouts et exclusions).
- **Glisser-déposer (`⠿`) et bouton « Placer tout en haut » (`⤒`)** sur « Mes groupes » et « Ordre et noms des groupes », modèles de groupes classés par famille (France, Maghreb & Arabe, Belgique & Suisse, Thématiques) et tiroirs de motifs repliés par défaut sur les grands modèles (OTT, Bouquet Canal+, Nilesat).

### Modifié
- **Refonte visuelle complète de l'interface Web** : palette **Broadcast Slate & Ocean Cyan** (thèmes sombre et clair automatiques, identité visuelle distincte par espace membre), en-tête d'éditeur compact sur une seule ligne, barre latérale épurée dès la première playlist créée, fiches **Appareils** condensées (réglages avancés et tuner HDHomeRun en tiroirs repliables), vue **Système** structurée en 4 sous-onglets (`État & Diagnostic`, `Abonnements & Espaces`, `Accès & Guides`, `Sauvegarde`), et barres de progression `<progress>` natives conformes à la CSP stricte.

### Corrigé
- **Couverture EPG affichée dans l'éditeur** : le compteur « chaînes couvertes » additionne désormais `xmltv.php` + **guides externes** + API Xtream (au lieu d'omettre les chaînes couvertes par les guides XMLTV externes), avec un compteur dédié « via guides externes ».
- **Numérotation automatique (`Numéroter 1…N`)** : numérote désormais aussi les chaînes rangées dans « Mes groupes » (`g:…`) dans l'ordre exact de leurs motifs en tête de playlist, et non plus uniquement les catégories brutes du fournisseur.
- **Bandeau d'expiration par espace membre** : affiche l'expiration de l'abonnement de l'espace actif (et non plus toujours celle de l'abonnement n° 1), et isolation par espace sur `/api/catalog/summary?profile=`, `/api/catalog/export?profile=` et les appareils Xtream sans playlist dédiée (`profile`).
- **Bouton « Tout effacer » des personnalisations** : efface bien les logos personnalisés, guides empruntés et choix XMLTV en plus des noms et numéros.

## [3.32.0] — 2026-11-24

### Corrigé
- **Chaînes dans plusieurs groupes invisibles dans TiviMate (mode Xtream)** : TiviMate ne garde qu'une chaîne par numéro de flux, donc beIN Sports 1/2/3 restaient dans « OTT » et disparaissaient de « Sport FR ». Chaque copie a maintenant son propre numéro (lecture, guide et replay identiques). Rafraîchir la playlist dans TiviMate.

### Modifié
- Correctifs d'audit (PR #11, autre IA) : épisodes Xtream autorisés dès l'ouverture de la série (index en mémoire), cache de secours sans collision, attente anti-boucle entre deux appareils derrière la même IP, préchargement des séries borné à 200, `Origin: null` refusé, arrêt propre du tunnel et des threads, diagnostic et fuseau par profil.
- Groupe préfabriqué « Francophonie » : chaînes francophones de Belgique en premier, puis Suisse romande, puis TV5Monde (sans Québec ni Monaco).

## [3.31.0] — 2026-11-23

### Ajouté
- **Une chaîne peut être dans plusieurs groupes** (Organisation, option de playlist `multi_groups`, décochée par défaut) : beIN Sports 1 à la fois dans « OTT » et « Sport FR », La Une dans « Belgique » et « Francophonie »… Même flux, même guide, aucune connexion en plus ; listée dans chaque catégorie en mode Xtream. Sans l'option, une chaîne va dans le premier groupe qui la contient (comportement d'avant).

### Modifié
- Groupe préfabriqué « Francophonie » sans les chaînes africaines : TV5Monde, Belgique, Suisse romande, Monaco, Québec.

## [3.30.0] — 2026-11-23

### Ajouté
- **Groupe préfabriqué « Belgique »** : chaînes belges francophones (La Une, Tipik, La Trois, RTL TVI, Club RTL, Plug RTL, LN24, AB3, BX1, chaînes locales…) puis néerlandophones (VRT 1/Eén, Canvas, Ketnet, VTM 1 à 4, Play4 à Play7, Q2, Kanaal Z…).
- **Groupe préfabriqué « Francophonie »** : chaînes francophones hors de France (TV5Monde, Belgique, Suisse romande RTS, Monaco, Québec : TVA, Radio-Canada, Noovo, RDS…, Afrique francophone : RTI, RTS Sénégal, CRTV, Africa 24…).

### Remarque
- Une chaîne ne va que dans **un seul** groupe : le premier de la liste « Mes groupes » qui la contient. Exemple réel : beIN Sports 1, 2 et 3 restent dans « OTT » s'il passe avant « Sport FR ».

## [3.29.0] — 2026-11-23

- **Nilesat, Sport FR et Sport AR** sont proposés dans « Mes groupes ». Un clic ajoute le groupe et les chaînes correspondantes disponibles dans le catalogue de la playlist en cours. L’ordre des groupes reste réglable avec les flèches.
- Les modèles Sport commencent par beIN. Les noms et catégories du fournisseur distinguent France et MENA, y compris pour les doublons et les versions de secours.

## [3.28.1] — 2026-11-23

### Guide TV

- La sélection et le diagnostic des guides tiennent compte des programmes en cours et des 24 prochaines heures. Un guide périmé ou une variante sans programme, comme « M6 4K », laisse la place à une source à jour.
- Les guides externes restent utilisables en mode XMLTV lorsque le guide principal est indisponible. Les sources ajoutées depuis l'interface activent aussi les identifiants EPG locaux dans les playlists M3U et les listes Xtream.
- L'image propose les guides vérifiés dans ses réglages par défaut pour OTT, TNT France et une partie du Maroc. Les sources existantes gardent leur ordre et la liste reste modifiable dans l'interface.

## [3.28.0] — 2026-11-23

### Ajouté
- **Guides externes dans l'interface** (Système → Guides externes) : adresses XMLTV ajoutées ou retirées sans redémarrer, en plus de `EPG_EXTRA_URLS` (affichées à part). Exemples à tester proposés (xmltvfr.fr, epgshare01), le diagnostic vérifie chaque guide.
- **Guide de « Mes groupes » depuis les guides externes d'abord** (option de playlist, cochée par défaut) : rapprochement par le nom propre du groupe, repli sur le guide du fournisseur. Un identifiant repris d'un guide externe n'est plus pris chez le fournisseur (pas de programmes en double).
- **Rapprochement manuel** : Playlist → Guide → « Guide de mes groupes » liste chaque chaîne avec sa source (guide externe n, fournisseur, API, aucun) ; « Changer » cherche dans tous les guides (`GET /api/epg/search?q=`), « Automatique » annule le choix. `GET /api/epg/groups?slug=`.
- **Groupe préfabriqué « Maroc »**, numéroté comme la SNRT : 1 Al Aoula, 2 2M, 3 Arryadia, 4 Athaqafia, 5 Al Maghribia, 6 Assadissa, 7 Tamazight, 8 Laâyoune, 9 Medi 1 TV, 10 Chada TV, 11 Télé Maroc (avec les variantes de noms courantes).

## [3.27.0] — 2026-11-23

### Ajouté
- **Adresses publiques de reverse proxy** (Système → Accès à distance) : Nginx Proxy Manager, Traefik… (ex. `tv2.mondomaine.fr`), en plus du tunnel Cloudflare. Dans Appareils, « Liens » propose chaque adresse publique ; la fiche affiche les adresses de celle choisie (`links` = `lan` ou une adresse `https://…`). `/api/status.public_addresses`.
- **Diagnostic « Accès distant » basé sur ce qui a été vu** : requêtes arrivées par un reverse proxy non déclaré (adresse à mettre dans `TRUSTED_PROXIES`, et `REMOTE_ACCESS=true` si fermé), adresse arrivée en http (« active Force SSL »), adresses déclarées vues en https ou pas encore visitées, tunnel. Plus d'alerte « PUBLIC_BASE_URL n'est pas en https » quand il est simplement vide (conseillé avec plusieurs accès).
- README : configuration pas à pas de Nginx Proxy Manager (DNS « DNS only », Force SSL, tampon désactivé pour la vidéo, `TRUSTED_PROXIES`).

## [3.26.0] — 2026-11-22

### Ajouté
- **Utilisateur et mot de passe visibles à la demande** (Système → Abonnements) : bouton « Afficher » sur chaque abonnement (configuration du conteneur comprise), et formulaire « Modifier » pré-rempli avec l'utilisateur et le mot de passe (masqué, bouton 👁 pour le voir). Servis seulement à l'interface ouverte depuis le réseau local (`GET /api/providers/<n>/credentials`, jamais à distance même avec `WEB_REMOTE`), jamais mis dans le journal.

## [3.25.0] — 2026-11-22

### Modifié
- **Modifier un abonnement = tout l'abonnement** (Système → Abonnements) : « Modifier » remplit le formulaire avec le nom, l'adresse du serveur, le user agent et le mélange ; utilisateur et mot de passe vides = inchangés. Utile quand le fournisseur change d'adresse ou d'identifiants : la connexion est testée avant l'enregistrement, et le profil garde ses playlists et ses appareils. Le bouton « User agent » séparé disparaît (champ du formulaire). L'abonnement de la configuration du conteneur reste modifiable dans Unraid (seul son mélange se règle ici).

## [3.24.0] — 2026-11-22

Retour réel : avec « Masquer les doublons » et la bascule automatique, « M6 4K » (une petite vidéo du logo en boucle, avec musique) était choisie à la place de M6 ; la bascule ne voit aucune coupure et ne change pas de version.

### Modifié
- **Versions 4K / UHD en dernier secours par défaut** (option de playlist « Versions 4K / UHD ») : la FHD, puis la HD… passent avant la 4K, qui ne sert que si tout le reste est indisponible. Au choix : « comme les autres » (meilleure qualité d'abord, comportement d'avant) ou « jamais » (4K écartée, sauf chaîne qui n'existe qu'en 4K). Même règle pour les secours pris hors des catégories cochées et pour l'aperçu de l'interface.

### Corrigé
- « Secours hors catégories cochées » reprenait aussi les chaînes **exclues** de la playlist : une chaîne exclue ne sert plus jamais de version de secours.

## [3.23.0] — 2026-11-22

Retour réel : appli testée hors de la maison par le tunnel Cloudflare ; les groupes s'affichent mais les chaînes non, journaux pleins de « BrokenPipeError » sur `player_api.php`.

### Corrigé
- **Listes Xtream beaucoup plus rapides** (chaînes, films, séries envoyés aux lecteurs) : le masquage des identifiants relisait `providers.json` sur le disque pour chaque champ de chaque élément (des centaines de milliers de lectures pour 17 000 films). Il lit maintenant les identifiants une fois par réponse et saute les textes sans secret : 17 000 films en 0,35 s au lieu de 3,6 s (bien plus sur un petit serveur). Les lecteurs distants n'abandonnent plus avant la fin.
- **Connexion d'un appareil immédiate** : la ligne de journal « Appareil … connecté (chaînes, films, séries) » est calculée en arrière-plan au lieu de retarder la réponse de connexion.
- **Plus de traces « Broken pipe »** dans le journal quand un lecteur ou le navigateur ferme la connexion avant la fin (zapping, rechargement) : c'est normal.

### Ajouté
- **« En lecture » dans la fiche de chaque appareil** : chaîne regardée, type et durée, mis à jour toutes les 8 s (identifiant de l'appareil gardé dans chaque lecture).

## [3.22.0] — 2026-11-22

### Ajouté
- **Liens par appareil : réseau local ou externe** (Appareils, à la création et dans la fiche). Un appareil « externe » affiche ses adresses (playlist, guide, serveur Xtream, tuner HDHomeRun) avec l'adresse publique : tunnel Cloudflare (`https://…`), sinon `PUBLIC_BASE_URL` ; avertissement si aucune adresse publique n'est configurée. Champ d'appareil `links` (`lan` par défaut) ; `/api/status` donne `external_base`.

## [3.21.0] — 2026-11-22

### Modifié
- **Mélange réglé par abonnement** au lieu d'une case globale : « Peut être mélangé aux autres abonnements » à l'ajout d'un abonnement (non coché = isolé), et bouton **Modifier** pour chaque abonnement, celui de la configuration du conteneur compris. Une playlist « mélange » d'un profil = son abonnement + les abonnements mélangeables seulement (catalogue, catégories, bascule automatique). Le choix n'apparaît dans une playlist que s'il existe un autre abonnement mélangeable ; il affiche les abonnements concernés (« Moi + Appoint (mélange) »).
- Ancienne case globale cochée : tous les abonnements deviennent mélangeables (rien ne change pour les playlists existantes). Réglage gardé dans `/data/settings.json` (`mixable`).
- API : `PUT /api/providers/<n>/mix` ; champ `mixable` des abonnements et des profils ; champ de playlist `mix`.

## [3.20.1] — 2026-11-22

### Sécurité
- **Aucun indice hors de la maison** : sans identifiants valides, toute requête venant de l'extérieur (tunnel Cloudflare, reverse proxy, accès distant) reçoit la même réponse « Introuvable » (404) : page d'accueil (version, adresses des playlists), `/health`, adresse inconnue, code faux ou absent, `player_api.php`, tuner HDHomeRun. Seule une adresse complète avec un bon code d'appareil fonctionne. Sur le réseau local, rien ne change.

## [3.20.0] — 2026-11-22

### Ajouté
- **Tunnel Cloudflare en un clic** (Système → Accès à distance) : adresse voulue (domaine ou sous-domaine), « Connecter à Cloudflare » (connexion au compte et autorisation du domaine dans Cloudflare), puis création automatique du tunnel, de l'enregistrement DNS et démarrage ; redémarrage automatique (coupure, conteneur), arrêt / démarrage / suppression depuis l'interface, état dans le diagnostic.
- Par le tunnel : seul le port des lecteurs est publié, code d'appareil obligatoire (sans `REMOTE_ACCESS`), vraie adresse du visiteur (`CF-Connecting-IP`) pour le blocage des essais, liens et `server_info` Xtream en `https`. L'interface de gestion reste à la maison.
- Liens en `https` derrière tout reverse proxy déclaré (`TRUSTED_PROXIES`) qui envoie `X-Forwarded-Proto: https`.
- Image Docker : `cloudflared` 2026.8.1 (amd64 et arm64).

## [3.19.0] — 2026-11-22

### Ajouté
- **Tuner HDHomeRun** (Plex, Jellyfin, Emby) : `/hdhr/<identifiant>/<mot de passe>/` (`discover.json`, `lineup.json`, `lineup_status.json`, `device.xml`, `guide.xml`) par appareil, et `/discover.json` à la racine pour Plex (appareil reconnu à l'adresse IP du serveur Plex, réseau local seulement). Tuners = connexions de l'abonnement ; chaînes lues avec les droits, la priorité et la bascule de l'appareil. Adresses affichées dans la fiche de chaque appareil.
- **Guides proposés pour les chaînes sans programme** : Playlist → Guide → « Proposer des guides » cherche dans le guide du fournisseur et les guides externes des chaînes au nom proche (score de ressemblance, numéros différents jamais proposés), à choisir en un clic (champ de playlist `item_xmltv`, appliqué comme `tvg-id`).
- **User agent par abonnement** : champ dans Système → Abonnements (testé avant l'enregistrement) et `XTREAM_USER_AGENT_2` … `_9` ; utilisé pour l'API, les flux, le HLS et le diagnostic de cet abonnement.

### Sécurité (audit)
- **Protection DNS rebinding** : l'interface (codes d'appareils, sauvegarde) et `mode=direct` (identifiants du fournisseur) refusent un nom d'hôte inconnu. Acceptés : adresses IP, noms locaux (`.local`, `.lan`, `.home.arpa`, `.ts.net`, nom sans point), `PUBLIC_BASE_URL`, `ALLOWED_HOSTS`, reverse proxys de `TRUSTED_PROXIES`.
- User agents refusés s'ils contiennent un saut de ligne ou un caractère de contrôle (pas d'en-tête injecté).

### Corrigé (audit)
- Restauration d'une sauvegarde : appareils entièrement validés avant toute écriture (plus de restauration à moitié faite), identifiants et codes en double refusés, identifiant interne invalide ou date illisible réparés au lieu d'une erreur 500.
- M3U : numéro de chaîne (`tvg-chno`) échappé comme les autres attributs.
- Serveur Xtream local : liste d'un appareil réutilisée seulement pour le même catalogue chargé (comparaison d'identité, plus de numéro mémoire réutilisable).
- Guide : les séparateurs (« ##### FR | GÉNÉRALISTES ##### ») ne comptent plus comme « chaînes sans programme ».

## [3.18.2] — 2026-11-21

Retour réel : appareil du profil 2 connecté (3 810 chaînes envoyées), mais TiviMate affiche « Une erreur s'est produite lors du traitement de la liste de lecture ».

### Corrigé
- **Identifiants courts pour les lecteurs Xtream** : les chaînes, films, séries, épisodes et catégories des abonnements 2 à 9 étaient envoyés avec des numéros comme `200000106975`, au-delà de 2 147 483 647 (entier 32 bits), que TiviMate et beaucoup d'applis Android ne savent pas lire. Le serveur Xtream local leur donne maintenant `1 000 000 000 + (k − 2) × 100 000 000 + id` (ex. `1000106975`) et accepte au retour les deux formes (lecture, replay, fiches, guide). Playlists M3U, interface et identifiants enregistrés : inchangés.
- Compte affiché à l'appareil : bon abonnement même si un abonnement a été supprimé dans l'interface (numéros non consécutifs).

## [3.18.1] — 2026-11-21

Retour réel : nouveau profil, playlist et appareil créés, TiviMate dit « OK » mais aucune chaîne, aucun film, aucune série ; même après suppression de l'appareil, la TV semble toujours connectée.

### Corrigé
- **Liste vide figée pour un appareil** : le serveur Xtream local gardait en mémoire le contenu calculé pour chaque appareil, avec une clé basée sur la date du catalogue fusionné. Un abonnement ajouté ou modifié dans l'interface qui charge une copie plus ancienne que celle du principal ne changeait pas cette date : une liste vide calculée avant son chargement restait servie à la TV. La clé suit maintenant le catalogue réellement chargé et toute la playlist.
- **Identifiants refusés visibles** : appareil supprimé ou code faux → erreur HTTP 401 sur les listes (le lecteur affiche une erreur au lieu d'une liste vide « OK »), la connexion garde la réponse Xtream standard (`auth: 0`).

### Ajouté
- Journal : « Appareil « X » connecté depuis IP : playlist « … », profil N — chaînes, films, séries » (une ligne par appareil toutes les 10 min, en avertissement si la playlist est vide) et « identifiants refusés depuis IP » (une ligne par adresse et par minute, sans mot de passe).

## [3.18.0] — 2026-11-21

### Ajouté
- **Playlist « mélange » : un bloc repliable par fournisseur** dans la liste des catégories, séparation nette (nom de l'abonnement, nombre de catégories cochées). L'abonnement du profil est en premier et déplié, les autres repliés ; les blocs ouverts sont retenus par le navigateur ; une recherche ouvre les blocs qui ont des résultats.

### Modifié
- « Cocher aussi les catégories liées » ne propose plus de catégorie d'un autre abonnement.

## [3.17.0] — 2026-11-21

### Ajouté
- **Nouvelles séries téléchargées la nuit** : les séries arrivées dans les playlists depuis la nuit précédente ont leurs épisodes demandés en premier, dans la file lente de la passe de nuit (une demande toutes les 5 s, arrêt au premier refus). Liste des séries connues : `/data/cache/series_known.json` ; la première nuit l'enregistre seulement. Une nouvelle série non traitée reste « nouvelle » la nuit suivante.

## [3.16.1] — 2026-11-21

Retour réel (tower-big, compte à 1 connexion) : la passe de nuit a planifié 30 587 séries d'un coup ; 429 au bout de 8 s à 2 demandes/s, toutes rejetées, 30 séries mises à jour.

### Corrigé
- **Passe de nuit des séries très douce** : seulement les séries déjà ouvertes (copie en cache périmée), les plus anciennes d'abord, **une demande toutes les 5 s**, une à la fois, 600 au plus par nuit. Les séries jamais ouvertes ne sont plus demandées en masse (elles le sont à leur ouverture). Arrêt au premier refus (429) ou à la fin de la fenêtre, reprise la nuit suivante ; journal en deux lignes (plan puis bilan).

## [3.16.0] — 2026-11-20

### Modifié
- **Un profil = un serveur à part.** Cliquer sur un profil recharge toute l'interface sur ce profil seul : playlists, appareils, guide, catalogue, lectures en cours, historique, diagnostic et compte de l'abonnement. Rien d'un autre profil n'est affiché ni mélangé. Les TV n'ont besoin que de leur code d'appareil.
- **Mélange désactivé par défaut** : « Tous les abonnements (mélange) » n'apparaît que si tu coches Système → Abonnements → « Autoriser les playlists qui mélangent plusieurs abonnements » (`/data/settings.json`). Sans cette case, une ancienne playlist sans abonnement utilise le profil principal seul.
- API : `?profile=N` sur `/api/streams`, `/api/history`, `/api/history/clear` et `/api/diagnostic` ; l'historique retient l'abonnement de chaque lecture.

## [3.15.0] — 2026-11-20

Retour réel : à chaque recréation du conteneur, rafale de 30 649 demandes d'épisodes (`get_series_info`), 30 713 lignes de journal et 4 « 429 », avant même de regarder la télé.

### Ajouté
- **Mise à jour de nuit** (`NIGHTLY_REFRESH`, 3 h–6 h par défaut) : catalogues films et séries et épisodes rafraîchis la nuit ; en journée, les copies en cache sont servies sans requête (seules les séries jamais vues sont demandées tout de suite). Le bouton « Actualiser le catalogue » reste immédiat.

### Corrigé
- **Épisodes des séries protégés comme le guide** : 2 demandes par seconde au maximum (`SERIES_PER_SECOND`), démarrage calme, mode prudent 1 h après un 429, journal résumé (une ligne par minute).
- Cache des épisodes : 7 jours par défaut (`SERIES_CACHE_HOURS=168`).

## [3.14.0] — 2026-11-19

### Ajouté
- **Système → « Accès à distance »** : case « Tailscale = mon réseau local » (100.64.0.0/10 et fd7a:115c:a1e0::/48), sans toucher à la configuration du conteneur ; confirmation à l'activation ; l'adresse d'où la page est ouverte est affichée. Réglage gardé dans `/data/settings.json`.

## [3.13.0] — 2026-11-19

Journaux réels en 3.12.0 : même à 1-2 appels par seconde, le fournisseur bloque (429) au bout d'environ une minute et refuse alors aussi les chaînes.

### Ajouté
- **Mode prudent automatique** : après un 429 du fournisseur, le guide « chaîne par chaîne » est suspendu 1 h (aucun appel), le 429 est retenu même après un redémarrage, et les catalogues gardent leur copie en cache 10 min au lieu d'être rafraîchis. Diagnostic : « Mode prudent » jusqu'à l'heure de reprise, sans appel de test.
- **Démarrage calme** : aucun appel « guide par chaîne » pendant les 2 premières minutes (`EPG_STARTUP_QUIET`).

## [3.12.0] — 2026-11-19

Journaux réels : en ouvrant l'interface, des milliers d'appels « guide par chaîne » en quelques secondes → « 429 » du fournisseur (pause 60 s) et ~2 500 lignes d'avertissement ; cause probable du noir de 30 s au démarrage de TiviMate (guide et flux demandés en même temps).

### Ajouté
- **Guides EPG externes** (`EPG_EXTRA_URLS`, `.xml` / `.xml.gz` / `.zip`) : utilisés après le guide du fournisseur et **avant** l'API ; chaîne trouvée par identifiant ou par nom ; programmes renommés vers les identifiants de la playlist. Diagnostic par guide (chaînes, couverture des playlists).

### Corrigé
- **Appels « guide par chaîne » freinés** : 2 par seconde au maximum (`EPG_API_PER_SECOND`), en attente 20 s quand une lecture démarre (priorité à la vidéo), au plus `EPG_API_MAX_CHANNELS` par playlist, journal résumé (une ligne par minute au lieu d'une par chaîne).
- Avec `EPG_SOURCE=xmltv` et des guides externes, les chaînes sans identifiant EPG reçoivent `tvg-id="xtream-<id>"` pour que leurs programmes externes s'affichent.

## [3.11.0] — 2026-11-19

### Ajouté
- **Abonnements depuis l'interface** (Système → « Abonnements ») : ajout (connexion testée avant l'enregistrement), renommage, changement de mot de passe et suppression, **sans redémarrer le conteneur** ; le profil apparaît aussitôt dans la barre « Profil ». Identifiants dans `/data/providers.json` (0600), jamais renvoyés à l'interface, masqués partout ; numéro fixe par abonnement (2 à 9), la configuration du conteneur reste prioritaire.
- **`LOCAL_NETWORKS`** : réseaux supplémentaires considérés comme le réseau local (ex. `100.64.0.0/10` pour gérer son serveur par Tailscale sans ouvrir l'accès distant).

## [3.10.0] — 2026-11-18

Demande : gérer chez soi l'abonnement et la playlist de sa sœur, sans tout mélanger.

### Ajouté
- **Profils** : avec plusieurs abonnements (`XTREAM_URL_2`…), barre « Profil » en haut de l'interface (un profil par abonnement, nommé par `XTREAM_NAME`, `XTREAM_NAME_2`…). Playlists, catalogue, Guide TV, appareils et badge d'abonnement filtrés par profil ; une playlist d'un profil n'utilise que son abonnement (chaînes, règles, secours, connexions). Option « Abonnement utilisé par cette playlist » (ou « Tous les abonnements » pour les playlists mixtes ; les playlists existantes le restent).
- Serveur Xtream local : un appareil voit l'expiration et les connexions de l'abonnement de son profil.
- Démo : `python -m tools.demo --profiles` ; test navigateur `tests/e2e_profiles.mjs`.

### Corrigé
- **Serveur Xtream derrière un reverse proxy HTTPS** : `server_info` annonçait toujours `http` et le port 80 ; avec `PUBLIC_BASE_URL=https://…`, les lecteurs reçoivent maintenant `server_protocol: https` et le bon `https_port`.

## [3.9.0] — 2026-11-18

Suite de l'audit (issue n° 7) et de la demande « accès à distance pour la famille ».

### Ajouté
- **Accès distant sécurisé** (`REMOTE_ACCESS`, fermé par défaut) : hors du réseau local, code d'appareil obligatoire, mode direct et catalogue complet refusés, adresse bloquée 15 min après 10 codes faux. `TRUSTED_PROXIES` : adresse réelle derrière Traefik / Nginx Proxy Manager (une requête relayée par un proxy non déclaré est toujours distante). Interface Web réservée au réseau local (`WEB_REMOTE` pour l'ouvrir, mot de passe obligatoire). Guide Tailscale et Traefik dans le README.
- **Diagnostic « Accès distant »** : fermé / ouvert, appareils sans playlist, adresse publique sans https, proxy non déclaré.

### Corrigé (audit)
- **Droits par appareil sur toutes les routes** : avec un code d'appareil (M3U ou Xtream), seules les chaînes, films, épisodes, replays et HLS de sa playlist sont lisibles ; versions de secours décidées par le serveur ; `/playlist.m3u` et `/xmltv.php` renvoient sa playlist et son guide. Les épisodes de séries n'étaient pas vérifiés en mode Xtream.
- **Journaux** : le mot de passe d'appareil présent dans les chemins Xtream (`/live/<utilisateur>/<mot de passe>/…`) est masqué.
- **Un cache de catalogue par fournisseur** : avec plusieurs abonnements, tous écrivaient dans le même fichier (le 2ᵉ pouvait reprendre le catalogue du 1ᵉʳ au démarrage). Fichier `catalog-<identifiant haché>-<type>.json.gz`, copie d'un autre fournisseur ignorée ; ancien fichier renommé (un abonnement) ou supprimé (plusieurs).
- **Quota sur la source réellement lue** : la bascule vers une version d'un autre fournisseur prend la place chez ce fournisseur (version sautée s'il est plein, sans couper personne).
- **Lectures identifiées par appareil** : deux TV derrière la même adresse (box, reverse proxy) ne se coupent plus l'une l'autre en croyant être le même appareil.

## [3.8.2] — 2026-11-18

Essai réel chez un proche : « Code 502 » dans TiviMate, journaux du serveur : HTTP 429 du fournisseur (abonnement à une connexion déjà utilisé).

### Corrigé
- **Message « Abonnement occupé »** : quand le fournisseur refuse une connexion de plus (HTTP 429, 458, 509), le lecteur reçoit un HTTP 503 explicite avec `Retry-After`, au lieu d'un 502 qui faisait croire à une panne.
- **Plus de réessais en rafale** : après un tel refus, le serveur répond directement pendant 30 s (ou le `Retry-After` du fournisseur, borné à 10–120 s) sans redemander ce fournisseur, pour toutes ses chaînes ; la bascule automatique n'essaie pas les autres versions (même abonnement).

## [3.8.1] — 2026-11-18

Retour d'essai réel (TiviMate) : image figée à chaque bascule automatique, obligation de zapper ; 11 bascules en 12 min dont 8 « débit trop faible ».

### Corrigé
- **Bascule automatique sans image figée** : au lieu d'enchaîner la version de secours dans le même flux (autre codec, résolution et horloge : la plupart des lecteurs gardent la dernière image), le serveur ferme la connexion et mémorise la version qui marche ; le lecteur se reconnecte tout seul et la reçoit directement (≈ un zap automatique). Même principe pour le retour à la meilleure qualité. Ancien comportement : `FAILOVER_MODE=splice`.
- **Fausses alertes « débit trop faible »** : la référence était le meilleur débit observé, rafale de démarrage comprise (le fournisseur remplit le tampon du lecteur) ; le débit normal paraissait donc « trop lent » au bout d'une minute. Désormais : 25 premières secondes ignorées, référence = médiane des fenêtres récentes, 3 fenêtres lentes d'affilée (30 s) avant de basculer.
- **Historique sur téléphone** : dans « Dernières lectures », le nom de la chaîne s'affichait une lettre par ligne.

## [3.8.0] — 2026-11-17

### Ajouté
- **Logos haute qualité** (option de playlist « Logos haute qualité », cochée par défaut) : remplace les logos du fournisseur par des logos propres pour les chaînes **françaises, belges et marocaines** — PNG transparents ~512 px de tv-logo/tv-logos en priorité, puis la base iptv-org (noms alternatifs, Maroc). Index rafraîchi chaque semaine, images téléchargées une fois et gardées en cache dans `/data/cache/logos`, servies par `/logo/<clé>.png` (port 7777 pour les lecteurs, 7778 pour l'interface). Utilisés dans les playlists M3U, le serveur Xtream local, le Guide TV et les vignettes de l'éditeur. Un logo choisi à la main reste prioritaire ; une chaîne d'un autre pays n'est jamais remplacée.
- Variables `LOGO_COUNTRIES` (défaut `FR,BE,MA`, vide = désactivé) et `LOGO_SOURCE`.
- **Diagnostic** : section « Logos haute qualité » (logos indexés, images en cache, couverture des playlists).

### Corrigé
- **Vignettes de l'éditeur** : les logos ne s'affichaient jamais (une image « lazy » créée hors de la page n'est jamais chargée par le navigateur).

## [3.7.0] — 2026-11-17

Suite à une question utilisateur sur la bascule automatique : une catégorie décochée n'a jamais servi de secours, même avec « Masquer les doublons » et « Bascule automatique » activés.

### Ajouté
- **Avertissement dans « Mes groupes »** : quand la bascule automatique est activée, un groupe dont les chaînes n'ont aucune version de secours (parmi les catégories cochées) l'affiche clairement, avec les deux façons d'y remédier.
- **« 🔗 Cocher aussi les catégories liées »** : sur une catégorie qui ne diffère d'une ou plusieurs autres que par la qualité (ex. « FRANCE FHD | OTT » / « FRANCE HD | OTT » / « FRANCE SD | OTT »), un lien les coche toutes en un clic.
- **Diagnostic** : nouvelle section « Bascule automatique » qui teste chaque playlist concernée — détecte une bascule activée sans « Masquer les doublons » (aucun secours possible), et donne le pourcentage de chaînes avec au moins une version de secours.
- **Option « Secours hors catégories cochées »** (sous « Bascule automatique » dans Options) : cherche des versions de secours dans tout le catalogue du fournisseur, même les catégories non cochées. Ces versions ne sont jamais ajoutées à la playlist ni affichées : elles ne servent que si toutes les versions cochées de la chaîne deviennent indisponibles.

## [3.6.2] — 2026-11-17

Comparaison du modèle « OTT » avec un 2ᵉ fournisseur réel (47 411 chaînes) qui écrit les noms autrement.

### Ajouté
- **11 alias** dans le modèle « OTT » pour les chaînes écrites différemment selon le fournisseur (ex. « National Geographic » en plus de « National Geo », « BFM2 » en plus de « BFM 2 », « LCP », « Sport en France », « Canal+ Cinema », « TV5Monde Europe », « RMC After Foot TV », « Tech&Eco », « Ginx Esports TV », « PadelTime TV »). Couverture du 2ᵉ fournisseur : 123 → 131 chaînes sur 188.

## [3.6.1] — 2026-11-17

Analyse des exports réels de deux fournisseurs (11 178 et 47 411 chaînes).

### Corrigé
- **Export JSON du catalogue** : `direct_source` est désormais vidé (un fournisseur y mettait une URL directe avec les identifiants d'un autre compte).
- **« Masquer les séparateurs »** masque aussi les emplacements d'événements vides (« NO EVENT STREAMING », 7 296 chez un fournisseur) ; ils réapparaissent avec leur vrai nom pendant un événement. Badge « Emplacement vide masqué ».

## [3.6.0] — 2026-11-17

### Ajouté
- **Versions de secours visibles** : sous chaque chaîne gardée, « 🔁 n versions de secours » se déplie et liste les autres versions dans l'ordre où la bascule automatique les essaie ; les versions masquées affichent « Secours 2/4 » ; aperçu des groupes « TF1 (+4) » ; Guide TV « 🔁 n secours ».
- Modèle de groupe **« OTT »** : les 188 chaînes françaises de la catégorie « FRANCE HD | OTT » d'un fournisseur, dans son ordre (correspondance exacte) ; les autres versions (VIP, 4K, FHD…) deviennent leurs secours.

### Corrigé
- Séparateurs non reconnus quand le fournisseur les encadre d'autres symboles (« ♣♦♣----|FR| FRANCE HD |FR|----♣♦♣ », « •●★---… ---★●• ») : règle générique « au moins 3 symboles au début et à la fin ».

## [3.5.1] — 2026-11-17

Retour d'essai réel : au redémarrage, le fournisseur a répondu HTTP 429 (« trop de requêtes ») pendant le rechargement simultané direct + films + séries ; les playlists ont renvoyé 502 environ une minute.

### Corrigé
- **Copie disque des catalogues** (`DATA_DIR/cache/catalog-*.json.gz`, sans `direct_source`) : au redémarrage, les playlists sont servies aussitôt depuis la copie, puis rafraîchies en arrière-plan.
- **Rafraîchissement en arrière-plan** : un catalogue périmé est servi immédiatement pendant son rechargement (plus d'attente de 30 s pour les TV) ; « Actualiser le catalogue » reste immédiat.
- **Un seul gros catalogue chargé à la fois**, au plus 2 appels API simultanés vers le fournisseur.
- **HTTP 429** : pause respectant `Retry-After` (60 s par défaut, 15 s à 10 min), aucun appel au fournisseur pendant la pause ; le catalogue en mémoire ou sur disque continue d'être servi.

## [3.5.0] — 2026-11-17

### Ajouté
- **Guide TV** (nouvelle vue) : programmes maintenant / ce soir 21 h / demain 21 h sur les chaînes d'une playlist (favoris et « Mes groupes » d'abord), progression, programme suivant, recherche sur 7 jours (`/api/now`).
- **Aperçu dans le navigateur** (▶ dans le guide et la liste des chaînes) : hls.js 1.5.20 embarqué (Apache 2.0), relais `/hls/` ouvert en CORS uniquement à l'interface Web ; la connexion est libérée à la fermeture.
- **Priorité des appareils** (haute / normale / basse) et adresse IP facultative : un appareil ne coupe jamais un appareil plus prioritaire ; message « connexion occupée par … ».
- **Retour à la meilleure qualité** après une bascule (`FAILOVER_RETURN_MINUTES`, 10 min, délai doublé si la meilleure version flanche encore).
- **Historique des lectures** (vue Système, `data/history.json`, 1 000 dernières) : chaînes les plus regardées, chaînes qui basculent, dernières lectures.
- **✎ Personnalisation** étendue : logo de remplacement (`item_logos`) et guide emprunté à une autre chaîne (`item_epg`).

### Modifié
- **Interface réorganisée** : éditeur en quatre parties (Contenu, Organisation, Options, Guide) au lieu d'un long écran à blocs dépliants.
- Le diagnostic ignore les sessions HLS inactives (aperçu fermé).

## [3.4.0] — 2026-11-16

### Ajouté
- **Guide : priorité à tes chaînes** — l'API est interrogée dans l'ordre de la playlist : favoris, puis « Mes groupes » (TNT, Bouquet Canal+…), puis le reste.
- **Guide emprunté à une autre version** : si le fournisseur n'a aucun programme pour la version gardée (ex. « VIP: TF1 ᴴᴰ »), le guide est pris sur une de ses versions masquées (« FR: TF1 »…), sous l'identifiant de la chaîne gardée.
- Bloc EPG : couverture « Mes groupes x % · toutes y % » et liste des chaînes sans programme dans l'ordre de la playlist.

## [3.3.0] — 2026-11-16

### Ajouté
- **Bascule automatique** (option de playlist `failover`) : les doublons masqués deviennent les versions de secours d'une chaîne (meilleure qualité d'abord). Coupure, flux qui ne démarre pas, silence (`FAILOVER_STALL_SECONDS`, 6 s) ou débit trop faible (`FAILOVER_SLOW_PERCENT`, 35 %) → version suivante enchaînée dans le même flux, une seule connexion fournisseur à la fois. M3U (`/stream/<id>.ts?alt=…`) et mode Xtream. Vue Système : « → secours n/N ».

### Corrigé
- Badge « x/y connexion » : le compteur du fournisseur n'était lu qu'au chargement de la page (souvent 0 pendant une lecture) ; il prend maintenant le plus grand avec les lectures en cours sur le serveur et se met à jour avec elles.
- Mobile : la pastille des options ne déborde plus.

## [3.2.1] — 2026-11-16

### Corrigé
- **Doublons non masqués** chez les fournisseurs qui écrivent la qualité en exposant (« VIP: TF1 ᴴᴰ », « ᴿᴬᵂ ») ou préfixent par VIP/FR/AF : les versions d'une même chaîne sont maintenant reconnues (nom comparable des groupes perso, normalisation NFKD) et seule la meilleure est gardée.
- Test multi-fournisseurs instable (rafraîchissement du compte en arrière-plan).

## [3.2.0] — 2026-11-16

### Ajouté
- Modèle **« Bouquet Canal+ »** : environ 190 chaînes de l'offre Canal+ rangées par thème comme sur le décodeur (TNT et généralistes, chaînes Canal+, cinéma, sport, séries, découverte, jeunesse, info, musique, Canal+ Live 1 à 19). Liste établie sans le plan de service officiel (inaccessible depuis l'environnement de développement) : numéros 1 à 7 seulement.
- **Numéros de chaînes dans les groupes** : « 4: Canal+ » range la chaîne et lui donne le numéro 4 (`tvg-chno`, num Xtream), sauf numéro personnalisé ✎.

### Modifié
- Le modèle « Canal+ » (noms contenant Canal+) s'appelle « Chaînes Canal+ ».

## [3.1.0] — 2026-11-16

### Ajouté
- **Mes groupes de chaînes** : groupes personnalisés du direct (« TNT », « Canal+ »…) placés en tête de la playlist, dans le M3U, le guide et le mode Xtream.
  - Remplissage automatique par noms de chaînes (`custom_groups[].patterns`, correspondance « contient » ou « exacte ») insensible au préfixe de pays, aux accents et à la qualité ; ordre du groupe = ordre des noms.
  - Rangement manuel par chaîne avec 📁 (`item_groups`), y compris « rester dans le groupe d'origine ».
  - Modèles : TNT, Canal+, Sport, Info, Cinéma, Jeunesse, Documentaires ; bouton « + Nouveau groupe en premier ».
  - Les doublons SD/HD/4K sont dédoublonnés à l'intérieur des groupes perso ; filtre « Rangées dans mes groupes ».
- Démo : quelques chaînes françaises réelles (TF1, France 2, Canal+…) pour essayer les modèles.

## [3.0.1] — 2026-11-16

Retour du premier diagnostic réel (47 408 chaînes, `xmltv.php` du fournisseur en erreur HTTP 502).

### Ajouté
- Option **« Masquer les séparateurs »** par playlist (`hide_separators`) : retire les fausses chaînes de titre de section du fournisseur (« #### PRIME ##### », « ===== FR ===== »…) du M3U, du guide et du mode Xtream ; badge « Séparateur masqué » dans l'éditeur.

### Corrigé
- **Diagnostic** : la chaîne testée n'est plus un séparateur ; le guide via l'API est testé sur 5 chaînes réparties dans le catalogue (« X/5 chaînes ont des programmes ») ; une erreur de `xmltv.php` passe en avertissement quand l'API prend le relais (mode auto).

## [3.0.0] — 2026-11-16

### Ajouté
- **Serveur Xtream Codes local** (`player_api.php`, `get.php`, `xmltv.php`, `/live|movie|series/<u>/<p>/…`, `/timeshift/…`) : chaque appareil voit sa playlist dans les rubriques natives du lecteur.
- **Appareils** : un code d'accès par TV, identifiants Xtream locaux, option « exiger un code » sur le port 7777, vue « Appareils ».
- **Relais HLS** : manifestes réécrits (variantes, pistes audio, clés, segment d'initialisation), segments relayés via des adresses opaques ; format TS/HLS par playlist et `?format=m3u8`.
- **Limite de connexions** (`MAX_CONNECTIONS`, `STREAM_TAKEOVER`) : reprise du flux du même appareil ou du plus ancien, délai anti-boucle de 30 s, lectures en cours avec bouton « Arrêter ».
- **Replay (catch-up)** : attributs `catchup` dans le M3U, relais `/timeshift` dans le fuseau du fournisseur (`PROVIDER_TIMEZONE`).
- **Personnalisation** : règles automatiques de catégories, doublons SD/HD/FHD/4K masqués, favoris (groupe en tête), renommage, numéros de chaînes et numérotation automatique.
- **Vue Système** : abonnement, diagnostic en un clic, sauvegarde / restauration ; bandeau d'expiration de l'abonnement.
- **Plusieurs abonnements** (`XTREAM_URL_2…_9`) : catalogues fusionnés, flux routés, limites et comptes par fournisseur.
- **Compression gzip** et **ETag/304** pour les playlists, guides et l'API Web.
- CI : tests et construction de l'image en parallèle, promotion `latest`/version sans reconstruction ; Dependabot.

### Modifié
- `/p/<slug>.m3u` et le guide utilisent un moteur de sélection commun (`app/builder.py`) partagé avec le mode Xtream.
- Les liens générés reprennent le code (`?token=`) de la requête (ACCESS_TOKEN ou code d'appareil).
- Démo : flux factices pour tous les contenus, guide réaliste, replay.

## [2.3.1] — 2026-11-16
- `/xmltv.php` (adresse EPG « à la Xtream ») ; guide complet complété par l'API pour les chaînes des playlists.

## [2.3.0] — 2026-11-16
- Guide EPG complété par l'API (`get_simple_data_table`), bloc « Guide des programmes », `EPG_SOURCE`, `EPG_URL`.

## [2.2.1] — 2026-11-15
- Éditeur films/séries mis en évidence (tuiles « Contenu de la playlist »), `/api/catalog/summary`.

## [2.2.0] — 2026-11-15
- Films (VOD) et séries dans les playlists, relais `/movie` et `/series` avec Range, cache des épisodes.

## [2.1.0] — 2026-11-15
- Audit de la V2, nouvelle interface, catalogue fournisseur, EPG filtré, Docker/Unraid, GHCR.
