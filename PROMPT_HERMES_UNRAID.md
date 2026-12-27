# Installer ou mettre à jour sur Unraid

Ce guide complète la [passation](PASSATION_IA.md) pour le propriétaire ou son assistant d’exploitation. Il couvre deux installations indépendantes avec la même image. La version utilisée dans le bilan du 27 décembre 2026 est `ghcr.io/rachid598/xtream-m3u-local:5.0.6`.

## Identifier la cible

- Vérifier localement le serveur, la version, le conteneur, le stockage persistant, les ports, la configuration réseau et les lectures en cours. Ne pas publier ces informations.
- Pour chaque installation, conserver le numéro et l’empreinte de l’image précédente ainsi que le modèle Unraid. Le nom de branche Git, le tag Git et le tag Docker désignent des choses différentes. Une installation reproductible utilise une version explicite.
- Conserver les secrets dans la configuration locale. Ne pas demander de les coller dans un chat, une commande partagée ou un rapport. Les copies complètes contiennent des identifiants.

## Première installation

1. Choisir un répertoire persistant dédié sur le stockage local et le monter dans `/data`. Ne pas réutiliser le dossier d’une autre instance. Prévoir un conteneur par installation.
2. Choisir la version validée de l’image dans le modèle Docker. Consulter le [modèle de configuration correspondant](https://github.com/rachid598/xtream-m3u-local/blob/v5.0.6/.env.example) pour les variables. Les ports habituels sont 7777 pour les lecteurs et 7778 pour l’administration. Restreindre l’administration au réseau prévu et configurer les protections d’accès.
3. Démarrer, contrôler la santé, la version et le catalogue. Créer une playlist de test et un appareil limité à cette playlist. Vérifier ses liens, son guide et les versions éligibles avant toute lecture. Éviter les essais sur un compte déjà occupé.
4. Si une construction locale est nécessaire, utiliser le [code du tag validé](https://github.com/rachid598/xtream-m3u-local/tree/v5.0.6) et son Dockerfile. Le fichier `compose.ghcr.yaml` vise `latest` par défaut. Spécifier la version souhaitée dans la configuration locale avant de l’utiliser.

## Mise à jour d’une installation existante

1. Vérifier le périmètre et la fenêtre de redémarrage. Un remplacement du conteneur interrompt les lectures en cours. Recontrôler l’activité juste avant l’opération.
2. Dans **Réglages → Sauvegardes**, créer une copie complète sur ce serveur. Vérifier sa présence, simuler le retour à cette copie, examiner les conflits, les appareils détachés et les changements d’accès. Conserver séparément et en privé le volume persistant, les variables et le modèle Docker.
3. À catalogue constant, relever les sorties des appareils, l’ordre des groupes et chaînes, les numéros, favoris, accès, sources de secours et réservations. Comparer les résultats en privé. Un export de playlists seul ne suffit pas à rétablir toute l’installation.
4. Remplacer uniquement l’image autorisée sur la cible. Conserver volumes, ports, variables, réseau et mode d’interface. Attendre la santé du conteneur puis vérifier la version servie sur l’interface et la réponse du service de lecture.
5. Contrôler à nouveau les exports M3U et les plans Xtream par appareil. Vérifier les exclusions et les abrégés de pays, les anciennes adresses et la cohérence du guide. Refaire une simulation de restauration. Distinguer une validation des exports d’une lecture réelle.
6. Si deux serveurs sont concernés, finir les contrôles du premier avant de passer au second. Chaque serveur garde sa propre sauvegarde. Un système simple doit continuer à fonctionner sans activer la vue foyer.

## Revenir en arrière

| Besoin | Action |
| --- | --- |
| Changer la présentation | Ouvrir `/?ui=2` pour la présentation précédente ou `/?ui=5` pour la vue foyer. Dans Réglages, choisir la présentation par défaut. |
| Annuler la priorité TS | Dans le réglage Direct Xtream de la TV, remettre « Choix du lecteur », actualiser le compte et vérifier la prochaine session. |
| Annuler une sélection de sources | Choisir « Reprendre les règles de la playlist » sur l’appareil concerné et vérifier les accès avant validation. |
| Annuler une mise à jour logicielle | Rétablir l’image précédente de cette installation, vérifier la compatibilité des données et refaire les contrôles. |
| Revenir à une ancienne configuration | Protéger l’état courant. Simuler la restauration de la copie de cette installation et examiner les modifications postérieures qui seraient perdues avant d’appliquer le retour. |

Consigner le résultat par installation avec la version, les vérifications, les écarts éventuels et les limites de l’observation. Ne joindre aucun journal brut ni lien personnel à un ticket public.
