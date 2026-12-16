# Le portail qui s'ouvre sur ta plaque

Frigate · Home Assistant · une caméra motorisée

La configuration complète de mon installation : Frigate lit les plaques, Home Assistant décide d'ouvrir, et une caméra motorisée se tourne du bon côté pour lire aussi les voitures qui sortent.

Vidéo : sur la chaîne [Raynoxis](https://www.youtube.com/@Raynoxis).

Partout où tu vois `AA-123-AA`, une adresse ou un mot en MAJUSCULES (`IP_DU_SERVEUR`, `UTILISATEUR`, `MOT_DE_PASSE`, `A_REMPLIR`…), remplace-le par tes valeurs.

## Contenu du dossier

| Fichier | Rôle |
|---|---|
| [`frigate/config-extrait.yml`](frigate/config-extrait.yml) | Lecture de plaques et les deux caméras (extrait à fusionner dans ta config Frigate) |
| [`homeassistant/input_text.yaml`](homeassistant/input_text.yaml) | La liste des plaques et trois mémoires |
| [`homeassistant/template.yaml`](homeassistant/template.yaml) | Le capteur « une voiture bouge dans l'allée » |
| [`homeassistant/automations.yaml`](homeassistant/automations.yaml) | Les quatre automatisations |
| [`serveur/frigate-watchdog.py`](serveur/frigate-watchdog.py) | Le chien de garde qui relance Frigate |
| [`serveur/systemd/`](serveur/systemd/) | Son service et son minuteur systemd |
| [`outils/rejouer_tolerance.py`](outils/rejouer_tolerance.py) | Rejoue la règle du portail sur les plaques déjà lues |
| [`outils/replay_zone_test.py`](outils/replay_zone_test.py) | Rejoue des enregistrements pour régler la zone de l'allée |

## Ce que ça fait

**Une voiture arrive**

1. La caméra des plaques regarde la rue.
2. La plaque est lue.
3. Si elle est dans la liste, le portail s'ouvre.

**Une voiture sort**

1. Elle bouge dans l'allée, vue par une autre caméra.
2. La caméra des plaques se tourne vers l'allée.
3. La plaque est lue, le portail s'ouvre.
4. Une minute sans mouvement : retour vers la rue.

> Du mouvement dans l'allée moins de 90 secondes après une ouverture ? C'est la voiture qui vient d'entrer : la caméra reste sur la rue.

Chez moi, du 25 novembre au 3 décembre 2026 : 21 sorties sur 22 et 12 arrivées autorisées sur 14 ouvertes par la plaque. Les deux ratés venaient de lettres mal lues, d'où la tolérance de l'étape 4.

## Ce qu'il faut

- **Frigate 0.18** sur un serveur, avec Mosquitto (MQTT) et Home Assistant.
- **Une caméra motorisée** qui garde des positions en mémoire et parle ONVIF. La mienne est une Tapo C500, en Wi-Fi. Elle s'appelle `cameraOuest` dans les fichiers.
- **Une deuxième caméra, fixe**, qui voit l'allée où les voitures manœuvrent avant de sortir : `cameraEst`.
- **Un portail pilotable par Home Assistant** : `cover.portail` chez moi.

La lecture de plaques tourne en local. Les modèles se téléchargent une fois, au premier lancement.

Pour installer Frigate, Mosquitto et Home Assistant, voir les autres dossiers de ce dépôt et les tutos de la chaîne.

## Étape 1 — Deux positions dans la caméra motorisée

Dans l'application de la caméra, enregistre deux positions : `rue` et `copro`, le côté de l'allée. Crée aussi le « compte caméra » : il sert au flux vidéo et à ONVIF, sur le port 2020 pour une Tapo.

Une fois Frigate relancé avec le bloc `onvif` de l'étape 2, vérifie qu'il voit les deux positions :

```bash
curl http://IP_DU_SERVEUR:5000/api/cameraOuest/ptz/info
```

Puis fais tourner la caméra à la main. Un déplacement prend environ 2,5 secondes.

```bash
mosquitto_pub -h IP_DU_SERVEUR -u UTILISATEUR -P MOT_DE_PASSE -t frigate/cameraOuest/ptz -m preset_copro
```

## Étape 2 — La caméra qui lit les plaques

Fichier : [`frigate/config-extrait.yml`](frigate/config-extrait.yml). Dans le bloc `cameraOuest`, quatre lignes comptent :

- `type: lpr` : la caméra est dédiée aux plaques, en pleine résolution.
- `lpr: enabled: true`, avec le bloc `lpr` global en haut du fichier.
- `detect: enabled: true` : sans lui, rien n'est lu. À écrire dans le fichier, pas seulement dans l'interface.
- `objects: track: []` : pas de suivi d'objets sur cette caméra.

Le masque de mouvement cache l'horodatage incrusté dans l'image, qui déclencherait une lecture à chaque seconde. L'enregistrement sur mouvement, gardé deux jours, sert à revoir un passage raté.

## Étape 3 — La caméra qui surveille l'allée

Dans le même fichier, le bloc `cameraEst` suit les voitures et déclare la zone `allee_est`, réservée aux voitures. Deux choses à savoir avant de dessiner la tienne :

- Frigate place un objet par le milieu du bas de son cadre. La zone doit couvrir l'endroit où passe le bas des voitures, pas leur toit.
- Une voiture garée dans le champ est détectée en permanence. Le masque `suv_gare`, posé sur le filtre `car`, l'écarte sans cacher la route.

Les coordonnées du fichier sont celles de mon allée. Redessine la zone et le masque à la souris, dans l'interface de Frigate.

## Étape 4 — Home Assistant

1. Ajoute les mémoires de [`homeassistant/input_text.yaml`](homeassistant/input_text.yaml) et mets tes plaques dans `portail_lpr_whitelist`, séparées par des virgules. C'est ce fichier qui fait foi : sa valeur est rechargée à chaque démarrage de Home Assistant, et une plaque ajoutée seulement dans l'interface disparaît au redémarrage suivant.
2. Ajoute le capteur de [`homeassistant/template.yaml`](homeassistant/template.yaml). Il s'active quand Frigate publie sur `frigate/allee_est/all/active`, et le reste une minute.
3. Ajoute les quatre automatisations de [`homeassistant/automations.yaml`](homeassistant/automations.yaml).

| Automatisation | Ce qu'elle fait |
|---|---|
| Ouvrir sur plaque autorisée | Garde les lectures de `cameraOuest`, nettoie la plaque, la compare à la liste à une erreur de lecture près, ouvre `cover.portail` et envoie la photo, avec la lecture brute si elle diffère. La même plaque ne rouvre pas avant 5 minutes. |
| Cooldown global | Note l'heure de chaque ordre d'ouverture, qu'il vienne de la plaque, de l'application ou d'un bouton. |
| Tapo : viser la copro… | Envoie `preset_copro` ou `preset_rue` à la caméra, et le réaffirme au démarrage et toutes les 10 minutes. |
| Ops Discord | Relaie les alertes du chien de garde. Remplace `script.discord_ops_notify` par ta notification. |

À adapter : `cover.portail`, les boutons `TON_BOUTON_…` et `notify.mobile_app_TON_TELEPHONE`.

> **La tolérance** : une lecture d'au moins 6 caractères passe à une erreur près, une lettre en trop, en moins ou fausse. W et V comptent pour un seul caractère, de même que Q, O, D et 0 : ce sont les confusions du lecteur de Frigate. Si deux plaques de ta liste conviennent, rien ne s'ouvre. Avant de l'activer, rejoue-la sur tes lectures passées avec l'outil plus bas.

## Étape 5 — Essayer sans sortir la voiture

Simule une voiture qui bouge dans l'allée. Chez moi, la caméra est sur `copro` six secondes plus tard.

```bash
mosquitto_pub -h IP_DU_SERVEUR -u UTILISATEUR -P MOT_DE_PASSE -t frigate/allee_est/all/active -m 1
```

Puis son départ. La caméra revient sur `rue` environ une minute après.

```bash
mosquitto_pub -h IP_DU_SERVEUR -u UTILISATEUR -P MOT_DE_PASSE -t frigate/allee_est/all/active -m 0
```

> Le portail ne bouge pas pendant ces essais : seule une plaque lue l'ouvre.

Pour régler la zone sur de vrais passages, [`outils/replay_zone_test.py`](outils/replay_zone_test.py) rejoue trois minutes d'enregistrement autour de chaque ouverture passée du portail. Mon premier réglage a échoué à ce test : il coupait les voitures qui longeaient le mur. Le mode d'emploi est en tête du script.

## Étape 6 — Le chien de garde

Frigate peut se figer sans rien écrire dans ses journaux, surtout avec une caméra en Wi-Fi qui décroche. Chez moi : deux pannes en novembre, dont une de quatre jours. Depuis, il a relancé Frigate une fois tout seul, le 29 novembre, et l'alerte est arrivée. Ce script, lancé toutes les deux minutes :

- relance Frigate après trois contrôles ratés de suite ;
- redémarre le conteneur s'il est arrêté, sauf si le fichier `/var/lib/frigate-watchdog/STOP` existe ;
- prévient par MQTT, en passant par le conteneur Mosquitto et non par Frigate.

Il est écrit pour Podman. Adapte `/chemin/vers/Frigate` dans [`serveur/frigate-watchdog.py`](serveur/frigate-watchdog.py) et dans [`serveur/systemd/frigate-watchdog.service`](serveur/systemd/frigate-watchdog.service). Il lit l'utilisateur et le mot de passe MQTT dans la config de Frigate, et il a besoin de PyYAML.

```bash
sudo cp serveur/systemd/frigate-watchdog.service serveur/systemd/frigate-watchdog.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now frigate-watchdog.timer
```

## Quand la lecture se trompe

En deux semaines, deux passages ratés sur trente-six, avec des plaques pourtant nettes. Avant de toucher à l'image, j'ai fait regarder les photos de chaque lecture, de jour, de nuit et à 4 h 30 du matin :

- L'éclairage public reste allumé toute la nuit : la caméra ne passe jamais en infrarouge, l'image reste en couleur.
- Sur chaque photo ratée, la plaque se lit à l'œil. Le lecteur confond des caractères : W lu V, Q lu O ou D, une lettre sautée.
- Seul défaut lié à la lumière : la nuit, les phares d'une voiture qui arrive de face débordent sur une plaque posée bas. La C500 n'a aucun réglage d'exposition pour ça.
- Les options `enhancement` et `model_size: large` de Frigate ne visent pas ce cas : la première sert aux plaques sombres ou floues, la seconde trouve mieux les caractères mais lit plus lentement.

La correction est donc dans la comparaison, pas dans l'image. Rejouée sur 130 lectures, la tolérance aurait accepté 12 des 16 lectures fausses de mes plaques, dont les deux ratés, et aucune des 58 plaques inconnues. Les 4 encore refusées sont des plaques coupées à cinq caractères.

Fais le même contrôle chez toi avant de l'activer. [`outils/rejouer_tolerance.py`](outils/rejouer_tolerance.py) rejoue la règle sur toutes les plaques que Frigate a déjà lues :

```bash
python3 outils/rejouer_tolerance.py /chemin/vers/Frigate/DATAS/config/frigate.db "AA-123-AA,BB-456-BB"
```

> Chaque lecture tolérée s'affiche avec son identifiant : ouvre sa photo et vérifie que c'est bien ta voiture.

## Limites

- Tournée vers l'allée, la caméra ne lit plus les voitures qui arrivent de la rue.
- Le portail s'ouvre pour toute plaque autorisée vue par la caméra, même celle d'une voiture garée à côté quand quelque chose bouge près d'elle.
- La tolérance accepte une plaque à un caractère près : une voiture dont la plaque ne diffère de la tienne que d'un caractère ouvrirait aussi.
- Une ouverture à la télécommande d'origine est invisible pour Home Assistant.
- Le Wi-Fi de la caméra est le point faible : un point d'accès près du portail règle plus de choses que n'importe quel réglage.
- Une plaque se copie. Ce système est un confort, pas une serrure.

> Avant de pointer une caméra vers la rue, vérifie ce que la loi autorise chez toi pour un particulier.

## Le faire faire par une IA

Ce que je demande à mon agent, dans cet ordre :

1. « Lis la page License Plate Recognition de la doc de Frigate, puis ma config. Dis-moi ce qu'il faut changer avant de toucher à quoi que ce soit. »
2. « Sauvegarde les fichiers, fais le changement, et écris la raison en commentaire à côté de chaque réglage. »
3. « Teste en simulant le signal, pas en attendant une voiture. Ne déclenche pas le portail. »
4. « Montre-moi les photos des lectures ratées avant de toucher aux réglages de l'image. »
5. « Avant de changer une règle, rejoue-la sur toutes les données passées et dis-moi ce qu'elle aurait ouvert. »
6. « Écris la note : ce qui est fait, ce qui est vérifié, ce qui ne l'est pas, et les limites. »

Tu peux aussi lui donner ce dossier en entier et lui demander de l'adapter à ton installation.

---

Configuration relevée le 3 décembre 2026. Identifiants, adresses et plaques ont été remplacés.
