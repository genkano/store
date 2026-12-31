# Le magasin de Genkano

Les extensions que [Genkano](https://github.com/Genkano/genkano) propose dans son écran « Magasin ». Ce dépôt ne contient pas leur code : seulement une fiche par extension, les règles et les contrôles.

Le magasin n'est pas encore ouvert. Il attend au moins trois relecteurs, et n'accepte pour l'instant que les extensions officielles.

## Proposer une extension

L'extension doit être dans un dépôt GitHub public, avec une licence libre et son `Cargo.lock`. Le [kit](https://github.com/Genkano/kit) explique comment l'écrire.

Ouvrir une demande (*pull request*) depuis une copie de ce dépôt, qui ajoute un seul fichier, `extensions/IDENTIFIANT.json` :

```json
{
  "repository": "ana/lampes",
  "path": ".",
  "version": "1.2.0",
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "maintainers": ["ana"]
}
```

| Champ | Contenu |
| --- | --- |
| `repository` | Le dépôt du code |
| `path` | Le dossier qui contient `Cargo.toml` et `manifest.json`, ou `.` |
| `version` | La même que dans `manifest.json`, en trois nombres |
| `commit` | Le commit exact, dans une branche ou une étiquette de ce dépôt |
| `maintainers` | Les comptes GitHub qui publient ses mises à jour |

Pour une mise à jour, changer `version` et `commit`. Les contrôles répondent dans la demande.

## Ce qui est contrôlé

Chaque version, sans exception :

- le magasin la compile lui-même depuis le code public ;
- Genkano accepte de la charger, et sa fiche correspond ;
- aucune dépendance n'a de faille connue ;
- la licence est libre.

## Qui relit

| Demande | Relecteurs |
| --- | --- |
| Mise à jour simple, par un de ses `maintainers` | Aucun : elle est fusionnée seule |
| Version sensible | Deux |
| Changement des règles, des outils ou des relecteurs | Deux, puis un administrateur fusionne |
| Retrait d'une extension | Un. Un relecteur ou un auteur qui le demande lui-même n'attend personne |

Est sensible :

- une première version, un changement d'auteur ou de dépôt, une demande faite par quelqu'un d'autre ;
- toute nouvelle permission ;
- ce qui touche aux serrures, à la présence, à l'endroit de la maison, au réseau, au courtier MQTT, au serveur Matter, aux appareils ESPHome, aux appareils du réseau de la maison ou à l'exécution des automatisations.

Un relecteur ne relit ni sa propre demande, ni une extension qu'il maintient. Son accord vaut pour un seul commit : une demande qui change est à relire. Un refus bloque la demande tant qu'il n'est pas levé.

Une version retirée est arrêtée dans les maisons qui l'ont installée, à leur lecture suivante du catalogue, une fois par jour. Il faut pour cela une version de Genkano plus récente que la 0.2.0.

## Relire

Le commentaire des contrôles donne les raisons, les permissions et le lien vers ce qui a changé. Regarder surtout :

1. si chaque permission sert vraiment à ce que l'extension annonce ;
2. ce qui part sur le réseau, et vers qui ;
3. ce que `build.rs` et les nouvelles dépendances font.

Donner ensuite son avis par *Review changes*. Une relecture réduit le risque sans l'annuler : la vraie barrière reste dans Genkano, qui isole chaque extension et ne lui donne que les permissions acceptées.

Les relecteurs sont dans `reviewers.json`. Ils utilisent la double authentification, et n'ont pas besoin du droit d'écrire dans ce dépôt.

## Ce que dit le badge

| `badge` | Ce qu'il garantit |
| --- | --- |
| `official` | Maintenue par l'organisation Genkano |
| `verified` | Cette version a été relue par deux personnes |
| `checked` | Cette version a passé les contrôles automatiques, sans relecture humaine |

## Comment ça marche

- `check.yml` contrôle une demande. Il vient toujours de `main` : une demande ne peut pas changer ses propres contrôles.
- `build.yml` compile le programme sur une machine à part, sans secret ni droit d'écrire. Le résultat est vérifié ailleurs.
- `decide.yml` compte les accords, écrit l'état `Relecture`, et fusionne.
- `publish.yml` compile de nouveau depuis `main`, puis publie le programme et `catalog.json` dans la publication `catalog`. Il ne publie rien tant que la variable `STORE_OPEN` ne vaut pas `true`.
- `tools/store.py` contient toutes les règles, `tools/genkano-version` la version de Genkano qui charge les extensions.

Essayer les règles : `cd tools && python3 -m unittest`.

## Réglages du dépôt

À faire par un administrateur avant l'ouverture :

1. rendre le dépôt public ;
2. protéger `main` : demande obligatoire, états `Contrôles` et `Relecture` obligatoires, pas de poussée forcée ;
3. ne donner le droit d'écrire à personne d'autre ;
4. créer la variable d'Actions `STORE_OPEN` avec `true`.
