# Plan de la version 5.0

> État au 26 décembre 2026. Version publiée : 4.2.0. À lire avec `PASSATION_IA.md` (architecture) et `CHANGELOG.md`
> (tout ce qui a changé depuis la 3.36.4, dernière version décrite en détail dans la passation).
> Prénoms, appareils et abonnements cités ici sont inventés. Aucun identifiant réel ne doit entrer dans ce dépôt public.

Le plan (parties 1 à 5) a été **validé par le propriétaire**. La partie 7 est une **proposition technique**, qui peut être discutée.

## 1. Le problème à résoudre

L'application s'est construite par ajouts. Pour comprendre qui regarde quoi, il faut connaître les espaces, les rôles d'abonnement, le mélange, les priorités, les connexions réservées, les appareils et les playlists. Plusieurs écrans montrent la même chose. Le propriétaire s'y perd et veut une refonte complète : un parcours facile, une migration sûre et un retour en arrière possible.

## 2. L'idée

**Une personne regarde ses chaînes, avec un abonnement. Si ça bloque, un autre prend le relais.**

![Accueil, Abonnements, une personne, migration](docs/plan-5.0.png)

| Écran | Contenu |
|---|---|
| **Accueil** | Qui regarde quoi, le programme en cours, et seulement ce qui demande attention (appareil à personne, abonnement qui se termine). Bouton « Ça ne marche pas » sur chaque lecture. |
| **Personnes** | Une page par personne : sur quelle TV, quelles chaînes, quel abonnement, qui prend le relais. Pause, horaires, « Envoyer ses codes ». |
| **Chaînes** | Les listes de chaînes (playlists) et leur éditeur. |
| **Abonnements** | Tous côte à côte : qui a quelle connexion, ce qui est libre, date de fin. |

Les Réglages sont derrière la roue dentée.

### Ce qui disparaît
- Les espaces et leur sélecteur, les rôles, le mélange, les priorités.
- Le secours devient **un seul choix** : « Si ça bloque, … prend le relais ». Aujourd'hui il dépend de `mixable` et `aux_providers` (abonnement) et de `mix`, `dedupe`, `failover`, `failover_any_category` (playlist).
- Les doublons : « Mes appareils » sur l'accueil, le formulaire « Une par personne » dans les Réglages. Le menu ⋯ d'un appareil ne garde que ce qui est propre à l'appareil. Un appareil sans personne garde tous ses réglages.

### Deux parcours
- **Ajouter quelqu'un** : prénom, chaînes, abonnement, puis ses codes s'affichent.
- **« Ça ne marche pas »** : trouve la cause et répare ce qui peut l'être (chaîne figée, abonnement occupé ou expiré, connexion prise ailleurs, appareil en pause ou hors horaires), puis dit en une phrase ce qui a été fait. L'historique garde déjà les démarrages lents, les coupures et les changements de version (4.2.0) : c'est sa matière première.

## 3. La migration

1. **Aperçu** : l'écran montre le nouveau rangement avant de toucher à quoi que ce soit, et pose une question dès qu'il y a un doute (« À qui est cet appareil ? »).
2. **Validation** : une copie complète est faite, puis le changement est appliqué.
3. **Contrôle** : les chaînes de chaque TV sont comparées avant et après. **À la moindre différence, tout est annulé.**

Les codes, adresses, chaînes, ordres et noms ne changent pas. Aucune TV à toucher.

## 4. Le retour en arrière

- Un bouton remet l'interface et les réglages d'avant. Il prévient que les changements faits depuis seront perdus.
- Si l'application ne démarre plus, on indique l'image exacte à remettre dans Unraid (`ghcr.io/rachid598/xtream-m3u-local:<version>`, numérotées depuis la 4.1.0).

## 5. L'ordre

| Étape | Contenu | État |
|---|---|---|
| 1 | **4.1.0** : copies complètes, retour en arrière, images numérotées | publiée |
| (en plus) | **4.2.0** : son, image et zapping, demandés en urgence | publiée, à confirmer sur de vraies TV |
| 2 | **5.0 à l'essai** : s'active volontairement. Sinon, rien ne change. | commencée |
| 3 | **5.0 définitive**, quand le propriétaire dit que c'est bon. Les anciennes interfaces (`app.js`, `app.css`, `index.html`, puis `nouvelle*` remplacées) sont alors supprimées. | à faire |

Chaque publication demande l'accord explicite du propriétaire.

**Point délicat** : changer l'abonnement d'une personne en gardant ses chaînes oblige à retrouver les chaînes par leur nom. Il en manquera quelques-unes : les lister **avant** de valider.

## 6. Ce qui existe déjà

| Fichier | Rôle pour la 5.0 |
|---|---|
| `app/rangement.py` | `preview()` : personnes, abonnement, relais, questions. `snapshot()` et `compare()` : preuve « mêmes chaînes ». **N'écrit rien et n'est encore branché nulle part.** Tests : `tests/test_v500_rangement.py`. |
| `app/people.py` | Personnes et connexions réservées (`settings.json` : `people`, `seats`). |
| `app/restoration.py`, `app/backups.py` | Copie complète et remplacement d'un bloc des quatre fichiers de `/data`, avec reprise après une coupure. |
| `app/raccord.py` | Reprise d'un direct sans déconnecter la TV. |
| `app/static/nouvelle*.js`, `nouvelle.css` | Interface actuelle : son style (couleurs, cartes, menus) est la base de la 5.0. |

Limites connues : `preview()` ne propose pas encore d'enregistrer les réponses. La reprise sans coupure de la 4.2.0 concerne le MPEG-TS, le format HLS n'a pas été revu.

## 7. Découpage technique proposé (non validé)

1. **Aperçu** : `GET /api/rangement` (lecture seule) et l'écran « Voici ton nouveau rangement ».
2. **Réponses** : calculer le résultat avec les réponses, sans l'écrire, et comparer les chaînes sur ce résultat provisoire.
3. **Bascule** : copie complète → écriture d'un bloc → `compare()` → annulation automatique si une TV diffère. Mémoriser que la 5.0 est active et quelle copie permet de revenir.
4. **Moteur du secours** : traduire « … prend le relais » vers les options existantes, sans second moteur. Le débordement vers un autre abonnement reste invisible pour la personne.
5. **Écrans** : Accueil, Personnes, Abonnements, puis Chaînes (l'éditeur actuel est réutilisé).
6. **« Ça ne marche pas »**.
7. **Bouton de retour**, avec un test de l'aller et du retour sur des données de la 4.2.0.

### Critères d'acceptation
- Sans activation, l'application se comporte exactement comme la 4.2.0.
- Après migration, `compare()` ne trouve aucune différence pour les chaînes, les films et les séries.
- Une coupure de courant à n'importe quel moment laisse l'ancien état ou le nouveau, jamais un mélange.
- L'aller puis le retour redonnent les mêmes réglages.
- Les écrans tiennent sur un téléphone de 390 px et se comprennent sans mode d'emploi.

## 8. Règles à respecter

- Python 3.13, bibliothèque standard seulement. HTML, CSS et JS sans cadre ni script en ligne (CSP stricte). Un seul conteneur, ports 7777 (TV) et 7778 (interface).
- Les adresses et les codes déjà saisis dans les TV ne changent jamais.
- Interface en français simple, phrases courtes. Ne pas parler de technique au propriétaire.
- Ne jamais afficher ni journaliser un mot de passe de fournisseur. Aucun nom, adresse ou identifiant réel dans le code, les tests ou la documentation.
- Tests : `python -m unittest discover -s tests -t .`, `node --check` sur les fichiers de `app/static`, et les scénarios `tests/e2e_*.mjs` contre `python -m tools.demo`.
- Un problème de lecture se **mesure** avant d'être corrigé : reproduire avec un faux fournisseur, comparer avant et après.
- Ne pas dire qu'une chose marche sur les vraies TV tant que le propriétaire ne l'a pas confirmé.

## 9. Idées en attente (aucun accord donné)

- Télécommande à distance : changer la chaîne d'une personne depuis l'interface.
- Enregistrement d'un programme.

## 10. Ce qu'un avis extérieur peut apporter

- La séparation personne / chaînes / abonnement / relais couvre-t-elle tous les cas de `settings.json` et `playlists.json` ?
- Que faire d'une personne qui a deux listes différentes, ou une connexion réservée sur un autre abonnement que celui de ses chaînes ?
- Quelle présentation pour les chaînes manquantes lors d'un changement d'abonnement ?
- Quels cas peuvent faire échouer la comparaison sans que rien n'ait vraiment changé (catalogue mis à jour entre les deux mesures) ?
