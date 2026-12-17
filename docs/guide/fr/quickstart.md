# Silene en dix minutes

Silene publie une API publique sûre, et un entrepôt OAI-PMH pour les
agrégateurs, au-dessus d'un catalogue que vous avez déjà. Il lit votre
source et n'y écrit jamais. Rien n'est publié tant que vous ne l'avez
pas décidé.

Il vous faut l'une de ces sources :

- un site Omeka S (son API REST publique) ;
- un entrepôt OAI-PMH (Koha, AtoM, PMB, ou tout autre) ;
- un fichier : CSV, Dublin Core XML, MARC ou MARCXML, LIDO ou EAD ;
- un index Elasticsearch, OpenSearch ou Solr, dans la configuration
  experte, le plus souvent avec une équipe informatique.

Ce pour quoi chaque logiciel et chaque version est qualifié figure dans
[Compatibilité](compatibility.md).

Prévoyez sur le disque trois fois la taille de la copie de votre
catalogue que garde Silene (755 Mo pour 250 000 notices, mesuré) : une
synchronisation complète construit la nouvelle copie à côté de
l'actuelle, et une sauvegarde en fait une de plus.

## 1. Installer

Choisissez le paquet de votre machine (environ deux minutes une fois
téléchargé) :

- **Serveur Linux :** l'archive serveur et son service systemd, voir
  [INSTALL, serveur Linux](../../../INSTALL.md#linux-server-archive-and-systemd-service) (en anglais).
- **Poste Linux :** la même archive, décompressée par un utilisateur
  ordinaire, voir [INSTALL, poste Linux](../../../INSTALL.md#linux-workstation-the-server-archive-in-user-mode).
- **Windows ou macOS :** les installateurs sont des aperçus d'évaluation
  technique, pas encore signés : lisez le [premier lancement](../../first-launch.md)
  avant d'en exécuter un.
- **Docker :** l'image `ghcr.io/maribakulj/silene`, voir
  [INSTALL, vérifier une version](../../../INSTALL.md#verifying-a-release).

Vérifiez d'abord le fichier téléchargé avec le `SHA256SUMS` de la
version.

## 2. Premier lancement

Lancez Silene par `silene start` (sur un poste) ou laissez le service
démarrer (sur un serveur). Silene :

- crée sa clé d'administration, l'affiche une fois et la garde dans
  `data/bootstrap_admin.key` (lisible par vous seul) ;
- ouvre l'assistant par un lien valable cinq minutes, une seule fois.

Gardez la clé d'administration en lieu sûr : elle vous connecte plus
tard. Sur un serveur, Silene n'écoute que `127.0.0.1:8000` ; passez par
un tunnel SSH tant que vous ne l'avez pas publié sur un réseau.

## 3. L'assistant

L'assistant compte sept écrans, numérotés de 0 à 6, et prend environ
cinq minutes pour un petit catalogue :

0. **Bienvenue :** la langue, l'essai sur ce poste ou le service, un
   contrôle du système et de la place libre.
1. **Connexion :** l'adresse de votre source, ou un fichier. Silene
   reconnaît le logiciel et sa version ; une source inconnue ou fermée
   est expliquée, avec une fiche d'assistance à transmettre à qui la
   gère.
2. **Collections :** ce que contient la source ; vous choisissez ce qui
   est publié.
3. **Notices :** un aperçu de vos notices telles que le public les
   verra.
4. **Publication :** privée, pour des partenaires munis d'une clé, ou
   publique ; quels champs, pour quels usages.
5. **Vérification :** un rapport lisible et une recherche faite sur la
   configuration que vous allez publier.
6. **Mise en service :** l'adresse de votre API, les clés des
   partenaires, et un contrôle de santé une fois en service.

Aucune commande, aucun fichier de configuration : la configuration
experte existe pour les moteurs de recherche gérés par une équipe
informatique, et le [glossaire](glossary.md) explique ses mots.

## 4. Premier appel public

Une fois la publication faite, interrogez votre API depuis tout poste
qui peut la joindre :

```bash
curl 'http://127.0.0.1:8000/v1/search?q=carte&page_size=5'
curl 'http://127.0.0.1:8000/v1/records/<identifiant>'
```

Pour un partenaire, ajoutez sa clé : `-H 'x-api-key: <clé>'`. Le
[guide de l'API](api.md) donne chaque point d'accès et chaque paramètre.

## 5. Et ensuite

- Exploitation au quotidien, sauvegardes et mises à jour :
  [exploitation](operations.md).
- Quelque chose ne marche pas : [dépannage](troubleshooting.md).
- Ce que Silene enregistre sur les appelants : [confidentialité](privacy.md).
- Chaque code d'erreur : [catalogue des erreurs](errors.md).
