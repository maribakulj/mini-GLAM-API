# Compatibilité

Ce que Silene sait lire, comment, et jusqu'où cela a été testé. La
matrice détaillée, générée depuis le registre des profils et vérifiée
par un test, est [docs/compatibility.md](../../compatibility.md) (en
anglais : son contenu est fait de noms, de versions et d'interfaces).

## Niveaux de support

| Niveau | Ce que cela veut dire | Ce que vous voyez |
|---|---|---|
| A | Une version réelle testée en CI, un profil du logiciel, le parcours complet et la visibilité prouvés | Compatible et testé |
| B | Un protocole reconnu et testé ; le logiciel précis non qualifié ; mapping et visibilité à valider | Compatible sous conditions |
| C | Un connecteur incomplet ou une version non vérifiée | Expérimental ; publication bloquée par défaut |
| D | Pas d'interface utilisable, accès refusé, ou visibilité impossible à établir | Non publiable ; les actions possibles expliquées |

Silene mesure le niveau de votre source quand il s'y connecte et à
chaque contrôle ; un niveau qui baisse arrête la publication.

## Logiciels et protocoles

- **Omeka S** 4.1 et 4.2 : niveau A, lu par son API REST publique.
- **Koha** 25.11 à partir de 25.11.05, MARC 21 et UNIMARC : niveau A, lu
  par OAI-PMH ; les versions connues pour fuir (avant 25.11.05, de 25.12
  à 26.04) et les versions inconnues sont refusées (D).
- **AtoM** 2.10.2 : niveau A, lu par OAI-PMH Dublin Core.
- **CollectiveAccess** 2.0.12 : niveau C, en attente d'une décision du
  mainteneur ; son entrepôt OAI-PMH peut être lu comme un entrepôt
  générique.
- **PMB** 8.1 : par l'OAI-PMH générique (B), pas encore de profil propre.
- **OAI-PMH 2.0** et **SRU 1.1 et 1.2**, génériques : niveau B.
- **Fichiers :** CSV, Dublin Core XML, MARC et MARCXML, LIDO, EAD.
- **Elasticsearch** 7.17 et 8.15, **OpenSearch** 1.3 et 2.19, **Solr**
  9.11 et 10.1 : lus en direct, dans la configuration experte.

## Systèmes

Les paquets et les systèmes sur lesquels ils sont testés sont listés
dans [README, current delivery](../../../README.md#current-delivery) :
archive serveur Linux (Ubuntu 22.04 et 24.04, Debian 12, Rocky Linux 9 ;
x86_64 et aarch64), image OCI (amd64 et arm64), et aperçus non signés
pour Windows x64 et macOS arm64.
