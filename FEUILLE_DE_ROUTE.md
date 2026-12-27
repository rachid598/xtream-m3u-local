# Feuille de route après la 5.0.6

[Reprise du projet](PASSATION_IA.md) · [Code de référence](https://github.com/rachid598/xtream-m3u-local/tree/v5.0.6)

Le premier objectif est de rendre une coupure compréhensible sans interrompre une lecture normale. Les propositions ci-dessous ne changent aucun réglage des serveurs. Seule la version 5.0.6 est indiquée comme installée dans ce bilan du 27 décembre 2026.

## 1. Rendre l’état de la vidéo vérifiable

### Ce qu’on a observé

Lors d’une session HLS, 14 fragments ont été servis pendant les 28 premières secondes, dont 6 depuis le cache. Pendant près de 20 minutes ensuite, les listes ont continué à arriver avec de nouveaux numéros de séquence. La somme des octets des listes et des fragments expliquait le total de la session au moment du contrôle. Aucun envoi vidéo supplémentaire n’était visible, aucune bascule n’a été tentée. On ignore ce qui s’affichait sur l’écran.

Dans la 5.0.6, `manifest_progress()` signale un intervalle sans nouveau fragment si une liste est redemandée après au moins un envoi et que l’intervalle atteint le plus grand de 25 secondes et 3,5 durées cibles. Le signal est effacé par `segment_sent()` sur la bonne source. Il est distinct de `stagnant()`, qui recherche une liste réellement bloquée. Si le tout premier fragment n’arrive jamais, le signal d’attente peut rester absent.

### Affichage à vérifier

Un [aperçu de travail](https://github.com/rachid598/xtream-m3u-local/tree/codex/apercu-video-hls) utilise les données déjà disponibles sur les deux accueils. Il ne modifie ni le relais ni les secours. Les sept scénarios navigateur ont réussi sur la démo locale, dont le contrôle mobile de la liste sans vidéo, du premier fragment absent et de la reprise sur un secours. Ce travail reste à valider sur lecteur réel avant généralisation.

| Situation à simuler | Réponse attendue |
| --- | --- |
| Liste reçue sans premier fragment | « Lecture non confirmée » et aucun envoi vidéo détecté sur cette source. |
| Liste redemandée après un long intervalle sans vidéo | Indiquer la dernière heure d’envoi détectée. Expliquer qu’une pause reste possible. Ne pas déclencher de secours sur ce seul indice. |
| Nouvel envoi pendant la même session | Actualiser l’heure et retirer le doute sur l’envoi. Distinguer vidéo transmise et pistes décodées par le serveur. |
| Analyse inactive ou ancienne | Masquer l’ancienne mesure de décalage. La durée de session reste distincte du temps réellement regardé. |
| Nouvelle source sélectionnée | Effacer la preuve de l’ancienne source. Afficher l’essai, le premier envoi puis le retour des deux pistes quand il est mesurable. Garder la cause et l’ancien fournisseur. |
| Pause, réseau du lecteur bloqué, liste figée, réponse fournisseur invalide | Produire des diagnostics distincts. Aucune panne fournisseur ne doit être déduite d’une pause. Vérifier également l’absence de secours, les quotas et les réservations. |

### Mesures encore manquantes

- [ ] Dans `app/server.py`, instrumenter le chemin de `hls_segment()` qui passe par `relay()` pour `Range`, `If-Range` ou l’absence de pool. Aujourd’hui le total d’octets peut progresser sans l’appel habituel à `segment_sent()`. Vérifier une vraie réponse 206 et les octets écrits. Distinguer envoi partiel, fragment complet et décodage. Exclure HEAD, clés, listes, annulations, erreurs et données d’une ancienne source.
- [ ] Horodater séparément dernière liste demandée, dernière séquence nouvelle, dernière demande de média, dernier octet envoyé et derniers décodages audio et vidéo. Prévoir les horloges décalées, le cache, les rafales, les listes maîtres et les flux chiffrés ou non analysables. Conserver des compteurs bornés sans URL.
- [ ] Relier les événements sur une chronologie courte accessible depuis la carte. Pour chaque changement, afficher motif, ancienne source, destination, délai de réaction, délai avant le premier envoi et résultat. Distinguer clairement tentative refusée, absence de secours éligible et reprise sur place.
- [ ] Si le lecteur expose volontairement son état, comparer pause, chargement et progression de la position de lecture. En son absence, garder « Lecture non confirmée ». Un deuxième flux de contrôle ne permet pas de savoir ce que voit la TV.

## 2. Comparer les modes de direct sur un écran pilote

**Proposition à tester** — Choisir MPEG-TS en priorité pour un appareil Xtream, avec HLS toujours disponible. Le relais TS reçoit un flux continu et permet d’observer directement les ruptures et l’écriture vers le lecteur. En HLS le lecteur demande une liste puis des fragments, parfois eux-mêmes au format [MPEG-TS](https://www.rfc-editor.org/rfc/rfc8216.html#section-3.2). Le stockage d’avance et la latence dépendent aussi du lecteur.

1. Conserver le réglage initial et le même appareil, la même chaîne, la même qualité et la même source lorsque c’est possible. Alterner les essais sans doubler les connexions. Refaire le test à un horaire comparable.
2. Actualiser le compte et vérifier sur l’accueil le format effectivement demandé. Un lecteur qui choisit explicitement HLS peut ignorer l’ordre proposé par Xtream. Un tel essai ne mesure pas le TS.
3. Relever le temps de démarrage, les gels et blancs sonores constatés sur la TV, les ruptures mesurées, la dérive des pistes, les changements et le retour effectif. Signaler toute différence de source. Examiner séparément erreurs du compteur et erreurs du média.
4. Si les résultats ne sont pas concluants, conserver le choix du lecteur. N’étendre la préférence qu’aux lecteurs où l’essai est favorable. Ne modifier ni les playlists ni les lecteurs des autres personnes pour faire la comparaison.

## 3. Fiabiliser les secours sans élargir les accès

- [ ] Revoir les trois chaînes OTT sans candidat quand les catalogues changent. Prévisualiser les règles inactives, doublons et éventuels homonymes. Conserver les chaînes seules lorsqu’aucun secours fiable et autorisé n’existe.
- [ ] Montrer séparément les variantes sur un même abonnement, les comptes sur un même hôte et les hôtes différents. Deux hôtes ne prouvent pas à eux seuls une indépendance technique. Expliquer pourquoi un candidat a été écarté et signaler un pays incertain.
- [ ] Prévoir une association manuelle réversible pour les équivalences difficiles, soumise à toutes les règles d’accès à chaque lecture. Vérifier changements de catalogue, ancienne adresse, cache, partage entre TV, reconnexion et sources épinglées.
- [ ] Pour les démarrages lents, mesurer le temps de programme reçu par seconde écoulée et l’évolution de la réserve avant d’ajuster les seuils. Rejouer les boucles, gels avec silence, plans fixes normaux, rafales et changements de qualité. Borner les tentatives et limiter les alertes répétées.
- [ ] Garder le diagnostic d’occupation prudent. Afficher âge du dernier compteur valide, écart au même instant, provenance du statut HTTP et état du relais local. Ne pas attribuer une connexion inconnue à une personne sans preuve.

## 4. Simplifier la gestion et sécuriser la prochaine migration

- [ ] Ajouter « Ça ne marche pas » depuis l’accueil. D’abord résumer ce que le serveur observe et proposer une action adaptée. Un changement manuel doit rester une action distincte.
- [ ] Rendre les parcours Personnes et Abonnements symétriques jusque dans la prévisualisation des chaînes perdues. Sur une même fiche, montrer les différences entre écrans, les réservations et l’origine de chaque règle.
- [ ] Dans Chaînes, rendre visible le maintien dans plusieurs groupes. Prévisualiser les occurrences ajoutées, conservées et retirées, puis vérifier les exports par appareil, y compris les groupes qui se recoupent.
- [ ] Compléter la simulation globale du plan initial avec comparaison à catalogue constant, contrôle des droits et restauration testée après interruption. Changer d’interface, annuler une attribution et restaurer toute la configuration sont trois opérations distinctes.
- [ ] Vérifier les deux présentations en clair et sombre, sur téléphone étroit et ordinateur. Mettre à jour le tutoriel avec des données de démonstration après validation de l’interface.

## 5. Publication et maintenance

- [ ] Décider séparément de la promotion de la branche 5.x sur le canal stable. Vérifier le diff depuis la branche par défaut, le Dockerfile, FFmpeg, les tests, les images multiarchitectures, les retours arrière et les tags. Une modification documentaire ne doit pas republier `latest`.
- [ ] Rejouer les scénarios navigateur dans l’intégration continue et qualifier les 16 problèmes Windows de référence. Examiner les mises à jour de Python et des actions Docker séparément.
- [ ] Conserver en étude les idées de télécommande et d’enregistrement. Elles ne font pas partie de la prochaine correction de stabilité.
