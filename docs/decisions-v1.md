# Arbitrages V1

Décisions prises le 14 décembre 2026 par l'agent d'analyse que le
mainteneur a mandaté (protocole de la boucle autonome, [plan](./plan-v1.md)).
Elles portent sur les questions D-1 à D-9 de
l'[audit](./audit/conformite-v1.md) et sur les arbitrages implicites que les
lots L2 à L8 exigeaient. Le format suit
[decisions-phase2.md](./decisions-phase2.md).

Ordre des critères, conformément à AGENTS.md : sécurité d'abord, puis
stabilité du contrat, puis simplicité. Le projet n'a jamais été déployé : une
rupture coûte moins qu'une incohérence.

Ces décisions s'imposent à la boucle. Le mainteneur peut renverser
n'importe laquelle. Chacune nomme le lot qui l'applique et ce qui la ferait
réviser. La [spécification V1](./specs/silene-v1.md) reste une proposition
(AGENTS.md) : ces arbitrages tranchent son exécution, pas sa validation.

## Récapitulatif

| # | Retenu | Lot | Reste humain |
|---|---|---|---|
| D-1 | FTS5 seul moteur détenu par Silene ; ES, OS et Solr en lecture directe seulement | L3 | — |
| D-2 | Gel immédiat de l'écriture vers ES/OS, puis reciblage vers le magasin FTS5 | L2-0, L3 | — |
| D-5 | Omeka S 4.2.1 et 4.1.1, Koha 25.11 (MARC21 et UNIMARC, I-46), AtoM 2.10.2 et CollectiveAccess 2.0.12 en CI ; PMB 8.1 sans instance (une tentative, I-47) | L4, L5 | Instance PMB ; Koha, AtoM et CA si le harnais échoue deux fois (I-48) |
| D-6 | Linux livré sans budget (archive serveur, OCI ; poste Linux par l'archive, I-26) ; Windows et macOS en préversions non signées | L7 | Signature Windows, notarisation Apple, tags de release |
| D-7 | L2 sans Solr → L3 → L4 → L2-S (Solr 9.11 et 10.1) → L7 → L6 → L5 → L8 | tous | — |
| D-8 | Vérification de version désactivée par défaut, activable dans l'UI | L2-0 | — |
| DP-9 | Miroir : filigrane bas exact ; direct : documenter, **sans marge** | L2-0, L3 | — |
| DP-10 | Avertir sans bloquer | L2 | — |
| DP-11 | Jeton ou clé admin toujours exigés pour `/metrics` | L2-0 | — |
| DP-12 | Instantané par requête et revalidation finale | L2 | — |
| I-1 à I-15 | Arbitrages implicites (registre, niveaux, jobs, sauvegarde, etc.) | L2–L8 | Panel, audit externe, corpus réel |
| I-16 | Bloc `network` à la place de `proxy` ; `oai.base_url` retiré | L7-b | — |
| I-17 | Noms de boucle locale admis seulement d'un pair local, sans en-tête de relais | L7-b | — |
| I-18 | HSTS `max-age=31536000` sans `includeSubDomains` ni `preload`, sur les seules réponses HTTPS | L7-b | — |
| I-19 | Restauration manuelle : publication suspendue au démarrage suivant ; retour arrière d'une mise à jour exempté (mécanisme révisé par I-33 : révision `suspended`, plus de marqueur) | L7-b | — |
| I-20 | `workflow_dispatch` toujours à blanc ; seule la relance des jobs échoués du run du tag republie, de façon idempotente | L7-c | — |
| I-21 | Release créée en brouillon, fichiers relus et vérifiés, puis publiée par le même job | L7-c | Releases immuables (réglage du dépôt) |
| I-22 | Environnement protégé `release` sur tout job qui signe ou publie ; protection vérifiée par `plan` | L7-c | Créer l'environnement (relecteur, tags `v*`) |
| I-23 | TST-19 échoue si l'image ou l'archive de la release précédente manque ; signature de la release précédente vérifiée | L7-c | Paquet GHCR public |
| I-24 | Installateurs de bureau gardés comme portes ; runners épinglés ; tag seulement après un essai à blanc vert | L7-c, L7-d | — |
| I-25 | Windows : SignPath Foundation dans un job après approbation, `signtool` et PFX retirés ; Trusted Signing en repli | L7-c | Candidature SignPath, compte Apple |
| I-26 | Pas de paquet de bureau Linux en V1 : poste Linux par l'archive serveur en mode utilisateur, testée ; D-6 amendée | L7-e | Écart de spec (pas de démarrage en un clic sous Linux), avec la validation de la spec |
| I-27 | `LICENSE` (Apache-2.0) fait foi ; toutes les déclarations alignées, `LICENSE` dans l'image | L7-e | Confirmation du mainteneur, non bloquante |
| I-28 | Cookie admin sans `Secure` dans le seul lanceur de bureau, sur la boucle locale, pour une requête locale sans adresse publique ; aller-retour réel dans la vue web en CI | L7-e | — |
| I-29 | Lanceur fenêtré sans fenêtre ni dialogue : arrêt, raison sur stderr et au journal, code 3 | L7-e | — |
| I-30 | I-20 à I-29 appliquées dans un sous-lot L7-e avant de cocher L7 ; secrets sortis de `desktop` d'abord | L7-e | Aucun secret de signature au niveau du dépôt ; aucun tag avant L7-e |
| I-31 | Les révisions font foi ; `SILENE_CONFIG_PATH` devient `SILENE_CONFIG_SEED`, graine importée en révision 1 seulement, puis signalée et importée par une action explicite ; volume k8s sur tout `SILENE_HOME`, ConfigMap hors de lui | L6-b | — |
| I-32 | Retour arrière et import : nouvelle révision, numéros jamais réutilisés ; état de service de l'active conservé ; écart non classé = plus large, hors d'une liste explicite de champs neutres | L6-b | — |
| I-33 | Restauration depuis l'interface : préparée en service, bascule journalisée au démarrage suivant avec une révision `suspended` ; marqueur d'I-19 supprimé ; redémarrage proposé sous un superviseur connu | L6-c | — |
| I-34 | Sauvegardes manuelles jamais supprimées d'office ; place vérifiée ; conseil puis incident au tableau de bord | L6-c, L6-d | Lecture de « rétention bornée », avec la validation de la spec |
| I-35 | Erreurs : API en anglais avec codes stables ; interface traduite par code (`errors.<code>`) | L6-e | — |
| I-36 | Parcours simple : Omeka S, OAI-PMH générique, fichiers ; ES, OS, Solr en configuration experte ; SPECS §26 amendé, pas réécrit | L6-f | Réécriture de §26, avec la validation de la spec |
| I-37 | Copie complète ; la sélection des collections est le périmètre de publication | L6-f | — |
| I-38 | Le désinstalleur du système garde les données ; choix, export et effacement dans Silene (« Retirer Silene ») | L6-g | — |
| I-39 | Retour arrière et import gardent la base d'état de l'active (`storage.sqlite_path`), avertissement à l'appui ; le champ sort des neutres d'I-32 | L6-b | — |
| I-40 | SRU générique en miroir seulement, synchronisation complète, B avec `verified_public_surface` (cas du Zebra de Koha nommé), sans attribution ; configuration experte | L5-a | — |
| I-41 | Profil Koha en OAI-PMH seulement ; SRU exclu (bug 42952), preuve négative gardée en sentinelle | L5-d, L5-e | — |
| I-42 | `unsafe_ranges` au registre : version dangereuse ou inconnue d'un produit qui en déclare → D, sans repli ni acquittement ; Koha < 25.11.05 (bug 37713) | L5-d | — |
| I-43 | `confirmé` = structure sur l'interface du profil + version lue dans une autre réponse de la même origine ; sans version prouvée, C et écart soumis au mainteneur | L5-d, L5-f à L5-i | Écart AtoM ou CA sans preuve de version |
| I-44 | Changements de visibilité sans datestamp : I-6 inchangé (24 h au plus), testé et documenté par profil | L5-d, L5-g | — |
| I-45 | CollectiveAccess en GraphQL, compte dédié en lecture seule prouvé en CI, `access = 1` par défaut, aucune mutation ; sans rôle en lecture seule, C (pas de bascule OAI) | L5-h, L5-i | — |
| I-46 | Koha lu en MARCXML (préfixe par espace de noms) ; MARC21 et UNIMARC qualifiés sur 25.11 ; `variant` dans `tested_versions` | L5-b, L5-d | — |
| I-47 | PMB : une seule tentative scriptée (L5-j0), seulement si l'archive officielle 8.1 est téléchargeable et épinglable | L5-j | Instance ou export PMB si la tentative échoue ou n'est pas possible |
| I-48 | Deux tentatives de harnais pour Koha aussi (KTD, puis KTD corrigé ou `koha-common` à la version exacte) ; OAI générique certifié par tout dépôt OAI réel de la CI | L5-b, L5-c, L5-f, L5-h | Instance Koha après deux échecs |
| I-49 | Images tierces par digest, trois tentatives, `docker login` seulement si un jeton existe ; limite de tirage ≠ échec de harnais | L5-b, L5-f, L5-h | Jeton Docker Hub en lecture seule, si la limite est constatée |
| I-50 | Archive PMB épinglée gardée dans le cache de GitHub, clé = son SHA-256, vérifiée par `pmb.sh` comme un téléchargement ; reprises actuelles inchangées ; sortie 75 reste rouge | L5-j0 | — (miroir seulement si le cache froid bute encore sur la forge, voir « Réviser si ») |
| I-51 | Porte de performance des PR gardée (P-1), élargie à toute PR vers `main` qui touche autre chose que la documentation ; nuit à 250 000 notices inchangée | L8-o | — |
| I-52 | Budgets mémoire (¼ de 8 Gio) et magasin (⅓ de 10 Gio) confirmés (P-2) comme budgets dérivés, pas comme chiffres de la spec ; règle « trois fois le magasin » documentée | L8-o | Validation avec les cibles du poste de référence (L8-i) |
| I-53 | Vers la source (P-3) : plafond de concurrence (5 par défaut), disjoncteur simple, aucune nouvelle tentative après un délai de lecture dépassé, budget global plafond réel | L8-l | — |
| I-54 | Montée de version tout de suite : starlette 1.3.1, anyio 4.14.2, idna 3.15, certifi 2026.10.18 ; `pre-commit` sort de `dev` vers l'extra non verrouillé `hooks` | L8-k | — |
| I-55 | `pip-audit` bloquant sur les deux verrous : PR, `main`, nuit et release ; une exception n'existe que par une décision datée | L8-k | — |
| I-56 | p95 à froid (10 à 20 s sur runner, cache vidé) accepté sans cible, rapporté et documenté comme limite | L8-o | Mesure à froid sur le poste de référence (L8-i) |
| I-57 | OpenAPI validé par `openapi-spec-validator` (dev, Python 3.11 et plus) ; réponses réelles validées contre leurs schémas | L8-o | — |
| I-58 | Garde de destination à chaque connexion sortante vers une source (TST-10, SEC-11) ; certificat invalide testé | L8-m | — |
| I-59 | TLS réel derrière nginx en CI, avec le gabarit que Silene génère (TST-20) | L8-n | — |
| I-60 | Périmètre de sortie déclaré, plus appris : classe attendue tirée du nom (adresse littérale, `localhost`, nom sans point, `.local`, `.internal`, `.home.arpa` : interne) ou de `address_scope: internal` confirmé par l'administrateur, gardé dans la révision ou la fiche de source ; tout écart refusé dans les deux sens (précise I-58) | L8-p | — |
| I-61 | Part de chaque appelant public : 2 appels en cours au plus par sujet (`rate_limit.public_max_inflight`, IPv6 par /64), 429 `concurrency_exceeded` ; un délai de lecture dépassé n'ouvre le disjoncteur que si la série vient d'au moins deux sujets ou contient un échec franc ; opérateurs flous, de proximité et de troncature retirés d'Elasticsearch et OpenSearch (précise I-53) | L8-q | — |

---

## D-1 — Moteur local : FTS5 par défaut (ADR-P02)

**Question.** Sur quoi repose le mode miroir, et donc le poste autonome
(INS-01, SYN-01) ? Quel rôle reste-t-il à Elasticsearch et OpenSearch ?

**Options considérées.**

| Option | Conséquence |
|---|---|
| **(a) SQLite FTS5 seul moteur détenu par Silene ; ES, OS et Solr en lecture directe seulement** | Aucune dépendance nouvelle (bibliothèque standard). Le miroir est transactionnel avec un seul fichier à sauvegarder. Silene n'écrit plus jamais dans un moteur externe. |
| (b) FTS5 par défaut, ES/OS aussi comme cible miroir écrite par Silene | Deux `OwnedIndexWriter` à qualifier. Silene garde un chemin d'écriture vers un moteur qui peut être celui de l'établissement. |
| (c) Moteur embarqué tiers (Tantivy via `tantivy-py`, binaire Meilisearch, ES téléchargé) | Dépendance binaire lourde ou processus séparé, empaquetage Briefcase risqué, contraire à INS-01 (« aucun téléchargement implicite de moteur lourd »). |

**Retenu : (a).**

**Raisons.**
- *Sécurité :* supprimer toute écriture vers un moteur externe ferme
  définitivement le constat bloquant n° 3 de l'audit. Sans cela, un défaut
  de configuration pourrait encore faire écrire Silene dans l'index de
  l'établissement.
- *Contrat :* le miroir stocke la projection publique déjà filtrée (SEC-04).
- *Simplicité :* un seul writer à qualifier, aucune dépendance.

Pour un corpus au-delà de la cible de 250 000 notices, l'établissement
garde le mode direct sur son propre moteur (SYN-02).

**Implémentation (L3).**

- **Fichiers.**
  - Le magasin documentaire est `SILENE_HOME/data/mirror.sqlite3`, distinct
    de l'état `data/silene_state.sqlite3` (§3.2), en 0600 dans un dossier
    0700.
  - Pragmas : `journal_mode=WAL`, `auto_vacuum=INCREMENTAL`, `foreign_keys=ON`.
  - Le schéma est versionné par `PRAGMA user_version`, avec des migrations
    en avant seulement. Un schéma plus récent que le code est refusé
    explicitement.
- **Générations dans un seul fichier.**
  - Une table `generations` porte un état parmi `building`, `ready`,
    `active`, `retired` et `failed`, la révision de politique et
    l'empreinte du mapping.
  - Une table `active_generation(source_id, gen_id)` sert de pointeur.
  - L'activation est une transaction qui met à jour ce pointeur et passe
    l'ancienne génération en `retired`. Ses lignes sont purgées par lots
    juste après : elles sont déjà invisibles, puisque toute lecture joint le
    pointeur.
  - Un fichier par génération a été écarté : plusieurs sources et les
    jointures entre fichiers attachés compliquent la recherche et les
    facettes, et une copie complète du fichier serait nécessaire à chaque
    synchronisation incrémentale.
- **Ce qui crée une génération ou s'applique en place.**
  - *Nouvelle génération :* collecte initiale, réconciliation complète,
    changement de mapping, ajout d'un champ ou d'un usage dans la matrice
    de publication, import de fichier en mode « remplacement intégral ».
  - *En place sur la génération active :* incrémental et import en mode
    « ajout/mise à jour ». Une transaction couvre une page source : écritures,
    suppressions, datestamps et checkpoint ensemble. Le checkpoint vit dans
    le même fichier que les données, si bien qu'il ne peut pas être en
    avance ou en retard sur elles.
  - *Retrait d'un champ :* effet immédiat par l'arrêt du service jusqu'à
    la reconstruction de la génération sans ce champ (précisé par I-15) ;
    le filtre de sortie de la politique reste en défense en profondeur.
- **Tables.**
  - `documents` : `rowid`, `gen_id`, `source_id`, `source_record_id`,
    `public_id`, le `record_json` (Record public normalisé, champs approuvés
    seulement), `datestamp` (voir DP-9), `source_version`, `sort_title`,
    `date_start`, `date_end`. Contraintes `UNIQUE(gen_id, source_id,
    source_record_id)` et `UNIQUE(gen_id, public_id)`. Une collision de
    `public_id` met la notice en quarantaine, jamais un écrasement.
  - `doc_values(rowid, field, value, value_norm)`, indexée par `(field,
    value_norm, rowid)`, ne contient que les champs approuvés pour le
    filtre, la facette ou la suggestion. La collection est le champ
    réservé `@collection`.
  - `fts` est une table FTS5 ordinaire (pas *contentless*, pour que la
    suppression reste simple sur les SQLite embarqués). Son `rowid` est
    celui de `documents` et elle a deux colonnes : `title` (poids 3) et
    `text` (les autres champs de recherche approuvés, concaténés).
    Tokenizer : `unicode61 remove_diacritics 2`.
  - `tombstones(source_id, source_record_id, public_id, deleted_at)` est
    hors génération (voir I-7).
  - `checkpoints` est décrite ci-dessus.
  - `quarantine` reçoit l'identifiant, le code d'erreur et le chemin du
    champ, jamais le contenu de la notice, et contient au plus 10 000 lignes
    par génération.
- **Traduction des requêtes** (SEC-12).
  - Silene découpe `q` en mots Unicode (`\w+`), au plus 32. Chaque mot est
    émis comme chaîne FTS5 entre guillemets (guillemets doublés), et les
    mots sont joints par un ET implicite.
  - Aucun opérateur, préfixe ni phrase n'est exposé en V1.
  - Toutes les valeurs passent par des paramètres liés. Le seul SQL
    construit dynamiquement porte sur des identifiants de colonnes tirés
    d'une liste fermée.
  - Tri : `bm25(fts, 3.0, 1.0)` puis `(source_id, source_record_id)`
    comme départage. Les tris autorisés portent sur des colonnes
    pré-normalisées (casefold + NFKD sans diacritiques), comparées en
    binaire.
  - Facettes : `GROUP BY` sur `doc_values` restreint à l'ensemble filtré,
    avec des comptes exacts (`total_relation: eq`).
  - Suggestions : intervalle de préfixe sur `value_norm`, compté et trié
    par fréquence. Le résultat suit le contrat `suggest` de L2-a : un
    document minimal `{champ: valeur}` par valeur distincte.
  - La profondeur de pagination est celle de la politique.
- **Connexions.**
  - Une seule connexion d'écriture, tenue par l'exécuteur de jobs (I-4).
  - Les lectures publiques passent par des connexions par thread ouvertes
    en `file:…?mode=ro` avec `PRAGMA query_only=1` : le chemin de lecture
    ne peut pas écrire.
- **Contrôles au démarrage.**
  - FTS5 et SQLite ≥ 3.37 : sinon, erreur explicite, sans repli.
  - Verrou d'instance exclusif sur `SILENE_HOME/silene.lock` (`fcntl` ou
    `msvcrt`), un seul processus. Uvicorn tourne avec un seul worker.
  - `SILENE_HOME` sur un partage réseau est refusé : NFS, CIFS/SMB, sshfs
    via `/proc/mounts` ; chemin UNC ou `DRIVE_REMOTE` sous Windows ;
    `smbfs`, `nfs` ou `afpfs` sous macOS.
  - Une commande `silene selfcheck --json` rapporte la version de SQLite,
    FTS5, les chemins et le verrou. Les jobs d'empaquetage la lancent sur
    chaque artefact construit (INS-01, TST-01).
- **Limites.**
  - Plafond `mirror.max_records` à 300 000 par défaut.
  - Avant un job, l'espace libre doit couvrir trois fois la taille estimée
    (moyenne de l'échantillon × volume annoncé). Volume inconnu : au moins
    2 Gio libres.

**Conséquences.** L3 est débloqué et L4 repose sur ce magasin. L'adaptateur
miroir implémente le `ReadAdapter` et l'`OwnedIndexWriter` de L2-a
(`app/connectors/contracts.py`). Son mapping s'applique à l'ingestion : il
renvoie le Record stocké comme `Document`, et le mapper du mode miroir est
l'identité, générée par Silene.

AGENTS.md (règle « read-only against backend ») est à réaligner dans la PR
de L3 : la seule écriture devient le magasin détenu par Silene.

**Réviser si** le rapport de performance de L3 manque les cibles du §15.1
(p95 ≤ 500 ms et ≤ 1 s avec facettes) sur 250 000 notices. Il faudrait alors
un ADR pour un `OwnedIndexWriter` externe.

---

## D-2 — Devenir des importeurs actuels

**Question.** Recibler les importeurs vers le magasin détenu par Silene, ou
les geler jusqu'à L3 ?

**Options.**
- (a) Les laisser tels quels jusqu'à L3. Ils continuent d'écrire dans
  l'index lu, sous `imports.enabled`.
- (b) Les geler maintenant, puis les recibler en L3.
- (c) Les supprimer.

**Retenu : (b), gel immédiat puis reciblage.**

- **L2-0, sous-lot transverse à insérer avant L2-b (L2-a est déjà fait).**
  - `bulk_index` sort du protocole de lecture, et `container.ingest`
    disparaît.
  - L'exécution des imports, le planificateur et les routes d'exécution
    répondent `409 imports_unavailable` (« disponible avec le magasin local
    de Silene »). La page Imports de l'UI l'explique.
  - Les parseurs (OAI DC, LIDO, MARC, MARCXML, EAD, CSV) restent avec
    leurs tests unitaires. Les tests qui écrivaient dans ES sont retirés.
- **L3.**
  - Les parseurs deviennent des sources du miroir. `importers/oaipmh.py`
    devient le `HarvestAdapter` OAI générique, enrichi de :
    ListMetadataFormats, ListSets, `from`/`until`, `status="deleted"`,
    `Retry-After` et détection des cycles de jetons.
  - Les fichiers arrivent par téléversement dans l'UI, au plus 200 Mio par
    défaut. Ils sont stockés sous `SILENE_HOME/tmp` et supprimés à la fin
    du job. Dublin Core XML est ajouté (obligatoire, §2.3).
  - Le planificateur devient un client de l'exécuteur de jobs (I-4).
- **Configuration.** Le bloc `imports` est remplacé par `sources` (liste)
  et `mirror` (`max_records`, `visibility_max_age_hours: 24`). Les noms
  sont indicatifs. Le mode miroir se choisit par `backend.type: mirror`
  (I-15), pas par un interrupteur `enabled`.
- **Gel sémantique de l'ADR-002 maintenu :** aucune couverture sémantique
  nouvelle dans les parseurs.

**Raisons.** Les imports n'écrivent plus jamais dans un index externe, ce qui
ferme SEC-18 et PRD-04 dès L2 au lieu de L3. La suppression aurait jeté des
parseurs utiles et testés. Le coût est nul : jamais déployé.

**Réviser si** L3 est abandonné, ce qui n'est pas prévu.

---

## D-5 — Versions des cinq profils et jeu de test (ADR-P01)

**Question.** Quelles versions qualifier, contre quoi, sachant qu'aucun
humain ne fournira d'instance réelle ?

**Contraintes constatées.**
- La CI GitHub dispose de Docker. Le bac à sable n'a ni démon Docker ni
  accès au registre, mais il dispose de PHP 8.3 (`pdo_mysql`), de MariaDB
  par apt, de Java, d'ES et d'OS locaux (`/opt`) et des archives Apache.
- Versions publiées au 14 décembre 2026 :

| Logiciel | Versions publiées | Prérequis connus |
|---|---|---|
| Omeka S | 4.2.1 (juin 2026), 4.2.0 | PHP 8.4 seulement depuis 4.2 |
| Koha | 26.11, 26.05, 25.11, 24.11 | Images `koha/koha-testing` par version |
| AtoM | 2.10.2 | PHP 8.1–8.3, MySQL 8.0, ES 7.x |
| CollectiveAccess | 2.0.12 | API JSON *legacy*, GraphQL et OAI-PMH |
| PMB | 8.1 | Aucune image maintenue |

**Principe retenu.**
- Un profil n'est qualifié que contre le logiciel réel lancé en CI, avec la
  version exacte épinglée (archive et SHA-256, ou digest d'image), peuplé
  par le jeu synthétique Silene.
- Les *fixtures* enregistrées depuis ces instances CI servent aux tests
  unitaires rapides. Elles ne qualifient rien.
- Des fixtures écrites d'après la documentation ne donnent jamais plus que
  C pour le connecteur de profil (voir I-2).
- Aucune sonde ni aucun enregistrement depuis l'instance en production
  d'un établissement tiers : pas de charge non consentie, pas de données
  réelles dans le dépôt.

**Versions et statut par profil.**

| Profil | Version de référence | Interface V1 | Harnais CI | Statut |
|---|---|---|---|---|
| Omeka S | **4.2.1**, et **4.1.1** (ligne précédente) | API REST publique, en anonyme | PHP 8.3 (`setup-php`), service `mariadb:11.4`, archive officielle, `php -S` avec un routeur (pas d'image Docker) ; installation par POST scripté de `/install` ; clé API d'amorçage insérée en SQL pour le seul peuplement | Niveau A atteignable (L4) |
| Koha | **25.11.x**, dernier correctif épinglé au moment de L5 | OAI-PMH (`marc21`, `oai_dc`), miroir | `koha-testing-docker` (image `koha/koha-testing:25.11-bookworm`), source Koha au tag ; préférence `OAI-PMH` activée en SQL ; notices chargées par `bulkmarcimport.pl` | Niveau A atteignable (L5) |
| AtoM | **2.10.2** | OAI-PMH Dublin Core, miroir (EAD hors qualification V1) | Compose de développement du dépôt AtoM au tag, `tools:install` non interactif, import CSV | A si le harnais aboutit (au plus deux sous-lots), sinon générique B |
| CollectiveAccess | **Providence 2.0.12** | API GraphQL avec un utilisateur en lecture seule dédié, prédicat sur les codes `access` ; repli OAI-PMH générique | PHP 8.3, service `mysql:8.0`, `caUtils install` sans interface | A si le harnais aboutit (au plus deux sous-lots), sinon connecteur de profil C et générique B |
| PMB | **8.1**, signatures d'après la documentation | Entrepôt OAI (connecteur sortant), miroir | Aucun : installation et configuration de l'entrepôt par formulaires d'administration, sans chemin automatisable | **BLOQUÉ (humain)** : connecteur de profil C, PMB utilisable en OAI générique B |

Koha 25.11 plutôt que 26.11 : branche maintenue jusqu'à fin 2027 et plus
proche du parc des petites institutions. 26.11 vient de sortir. Une seule
ligne Koha, parce que le harnais est lourd.

Pour Omeka S, deux lignes pour un coût marginal : même harnais, autre
archive. La version vient de l'en-tête `Omeka-S-Version` des réponses API,
si l'instance CI le confirme. Sinon, la version est inconnue (I-2).

**Jeu de test `silene-synthetic-v1`.**
- Généré par `scripts/qualification/make_dataset.py --seed 20261214`, sous
  licence CC0, déterministe et versionné. Seul le script est dans le dépôt,
  pas d'export lourd.
- Environ 240 notices : 200 publiques, 20 privées canaris, 10 publiques
  portant un champ canari non approuvé, 10 cas limites. Les cas limites
  couvrent : ARK avec `/`, `%`, Unicode NFC et NFD ; dates `1850`, `1850?`,
  `ca. 1700`, `[18..]` ; multivalués ; titre absent.
- Trois collections, dont une privée.
- Les canaris sont des jetons d'un seul mot, `SILENECANARY` suivi de
  12 hexadécimaux, que tous les analyseurs gardent entiers et que `grep`
  retrouve.
- Projection par profil :
  - *Omeka S :* item privé ; valeur privée sur item public ; média privé
    sur item public ; jeu d'items privé contenant un item public ;
    bascule de visibilité pendant le test (TST-08) ; suppression (TST-16).
  - *Koha :* notice supprimée de l'OPAC (942$n, `OpacSuppression`) ;
    exemplaire masqué (`OpacHiddenItems`) ; note interne 952$x canari ;
    notice supprimée.
  - *AtoM :* description en brouillon ; description non communicable.
  - *CA :* objet `access=0` ; représentation restreinte.
- Les fixtures enregistrées ne contiennent que des notices du jeu
  synthétique : l'enregistreur filtre par identifiant, ce qui écarte par
  exemple les données d'exemple de koha-testing-docker.

**Exécution.**
- Workflow `qualification.yml`, avec un job par profil et par version,
  lancé :
  - sur les PR qui touchent `app/connectors/` ;
  - chaque nuit ;
  - au moment de la release.
- Chaque job :
  - démarre l'instance ;
  - la peuple ;
  - lance `pytest -m qualification tests/qualification/<profil>` ;
  - publie en artefact un rapport JSON : versions, digests, empreinte du
    jeu, résultats, lien du run.
- Le registre (I-1) n'inscrit une version dans `tested_versions` qu'avec ce
  rapport.
- Dans le bac à sable, la boucle peut lancer Omeka S localement (PHP +
  MariaDB par apt) si l'archive est accessible. Sinon, et toujours pour
  Koha, AtoM et CA, la CI de la PR fait foi : la boucle lit ses résultats
  avant de cocher.

**Étiquetage honnête.**
- Le registre et la matrice publique écrivent « qualifié en CI sur jeu
  synthétique (CC0) ; non qualifié sur corpus d'établissement ».
- Le niveau A dit « compatible et testé » pour une version réelle du
  logiciel. Le corpus réel et le panel restent L8.
- Tant qu'un des cinq profils n'est pas au niveau A, aucune release
  « 1.0 » n'est étiquetée. Les livraisons sont des `1.0.0-rc.N`, avec la
  matrice des niveaux réels. Pas de réduction de périmètre décidée ici.

**Reste humain.**
- Une instance PMB 8.1 de référence, ou l'export d'un entrepôt OAI produit
  par PMB sur des données synthétiques.
- Pour AtoM et CA, une instance si leur harnais échoue deux fois.
- Le corpus réel par profil (L8).

**Réviser si** un partenaire fournit une instance ou si une nouvelle
version majeure change l'interface d'un profil.

---

## D-6 — Signature, notarisation et formats Linux (ADR-P06)

**Question.** Que livrer sans budget de signature, et comment documenter
l'écart (INS-02, TST-01) ?

**Options.**

| Option | Conséquence |
|---|---|
| (a) Attendre la signature pour toute distribution | L7 entier bloqué, y compris Linux, qui n'exige pas de signature |
| **(b) Livrer Linux complet ; Windows et macOS en préversions non signées, testées en CI, hors du parcours normal** | INS-02 satisfait sous Linux ; l'écart Windows et macOS est visible et borné |
| (c) Livrer Windows et macOS non signés comme parcours normal | Contraire à INS-02 (« ne pas demander de contourner SmartScreen/Gatekeeper ») |

**Retenu : (b).**

> Amendée par I-26 : pas de paquet de bureau Linux en V1 ; le poste
> Linux passe par l'archive serveur en mode utilisateur. Précisée par
> I-25 pour la place des secrets de signature.

- **Livré sans budget.**
  - *Linux poste :* AppImage x86_64 (existant).
  - *Linux serveur :* archive autonome `silene-server-<v>-linux-<x86_64|aarch64>.tar.gz`
    contenant un runtime `python-build-standalone`, l'environnement figé,
    une unité systemd et `install.sh`. Le script crée l'utilisateur
    `silene`, `/opt/silene` et `/var/lib/silene`, ne change rien sans
    confirmation et sert aussi à installer hors ligne (TST-23).
  - *Image OCI* multi-architecture `linux/amd64` et `linux/arm64`.
  - *Pour tous les artefacts :* `SHA256SUMS`, SBOM CycloneDX, attestation
    de provenance GitHub (`actions/attest-build-provenance`, dépôt
    public), et signature cosign sans clé (OIDC GitHub) de l'image et des
    archives.
- **Préversions non signées.** Le MSI Windows x64 et le `.pkg` macOS arm64
  sont construits et testés en CI :
  - installation sur un runner vierge, puis lancement ;
  - `silene selfcheck` avec `PATH` purgé de tout Python ;
  - assistant joignable.

  Ils sont publiés comme « préversion d'évaluation technique, non
  signée ». Le README ne les présente pas aux utilisateurs non techniques.
  `docs/first-launch.md` garde le contournement comme pis-aller assumé.
- **Préparé pour un humain.** Les étapes de signature existent déjà dans
  les workflows et ne s'activent que si les secrets sont présents
  (`docs/signing.md` mis à jour) :
  - *Windows :* SignPath Foundation, gratuit pour l'open source sur
    candidature, ou Azure Trusted Signing, payant.
  - *macOS :* Developer ID et notarisation (Apple Developer Program,
    99 USD par an).
- **Formats écartés en V1 :** `.deb`, `.rpm`, Flatpak et Snap. Ils exigent
  un dépôt de paquets, sa clé et sa maintenance par distribution. L'archive
  autonome couvre toutes les distributions glibc testées.
- **OS déclarés,** seulement ceux qui sont testés en CI :
  - serveur : Ubuntu 22.04 et 24.04, Debian 12, Rocky 9 (installation en
    conteneur, systemd réel sur le runner Ubuntu) ;
  - AppImage : Ubuntu 22.04 et 24.04.
  - Windows et macOS sont déclarés « préversion » avec la version du
    runner réellement utilisée.
- **Mise à jour assistée :** voir I-12.

**Raisons.** Linux n'exige aucune signature de plateforme : rien ne
justifie d'y attendre. Côté Windows et macOS, la sécurité de l'utilisateur
non technique prime. Ne pas lui présenter un binaire non signé comme
normal est plus honnête que de le bloquer sans rien livrer.

**Reste humain.**
- Candidature SignPath ou budget Trusted Signing pour Windows.
- Compte Apple Developer et budget de 99 USD par an pour macOS.
- Pousser les tags de release : la boucle ne publie jamais de release.
  Elle teste les workflows en `workflow_dispatch` sur sa branche, sans
  publier.

**Réviser si** un certificat devient disponible : il suffit d'ajouter les
secrets, et les préversions deviennent le parcours normal.

---

## D-7 — Ordre de L2 et L4 ; place de Solr

**Question.** La tranche verticale Omeka S passe-t-elle avant Solr ? Solr
est-il en L2, plus tard, ou hors V1 ?

**Options.**
- (a) Solr dans L2.
- (b) Solr après la tranche verticale, avant L5.
- (c) Solr hors V1.

**Retenu : (b).**
- L2 porte les contrats, le registre, la détection et les niveaux, sur
  ES/OS.
- L3 porte le miroir FTS5, l'OAI générique et les fichiers.
- L4 porte Omeka S.
- Puis **L2-S, adaptateur Solr direct.**

Ordre de la boucle : **L2 → L3 → L4 → L2-S → L7 → L6 → L5 → L8.**

Dans le plan, le sous-lot L2-f (« Solr selon D-7 ») devient L2-S et passe
après L4. L2 se clôt sans lui.

**Solr (L2-S).**
- Versions **9.11.0** et **10.1.0** en matrice CI (images `solr`
  officielles). Dans le bac à sable, archive Apache et Java locaux.
- Lecture directe seulement. Parseur `edismax` avec `qf`, `q.op=AND` et
  `defType` fixés par Silene.
- Aucun paramètre Solr transmis. Les *local params* (`{!`) sont neutralisés
  par échappement, et le fuzzing est celui de TST-11 et SEC-12.
- Le périmètre passe par des `fq` construits depuis les `Clause` typées,
  avec le parseur `term`, une valeur par clause.
- OAI sur Solr par `cursorMark`, jamais par un `start` profond.
- Détection par `/solr/admin/info/system`.

*Précision (2026-12-15, lot L2-S-c et revue L2-S).* Silene envoie aussi
`expandMacros=false` sur chaque requête. Solr développe les macros
`${nom}` et `${nom:défaut}` dans tout paramètre avant tout parseur, y
compris la valeur que le parseur `term` prendrait littéralement :
`/v1/records/${x:pub-0}` rendait la notice `pub-0` sous un identifiant
qui n'est pas le sien. Sans cette précision, « aucun paramètre Solr
transmis » et « une valeur par clause » ne tiendraient pas.

**Raisons.**
- L'annexe A demande une tranche réelle avant d'élargir. Omeka S éprouve
  les contrats de L2 sur un connecteur applicatif en miroir, ce qui est
  plus risqué qu'un troisième moteur direct.
- Solr reste obligatoire au §2.3 et au §15.1 : le reporter hors V1 serait
  une réduction de périmètre.
- L2-S arrive avant L7 pour que la distribution embarque tous les
  adaptateurs.

**Réviser si** L4 révèle un défaut de contrat qui oblige à refaire L2 :
Solr attend alors la correction.

---

## D-8 — Vérification de version GitHub

**Question.** L'appel sortant vers `api.github.com`, actif par défaut,
doit-il devenir opt-in (PRD-07, §9.3) ?

**Retenu : opt-in.**
- Nouveau champ `maintenance.release_check: false` par défaut, modifiable
  dans la zone Maintenance du tableau de bord.
- `SILENE_DISABLE_RELEASE_CHECK` est supprimé : une seule source de vérité.
- Une fois activé, l'appel envoie `User-Agent: Silene`, sans version ni
  identifiant d'instance, et le résultat est mis en cache 24 h.
- Désactivé, le tableau de bord affiche « vérification des mises à jour
  désactivée », en état inconnu et non en vert.
- Appliqué en L2-0.

**Raisons.** La spec interdit toute connexion externe opt-out. Le poste
hors ligne (INS-10) ne doit rien tenter.

**Réviser si** un canal de mise à jour signé est mis en place (I-12).

---

## D-9 — Décisions ouvertes de la phase 2

### DP-9 — Moissonnage incrémental et visibilité différée

**Constat nouveau.** L'option (b) recommandée (borne haute à « maintenant
− marge ») **perd des notices** chez les moissonneurs qui reprennent au
`responseDate` précédent, pratique courante et recommandée.

Exemple : un moissonnage démarre à T avec une borne T − 30 s. Il renvoie
`responseDate` = T. Le suivant demande `from=T`. Les notices datées dans
]T − 30 s, T[ ne sont jamais servies. On remplace une course d'une seconde
par un trou garanti de 30 secondes.

Élargir `from` côté serveur renverrait des notices antérieures à `from`,
ce qui viole la sémantique du moissonnage sélectif. Option écartée aussi.

**Retenu.**

- **Mode miroir (L3) : exact.**
  - Le datestamp OAI d'une notice est l'heure, dans Silene, de la
    transaction qui l'a modifiée, pas la date source.
  - L'exécuteur de jobs est l'unique writer, dans le même processus (I-4).
    Il publie en mémoire un *filigrane bas* : l'heure de début de la plus
    ancienne transaction d'écriture en cours.
  - La borne haute gelée au premier appel de liste vaut
    `min(until, maintenant, filigrane − 1 ms)`. Une notice datée sous la
    borne est donc déjà validée quand le moissonnage commence.
  - Le verrou d'instance (D-1) garantit qu'aucun autre processus n'écrit.
- **Mode direct (ES, OS, Solr) : option (a) seule, sans marge.**
  - Documenter que l'indexeur doit horodater une notice au moment où elle
    devient visible, ou rafraîchir avant de dater.
  - Pour activer l'OAI en mode direct, l'assistant exige que l'opérateur
    reconnaisse explicitement que « l'exhaustivité dépend de l'indexeur »
    (API-04), et recommande le miroir.

**Lot.** L2-0 pour la documentation et l'assistant en mode direct, L3 pour
le filigrane.

### DP-10 — Alias multi-index

**Retenu : la recommandation, avertir sans bloquer.**
- La vérification de publication, côté admin et jamais sur une requête
  publique, appelle `GET _alias/<index>`.
- Elle avertit quand l'alias ou le motif couvre plusieurs index et que le
  champ identifiant manque dans l'un d'eux. L'unicité inter-index n'est pas
  vérifiable : l'avertissement le dit.
- Un 403 sur `_alias` (compte restreint sans `view_index_metadata`) donne
  « non vérifié », pas une erreur.
- Lot L2 (capacités).

### DP-11 — `/metrics`

**Retenu : (b), jeton `SILENE_METRICS_TOKEN` ou clé admin exigés dans tous
les environnements.**
- Sans jeton configuré, seule la clé admin ouvre `/metrics`.
- L'exemple Prometheus utilise `bearer_token_file`.
- Lot L2-0.

Raison : sûr par défaut. Le compose livré exposait les métriques, et le
contrat d'observabilité n'a aucun déploiement à préserver.

### DP-12 — Instantané par requête

**Retenu : fait en L2**, qui réécrit de toute façon les routes sur les
contrats typés.

- **Contexte figé.**
  - Une dépendance FastAPI construit, une fois par requête, un
    `RequestContext` figé : copie immuable de `AppConfig`, politique,
    adaptateur, mapper et `publication_epoch`.
  - Les routes et le fournisseur OAI ne lisent que lui.
  - `ContainerState` porte sa propre copie de la configuration, pas le
    `ConfigManager` partagé.
- **Revalidation finale** (OPS-02).
  - Tout changement qui restreint la publication (suspension, réduction du
    périmètre ou de la matrice, révocation de clé) incrémente
    `publication_epoch`.
  - Avant d'émettre le corps, une route de données compare l'epoch du
    contexte à l'epoch courant. S'ils diffèrent, elle répond
    `503 publication_changed` avec `Retry-After: 1`.
- **Ancien adaptateur :** fermé après drainage, au plus tard 30 s après le
  rechargement.

---

## Arbitrages implicites des lots L2 à L8

### I-1 — Registre des profils (L2)

- **Fichiers.**
  - Fichiers YAML dans `app/connectors/registry/`, embarqués dans le
    paquet, validés au démarrage et en CI par un modèle Pydantic strict
    `RegistryEntry` (`registry_version: 1`).
  - Aucune mise à jour téléchargée en V1 : CON-02 est satisfait par « fourni
    avec le paquet ».
- **Contenu de chaque entrée :**
  - identifiant ;
  - signatures par version ;
  - interfaces ;
  - mode (`direct` ou `mirror`) ;
  - stratégie de visibilité ;
  - profil de mapping ;
  - `qualification.status` parmi `certified`, `experimental` et `none` ;
  - `tested_versions`, chaque entrée avec sa ligne, sa date, son lien CI et
    son jeu de données ;
  - `supported_range`, plage fermée et justifiée (CON-01).
- **Matrice publique.**
  - `docs/compatibility.md` est généré depuis le registre.
  - La CI échoue si la page n'est pas à jour.

### I-2 — Calcul des niveaux A–D (L2)

Une fonction pure `support_level(detection, entry, capabilities,
visibility)` applique les règles dans cet ordre :

1. **D** si aucune interface n'est utilisable, si l'accès est refusé, ou
   si la preuve de visibilité est absente ou en échec.
2. **C** si le connecteur est `experimental`, si un contrôle vivant échoue
   (une capacité promise par le registre manque), ou si la version est
   hors de `supported_range` ou inconnue pour un connecteur de profil.
3. **A** si toutes ces conditions sont réunies :
   - profil applicatif `certified` ;
   - détection `confirmé` ;
   - version prouvée dans une ligne de `tested_versions` ;
   - contrôles vivants et preuve de visibilité passés.
4. **B** sinon : protocole ou moteur générique `certified`, ou profil dans
   sa `supported_range` mais pas dans une ligne testée.

ES, OS et Solr plafonnent à B : le logiciel qui remplit l'index est
inconnu. Leur `supported_range` va de la mineure testée à la majeure
suivante exclue, par exemple ES 8.15 ≤ v < 9. Au-delà, ou en dessous, C.

**Compte sans privilège `monitor` (ES, OS)** (arbitrage du 2026-12-15,
revue L2, constat 1). La racine `GET /` exige le privilège de cluster
`monitor` ; le compte recommandé par le registre (`read` et
`view_index_metadata` sur l'index) y reçoit 403. Ce 403 ne vaut pas
« accès refusé » : D reste réservé au 401 et au refus sur l'index lui-même
(`_search` ou `_settings`).

- Silene lit alors `index.version.created` de chaque index désigné et
  note l'en-tête `X-Elastic-Product`.
- **Produit.** Un identifiant portant le bit `0x08000000` désigne un index
  créé par OpenSearch, donc un cluster OpenSearch. Un identifiant sans ce
  bit et d'au moins 8 000 000 désigne Elasticsearch 8 ou plus,
  qu'OpenSearch ne lit pas. Sinon, pour des index créés en 7.x ou avant,
  l'en-tête `X-Elastic-Product: Elasticsearch` fait foi ; sans lui, le
  produit est inconnu : C. Des preuves contradictoires sont une erreur
  explicite. Un autre produit que celui configuré : D.
- **Version.** `index.version.created` est la version qui a créé l'index,
  pas celle du cluster : c'est un plancher, jamais affiché comme la
  version. Décodage :
  - OpenSearch : `id ^ 0x08000000`, puis `MMmmrr99` (2.19.8 → 136408627) ;
  - Elasticsearch sous 8 500 000 : `MMmmrr99` (7.17.29 → 7172999) ;
  - Elasticsearch à partir de 8.11 : identifiant détaché de la version
    publiée (8.15.3 → 8512000), dont seule la majeure est retenue, sans
    table de correspondance.

  Pour un alias, le plancher est l'index le plus récent.
- **Niveau.** Détection `probable`, version du cluster inconnue. Si le
  plancher dépasse toutes les `supported_range`, par exemple un index créé
  par ES 9 ou OS 3 : C. Sinon B, avec la raison « version du cluster non
  vérifiée : le compte n'a pas `monitor` ». Pour un moteur, qui plafonne à
  B, la version invérifiable est une condition de plus, pas un risque à
  acquitter. La règle « version inconnue → C » reste pour les profils
  applicatifs et pour une racine lisible sans version exploitable.
- **Pas de privilège élargi par défaut.** Sous Elasticsearch, `monitor`
  ouvre l'état du cluster : noms, réglages et mappings de tous les index,
  nœuds. Il reste facultatif et documenté comme tel. Sous OpenSearch,
  l'action seule `cluster:monitor/main` suffit et est recommandée.

**Acquittement lié à la source** (revue L2, constat 5). Le serveur scelle
un `level_override` accepté avec `source`, empreinte du type, de l'URL, de
l'index, de la version et des raisons du niveau C. Une autre source ou
d'autres raisons exigent un nouvel acquittement (soumis sans `source`).

**Effet des niveaux.**

| Niveau | Effet |
|---|---|
| A, B | Publication possible ; B affiche « compatible sous conditions » et exige la validation du mapping et de la visibilité |
| C | Publication refusée, sauf en mode expert avec un acquittement inscrit dans la révision de publication (`level_override`, raison, date) et affiché en zone Sécurité. L'acquittement couvre un risque fonctionnel, jamais la visibilité, qui relève de D |
| D | Jamais publiable. Si le niveau tombe à D en exploitation (contrôle périodique, MAP-05), la publication est suspendue automatiquement avec sa raison |

Un profil reconnu mais non éligible à A propose le repli générique quand il
existe, par exemple « Koha 24.11 reconnu, version non certifiée : continuer
en OAI-PMH générique ».

*Précisé par I-42 :* jamais de repli quand le niveau vient d'une plage
`unsafe_ranges`, ou d'une version inconnue d'un produit qui en déclare.
Koha 24.11 est justement dans ce cas (bug 37713) : D, sans repli.
L'exemple vaut pour une version saine hors plage, comme Koha 26.11.

### I-3 — Détection (L2)

- **Budget de sondes** (CON-03) : 16 requêtes, 4 en parallèle, 2 s par
  requête, 10 s au total. Configurable, et testé avec un serveur lent.
- **Sondes :** sur l'URL saisie et sur le loopback seulement. Les hôtes
  Docker ne sont plus sondés par défaut, seulement via
  `SILENE_DISCOVERY_HOSTS`.
- **Preuves :** stockées dans l'état (`detection_evidence`) sous forme de
  chemin, statut, identifiant de signature et chaîne de version, jamais de
  corps de réponse.
- **HTTPS et identifiants :**
  - HTTPS par défaut pour une adresse distante.
  - Des identifiants sur HTTP clair sont refusés, sauf en loopback
    (`127.0.0.0/8`, `::1`, `localhost`), y compris sur un réseau Docker
    privé : la sécurité prime, et le contournement documenté est TLS ou un
    accès anonyme.
- **Corpus négatif du critère « 0 faux positif » :**
  - réponses enregistrées en CI (ES, OS, Solr, OAI de Silene, puis Omeka S
    et Koha) ;
  - pages HTML contenant les noms de logiciels ;
  - faux marqueurs ;
  - JSON arbitraire.

### I-4 — Exécuteur de jobs (L3)

- **Modèle d'exécution.**
  - Un thread de travail unique dans le processus Silene. Pas de processus
    séparé : `multiprocessing` est fragile dans les bundles Briefcase
    (Windows et macOS) et sans gain à cette échelle.
  - Un seul job d'écriture à la fois pour toute l'instance, les autres
    attendent en file. C'est plus strict que « un par source » et plus
    simple.
- **État et checkpoints.**
  - Les jobs sont persistés dans l'état et suivent les transitions du
    §10.2.
  - Pause et annulation sont coopératives, vérifiées entre deux pages.
  - Le checkpoint est dans le miroir, avec les données (D-1).
- **Redémarrage.** Un job `running` trouvé au démarrage passe en `failed`
  (`interrupted`) et propose « reprendre au checkpoint ».
- **Exposition.** Les opérations longues de l'API admin renvoient
  `202 {job_id}`, consultable par `GET /admin/v1/jobs/{id}` (§12.1).
- **Réviser si** la latence publique sort des cibles du §15.1 pendant une
  synchronisation.

### I-5 — Modes par connecteur (L3, L4)

| Connecteur | Mode en V1 |
|---|---|
| ES, OS, Solr | Direct seulement : aucun miroir d'un moteur |
| Omeka S | Miroir seulement : la recherche et les facettes de l'API REST ne suffisent pas au contrat ; le direct est reporté après V1 |
| OAI-PMH, fichiers | Miroir (§6.3) |
| Koha, AtoM, PMB | Miroir par OAI |
| CollectiveAccess | Miroir |
| SRU | Miroir seulement en V1 (I-40) ; direct reporté après V1 |

### I-6 — Visibilité en miroir (L3, L4)

- **Filtrage à la collecte.**
  - La visibilité est appliquée avant toute persistance.
  - *Omeka S :* collecte anonyme. Défense en profondeur sur chaque
    ressource, valeur, média et jeu d'items : `o:is_public` doit valoir
    `true`, et son absence vaut privé.
  - *CollectiveAccess :* prédicat `access` du profil.
  - *OAI générique :* la surface anonyme de l'entrepôt, plus
    l'acquittement de l'opérateur (`verified_public_surface`).
- **Fraîcheur** (SEC-05).
  - Une réconciliation complète des identifiants et de la visibilité a
    lieu au moins toutes les 24 h, valeur `visibility_max_age_hours`,
    qu'on ne peut que baisser.
  - Au-delà sans réussite, la publication affectée est suspendue
    automatiquement.
  - *Omeka S :* énumération complète quotidienne et incrémental par tri
    `modified`.
- **Collections** (suite de D-3) : jeux d'items pour Omeka S, sets pour
  OAI, un fichier par source fichier.

### I-7 — OAI sortant sur miroir (L3)

- **Datestamps :** heure de commit dans Silene (DP-9).
- **Suppressions.**
  - `deletedRecord=persistent`.
  - Les tombstones sont conservés sans limite (identifiant et date) et
    reportés d'une génération à l'autre.
- **Garde-fou anti-fuite.** Un tombstone n'est créé que pour un
  `public_id` déjà servi par une génération activée. Une notice jamais
  publiée ne laisse aucune trace : sinon un identifiant privé fuiterait.
  Un test canari le vérifie.
- **Changement de visibilité :** une notice qui sort du périmètre est
  traitée comme une suppression.
- **Sets :** les collections publiées.
- **Mode direct :** inchangé (`deletedRecord=no`).

### I-8 — Sources fichiers (L3)

- **Formats** obligatoires : CSV UTF-8 et Dublin Core XML. Formats
  conservés : MARCXML, MARC binaire, LIDO et EAD.
- **Mode d'import :** choisi explicitement à chaque fois (SYN-06).
  - « Remplacement intégral validé » crée une nouvelle génération, et
    seule une absence dans ce mode vaut suppression.
  - « Ajout/mise à jour » s'applique en place et ne supprime jamais ce
    que le fichier omet.
  - *Précision (revue L3)* : un enregistrement que le fichier contient
    mais qui sort du périmètre public (prédicat de visibilité, aucune
    collection) est une suppression dans les deux modes, comme le veut
    I-7 ; sinon un ajout/mise à jour continuerait de servir un
    enregistrement devenu privé. La règle de sûreté l'emporte.
- **Changement de mapping :** il faut téléverser à nouveau le fichier, et
  l'assistant le dit. Aucune copie brute n'est conservée « au cas où »
  (SEC-04).

### I-9 — Tests navigateur et accessibilité (L6)

- **Outillage.**
  - `playwright` (Python) en dépendance de développement, sur Chromium
    seulement en V1.
  - `axe-core` est vendu épinglé dans `tests/browser/vendor/`. Il est sous
    MPL-2.0, sert aux tests et n'est pas distribué.
- **Exécution.** Contre un vrai serveur uvicorn, jamais `TestClient`,
  dans un job CI `browser` (`playwright install --with-deps chromium`). Les
  navigateurs sont déjà présents dans le bac à sable.
- **Règles axe.** Étiquettes `wcag2a`, `wcag2aa`, `wcag21aa` et `wcag22aa`.
  Toute violation d'impact `serious` ou `critical` bloque. Les autres
  figurent au rapport.
- **Tests clavier scriptés :** ordre de tabulation, focus visible, lien
  d'évitement, pas de piège.
- **Couverture :** parcours complet de l'assistant en FR et en EN.
- **Reste humain (L8) :** les tests avec lecteur d'écran et l'observation
  d'utilisateurs.

### I-10 — Sauvegarde et restauration (L6)

- **Format.** Une archive `.silene-backup` (zip) contenant :
  - un `manifest.json` : version du format, version de Silene, date,
    SHA-256 de chaque membre, `contains_secrets: false` ;
  - l'état ;
  - les révisions de configuration ;
  - le miroir, en option, inclus par défaut.
- **Cohérence :** les bases sont copiées par l'API `backup()` de SQLite,
  à chaud, et la configuration sous son verrou.
- **Secrets.**
  - La sauvegarde est toujours expurgée : aucun secret (identifiants
    source, clé HMAC OAI).
  - Les empreintes des clés admin et partenaires sont conservées : les
    accès survivent à la restauration.
  - À la restauration, l'assistant redemande les identifiants de la
    source. La rotation de la clé HMAC invalide les jetons OAI en cours,
    comme documenté.
  - Pas de dépendance cryptographique ajoutée. Une option chiffrée
    attendra un besoin pilote et un ADR (`cryptography`, AES-GCM et
    scrypt).
- **Procédure de restauration.**
  - Vérifier l'intégrité de l'archive et refuser un format plus récent.
  - Préparer la restauration dans un dossier temporaire, puis basculer.
  - Si le miroir restauré est plus vieux que `visibility_max_age_hours`, la
    publication est restaurée en `suspended`, jamais republiée
    automatiquement (OPS-04).
- **Conservation.** Les 7 dernières sauvegardes automatiques, dans
  `SILENE_HOME/backups` (0700). Une sauvegarde est faite obligatoirement
  avant chaque migration (I-12).
- **CI :** une sauvegarde suivie d'une restauration sur une installation
  vierge.

### I-11 — Configuration versionnée (L6)

- **Révisions.**
  - Chaque révision est immuable, sous
    `SILENE_HOME/config/revisions/<n>/`.
  - Le pointeur `config/active.json` est remplacé par `os.replace`, ce qui
    est atomique aussi sous Windows, sans lien symbolique.
- **Secrets :** chaque nouvelle valeur est écrite sous un nom suffixé par
  la révision et n'est jamais écrasée (OPS-01).
- **Rollback.**
  - Le rollback repasse par le service de publication.
  - Une révision antérieure plus large (statut ou périmètre) exige une
    confirmation explicite : un rollback n'élargit jamais l'exposition en
    silence.
- **Nettoyage :** les 20 dernières révisions sont gardées.

### I-12 — Mise à jour (L7)

- **Pas de téléchargement ni d'installation depuis l'application en V1 :**
  il faudrait un canal signé, voir D-6.
- **Au premier démarrage d'une nouvelle version,** quand un schéma doit
  migrer :
  - sauvegarde automatique, bloquante si l'espace manque ;
  - migration ;
  - en cas d'échec, restauration et message.
- **Points d'application :** `install.sh --upgrade` pour l'archive serveur,
  le démarrage du conteneur pour l'image OCI.
- **TST-19** est testé en CI depuis la release précédente, comme le fait
  déjà `docker-e2e`.

### I-13 — Mode serveur Linux (L7)

- **TLS.** Silene ne termine pas TLS en V1. Des configurations documentées
  et testées sont fournies pour Caddy (ACME) et nginx. Aucun proxy n'est
  embarqué : ce serait une charge de mises à jour de sécurité.
- **Assistant réseau.** Il valide :
  - le FQDN et l'URL externe ;
  - les proxies de confiance et l'en-tête `Host` ;
  - puis `GET <url externe>/v1/livez` depuis le serveur, sur action de
    l'utilisateur.
- **Échec :** état « prêt localement, publication externe non validée ».

### I-14 — Performance (L3, L8)

- **Corpus.** Un générateur synthétique de 250 000 notices, déterministe
  et non versionné, distinct du jeu de qualification.
- **Mesure.**
  - Job CI de performance de nuit, pas sur chaque PR.
  - Le rapport en artefact est étiqueté « runner GitHub, pas poste de
    référence ».
  - Il donne la configuration, le cache froid et chaud, et la mémoire.
- **Reste humain (L8) :** la mesure sur le poste de référence.

### I-15 — Service public sur le miroir (L3-e)

Arbitrage du sous-agent Opus de la boucle (décembre 2026).

- **Mode.** `backend.type: mirror` fait lire le magasin (D-1) à l'API
  publique et à l'OAI ; `mirror.enabled` disparaît. Un bloc `backend` de
  type `mirror` n'a ni URL, ni index, ni identifiants. Sources et imports
  n'existent qu'en mode miroir (`409 imports_unavailable` sinon). Un
  statut servant exige une génération active (`409 mirror_empty`) ;
  publier n'appelle jamais ES ou OS.
- **Empreinte.** Chaque génération garde le SHA-256 de `schema_profile`,
  `mapping`, `publication.fields`, visibilité (stratégie, champ, valeurs)
  et collections (id, prédicat), à la place de `mapping_fingerprint`.
  `policy_revision` reste informatif : il bouge à chaque suspension.
- **Garde de lecture.** Chaque génération active porte l'empreinte en
  vigueur et, pour une source moissonnée, une visibilité vérifiée depuis
  moins de `visibility_max_age_hours`. Sinon toute la publication répond
  503 (`publication_rebuilding` ou `publication_suspended`), et
  `/v1/readyz` aussi : jamais de résultats partiels silencieux.
- **Changement de publication.** Le service s'arrête jusqu'à la
  reconstruction, lancée d'office : locale depuis `record_json` pour un
  retrait (champ, usage, collection) ou un usage nouveau d'un champ déjà
  affiché ; depuis la source sinon (`full` OAI, nouveau téléversement d'un
  fichier). Incrémental et ajout/mise à jour refusent une autre empreinte
  (`409 resync_required`). Le filtre de sortie de D-1 reste en défense en
  profondeur (un champ retiré resterait sinon dans le texte indexé).
- **Fraîcheur** (I-6). L'horloge est le début du dernier `full` activé ;
  une reconstruction locale en hérite. Les fichiers en sont exemptés :
  instantané acquitté à la déclaration (SEC-05). Le planificateur lance
  un `full` à 75 % du délai. Au-delà : garde, puis `suspend()` avec sa
  raison, comme le niveau D ; reprise manuelle, refusée tant que la
  source est périmée (`409 visibility_stale`).
- **OAI sortant** (I-7).
  - Le datestamp ne bouge que si la représentation publique (notice et
    collections) change ; à l'activation, les lignes changées prennent
    l'heure d'activation.
  - Borne `min(until, maintenant)` ; une transaction d'écriture ouverte
    est attendue 5 s, sinon `503`. Corrige DP-9 : le filigrane − 1 ms
    laissait un trou jusqu'au `responseDate`.
  - Sets = collections publiées ; les tombstones figurent dans toutes les
    listes, `set` compris (un identifiant déjà public ne révèle rien).
  - Source périmée ou en reconstruction : tout l'OAI répond 503 avec
    `Retry-After`, si bien qu'aucune notice ne disparaît sans suppression.
  - `oai.datestamp_field` et l'acquittement DP-9 ne valent qu'en direct.
- **Sources.** Un fichier se téléverse vers une source déclarée
  `source-<n>`. Supprimer une source retire sa génération (tombstones) et
  est refusé pendant un job de la source. Une collision de `public_id`
  entre sources va en quarantaine ; la première notice publiée garde
  l'identifiant.

**Réviser si** les pilotes jugent l'arrêt pendant une resynchronisation
trop long : servir l'ancienne projection pour les seuls ajouts.

### I-16 — Bloc de configuration réseau (L7-b)

Arbitrages I-16 à I-19 : agent d'analyse mandaté, 15 décembre 2026,
sur les points laissés ouverts par le sous-lot L7-b (« Écarts L7-b » du
[plan](./plan-v1.md)).

**Question.** L'adresse publique, les proxies de confiance et les hôtes
admis restent-ils dans le bloc `proxy`, où L7-b a ajouté
`public_base_url`, ou passent-ils dans un bloc `network` ?

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder `proxy` | Aucun renommage. Mais deux champs sur trois (adresse publique, hôtes admis) ne concernent pas un proxy : une publication HTTP directe, sans proxy, déclare son adresse dans un bloc `proxy`. Le nom trompe l'exploitant. |
| **(b) Renommer le bloc `network`, mêmes trois champs** | Le nom suit §4.2 (« publication réseau »), l'assistant (`/admin/ui/network`) et le module (`app/network/`). Rupture de configuration, sans coût : rien n'est déployé (AGENTS.md). |
| (c) Sortir `public_base_url` au premier niveau, garder `proxy` pour le reste | Deux endroits pour une même déclaration, que l'assistant écrit d'un seul geste. |

**Retenu : (b),** et `oai.base_url` disparaît. Le `baseURL` OAI devient
`network.public_base_url` suivi du chemin de la route. Sans adresse
déclarée, il reprend le repli de `app/network/links.py` (socket
d'écoute).

**Raisons.**
- Le projet n'a jamais été déployé : la cohérence prime sur la
  compatibilité.
- Une seule adresse publique doit exister. `oai.base_url` pouvait nommer
  un hôte que la validation `Host` refuse : les moissonneurs recevraient
  alors `400 invalid_host`. Il pouvait aussi diverger des liens de la
  console. L'adresse publique étant une origine sans chemin (L7-b), il
  n'ajoutait rien.
- Une configuration ancienne échoue au chargement avec un message
  explicite, sans migration silencieuse.

**Conséquences dans le code.**
- `ProxyConfig` devient `NetworkConfig`, et `AppConfig.proxy` devient
  `AppConfig.network`. Messages d'erreur en `network.*`, paramètre de
  `EdgeMiddleware`, et tous les usages : `network_routes`, `routes.py`,
  `landing`, `links`, `service`, `probe`, `snippets`, commentaires de
  `cli.py`.
- Une clé `proxy:` est refusée au chargement par un message qui nomme
  `network` (I-16). `oai.base_url` est refusé de même, avec un message
  qui renvoie à `network.public_base_url`. La route OAI ne passe plus que
  par `public_origin`.
- À mettre à jour : `examples/config.yaml`, `deploy/k8s/silene.yaml`,
  README, INSTALL, CHANGELOG, SPECS, les tests (dont `test_oai_xsd` et
  `test_audit_2026_12`), et la ligne correspondante des « Écarts L7-b ».

**Réviser si** une release a déjà diffusé des configurations `proxy:`
avant l'application : il faudrait alors une migration au chargement.
Réviser aussi si la publication sous un préfixe de chemin entre en
périmètre : le `baseURL` OAI suivrait le chemin de `public_base_url`,
toujours depuis ce bloc.

### I-17 — Noms de boucle locale une fois l'adresse publique déclarée (L7-b)

**Question.** Une fois `public_base_url` déclarée, `localhost`,
`127.0.0.1` et `::1` doivent-ils toujours être admis comme `Host` ?

**Analyse.**
- *Rebinding DNS contre un navigateur local.* Le navigateur envoie le nom
  de l'attaquant dans `Host`, jamais `localhost` : la requête est refusée
  dans tous les cas. L'exception n'ouvre pas ce vecteur.
- *Proxy qui relaie le `Host` du client.* Les configurations générées
  relaient le `Host` du client : nginx par `proxy_set_header Host $host`,
  Apache par `ProxyPreserveHost On`. Elles le font aussi pour
  `Host: localhost` envoyé de l'extérieur, dès que leur bloc est le
  serveur par défaut. Si le proxy tourne sur la même machine, Silene
  voit un pair `127.0.0.1`. La validation `Host` (SEC-15) se contourne
  alors en écrivant `localhost`.
  - L'effet actuel est faible : les liens sont bâtis sur l'adresse
    déclarée, et `/admin` est fermé par chemin au proxy.
  - Mais la garde n'en est plus une. Tout code futur qui lirait `Host`
    (redirections de Starlette, `url_for`) hériterait du trou.
- *Exposition de la console.* `Host` n'est pas un contrôle d'accès.
  L'exception n'élargit pas l'accès à la console, qui repose sur
  l'authentification et sur le blocage par chemin au proxy. Aucune règle
  ne doit jamais tenir `Host: localhost` pour une preuve d'accès local.
- *Exploitation.* Le contrôle de santé de `update apply`, le
  `HEALTHCHECK` du conteneur et un tunnel SSH vers une installation
  native arrivent tous d'un pair de boucle locale, sans en-tête de
  relais.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Toujours admis (implémentation L7-b) | Validation `Host` contournable derrière un proxy local |
| (b) Jamais : l'exploitant liste ces noms lui-même | Casse le contrôle de santé de `update apply` et le `HEALTHCHECK` dès qu'une adresse est déclarée |
| (c) Seulement si le pair TCP est de boucle locale | Un proxy sur la même machine reste un contournement |
| **(d) Seulement si le pair TCP, lu avant toute réécriture `X-Forwarded-For`, est une adresse de boucle locale et que la requête ne porte aucun en-tête de relais** (`Forwarded`, `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Real-IP`) | Ferme le relais par proxy et garde les trois usages. Ne couvre pas un port Docker publié, vu depuis la passerelle du pont |

**Retenu : (d).**
- Un nom listé explicitement dans `network.allowed_hosts`, `localhost`
  compris, reste admis sans condition : c'est un choix explicite de
  l'exploitant.
- Sans adresse déclarée, rien ne change.

**Raisons.** Une garde que n'importe qui contourne en écrivant
`localhost` ne remplit pas SEC-15. Tous les usages légitimes recensés
viennent de la machine elle-même et sans relais. Le cas Docker se règle
par une déclaration explicite plutôt que par une exception implicite.

**Conséquences dans le code.**
- `effective_allowed_hosts()` ne contient plus `LOOPBACK_HOSTS`.
- Une fonction pure dans `app/network/address.py` décide de l'exception :
  nom de boucle locale, pair `is_loopback` (IPv4 projetée `::ffff:127.0.0.1`
  comprise), aucun en-tête de relais.
- `EdgeMiddleware` l'applique avec le pair brut `scope["client"]`, capté
  avant la réécriture.
- `service.refuse_lockout` applique le même prédicat (hôte, pair brut,
  en-têtes). Il refuse ainsi une déclaration qui couperait une console
  jointe par un port Docker publié. Son message propose d'ajouter le nom
  aux hôtes supplémentaires.
- Tests :
  - `localhost` venant de `127.0.0.1` ou de `::1` sans relais : 200 ;
  - venant d'un pair distant ou de `testclient` : 400 ;
  - venant de `127.0.0.1` avec `X-Forwarded-For` : 400 ;
  - `allowed_hosts: [localhost]` : 200 depuis tout pair.
- INSTALL et manifeste k8s :
  - un port Docker publié n'est pas de boucle locale : passer par
    l'adresse publique, ou lister le nom dans `network.allowed_hosts` ;
  - les sondes kubelet envoient `Host` = IP du pod, déjà refusé dès
    qu'une adresse est déclarée. Le manifeste doit ajouter
    `httpHeaders: [{name: Host, value: <hôte public>}]` aux sondes, en
    commentaire à côté de `public_base_url`.

**Réviser si** un déploiement documenté doit sonder Silene depuis un pair
non local sans pouvoir fixer `Host`, ou si Silene termine un jour TLS
lui-même.

### I-18 — HSTS (L7-b)

**Question.** Garder `Strict-Transport-Security: max-age=31536000` sans
`includeSubDomains` ni `preload`, envoyé dès que l'adresse déclarée est
https ?

**Options.**

| Option | Conséquence |
|---|---|
| **(a) `max-age=31536000` seul** | Épingle HTTPS sur le seul nom publié, pour un an |
| (b) Ajouter `includeSubDomains` | Si l'adresse est l'apex de l'établissement (`https://musee.example`), HTTPS est imposé à tous ses sous-domaines : intranet, anciens sites HTTP. Cette décision dépasse Silene |
| (c) Ajouter `preload` | Exige (b) et une inscription aux listes des navigateurs, presque irréversible : c'est une décision institutionnelle |
| (d) `max-age` court ou progressif | L'en-tête n'est retenu que sur une connexion HTTPS valide : une erreur de déclaration avant que TLS fonctionne n'a pas d'effet. Un délai court rouvre plus souvent la fenêtre de première visite |
| (e) Laisser HSTS au proxy | Dispersé entre Caddy, nginx, Apache et Traefik, et absent dès que l'exploitant écrit sa propre configuration |

**Retenu : (a),** avec deux précisions.
- L'en-tête n'est émis qu'en réponse à une requête dont le schéma
  effectif est https, c'est-à-dire après `X-Forwarded-Proto` d'un proxy
  de confiance. La RFC 6797 (§7.2) interdit l'en-tête sur un transport
  non sûr. Le contrôle de santé en HTTP sur la boucle locale ne le reçoit
  plus.
- `includeSubDomains` et `preload` restent un choix de l'établissement,
  fait à son proxy ou à son domaine. Le proxy doit alors remplacer
  l'en-tête de Silene, pas en ajouter un second : le navigateur ne lit
  que le premier.

**Raisons.** Un an est la valeur usuelle. Elle ne risque rien tant que
TLS ne fonctionne pas. Silene ne contrôle ni les sous-domaines ni la
liste de préchargement.

**Conséquences dans le code.**
- Dans `EdgeMiddleware`, HSTS exige
  `cfg.public_scheme == "https"` et `scope["scheme"] in {"https", "wss"}`
  après réécriture.
- Le test HSTS passe par un pair de confiance avec
  `X-Forwarded-Proto: https`. Sans cet en-tête, pas de HSTS.
- Sur la page réseau, quand l'adresse est https, un avertissement en FR
  et en EN signale que revenir à HTTP bloquera pendant un an les
  visiteurs déjà venus.
- INSTALL.md indique comment ajouter `includeSubDomains` ou `preload` au
  proxy, en remplaçant l'en-tête de Silene.

**Réviser si** des établissements demandent à régler HSTS depuis Silene
(il faudrait un champ `network.hsts_include_subdomains`), ou si Silene
termine TLS lui-même.

### I-19 — Restauration et republication (L7-b)

**Question.** I-10 voulait qu'un miroir restauré plus vieux que
`visibility_max_age_hours` le soit en `suspended`. L7-b ne l'applique
pas et s'en remet à la garde de I-15. Cela suffit-il à OPS-04 (« aucune
republication automatique si la visibilité a expiré ») ?

**Analyse.**
- *Sur la lettre d'OPS-04, I-15 suffit.*
  - La garde répond 503 sur toutes les surfaces publiques et sur l'OAI
    dès la première requête.
  - En mode miroir, l'ordonnanceur démarre avec l'application. Son
    premier passage, avant tout import dû, appelle `maintain`, donc
    `suspend(visibility_stale)`.
  - La reprise est manuelle, et refusée tant que la source reste périmée.
  - Un `full` qui aurait abouti avant ce passage aurait remplacé la
    génération par une génération vérifiée.
  - Rien de non vérifié n'est donc servi : la règle de I-10 fait doublon
    pour ce cas.
- *Deux élargissements silencieux échappent à I-15.*
  1. La configuration est réécrite si elle a changé depuis la sauvegarde.
     Une dépublication d'urgence (SEC-05) ou un resserrement de politique
     postérieur à la sauvegarde est alors annulé, et le statut redevient
     publié. C'est contraire à I-11 : un retour arrière n'élargit jamais
     l'exposition en silence.
  2. Un miroir restauré encore dans le délai fait revenir les notices
     qu'un `full` avait retirées après la sauvegarde (devenues privées à
     la source), jusqu'au `full` suivant. De même pour une source fichier
     retéléversée depuis : un instantané acquitté n'a pas d'horloge.

**Options.**

| Option | Conséquence |
|---|---|
| (a) I-15 seul (L7-b) | Lettre d'OPS-04 tenue ; les cas 1 et 2 restent ouverts |
| (b) Règle littérale de I-10 | Doublon de I-15, ne ferme ni 1 ni 2 |
| **(c) Une restauration demandée par l'exploitant laisse toujours la publication suspendue, quels que soient le mode et l'âge** | Ferme 1 et 2 ; une reprise manuelle après chaque restauration manuelle |
| (d) Périmer d'office les horloges de visibilité restaurées | Force un `full`, mais laisse les sources fichiers et le cas 1 ouverts |

**Retenu : (c).** Cette décision remplace la puce de I-10 sur le miroir
périmé.
- *Raison de la suspension :* `restored_from_backup`.
- *Reprise :* manuelle, par le service de publication, et refusée tant
  qu'une source moissonnée est périmée (I-15).
- *Exemption :* le retour arrière automatique d'une mise à jour. Il
  restaure la sauvegarde que la même mise à jour a prise quelques
  minutes plus tôt, service arrêté. I-15 y suffit.

**Raisons.**
- Une restauration manuelle remet en service un état dont l'exploitant
  ne voit pas l'écart avec le présent. Seul un humain peut juger que
  l'exposition qui revient est voulue.
- Suspendre sans condition est plus simple et plus sûr que de calculer
  ce qui a changé depuis.
- Le retour arrière automatique reste sans effet sur le public, sinon
  chaque mise à jour échouée deviendrait une panne publique.
- Risque résiduel : le retour arrière d'une nouvelle version muette, qui
  aurait tourné le temps du contrôle de santé.

**Conséquences dans le code.**
- `backup.restore()` reste une opération sur les fichiers.
- `silene update restore` (manuel) écrit, après une restauration
  réussie, un marqueur `SILENE_HOME/data/restore_pending.json` (0600 :
  archive, date de la sauvegarde, date de restauration).
  - Il ne l'écrit pas avec un drapeau explicite de retour arrière
    (`--rollback`), que `app/update/install.py` passe pour la sauvegarde
    de sa propre mise à jour.
  - `migrate._restore_after`, qui restaure dans le même processus,
    n'écrit rien.
- Au démarrage, dans le lifespan, avant l'ordonnanceur et avant toute
  requête servie, si le marqueur existe :
  - quel que soit le mode, si le statut est dans `SERVING_STATUSES`,
    appel de `service.suspend("restored_from_backup: <archive>")` ;
  - puis suppression du marqueur.
  - Si la suspension échoue, Silene refuse de démarrer avec une erreur
    explicite, et le marqueur reste.
- La sortie JSON de `update restore` porte `"publication":
  "suspended_at_next_start"`, ou `"unchanged"` avec `--rollback`.
- Tests :
  - restauration manuelle, puis démarrage : suspendu, avec sa raison ;
  - reprise acceptée sur un miroir frais, `409 visibility_stale` sur un
    miroir périmé ;
  - une configuration restaurée qui annulerait une suspension reste
    suspendue ;
  - `--rollback` : statut inchangé.
- INSTALL (restauration) et « Écarts L7-b » sont mis à jour.

**Réviser si** L6 livre la restauration sur une installation vierge et
les révisions de configuration (I-11) — fait par I-33. La suspension s'inscrit alors
comme une révision au moment de la restauration, sans marqueur. Réviser
aussi si les pilotes jugent la reprise après restauration trop lourde :
on exempterait alors une archive postérieure au dernier `full` et au
dernier changement de configuration.

### I-20 — Relance publiante par `workflow_dispatch` (L7-c)

Arbitrages I-20 à I-25 : agent d'analyse mandaté, 15 décembre 2026,
sur les points laissés ouverts par le sous-lot L7-c (« Écarts L7-c » du
[plan](./plan-v1.md)). Ils se lisent ensemble : I-22 place le contrôle
humain, I-20 et I-21 rendent la publication idempotente et complète,
I-25 place la signature des installateurs après ce contrôle.

**Question.** Un lancement manuel sur un tag `v*` avec `dry_run` décoché
publie, pour relancer une release échouée. Le garder, le restreindre ou
le retirer ?

**Analyse.**
- Une relance manuelle reconstruit tout. La construction n'est pas
  reproductible à l'octet (`python:3.12-slim` non épinglé, « Écarts
  L7-c ») : la même version peut donner un autre digest d'image et
  d'autres archives. Publier ensuite, c'est réécrire
  `ghcr.io/…/silene:<v>` et les fichiers d'une release déjà téléchargée,
  ou échouer à mi-chemin.
- Une version publiée doit désigner un seul contenu : c'est ce que
  promettent `SHA256SUMS`, les signatures et le déploiement par digest
  (INSTALL).
- GitHub relance déjà les jobs échoués d'un run (« Re-run failed jobs ») :
  même événement `push`, même commit, mêmes artefacts des jobs réussis,
  même identité OIDC. Cette relance ne change pas le contenu.
- Un second chemin de publication est un second chemin à protéger
  (I-22).

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder (implémentation L7-c) | Deux chemins de publication ; le contenu d'une version publiée peut changer |
| (b) Restreindre : publiant seulement si rien n'est publié pour la version | Garde-fou utile, mais toujours une reconstruction et un second chemin |
| **(c) Retirer : `workflow_dispatch` est toujours un essai à blanc ; seule la relance des jobs échoués du run du tag republie, et elle est idempotente** | Un seul chemin ; une version garde un seul contenu |

**Retenu : (c).** Une release que la relance ne peut pas finir (correctif
nécessaire, artefacts expirés après 7 jours, relance refusée par GitHub
après 30 jours) se refait sous une nouvelle version. Un tag n'est jamais
déplacé ni réutilisé.

**Raisons.** Stabilité du contrat : une version, un contenu. La relance
de GitHub couvre le seul besoin réel (panne passagère) sans rien
reconstruire.

**Conséquences.**
- `release.yml` : l'entrée `dry_run` disparaît. `workflow_dispatch`
  reste, sans entrée, toujours à blanc.
- `plan.sh` : `publish=true` seulement pour `GITHUB_EVENT_NAME=push` sur
  un tag ; `DRY_RUN` n'est plus lu. Le job publiant (I-22) ajoute
  `github.event_name == 'push'` à son `if`.
- Idempotence de la relance, dans le job publiant :
  - si `<image>:<v>` existe déjà au registre avec le digest vérifié par
    `image-index`, pas de nouveau push et la suite continue ; avec un
    autre digest, échec (« version déjà publiée avec un autre contenu ») ;
  - un brouillon de release laissé pour ce tag par une tentative
    échouée (I-21) est supprimé puis recréé ; une release déjà publiée
    pour ce tag fait échouer le job.
- Tests (`test_v1_l7c_release.py`) : `workflow_dispatch` sans entrée ;
  `plan.sh` rend `publish=false` pour `workflow_dispatch` sur un tag,
  quel que soit `DRY_RUN` ; le `if` du job publiant exige `push`.
- Docs : INSTALL (« Release dry run » et procédure de relance : relancer
  les jobs échoués, sinon nouvelle version), docs/signing.md,
  CHANGELOG, « Écarts L7-c ».

**Réviser si** la construction devient reproductible à l'octet et
vérifiée en CI (une reconstruction donnerait le même contenu), ou si
GitHub cesse de garder les artefacts d'un run pour ses relances.

### I-21 — Release GitHub : brouillon ou finale (L7-c)

**Question.** La release GitHub est créée finale. Faut-il la créer en
brouillon ?

**Analyse.**
- Un brouillon laissé au mainteneur serait un contrôle humain *après*
  coup : l'image est déjà poussée (et `latest` déplacé) avant la release.
  Il ne retiendrait pas l'artefact le plus utilisé. Le contrôle humain
  doit précéder toute publication : c'est I-22.
- Créer la release finale puis y téléverser les fichiers (fonctionnement
  actuel de l'action) la montre un temps sans ses fichiers, ou avec une
  partie seulement si un téléversement échoue.
- Les releases immuables de GitHub (réglage du dépôt) verrouillent les
  fichiers et le tag d'une release publiée, ce que veut I-20. Elles
  refusent tout ajout après publication : il faut créer en brouillon,
  téléverser, puis publier.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Finale directe (implémentation L7-c) | Release visible incomplète ; incompatible avec les releases immuables |
| (b) Brouillon laissé au mainteneur | Second geste humain après I-22 ; image publique et release absente entre-temps, état mixte qui peut durer |
| **(c) Brouillon transitoire : créé en brouillon, fichiers téléversés, relus et vérifiés, puis publié par le même job** | Release complète ou absente ; compatible avec les releases immuables |

**Retenu : (c).** L'état final est une release publiée, `prerelease`
selon le plan, marquée « latest » pour une version finale seulement.

**Raisons.** Ce qu'on publie doit être exactement ce qu'on a vérifié, et
d'un bloc. Le contrôle humain est déjà en amont (I-22) ; en ajouter un en
aval ne protège rien.

**Conséquences.**
- Création en brouillon (`draft: true`). Puis, dans le même job :
  - téléchargement des fichiers du brouillon, par l'identifiant de la
    release créée, dans un répertoire vide ;
  - `cosign verify-blob` de `SHA256SUMS`, `sha256sum --strict -c
    SHA256SUMS`, et liste des fichiers identique à `release/` (ni
    manquant ni en trop) ;
  - enfin publication (`gh release edit <tag> --draft=false`, avec
    `--prerelease` selon le plan et `--latest` pour une version finale
    seulement).
- Un échec avant la dernière étape laisse un brouillon et rien de public
  côté release ; la relance suit I-20.
- Tests : `draft: true` à la création, vérification avant publication,
  publication en dernière étape.
- Docs : docs/signing.md (séquence), CHANGELOG, « Écarts L7-c ».
- **BLOQUÉ (humain)** : activer les releases immuables dans les réglages
  du dépôt. Sans elles, la séquence fonctionne, mais un compte en
  écriture peut encore remplacer un fichier publié.

**Réviser si** GitHub permet de créer une release et ses fichiers d'une
seule opération.

### I-22 — Environnement protégé `release` (L7-c)

**Question.** `publish-image` et `github-release` n'ont pas
d'environnement GitHub protégé. Faut-il en ajouter un (`release`, avec
relecteurs requis) ?

**Analyse.**
- Aujourd'hui, quiconque a le droit d'écriture et pousse un tag
  `v<version>` publie : image, signatures sous l'identité du workflow,
  release. Les portes vérifient la qualité, pas l'intention.
- Les secrets de signature (I-25) seraient des secrets de dépôt. Tout
  workflow poussé sur n'importe quelle branche par un compte en écriture
  pourrait les lire.
- Un environnement avec relecteur requis suspend chaque job qui le nomme
  jusqu'à approbation. Ses secrets ne vont qu'à ces jobs, et une règle de
  déploiement limite les réfs admises (tags `v*`). C'est gratuit sur un
  dépôt public.
- Piège : un job qui nomme un environnement inexistant le crée, sans
  protection. Le run passerait alors sans relecture, en silence.
- Coût : une approbation par moment d'attente (les jobs qui attendent en
  même temps s'approuvent ensemble).
- L'identité des certificats Fulcio
  (`…/release.yml@refs/tags/v<version>`) vient du workflow et de la réf,
  pas de l'environnement : la vérification d'INSTALL ne change pas (à
  confirmer sur la première release).

**Options.**

| Option | Conséquence |
|---|---|
| (a) Pas d'environnement (implémentation L7-c) | Publication sur simple tag ; secrets de signature au niveau du dépôt |
| (b) Environnement sans relecteur, règle de tags seule | Isole les secrets, sans contrôle humain |
| **(c) Environnement `release` : relecteur requis, tags `v*` seulement, secrets de signature dedans, sur tout job qui signe ou publie ; sa protection vérifiée par `plan` avant toute construction d'un run publiant** | Contrôle humain après les portes, avant toute publication ; jamais d'environnement créé sans protection |

**Retenu : (c).**

**Raisons.** Une publication est irréversible : les signatures sont dans
un journal public, l'image et les fichiers sont copiés dès leur sortie.
Un geste humain explicite après des portes vertes est le contrôle le moins
coûteux, et il protège aussi les secrets de signature.

**Conséquences.**
- `publish-image` et `github-release` fusionnent en un seul job
  `publish` : image, signatures, attestations, puis release (I-21), avec
  `environment: release` et l'union de leurs permissions (`contents`,
  `packages`, `id-token`, `attestations` en écriture). Deux jobs
  successifs demanderaient deux approbations pour une même release.
- Les jobs de signature des installateurs (I-25) portent aussi
  `environment: release`. Ils partent ensemble, après les portes : une
  approbation pour eux, une pour `publish`. Sans signature configurée,
  une seule.
- `plan`, sur un run publiant seulement, lit l'environnement `release`
  par l'API (jeton du job ; permission de lecture à confirmer en CI,
  `actions: read`). Il échoue, avec un message qui nomme le réglage :
  - si l'environnement n'existe pas ;
  - s'il n'a pas de règle `required_reviewers` avec au moins un
    relecteur ;
  - si sa politique de déploiement n'est pas restreinte.
  Aucun job ne nomme ainsi l'environnement avant cette vérification.
  Le contrôle vit dans un script testable sur des réponses JSON
  enregistrées.
- Le résumé du run annonce l'attente d'approbation.
- Tests : `environment: release` sur `publish` et les jobs de signature,
  nulle part ailleurs ; aucun `secrets.` hors de ces jobs, sauf
  `GITHUB_TOKEN` ; le script de contrôle refuse un environnement absent,
  sans relecteur ou sans restriction, et accepte un environnement
  conforme.
- Docs : docs/signing.md (réglage de l'environnement, approbations),
  INSTALL (procédure de release), CHANGELOG, « Écarts L7-c ».
- **BLOQUÉ (humain)** : créer l'environnement `release` (Settings →
  Environments) :
  - relecteur requis : le mainteneur, avec « Prevent self-review »
    décoché tant qu'il est seul ;
  - « Deployment branches and tags » : tags `v*` seulement ;
  - y placer les secrets de signature (I-25).

  Sans cela, un run de tag échoue à `plan` sans rien publier ; une fois
  l'environnement réglé, « Re-run all jobs » sur ce run suffit (I-20).

**Réviser si** un second mainteneur rejoint le projet (activer alors
« Prevent self-review »), ou si la publication passe par un service
externe.

### I-23 — TST-19 sans image précédente au registre (L7-c)

**Question.** Si l'image de la release précédente manque au registre,
TST-19 la construit depuis son tag, avec un avertissement. Garder ce
repli ou échouer ?

**Analyse.**
- TST-19 doit partir de ce que les exploitants ont réellement installé :
  l'image publiée. Une image reconstruite depuis le tag n'est pas
  celle-là (base non épinglée, dates). Elle teste le code de migration,
  pas la mise à jour réelle.
- Toute release de cette chaîne publie l'image avant la release GitHub
  (I-22). Une release précédente sans image ne peut donc venir que d'une
  panne du registre, d'un paquet supprimé ou d'un paquet resté privé.
  Les deux derniers cas privent aussi les exploitants de l'image : la
  release suivante ne doit pas les masquer.
- L'archive serveur est dans le même cas : toute release de la chaîne la
  porte. Son absence n'est plus un « saut annoncé » légitime.
- AGENTS.md : une erreur explicite plutôt qu'un repli silencieux. Un
  avertissement dans un run vert en est presque un.
- Le jeu de données d'une release précédente est le meilleur endroit
  pour exercer, à chaque release, la vérification documentée dans
  INSTALL (« Verifying a release »).

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder la reconstruction avec avertissement (implémentation L7-c) | Release verte sans le test qu'exige TST-19 |
| **(b) Échouer après quelques tentatives bornées ; même règle pour l'archive serveur ; signature de la release précédente vérifiée** | TST-19 porte toujours sur les artefacts publiés ; un paquet privé ou supprimé arrête la release |
| (c) Échouer seulement sur un run publiant | Essais à blanc verts trompeurs ; la panne se découvre au tag |

**Retenu : (b).** Le seul saut admis reste l'absence de toute release
finale antérieure (premier tag), annoncée par `TST-19 skipped`. La release
précédente se lit dans le dépôt de référence
(`maribakulj/mini-GLAM-API`, `ghcr.io/maribakulj/silene`), pas chez le
propriétaire du run : un fork hérite des tags, pas des releases.

**Raisons.** TST-19 protège les exploitants existants : il doit porter
sur ce qu'ils ont. Un artefact publié devenu introuvable est un défaut de
la distribution, à corriger avant d'en publier un autre.

**Conséquences.**
- `docker-e2e` :
  - `docker pull` en trois tentatives espacées, puis échec. Le message
    nomme les causes possibles : registre indisponible, paquet privé (le
    rendre public), image supprimée ;
  - avant usage, `cosign verify` de l'image par son digest, identité
    épinglée sur `…/release.yml@refs/tags/<tag précédent>` ;
  - plus de `PREVIOUS_REF` dans `release.yml`. `docker-e2e.sh` le garde
    pour `ci.yml`, dont la montée depuis `main` n'est pas TST-19.
- `archive-upgrade` : archive absente des fichiers de la release
  précédente → échec. `SHA256SUMS` y est vérifié par `cosign verify-blob`
  (bundle `SHA256SUMS.sigstore.json`) avant `sha256sum`.
- `plan.sh` sort le dépôt et l'image de référence de TST-19, distincts de
  l'image publiée par le run.
- Tests : plus de chemin « TST-19 from source » ni de `PREVIOUS_REF`
  dans `release.yml` ; archive absente → `exit 1` ; étapes cosign
  présentes avec l'identité épinglée sur le tag précédent.
- Docs : INSTALL, CHANGELOG, « Écarts L7-c ».
- **BLOQUÉ (humain)** : rendre public le paquet GHCR après la première
  publication (déjà listé). C'est désormais une condition de la deuxième
  release.

**Réviser si** l'image change de registre, ou si une release est publiée
hors de cette chaîne.

### I-24 — Installateurs de bureau comme portes de la release (L7-c, L7-d)

**Question.** Les installateurs de bureau (pas encore testés : L7-d) sont
des portes : une construction de bureau cassée bloque une release serveur
et OCI. Garder ces portes ou découpler ?

**Analyse.**
- *Pour découpler :* une préversion (D-6) ne devrait pas retenir un
  correctif de sécurité du serveur ou de l'image.
- *Pour garder :*
  - une release est un ensemble : un `SHA256SUMS`, une signature, une
    liste de fichiers que voient l'exploitant et
    `GET /admin/v1/releases`. Une liste qui varierait selon les jobs
    réussis casse ce contrat, et taire l'absence serait un repli
    silencieux ;
  - l'AppImage n'est pas une préversion : D-6 la livre (Linux poste) ;
  - TST-01 et le §14 de la spécification veulent les OS déclarés testés
    avant la release.
- Les deux causes réalistes de casse s'évitent avant le tag :
  - la dérive des runners `*-latest` ;
  - un changement de l'arbre que seule la chaîne de release construit
    (ni `ci.yml` ni les PR hors chaîne ne construisent le bureau).

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Garder les installateurs comme portes ; runners épinglés ; tag seulement sur un commit dont l'essai à blanc est vert** | Un ensemble complet par version ; casse découverte avant le tag |
| (b) Découpler : serveur et OCI d'un côté, installateurs publiés à part | Deux ensembles signés, deux listes de fichiers, `releases` à revoir |
| (c) Portes souples : un installateur en échec est omis, la release le dit | Liste de fichiers variable d'une version à l'autre |

**Retenu : (a).**

> I-26 retire l'AppImage : l'argument du poste Linux tombe. La décision
> tient par le contrat de l'ensemble et par TST-01 ; aucun runner Ubuntu
> de bureau n'est à épingler.

**Raisons.** La stabilité du contrat de release prime. Le risque de
retard se traite à la source (épinglage, essai à blanc avant le tag),
pas en publiant des ensembles incomplets.

**Conséquences.**
- `desktop` reste dans les `needs` de `bundle`. Les tests de L7-d
  (installation sur runner vierge, lancement, `selfcheck` sans Python,
  assistant joignable) deviennent des portes au même titre, dans
  `release.yml`.
- Runners épinglés par version au lieu de `*-latest`, dans `release.yml`
  et `desktop-package.yml` (par exemple `macos-15`, `windows-2025`, et
  pour l'AppImage la version d'Ubuntu déclarée). La version épinglée est
  celle que déclarent INSTALL et D-6 ; en changer passe par une PR, qui
  lance l'essai à blanc.
- Le filtre `paths` des PR de `release.yml` couvre aussi les fichiers
  propres au bureau (`app/desktop.py`, ressources Briefcase,
  `desktop-package.yml`).
- Procédure documentée : avant de pousser un tag, lancer `release.yml`
  en `workflow_dispatch` sur le commit à étiqueter, et ne pousser le tag
  que si ce run est vert.
- Tests : aucun runner `*-latest` dans ces deux workflows ; `desktop`
  dans les `needs` de `bundle` (existant) ; filtre `paths`.
- Docs : INSTALL (procédure de release), CHANGELOG, « Écarts L7-c ».

**Réviser si** une release est retardée par le seul bureau alors que
l'essai à blanc du même commit était vert (signe d'instabilité) : on
étudierait alors (b).

### I-25 — Forme de la signature Windows et place des signatures de plateforme (L7-c)

**Question.** L'étape Windows signe par `signtool` avec un PFX en secret.
Depuis 2023, la clé d'un certificat de signature de code doit rester sur
un matériel (jeton, HSM, service cloud). Quelle forme donner dès
maintenant à l'étape, en attendant le certificat ?

**Analyse.**
- Un PFX exportable n'est plus délivré : l'étape actuelle ne peut servir
  à aucun certificat obtenu aujourd'hui. C'est du code mort, présenté
  comme une solution dans docs/signing.md.
- Deux services remplacent le fichier, tous deux nommés par D-6.
  - *SignPath Foundation :* gratuit pour l'open source, sur candidature.
    Le run soumet un artefact (`actions/upload-artifact`) par l'action de
    SignPath. SignPath vérifie l'origine (dépôt, runner hébergé par
    GitHub, réf), signe selon une politique (le MSI et les exécutables
    qu'il contient), horodate et rend le fichier signé. Le dépôt ne garde
    qu'un jeton d'API. Le certificat est celui de SignPath Foundation :
    l'éditeur affiché est à vérifier dans ses conditions.
  - *Azure Trusted Signing :* payant (abonnement mensuel), conditions
    d'admissibilité de l'identité à vérifier. Il signe sur le runner
    Windows par son action, avec une authentification fédérée OIDC, sans
    secret long.
- D-6 ne prévoit aucun budget : SignPath est la seule voie sans dépense.
- La signature doit suivre l'approbation (I-22) et porter sur
  l'installateur testé par les portes, sans le reconstruire. SignPath s'y
  prête : il signe un artefact déjà produit.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder `signtool` et PFX (implémentation L7-c) | Ne sert à aucun certificat actuel ; secret dans le job `desktop`, hors de tout contrôle humain |
| (b) Deux implémentations (SignPath et Trusted Signing) choisies par une variable | Deux chemins jamais exécutés |
| **(c) SignPath Foundation seulement, dans un job `sign-windows` après approbation ; Trusted Signing en repli si la candidature échoue** | Une voie sans budget, sans clé dans le dépôt, sur l'artefact testé |
| (d) Trusted Signing seulement | Dépense que D-6 n'a pas décidée |

**Retenu : (c),** avec des règles communes aux signatures de plateforme
(Windows et macOS) :
- la porte `desktop` construit toujours les installateurs non signés, sur
  tout run, et ne reçoit aucun secret ;
- la signature n'a lieu que sur un run publiant, après toutes les
  portes, dans un job qui porte `environment: release` (I-22). Les
  secrets sont dans l'environnement, jamais au niveau du dépôt ;
- l'installateur publié est celui qui a passé le test d'installation
  (L7-d). Quand il est signé, ce test tourne aussi sur la version
  signée, avant `publish` ;
- un job de signature activé qui échoue arrête la release : jamais de
  repli silencieux vers un installateur non signé. Non activé,
  l'installateur part non signé, et les notes de release le disent pour
  chaque fichier ;
- *macOS :* Apple admet encore un `.p12` exportable, la forme reste
  (trousseau temporaire, profil notarytool, `briefcase package
  --identity`). Elle passe du job `desktop` à un job `sign-macos` (runner
  macOS, `environment: release`) qui empaquette l'application construite
  par la porte, transmise en artefact. Si Briefcase ne peut empaqueter
  sans reconstruire, la reconstruction a lieu dans ce job, et le test
  d'installation tourne sur le `.pkg` signé avant `publish`.

Cette décision précise D-6 : « il suffit d'ajouter les secrets » devient
« secrets dans l'environnement `release` et variable d'activation ».

**Raisons.** Une étape de signature qui ne peut servir trompe
l'exploitant et le mainteneur. Un service qui signe un artefact déjà
testé, sans clé dans le dépôt et après un contrôle humain, est la forme
la plus sûre, et la seule sans budget.

**Conséquences.**
- `release.yml` :
  - retirer l'étape `signtool`, `SIGN_WINDOWS` et les secrets
    `WINDOWS_CERTIFICATE_*` ;
  - sortir de `desktop` les étapes de signature macOS et `SIGN_MACOS` :
    `desktop` empaquette toujours non signé et expose l'`artifact-id` de
    son téléversement ;
  - nouveau job `sign-windows` (`ubuntu-24.04`, `environment: release`).
    Il ne tourne que si le run publie, sur `push`, et si
    `vars.SIGNPATH_PROJECT_SLUG` est défini (variable de dépôt non
    secrète, lisible dans le `if:` d'un job). Il appelle l'action
    SignPath épinglée par SHA : organisation, projet et politique en
    `vars`, `SIGNPATH_API_TOKEN` en secret d'environnement, `artifact-id`
    de `desktop-Windows`, attente du résultat. Puis il vérifie la
    signature Authenticode et téléverse le MSI signé ;
  - le test d'installation de L7-d tourne sur le MSI signé (runner
    Windows, sans secret) ;
  - nouveau job `sign-macos`, même place, activé par
    `vars.MACOS_SIGNING == 'developer-id'` ;
  - `publish` (I-22) remplace dans l'ensemble les installateurs signés,
    recalcule `SHA256SUMS` (`bundle.py sums` puis `verify`), puis atteste
    et signe : provenance et cosign couvrent l'installateur publié.
- Copie de référence de la configuration d'artefact SignPath (MSI et
  exécutables qu'il contient) versionnée sous `scripts/release/`,
  citée par docs/signing.md.
- Tests :
  - plus de `signtool`, de `.pfx` ni de `WINDOWS_CERTIFICATE_*` ;
  - `desktop` sans aucun secret ;
  - action SignPath épinglée par SHA ;
  - jobs de signature conditionnés à la publication, à `push` et à leur
    variable ;
  - `publish` recalcule et vérifie les sommes après remplacement ;
  - `test_platform_signing_is_secret_gated` et
    `test_no_secret_outside_publication_and_signing` réécrits.
- Docs : docs/signing.md (section Windows réécrite pour SignPath, tableau,
  place des secrets macOS, variables d'activation, approbations), INSTALL
  (état de signature des installateurs), CHANGELOG, « Écarts L7-c ».
- **BLOQUÉ (humain)** :
  - candidature SignPath Foundation. Une fois acceptée : projet SignPath
    (GitHub comme système de construction de confiance, configuration
    d'artefact, politique limitée aux tags `v*` si elle le permet),
    `SIGNPATH_API_TOKEN` dans l'environnement `release`, variables
    `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG` et
    `SIGNPATH_SIGNING_POLICY_SLUG` ;
  - macOS : compte Apple Developer, secrets `APPLE_*` dans
    l'environnement `release`, variable `MACOS_SIGNING=developer-id`.

**Réviser si** SignPath refuse la candidature, ou si ses conditions
(éditeur affiché, politique) ne conviennent pas. Trusted Signing
remplace alors le job `sign-windows` : action Azure, fédération OIDC,
runner Windows, même place et mêmes règles. Réviser aussi si Apple impose
à son tour une clé matérielle.

### I-26 — Poste Linux sans paquet de bureau (L7-d)

Arbitrages I-26 à I-30 : agent d'analyse mandaté, 15 décembre 2026,
sur les points laissés ouverts par le sous-lot L7-d (« Écarts L7-d » du
[plan](./plan-v1.md)). I-30 place leur application, avec celle de I-20
à I-25, avant la clôture de L7.

**Question.** L7-d a retiré l'AppImage : elle ne se construit pas avec
Briefcase 0.4.8. D-6 (« Linux poste : AppImage ») et I-24 la citent
encore. Faut-il amender D-6, adopter un autre format de bureau Linux, ou
reporter ?

**Analyse.**
- *AppImage :* Briefcase la déclare lui-même peu fiable. Son modèle ne se
  génère pas (`host_arch` absent), et sa base manylinux n'a pas
  WebKitGTK 4.1. La réparer, ce serait maintenir un modèle Briefcase
  dérivé.
- *Flatpak* (`briefcase … linux flatpak`) :
  - pour : le runtime GNOME porte WebKitGTK, et l'installation par
    `--user` ne demande pas de droits d'administrateur ;
  - contre : le runtime se télécharge depuis Flathub à l'installation,
    ce qui est contraire à TST-23 (hors ligne) ;
  - contre : Flatpak est absent par défaut d'Ubuntu ;
  - contre : le bac à sable déplace `SILENE_HOME` et filtre l'accès aux
    fichiers sources (I-8) ;
  - contre : sans Flathub (relecture externe), pas de mise à jour.

  Ce serait une quatrième chaîne d'empaquetage, pour un format que D-6
  avait écarté.
- *`linux system` (.deb, .rpm) :* L7-d l'a construit localement avec
  succès.
  - Il s'installe en root, ce qui est contraire à INS-03 pour un poste.
  - Il faut une construction par distribution déclarée : quatre.
  - Il dépend du Python de la distribution, en tension avec INS-01.
  - Des mises à jour demanderaient un dépôt et sa clé, ce que D-6
    écartait.
- *Ce qui existe déjà :* l'archive serveur embarque son runtime et son
  environnement figé, et elle est testée sur quatre distributions sans
  Python hôte. Son lanceur `bin/silene` tourne sans root et sans
  installation quand `/etc/silene/silene.env` est absent. `silene start`
  sert alors sur `127.0.0.1` et ouvre le navigateur sur un lien à usage
  unique (INS-04). Ce chemin n'est ni documenté ni testé.
- La spécification (§ modes, poste local) demande pour Linux un
  « paquet/format adapté » et un « démarrage en un clic ». L'archive en
  mode utilisateur tient le premier, pas le second : il faut une commande
  dans un terminal.
- Reporter sans amender laisserait D-6 promettre un artefact absent de
  la release. Le contrat serait faux.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Amender D-6 : pas de paquet de bureau Linux en V1 ; le poste Linux passe par l'archive serveur en mode utilisateur, documentée et testée** | Aucune chaîne nouvelle ; INS-01, INS-03 et INS-04 tenus ; sous Linux, ni fenêtre ni démarrage en un clic |
| (b) Flatpak | Runtime téléchargé à l'installation, bac à sable, dépendance à Flathub ; chaîne nouvelle |
| (c) `.deb` et `.rpm` par distribution | Installation en root, quatre constructions, Python de la distribution |
| (d) Reporter sans amender | D-6 et I-24 décrivent un artefact qui n'existe pas |

**Retenu : (a).**

**Raisons.**
- Stabilité du contrat : D-6 doit dire ce qu'une release contient.
- Sécurité : évaluer Silene ne demande ni root ni téléchargement
  implicite.
- Simplicité : le chemin existe déjà, il ne lui manque que d'être
  documenté et testé.

**Conséquences.**
- D-6 est amendée :
  - « Linux poste » devient l'archive serveur sans installation (mode
    utilisateur) ;
  - la ligne « AppImage : Ubuntu 22.04 et 24.04 » des OS déclarés
    disparaît. Le poste Linux est déclaré sur les OS et architectures où
    le mode utilisateur est testé.
- I-24 perd son argument « l'AppImage n'est pas une préversion ». La
  décision tient par le contrat de l'ensemble et par TST-01. Il n'y a
  plus de runner Ubuntu de bureau à épingler.
- Code : rien dans `app/`, sauf si le test révèle un écart. Le mode
  utilisateur, c'est `bin/silene start` sans `/etc/silene/silene.env`,
  avec le `SILENE_HOME` par défaut de l'utilisateur.
- Tests, dans `server-archive.yml` (porte de la release), sur les
  conteneurs déjà utilisés (Ubuntu 22.04 et 24.04, Debian 12, Rocky 9) :
  - l'archive est extraite par un utilisateur non root dans son
    répertoire, sans Python dans le `PATH` ;
  - `bin/silene selfcheck --json` réussit (`"fts5": true`) ;
  - `bin/silene start --no-browser --port 8765` sert, et `probe.sh`
    passe, avec la clé lue dans le fichier que nomme `start` ;
  - arrêt, puis rien d'écrit sous `/etc`, `/opt` ni `/var/lib`.
- Test statique : aucune mention d'AppImage dans les workflows, et pas
  de section `linux` dans `[tool.briefcase]` (existant).
- Docs :
  - INSTALL : section « Linux workstation » (extraction, `bin/silene
    start`, emplacement des données, arrêt par Ctrl+C, suppression) ;
  - docs/first-launch.md (Linux), README (tableau des artefacts),
    CHANGELOG ;
  - plan : « Écarts L7-d » renvoie à I-26.
- L'écart à la spécification (pas de démarrage en un clic sous Linux)
  se tranche avec la validation de la spécification V1 par le
  mainteneur. Il ne bloque pas la boucle.

**Réviser si** Briefcase rend fiable un format Linux de bureau (AppImage
réparée, ou Flatpak sans runtime à télécharger), ou si le panel (L8)
montre que des utilisateurs Linux non techniques échouent en mode
utilisateur.

### I-27 — Licence du projet (L7-d)

**Question.** `[project].license` déclare MIT, alors que le fichier
`LICENSE` est l'Apache License 2.0. Les installateurs déclarent
Apache-2.0. Qu'est-ce qui fait foi, et que faut-il changer ?

**Analyse.**
- `LICENSE` est l'Apache-2.0 depuis le commit initial (11 mars 2026).
  `license = { text = "MIT" }` est arrivé le même jour.
- D'autres déclarations disent aussi MIT :
  - le label OCI `org.opencontainers.image.licenses=MIT`
    (`scripts/release/build-image.sh`), recopié dans le SBOM de l'image ;
  - CONTRIBUTING (« MIT license (see `LICENSE`) ») ;
  - `docs/site/index.html`.
- Seul `[tool.briefcase]` déclare Apache-2.0.
- Le texte qui accorde les droits est le fichier `LICENSE`. Les
  artefacts le distribuent (archive serveur, installateurs), et
  AGENTS.md ordonne de le préserver. Les métadonnées ne font que le
  déclarer. Aujourd'hui, elles se contredisent d'un artefact à l'autre
  d'une même release (roue MIT, MSI Apache-2.0), jusque dans le SBOM et
  la provenance signés.
- Remplacer `LICENSE` par MIT serait un changement de licence. Le §17
  de la spécification le réserve au mainteneur, et AGENTS.md l'interdit.
  Aligner les déclarations sur le fichier n'en change pas : ce qui fait
  foi reste ce qui a toujours été distribué.
- Contributeurs à ce jour : le mainteneur (deux identités, une même
  adresse), l'agent et dependabot. Aucun tiers n'a contribué en se
  fiant à « MIT ». Le §5 de l'Apache-2.0 couvre les contributions
  entrantes.
- `license = "Apache-2.0"` avec `license-files` (PEP 639) exige
  setuptools 77 ou plus ; le dépôt demande `setuptools>=68`.
- L'image OCI ne contient pas `LICENSE`, alors que le §4(a) de
  l'Apache-2.0 demande d'en remettre une copie avec toute
  redistribution.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) `LICENSE` fait foi ; toutes les déclarations s'alignent sur Apache-2.0** | Le texte distribué ne change pas ; métadonnées, label et SBOM deviennent cohérents |
| (b) MIT fait foi : remplacer `LICENSE` | Changement de licence ; contraire à AGENTS.md ; réservé au mainteneur |
| (c) Laisser l'écart | Déclarations contradictoires dans des artefacts signés |

**Retenu : (a).**

**Raisons.** Une release ne peut pas déclarer deux licences, et seul le
fichier engage. L'aligner ne change aucun droit accordé.

**Conséquences.**
- Code et construction :
  - `pyproject.toml`, `[project]` : `license = "Apache-2.0"` et
    `license-files = ["LICENSE"]` ;
  - `[build-system]` : `setuptools>=77` ;
  - `scripts/release/build-image.sh` : label
    `org.opencontainers.image.licenses=Apache-2.0` ;
  - `Dockerfile` : `LICENSE` copié dans l'image ;
  - pas de fichier `NOTICE` : l'Apache-2.0 n'en exige un que si le
    projet en a déjà un.
- Docs : CONTRIBUTING (contributions sous Apache License 2.0, voir
  `LICENSE`), `docs/site/index.html`, README (section License, qui nomme
  la licence), CHANGELOG. L'audit (`docs/audit/conformite-v1.md`) est une
  photo datée : il n'est pas réécrit.
- Tests :
  - un test lit toutes les déclarations (`[project].license`,
    `[tool.briefcase].license`, label OCI, CONTRIBUTING, site) et exige
    `Apache-2.0`, avec un `LICENSE` qui commence par « Apache License »
    et nomme la version 2.0 ;
  - dans le job `wheel`, les métadonnées de la roue construite portent
    `License-Expression: Apache-2.0` et `License-File: LICENSE` ;
  - `LICENSE` est présent dans l'image (test du Dockerfile ou
    docker-e2e) et dans l'archive serveur (existant).
- **Confirmation du mainteneur, non bloquante :** que `LICENSE`
  (Apache-2.0) fait foi. L'alignement s'applique sans attendre. S'il
  voulait MIT, ce serait un changement de licence de son seul ressort :
  il remplacerait `LICENSE`, et toutes les déclarations suivraient.

**Réviser si** le mainteneur choisit une autre licence.

### I-28 — Cookie de session admin du lanceur de bureau (L7-d)

**Question.** Le cookie de session admin est `Secure` par défaut. Le
lanceur de bureau sert sur `http://127.0.0.1:<port>`, dans WebView2
(Windows), dans WKWebView (macOS) ou dans le navigateur de
l'utilisateur. Le garder `Secure`, ôter `Secure` pour la seule liaison
de boucle locale du bureau, ou autre chose ?

**Analyse.**
- `Secure` dit une seule chose au navigateur : n'envoyer le cookie que
  sur un canal sûr.
  - Sur `http://127.0.0.1`, le trafic ne quitte pas la machine.
  - Chromium (donc WebView2), Firefox et curl traitent déjà la boucle
    locale comme sûre : ils gardent et renvoient le cookie. C'est
    pourquoi le test de L7-d, en curl, passe.
- WebKit (WKWebView du `.pkg`, Safari) a varié selon les versions sur ce
  point, et rien ne le teste.
  - S'il refuse le cookie, l'échange du lien à usage unique pose un
    cookie aussitôt jeté, puis redirige.
  - La fenêtre retombe alors sur la page de connexion, sans erreur.
  - Le parcours principal du poste macOS serait cassé, en silence.
- SEC-14 exige `Secure` « sous HTTPS ». I-13 l'impose dès qu'une
  adresse publique https est déclarée (validation de la configuration).
- Le risque d'ôter `Secure` tient à la portée d'un cookie : elle vient
  de l'URL que voit le navigateur, pas de l'en-tête `Host`.
  - Si la réponse arrive au navigateur par une autre origine (proxy sur
    la même machine, écoute hors de la boucle locale), un cookie sans
    `Secure` pour `musee.example` repartirait en clair en HTTP.
  - La requête seule ne permet pas de le savoir : un nginx par défaut
    (`proxy_pass http://127.0.0.1:…`) n'ajoute aucun en-tête de relais
    et envoie `Host: 127.0.0.1:…`.
  - La décision doit donc reposer d'abord sur des faits du processus.
- Ces faits existent :
  - le lanceur écoute toujours sur `127.0.0.1` (constante `LOOPBACK`,
    aucune option `--host`) ;
  - il sert `app.main:app` dans son propre processus. Un drapeau en
    mémoire, posé par lui seul, est donc un fait vérifiable. Une variable
    `SILENE_*` n'en est pas un : un serveur pourrait la poser.
- Écrire `admin_cookie_secure: false` dans la configuration du poste ne
  convient pas : la valeur persiste et voyage avec la configuration vers
  un serveur (sauvegarde, restauration, I-11).

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder `Secure` | Sûr partout ; connexion peut-être cassée dans WKWebView et Safari, et rien ne le dirait avant un test réel |
| (b) Écrire `admin_cookie_secure: false` dans la configuration du poste | Persiste et voyage avec la configuration |
| (c) `Secure` selon le schéma de chaque requête | Un serveur en HTTP hors boucle locale émet des cookies en clair au lieu d'échouer visiblement |
| **(d) `Secure` omis par le seul lanceur de bureau, en mémoire, sur sa liaison de boucle locale, pour une requête locale (I-17), sans adresse publique déclarée** | Parcours du poste fiable sur tous les moteurs web ; serveur, archive et image inchangés |

**Retenu : (d).** `Secure` n'est omis que si toutes ces conditions
tiennent :
1. le processus a été lancé par `app.desktop` : drapeau en mémoire, posé
   avant le démarrage d'uvicorn, jamais lu d'une variable d'environnement
   ni de la configuration ;
2. l'écoute se fait sur un littéral de boucle locale : le lanceur refuse
   tout autre hôte ;
3. `loopback_exception` (I-17) est vraie pour la requête : `Host` de
   boucle locale, pair TCP brut de boucle locale, aucun en-tête de
   relais ;
4. aucune `network.public_base_url` n'est déclarée ;
5. `auth.admin_cookie_samesite` vaut `strict` ou `lax` : `none` exige
   `Secure`.

Sinon, `Secure` est posé. `HttpOnly` et `SameSite` ne changent pas.
`admin_cookie_secure` garde son sens et son défaut `true` pour tout le
reste : `silene run`, `silene start`, l'archive serveur et l'image ne
sont pas concernés.

**Raisons.**
- Sur la boucle locale, `Secure` ne protège rien et peut casser le
  parcours.
- Les gardes ancrent l'exception sur des faits du processus, puis sur
  la requête. Hors de ce cas exact, le comportement sûr par défaut
  reste en place.

**Conséquences.**
- Code :
  - une fonction de service (par exemple `session_cookie_secure(request,
    config)` sous `app/auth/`) décide de l'attribut ;
  - `_set_session_cookie` (route mince) l'appelle, comme tout endroit
    qui pose ou efface le cookie de session ;
  - le drapeau vit dans le conteneur, en mémoire. `app.desktop.launch`
    le pose, en fenêtre comme en `--headless`, après avoir vérifié
    l'hôte ;
  - `launch(host=…)` refuse un hôte qui n'est pas un littéral de boucle
    locale ;
  - le journal du lanceur note l'exception (I-28) au démarrage.
- Tests (pytest) :
  - sans drapeau : `Secure` (défaut inchangé) ;
  - drapeau, requête locale sans relais, sans adresse publique : ni
    `Secure`, mais `HttpOnly` et `SameSite=Strict` ;
  - drapeau avec chacun des en-têtes de relais, avec un pair hors boucle
    locale, avec un `Host` hors boucle locale, avec une adresse publique
    déclarée ou avec `samesite: none` : `Secure` ;
  - aucune variable `SILENE_*` ni clé de configuration n'active le
    drapeau ;
  - `launch` refuse `0.0.0.0` et toute adresse hors boucle locale.
- CI d'installation (`scripts/desktop/`, porte de la release) :
  - `probe.sh` lit le `Set-Cookie` de la connexion (303) de
    l'application installée : `HttpOnly`, `SameSite=Strict`, pas de
    `Secure` ;
  - aller-retour réel dans la vue web, par une nouvelle option du
    lanceur, `--webview-check`. Elle ouvre la vraie fenêtre sur le lien
    à usage unique et attend le chargement. Par `evaluate_js`, elle lit
    le chemin de la page et vérifie la présence du formulaire de
    l'assistant. Elle écrit une ligne JSON qui ne contient jamais le
    lien, ferme la fenêtre et sort avec le code 0 ou 1, dans un délai
    borné ;
  - `--webview-check` tourne après l'installation, sur `macos-15`
    (WKWebView) et `windows-2025` (WebView2), comme porte ;
  - une fenêtre impossible à ouvrir fait échouer l'étape, jamais un
    saut silencieux. Si l'impossibilité est structurelle (runner sans
    session graphique), le sous-lot la prouve dans ses « Écarts ».
    INSTALL déclare alors la limite par OS (« connexion dans la fenêtre
    intégrée non testée en CI »), et cette décision est révisée.
- Docs : INSTALL et docs/first-launch.md (cookie du poste de bureau :
  sans `Secure` sur la boucle locale seulement, et pourquoi), README
  (sécurité, SEC-14), CHANGELOG, plan.

**Réviser si** le lanceur doit un jour écouter hors de la boucle
locale, ou si `--webview-check` passe avec `Secure` sur toutes les vues
web visées et que Safari l'accepte aussi : revenir alors à (a).

### I-29 — Lanceur fenêtré sans fenêtre ni dialogue (L7-d)

**Question.** Sans pywebview utilisable ni tkinter, le lanceur fenêtré
reste bloqué une fois le dialogue de repli en échec. Quel comportement
attendre ?

**Analyse.**
- Aujourd'hui, l'échec du dialogue mène à `server_thread.join()` sans
  fin :
  - le processus sert, invisible ;
  - la sortie va dans `launcher.log` (stdout et stderr redirigés), donc
    même un terminal n'affiche rien ;
  - le verrou d'instance reste pris, et le lancement suivant est refusé
    (« instance déjà lancée ») ;
  - il ne reste qu'à tuer le processus.

  C'est un repli silencieux, contraire à AGENTS.md.
- Les cas réels :
  - `silene-desktop` depuis une copie du dépôt sous Linux, sans
    WebKitGTK ni tkinter, ou sans affichage ;
  - Windows sans runtime WebView2, si `MessageBoxW` échoue.
- Le dialogue macOS lance `osascript` avec un délai de 10 s. Un
  utilisateur qui ne clique pas à temps provoque `TimeoutExpired`, que
  le code compte comme un échec alors que le dialogue a été montré.
  Avec la règle retenue, cela arrêterait une application bien démarrée.
- Basculer d'office en `--headless` servirait encore sans rien montrer,
  et sans lien à usage unique. Une option doit garder un seul
  comportement.
- Ouvrir le navigateur du système ajoute un chemin, inutile là où il
  n'y a pas d'affichage, c'est-à-dire précisément ici.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder | Processus invisible, verrou pris, aucune explication |
| (b) Basculer d'office en `--headless` | Sert sans rien montrer : même défaut, avec un message au journal |
| **(c) Sans surface visible : arrêt ; raison sur la sortie d'erreur d'origine et au journal ; code de sortie dédié ; `--headless` nommé comme moyen de servir sans fenêtre** | Erreur explicite ; port et verrou libérés |
| (d) Ouvrir le navigateur du système avant d'abandonner | Chemin nouveau, sans effet sans affichage |

**Retenu : (c).**
- *Surface visible :* une fenêtre pywebview ouverte, ou un dialogue
  montré. Pour `osascript`, le dialogue compte comme montré dès que le
  processus a démarré : un délai dépassé n'est pas un échec.
- *Sans surface :*
  - journal `desktop_no_display` ;
  - sur `sys.__stderr__`, quand il existe, un message qui dit que rien
    n'est servi et donne la commande `silene-desktop --headless`, avec
    l'endroit où lire la clé d'administration ;
  - le message ne contient jamais le lien à usage unique, qui expire de
    lui-même (5 minutes) ;
  - le serveur s'arrête et le verrou est libéré ;
  - code de sortie `3` (`EXIT_NO_DISPLAY`), à côté de `1` (démarrage
    refusé) et `2` (port occupé).
- Un dialogue montré puis fermé ne change pas : le serveur continue,
  puisque le dialogue a donné l'adresse.

**Raisons.** Mieux vaut une erreur explicite qu'un repli silencieux. Un
processus invisible qui garde le verrou est le pire état pour un
utilisateur non technique.

**Conséquences.**
- Code : `app/desktop.py` (repli par dialogue, `show_native_dialog`
  pour macOS, nouveau code de sortie, arrêt du serveur avant de
  rendre la main).
- Tests (pytest) :
  - pywebview absent et dialogue en échec : `launch` rend `3` dans un
    délai borné, le port est libre ensuite, la sortie d'erreur nomme
    `--headless`, et ni la sortie d'erreur ni le journal ne contiennent
    le lien ;
  - `webview.start` qui lève et dialogue en échec : même résultat ;
  - délai d'`osascript` dépassé : compté comme montré ;
  - dialogue montré : le serveur continue (existant).
- Docs : INSTALL et docs/first-launch.md (codes de sortie 1, 2 et 3 ;
  Linux depuis une copie sans WebKitGTK → `--headless`), CHANGELOG,
  plan.

**Réviser si** un contrôle depuis l'interface (INS-06, zone de
notification) ou un repli par le navigateur du système est ajouté :
étudier alors (d).

### I-30 — Signature hors de `desktop` avant la clôture de L7 (L7-d)

**Question.** I-25 n'est pas appliquée : le job `desktop` reçoit encore
des secrets de signature sur un tag publiant. Faut-il l'appliquer dans
L7, avant la clôture du lot ?

**Analyse.**
- État de `release.yml` à `c0d86de` :
  - `desktop`, une porte qui tourne sur tout run et sur les deux OS,
    lit `secrets.APPLE_*` et `secrets.WINDOWS_CERTIFICATE_*` ;
    `SIGN_MACOS` et `SIGN_WINDOWS` s'activent sur un tag publiant dès
    que ces secrets existent ;
  - I-20 à I-23 ne sont pas appliquées non plus : entrée `dry_run`,
    `draft: false`, `PREVIOUS_REF`, `publish-image` et `github-release`
    séparés, sans environnement. Seule I-24 l'est (L7-d).
- Aucun secret n'existe aujourd'hui : le risque est latent. Il devient
  réel dès qu'un humain crée des secrets au niveau du dépôt. Un job sans
  approbation, qui exécute du code de construction tiers (Briefcase,
  pip), les recevrait. Et l'étape `signtool` avec un PFX ne peut de
  toute façon servir à aucun certificat actuel.
- Ces décisions dépendent les unes des autres :
  - les secrets ne vivent dans l'environnement `release` (I-22) que
    pour les jobs qui le nomment (I-25) ;
  - la vérification de cet environnement par `plan` (I-22) doit
    précéder tout job qui le nomme.
- Clore L7 avec une chaîne qui contredit ses décisions rendrait le
  contrat faux. Le premier tag, geste humain, partirait de cette
  chaîne.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Clore L7 ; appliquer I-25 après la candidature SignPath | `desktop` garde ses secrets ; la chaîne contredit I-22 et I-25 au premier tag |
| **(b) Sous-lot L7-e : I-20 à I-25 appliquées avant de cocher L7, les secrets sortis de `desktop` en premier** | Une seule chaîne, conforme, avant tout tag |
| (c) Retirer seulement les étapes de signature de `desktop` ; reporter les jobs de signature | Ferme le risque, mais laisse la place de la signature et le test de l'installateur signé à refaire plus tard |

**Retenu : (b).** I-25 s'applique dans L7, avant sa clôture. I-20 à
I-23 aussi, puisqu'elles sont dans le même état, ainsi que I-26 à I-29.

**Raisons.** Une chaîne de publication doit être conforme avant le
premier tag, pas après. Retirer les secrets de `desktop` ne coûte rien
et ferme le risque latent avant qu'un humain ne le rende réel.

**Conséquences.**
- Plan : nouveau sous-lot **L7-e**, « Chaîne de publication conforme
  (I-20 à I-25) et suites de L7-d (I-26 à I-30) ». L7 n'est coché que
  quand L7-e est vert. Ordre interne :
  1. `desktop` sans aucune expression `secrets.` ni étape de signature ;
  2. vérification de l'environnement par `plan`, et job `publish`
     fusionné (I-22) ;
  3. brouillon transitoire (I-21), relance (I-20), TST-19 strict
     (I-23) ;
  4. `sign-windows` et `sign-macos`, et test d'installation sur
     l'installateur signé (I-25) ;
  5. I-26 à I-29.
- Tests :
  - aucune expression `secrets.` dans `desktop` ni dans aucune porte ;
  - plus de `signtool`, de `.pfx` ni de `WINDOWS_CERTIFICATE_*`
    (I-25) ;
  - `test_no_secret_outside_publication_and_signing` réécrit en
    conséquence.
- Les chemins signés ne tournent pas tant que les comptes manquent. Ils
  sont vérifiés de façon statique (tests, actionlint), et les « Écarts
  L7-e » le déclarent. Le premier run signé vient après la mise en place
  humaine (I-25).
- docs/signing.md : dès maintenant, un avertissement « aucun secret de
  signature au niveau du dépôt » ; après L7-e, la procédure par
  l'environnement `release`.
- **BLOQUÉ (humain)** : ne créer aucun secret de signature (`APPLE_*`,
  `WINDOWS_CERTIFICATE_*`, `SIGNPATH_*`) au niveau du dépôt, ni avant
  ni après L7-e. Ils vont seulement dans l'environnement `release`, une
  fois L7-e fusionné. Ne pousser aucun tag avant cette fusion.

**Réviser si** L7-e montre qu'une des décisions I-20 à I-25 est
inapplicable telle quelle (par exemple, si le jeton du job ne peut pas
lire l'environnement depuis `plan`). Cet écart revient seul à
l'arbitrage, sans retenir les autres décisions.

### I-31 — Autorité de la configuration : révisions et fichier graine (L6-b)

Arbitrages I-31 à I-38 : agent d'analyse mandaté, 15 décembre 2026,
sur les arbitrages ouverts A1 à A8 du lot L6 (« Arbitrages ouverts » du
[plan](./plan-v1.md)) et sur deux précisions de L6-b écrites sans
arbitrage (I-32).

**Question (A1).** OPS-01 et I-11 introduisent des révisions immuables
et un pointeur `config/active.json`. Aujourd'hui, la configuration est
un fichier : `SILENE_HOME/config/silene.yaml`, ou le chemin de
`SILENE_CONFIG_PATH`. Le manifeste k8s y monte une ConfigMap en lecture
seule, sur `SILENE_HOME/config` ; `docker-compose.yml` monte
`examples/config.docker.yaml` en lecture seule au même chemin ;
`install.sh` (par `silene init`) et le lanceur de bureau l'écrivent une
fois. Une fois les révisions en place, qu'est-ce qui fait foi ?

**Analyse.**
- *Le fichier fait foi, les révisions ne sont qu'un historique :* deux
  écritures à tenir d'accord ; le pointeur atomique d'OPS-01 ne désigne
  plus rien ; sous une ConfigMap en lecture seule, ni l'interface ni le
  retour arrière ne peuvent écrire. Contraire à OPS-01.
- *Les révisions font foi :* une seule source, celle qu'écrit le service
  de publication (compare-and-swap, contrôles, `publication.revision`).
  Reste à dire ce que devient le fichier.
- *Fichier réimporté quand son empreinte change* (recommandation du
  planificateur) :
  - fichier et révisions divergent dès le premier changement fait dans
    l'interface (mapping, politique, suspension, dépublication) : le
    fichier n'en sait rien ;
  - à la retouche suivante du fichier, même sans rapport (un délai
    d'attente), l'import remplace tout l'état actif par le fichier. Une
    suspension d'urgence (SEC-05), une dépublication ou un resserrement
    de politique faits dans l'interface sont annulés au redémarrage, sans
    que personne l'ait demandé : l'élargissement silencieux qu'I-11 et
    I-19 interdisent ;
  - après une restauration (I-33) sur une installation dont le fichier a
    une autre empreinte que celle de l'archive, l'import défait la
    restauration au démarrage suivant ;
  - l'import a lieu au démarrage, sans personne devant l'écran pour
    confirmer un élargissement.
- *Graine importée une fois, puis import explicite :* le fichier ne crée
  que la révision 1 ; un changement ultérieur est détecté, signalé, et
  appliqué par une action humaine qui passe par les contrôles du retour
  arrière (I-32). Le cas GitOps (ConfigMap modifiée) demande une
  commande de plus ; Docker et Kubernetes sont optionnels (§4.1).
- *État actuel des manifestes :* avec `readOnlyRootFilesystem: true` et
  un seul volume sur `SILENE_HOME/data`, ni `config/`, ni `secrets/`, ni
  `backups/` ne sont inscriptibles dans le pod. La sauvegarde avant
  migration d'I-12 y échouerait déjà, et l'interface ne peut rien
  enregistrer. Sous compose, `config/` est dans la couche du conteneur :
  des révisions y seraient perdues à la recréation.
- Une ConfigMap montée en répertoire passe par un lien symbolique
  (`..data/silene.yaml`) : le refus des liens symboliques prévu pour
  `SILENE_HOME/config` ne peut pas s'appliquer à la graine.
- Aucune release n'existe : renommer `SILENE_CONFIG_PATH` ne casse
  personne (AGENTS.md : la cohérence d'abord).

**Options.**

| Option | Conséquence |
|---|---|
| (a) Le fichier fait foi ; révisions en historique | Deux sources ; rien d'inscriptible sous une ConfigMap ; contraire à OPS-01 |
| (b) Révisions seules ; plus de fichier | Plus de déploiement déclaratif ; k8s et compose passent par l'assistant |
| (c) Révisions ; fichier graine réimporté quand son empreinte change | Une retouche du fichier annule au redémarrage les changements de l'interface, suspensions et dépublications comprises |
| **(d) Révisions ; graine importée en révision 1 seulement, puis changement signalé et importé par une action explicite, sous les contrôles du retour arrière** | Une source ; aucun élargissement au démarrage ; une commande de plus en GitOps |

**Retenu : (d).** L'option (c), recommandée par le planificateur, est
écartée pour l'annulation silencieuse qu'elle permet.
- *Autorité :* la révision que désigne `config/active.json` est la
  configuration, partout : service, CLI, `Layout.current()` des
  sauvegardes, `selfcheck`.
- *Graine :* `SILENE_CONFIG_PATH` devient `SILENE_CONFIG_SEED`, lue par
  `app/env.py`.
  - Une variable `SILENE_CONFIG_PATH` encore posée fait refuser le
    démarrage, par un message qui nomme `SILENE_CONFIG_SEED` et le
    changement de sens (comme `proxy:` pour `network`, I-16).
  - La graine est lue par son contenu, jamais écrite. Elle peut vivre
    hors de `SILENE_HOME` et être un lien symbolique (ConfigMap).
- *Révision 1,* au premier démarrage sans révision, après la sauvegarde
  d'I-12 s'il y a des données, dans cet ordre :
  1. `SILENE_HOME/config/silene.yaml` s'il existe (installation
     antérieure à L6-b) : importé, puis renommé `silene.yaml.imported`,
     pour qu'une retouche ne laisse pas croire qu'elle s'applique ;
  2. sinon la graine, si elle est déclarée ;
  3. sinon rien, comme aujourd'hui sans configuration ; `silene init`
     écrit désormais la révision 1.

  L'import passe par les validations du chargement et par
  `publication.service.apply_config` (capacités, niveau). La révision
  note son origine (`legacy`, `seed`, `init`) et l'empreinte SHA-256 du
  fichier importé.
- *Ensuite,* l'empreinte de la graine est comparée à celle du dernier
  import, au démarrage et à chaque lecture du tableau de bord :
  - différente : avertissement au journal, `conseil` dans la zone
    Maintenance (« le fichier de configuration déclaré a changé ; il
    n'est pas appliqué »), état dans `GET /admin/v1/config/revisions` et
    dans `silene config status` ; rien n'est appliqué ;
  - application par `silene config import` (la graine, ou un fichier
    nommé, en CLI seulement), par `POST /admin/v1/config/import` et par
    un bouton de la page « Historique » du mode expert. L'API et la page
    n'importent que la graine déclarée, jamais un chemin reçu ;
  - l'import crée une nouvelle révision selon les règles du retour
    arrière (I-32) : état de service conservé, contrôle d'élargissement,
    `409 import_widens` sans confirmation explicite.
- *Déploiements :*
  - k8s : ConfigMap montée en lecture seule sous `/etc/silene/seed/`,
    `SILENE_CONFIG_SEED=/etc/silene/seed/silene.yaml` ; le volume
    persistant couvre tout `SILENE_HOME` (`/var/lib/silene` : `config/`,
    `secrets/`, `data/`, `backups/`), plus seulement `data/` ;
    `readOnlyRootFilesystem` reste ;
  - compose : volume nommé sur `/var/lib/silene` ; graine
    `./examples/config.docker.yaml` montée en lecture seule sur
    `/etc/silene/seed.yaml` ;
  - archive serveur, poste de bureau, mode utilisateur : pas de graine.

**Raisons.**
- Une seule source de vérité, celle qu'écrit le service de publication :
  c'est elle qui rend atomiques le pointeur, les secrets et le retour
  arrière (OPS-01).
- Aucun changement d'exposition au démarrage sans un humain qui le voit
  (I-11, I-19 ; INS-08 : « aucun changement de politique d'exposition
  silencieux »).
- La graine garde le déploiement déclaratif pour la première
  installation, son usage principal.

**Conséquences.**
- L6-b : `get_config_path()` cède la place à un lecteur de la révision
  active ; les tests et scripts qui posent `SILENE_CONFIG_PATH` (17
  fichiers) passent à `SILENE_CONFIG_SEED` ou à `silene init` ;
  `user_errors.py` ne renvoie plus à `config/silene.yaml`.
- Tests :
  - graine importée en révision 1 ; graine modifiée → `conseil`,
    révision active inchangée au redémarrage ;
  - suspension faite dans l'interface, graine modifiée, redémarrage :
    toujours suspendu ;
  - `silene config import` qui élargit → `409 import_widens`, accepté
    avec confirmation ;
  - `SILENE_CONFIG_PATH` posée → démarrage refusé, message avec le
    nouveau nom ;
  - graine en lien symbolique acceptée ; `silene.yaml` antérieur importé
    puis renommé ;
  - test statique du manifeste k8s : volume inscriptible sur
    `SILENE_HOME`, ConfigMap hors de `SILENE_HOME`.
- docker-e2e : la configuration de l'image précédente devient la
  révision 1.
- Docs : INSTALL (graine, `silene config import`, k8s, compose), README,
  CHANGELOG (variable renommée), commentaires du manifeste k8s.

**Réviser si** un déploiement multi-instance ou entièrement déclaratif
(GitOps sans interface) entre dans le périmètre. Il faudrait alors un
mode « déclaré » où le fichier fait foi et où l'interface ne modifie plus
la configuration : jamais les deux à la fois.

### I-32 — Retour arrière : numérotation, état de service et élargissement (L6-b)

**Question.** Le plan (L6-b) pose deux précisions sans arbitrage :
(1) un retour arrière crée une nouvelle révision et `publication.revision`
ne recule jamais ; (2) au contrôle d'élargissement, un écart non classé
compte comme plus large. Les tenir ? Et que fait un retour arrière de
l'état de service (en service, suspendu, dépublié) ?

**Analyse.**
- *Numérotation.*
  - `publication.revision` entre dans les ETag et dans les jetons de
    reprise OAI (TST-08). Revenir à un numéro déjà servi ferait accepter
    un ETag ou un jeton émis pour un autre contenu : un 304 sur une
    réponse périmée, une reprise OAI sous une autre politique.
  - `with_revision` donne déjà « inchangé ou +1 » : il suffit que le
    retour arrière passe par `apply_config`.
  - Un numéro de révision de configuration réutilisé rendrait ambigus
    les jobs et les contextes de requête qui le portent (OPS-02).
- *Écarts non classés.*
  - Les axes nommés (statut, périmètre, matrice champ × usage, capacités
    anonymes, OAI) ne couvrent pas tout : une autre source ou une autre
    collection (`backend`), CORS, IIIF, un champ ajouté plus tard au
    modèle.
  - Compter l'inconnu comme plus large est la seule règle sûre.
  - Appliquée à toute la configuration, elle demanderait une
    confirmation pour un délai d'attente ou un niveau de journal ; la
    confirmation deviendrait un réflexe.
- *État de service.* `publication.status` mêle l'état de service
  (`unpublished`, `suspended`, en service) et le mode d'accès (`private`,
  `partners`, `public`). Restaurer l'état de la révision k :
  - lèverait une suspension sans passer par `resume()`, donc sans le
    refus `409 visibility_stale` d'I-15 ni la raison
    `restored_from_backup` d'I-19 et d'I-33. Une confirmation
    d'élargissement n'y supplée pas : elle ne vérifie pas la fraîcheur ;
  - republierait une installation dépubliée (L6-g) ;
  - ou dépublierait en douce, ce qui n'est pas plus voulu.

  Le mode d'accès, lui, fait partie de la politique : revenir de
  `public` à `partners` est un retour arrière légitime.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Restaurer la révision k telle quelle, numéros compris | ETag et jetons OAI réutilisés ; suspension levée hors de `resume()` |
| (b) Nouvelle révision, numéros croissants, contenu de k entier (état de service compris) sous confirmation | Numéros sûrs ; une confirmation contourne I-15 |
| **(c) Nouvelle révision, numéros croissants ; état de service de l'active conservé ; mode d'accès et politique de k sous contrôle d'élargissement ; écart non classé = plus large, sur toute la configuration hors d'une liste explicite de champs neutres** | Numéros sûrs ; ni levée de suspension ni (dé)publication par retour arrière ; confirmation réservée à l'exposition |

**Retenu : (c).** Les deux précisions du plan sont confirmées et
complétées.
- *Numéros :* un retour arrière crée la révision n+1 au contenu de k, par
  `apply_config` (contrôles, compare-and-swap). Sur une installation, ni
  `publication.revision` ni le numéro de révision de configuration ne
  reculent ni ne sont réutilisés, restauration comprise (I-33).
- *État de service conservé,* au retour arrière comme à l'import (I-31) :
  - `unpublished` reste `unpublished` ; `suspended` reste `suspended`,
    raison gardée ; en service reste en service ;
  - le mode d'accès de k s'applique à `status` si l'active est en
    service, à `resume_status` si elle est suspendue : `resume()`
    l'appliquera ensuite, sous la garde d'I-15 ;
  - une révision k sans mode d'accès (jamais publiée) garde celui de
    l'active ;
  - publier, suspendre, reprendre et dépublier restent les seules
    opérations qui changent l'état de service.
- *Élargissement :*
  - la comparaison porte sur la configuration effective entière, sauf
    une liste explicite de champs neutres (délais, tentatives,
    journalisation, rétention…), tenue dans le code à côté du
    classificateur. Les chemins de stockage, d'abord rangés ici, n'en
    sont pas : un retour arrière ou un import garde celui de l'active,
    comme l'état de service (I-39) ;
  - chaque axe classé (mode d'accès, périmètre, matrice champ × usage,
    capacités anonymes, OAI) dit plus large, égal ou plus étroit ;
  - tout autre écart hors des champs neutres compte comme plus large, en
    particulier un changement de source (connecteur, URL, index,
    collection).
- *Confirmation :* `409 rollback_widens` (`409 import_widens` pour I-31)
  avec la liste des axes élargis, en codes stables. La confirmation nomme
  la paire (révision active, révision cible) ; si l'active a changé
  entre-temps, `409 conflict` et nouveau contrôle.

**Raisons.**
- Des numéros monotones gardent sans ambiguïté ETag, jetons OAI,
  contextes de requête et jobs, sans rien de plus que ce que fait déjà
  `with_revision`.
- L'état de service a ses propres gardes (I-15, I-19, SEC-05) : un
  retour arrière n'a pas à les contourner, même confirmé.
- « Inconnu = plus large » est sûr ; la liste neutre explicite garde la
  confirmation rare, donc lue.

**Conséquences.**
- L6-b : le classificateur et la liste neutre vivent dans un module de
  service ; un test statique parcourt chaque champ d'`AppConfig`, bloc
  par bloc : un champ ni neutre ni couvert par un axe compte comme plus
  large, et la liste neutre ne peut grandir que par un changement relu
  du test.
- L'axe « statut » de la liste du plan devient « mode d'accès ».
- Tests :
  - retour arrière vers k : révision n+1, `publication.revision`
    strictement croissante, contenu de k ;
  - active suspendue → reste suspendue, `resume_status` = mode de k,
    `resume()` refusé sur miroir périmé ; active dépubliée → reste
    dépubliée ;
  - chaque axe qui élargit, et un changement de source, refusés sans
    confirmation ; un champ neutre seul passe sans confirmation ;
  - confirmation pour (n, k) refusée si l'active est devenue n+1.

**Réviser si** des exploitants demandent qu'un retour arrière reprenne
une publication suspendue en une seule action : il faudrait y rejouer les
gardes de `resume()`, pas les contourner.

### I-33 — Restauration depuis l'interface ; suspension par révision (L6-c ; révise I-19)

**Question (A2, A3).**
- A2 : §5.1 exclut le terminal du parcours simple. Comment restaurer une
  sauvegarde depuis l'interface, alors que `silene update restore` exige
  le service arrêté ?
- A3 : la clause « Réviser si » d'I-19 prévoyait d'inscrire la
  suspension comme une révision une fois I-11 livrée. Faut-il le faire ?

**Analyse.**
- *Restaurer à chaud* (fermer les bases, échanger, rouvrir) : requêtes
  en vol, adaptateur et ordonnanceur à drainer ; sous Windows, des
  fichiers SQLite ouverts qu'on ne peut ni renommer ni supprimer. Une
  panne entre deux échanges laisserait un mélange, ce que TST-17 et
  l'acceptation de L6-c interdisent.
- *Préparer en service, basculer au démarrage :* tout ce qui peut échouer
  (lecture, sommes, format, place, extraction) se fait pendant que
  Silene sert, sans rien changer. La bascule a lieu au seul moment où
  aucune base n'est ouverte, celui où I-12 migre déjà.
- *Redémarrer depuis l'interface* n'a de sens que si quelqu'un relance
  le processus :
  - systemd : `Restart=on-failure` ne relance pas une sortie en 0 ;
  - lanceur de bureau : il possède le processus et peut relancer son
    serveur ;
  - k8s (`restartPolicy: Always`) relance toujours ; compose seulement
    avec `restart:` ;
  - `silene start` en mode utilisateur : personne.

  Un bouton qui arrête un service que rien ne relance fabrique une
  panne.
- *Marqueur d'I-19 :* un fichier à part, lu au démarrage suivant, qui
  suspend par `apply_config`. Avec les révisions, la suspension peut
  faire partie de l'état restauré lui-même. Il n'y a plus d'instant où
  l'état restauré est actif sans être suspendu, ni de démarrage refusé
  parce que la suspension a échoué : elle échoue avec la bascule.
- Aucune release n'existe, donc aucune version installée n'écrit le
  marqueur : le garder par compatibilité serait du code mort.
- *Numérotation :* une archive porte ses révisions et sa
  `publication.revision`, souvent plus anciennes que celles de l'état
  remplacé. Sur la même installation, la clé HMAC OAI (hors archive) et
  les caches des clients survivent : I-32 s'applique.
- Une restauration remplace les données présentes : depuis l'interface,
  le mauvais fichier choisi par erreur ne doit pas être irréversible.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Restauration à chaud | Drainage ; fichiers ouverts sous Windows ; mélange possible |
| **(b) Archive vérifiée et préparée en service ; bascule journalisée au démarrage suivant, avant l'ouverture des bases ; révision `suspended` écrite dans la bascule ; redémarrage proposé seulement sous un superviseur connu** | Aucun mélange ; suspension atomique avec l'état restauré ; marqueur supprimé |
| (c) Terminal seulement (service arrêté) | Contraire à §5.1 sur le poste |
| (d) (b) en gardant le marqueur d'I-19 | Deux mécanismes ; un instant non suspendu possible entre bascule et lifespan |

**Retenu : (b)**, recommandations A2 et A3 du planificateur, précisées.
- *Préparation* (interface, API admin, ou CLI quand le service tourne) :
  - vérification de l'archive (sommes, `contains_secrets`), refus d'un
    format plus récent, place vérifiée ;
  - sauvegarde automatique de l'état présent (`auto-pre-restore-*`,
    format I-10) : une restauration se défait par une autre ;
  - extraction dans `SILENE_HOME/restore/staged-<id>/`, puis écriture
    atomique de `restore/pending.json`, en dernier ;
  - annulable depuis l'interface tant que le service n'a pas redémarré.
- *Bascule,* au démarrage suivant, dans le prédémarrage de `silene run`,
  `silene start` et du lanceur de bureau, avant la migration d'I-12 et
  avant l'ouverture de toute base :
  1. journal `restore/switch.json` écrit d'abord ; état remplacé déplacé
     dans `restore/replaced-<date>/`, état préparé mis en place (bases,
     révisions) ;
  2. si la révision active restaurée est en service : nouvelle révision
     `suspended`, `resume_status` = son mode d'accès, raison
     `restored_from_backup: <archive>` ; numéro de révision et
     `publication.revision` = le plus grand de l'archive et de l'état
     remplacé, plus un (I-32) ;
  3. pointeur, puis suppression du journal et de `pending.json`.

  Un démarrage qui trouve le journal défait la bascule (état remplacé
  remis), puis la retente une fois ; un second échec abandonne la
  restauration préparée, avec un `incident` au tableau de bord. Jamais
  un mélange. Un processus lancé autrement (uvicorn direct) refuse de
  démarrer tant qu'un journal ou une restauration préparée existe, en
  nommant `silene run`.
- *Marqueur d'I-19 supprimé :* `restore_pending.json` et
  `restore_marker.apply_pending` disparaissent.
  - `silene update restore` et `silene backup restore`, service arrêté :
    préparation et bascule tout de suite, même code.
  - `silene update mark-restored` (copie brute remise par
    `install.sh --rollback`) écrit seulement la révision `suspended`.
  - L'exemption d'I-19 ne change pas : `--rollback` d'une mise à jour et
    restauration interne d'une migration échouée n'écrivent rien.
- *Redémarrage :* l'interface propose « Redémarrer maintenant » seulement
  si un superviseur relancera le processus :
  - unité systemd : `Environment=SILENE_SUPERVISOR=systemd` et
    `RestartForceExitStatus=75` ; Silene sort en 75 (`EX_TEMPFAIL`)
    après drainage ;
  - lanceur de bureau : drapeau en mémoire (comme I-28) ; il relance son
    serveur ;
  - conteneur : `SILENE_SUPERVISOR=container`, posé par le manifeste k8s
    et par compose (qui reçoit `restart: unless-stopped`) ;
  - sinon, pas de bouton : un texte « arrêtez puis relancez Silene »,
    avec la commande du mode courant.

  `SILENE_SUPERVISOR` est lue par `app/env.py` ; elle ne fait
  qu'afficher un bouton et n'ouvre aucun droit.
- La règle d'I-19 ne change pas : toute restauration manuelle laisse la
  publication suspendue, et la reprise est manuelle, refusée sur un
  miroir périmé (I-15). Seul son mécanisme change.

**Raisons.**
- La bascule hors service est la seule qui tienne TST-17 et l'acceptation
  de L6-c (« panne pendant la bascule : état antérieur intact ») sur les
  trois OS.
- Une suspension écrite avec l'état restauré ne peut pas manquer ; un
  marqueur le pouvait.
- Un bouton de redémarrage qui arrête sans relancer serait une panne
  fabriquée par l'interface.

**Conséquences.**
- L6-c : `app/update/restore_marker.py` et ses appels supprimés.
- Tests :
  - ceux d'I-19 réécrits sur la révision : suspendu dès le démarrage,
    raison, reprise acceptée sur miroir frais, `409 visibility_stale`
    sur miroir périmé, `--rollback` sans révision ajoutée ;
  - panne injectée à chaque étape de la bascule (avant, pendant, après
    le pointeur) : état antérieur ou restauré complet, jamais un
    mélange ;
  - annulation d'une restauration préparée ; `publication.revision`
    après restauration supérieure à celle de l'état remplacé ;
  - bouton absent sans `SILENE_SUPERVISOR` ; sortie 75 relancée sous un
    systemd réel (`test-systemd.sh`).
- Unité systemd, manifeste k8s, compose : variables et `restart:`
  ci-dessus.
- Docs : INSTALL (restauration depuis l'interface, redémarrage selon le
  mode), CHANGELOG ; « Écarts L7-b » du plan renvoie à I-33 pour le
  marqueur.

**Réviser si** un mode de déploiement sans superviseur devient courant
(le bouton y manque), ou si une instance qu'on ne peut pas redémarrer
demande une restauration à chaud.

### I-34 — Rétention des sauvegardes manuelles (L6-c)

**Question (A5).** OPS-04 demande une « rétention bornée ». I-10 ne borne
que les sauvegardes automatiques (7). Que faire des manuelles ?

**Analyse.**
- Supprimer d'office une sauvegarde qu'un humain a demandée, c'est
  détruire en silence ce qu'il croit avoir. La plus ancienne est souvent
  celle qu'on garde exprès (avant un grand changement).
- Laisser croître sans limite remplit le disque. Le premier effet
  visible serait le refus de la sauvegarde avant migration
  (`update_insufficient_space`, I-12), donc d'une mise à jour :
  explicite, mais tardif.
- Un quota qui refuse la création force un choix humain, mais au mauvais
  moment : juste avant une opération risquée.
- Les manuelles se téléchargent (export) : les garder hors de la machine
  est l'usage à recommander.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder les N dernières manuelles (N = 10) | Suppression silencieuse d'une sauvegarde voulue |
| (b) Quota de taille, création refusée au-delà | Refus au moment d'une opération risquée |
| **(c) Jamais supprimées d'office ; place vérifiée avant chaque création ; conseil, puis incident, au tableau de bord** | Aucune perte silencieuse ; la borne est une décision humaine, signalée tôt |

**Retenu : (c)**, recommandation du planificateur, avec un seuil
d'incident.
- Manuelles (`manual-*`) : supprimées seulement par l'exploitant
  (interface, API, `silene backup delete`).
- Automatiques (`auto-*`, dont `auto-pre-restore-*` d'I-33) : 7 gardées
  (I-10) ; l'élagage ne touche jamais une manuelle.
- Création refusée sans rien écrire si la place manque
  (`backup_insufficient_space`, même calcul qu'I-12).
- Tableau de bord, zone Maintenance :
  - `conseil` au-delà de 10 manuelles, avec leur taille totale et
    l'action « télécharger, puis supprimer les plus anciennes » ;
  - `conseil` quand la place libre passe sous la taille de la plus
    grosse sauvegarde ;
  - `incident` quand la place libre ne permet plus la sauvegarde avant
    migration (calcul d'I-12) : la prochaine mise à jour serait refusée.
- Lecture de « rétention bornée » : une règle écrite et visible
  (automatiques : 7 ; manuelles : décision de l'exploitant, alertée),
  pas une suppression automatique.

**Raisons.** Une sauvegarde est ce qu'on veut retrouver quand le reste a
échoué : elle ne se perd jamais sans qu'un humain l'ait voulu. Les
alertes portent la borne avant qu'elle ne bloque une mise à jour.

**Conséquences.**
- L6-c et L6-d : préfixes, code d'erreur, trois indicateurs.
- Tests : douze manuelles et une place qui baisse → aucune supprimée,
  `conseil` puis `incident` ; l'élagage des automatiques laisse les
  manuelles.
- INSTALL : rétention et procédure d'effacement (OPS-04).
- La lecture de « rétention bornée » est soumise au mainteneur avec la
  validation de la spécification V1 ; elle ne bloque pas la boucle.

**Réviser si** des pilotes laissent le disque se remplir malgré les
alertes : on ajouterait un plafond configurable, désactivé par défaut.

### I-35 — Langue des messages d'erreur (L6-e)

**Question (A7).** §5.1 veut FR et EN sur tous les écrans et toutes les
erreurs ; §14 veut des « erreurs machine stables indépendamment de la
langue ». L'API doit-elle traduire ses messages ?

**Analyse.**
- Les clients de l'API publique sont des programmes : ils lisent le code
  (SPECS §24), pas la phrase. Une phrase traduite selon
  `Accept-Language` rendrait le corps variable, donc l'ETag et les
  caches aussi.
- L'OAI-PMH a ses codes et ses messages, définis par le protocole.
- L'interface d'administration est le lieu des humains, et elle connaît
  la langue choisie.
- Les messages `AppError` sont en anglais et parfois techniques (noms de
  champ, URL) ; `user_errors.py` a commencé un catalogue, en anglais.
- Les `details` peuvent porter des valeurs venues de la source : les
  interpoler dans un texte d'interface exige l'échappement.

**Options.**

| Option | Conséquence |
|---|---|
| (a) API traduite selon `Accept-Language` | Contrat variable, caches par langue, deux catalogues côté API |
| **(b) API : message anglais et code stable ; interface : texte du catalogue `errors.<code>` dans sa langue** | Contrat stable ; traduction là où sont les humains |
| (c) Les deux | Le coût de (a) sans besoin |

**Retenu : (b).**
- API publique, API admin, OAI-PMH et CLI : messages anglais, codes
  stables (§14) ; aucun `Accept-Language` lu pour les erreurs.
- Interface :
  - texte `errors.<code>` (ou `errors.<code>.<sujet>` quand
    `user_errors.py` distingue un sujet), en FR et en EN, avec une
    action proposée ;
  - valeurs de `details` interpolées et échappées (gabarits à
    échappement automatique) ;
  - le message anglais de l'API n'apparaît qu'en mode expert, à côté du
    texte traduit.
- Code sans entrée au catalogue : texte générique traduit, avec le code,
  et une ligne au journal ; jamais le message anglais seul en mode
  simple. Le test statique de L6-e (chaque code qui peut atteindre
  l'interface a ses deux entrées) fait de ce cas une anomalie.
- `user_errors.py` devient la table (code, sujet) → clé de catalogue ;
  ses textes passent au catalogue i18n.

**Raisons.** Le contrat reste le même pour tous les clients ; la langue
est l'affaire de l'interface, qui la connaît.

**Conséquences.** L6-e : catalogue, balayage AST des codes, test FR/EN ;
aucun changement de l'API publique ni de SPECS §24. README (erreurs).

**Réviser si** un client humain de l'API publique (un portail sans
interface propre) demande des messages traduits : ce serait un champ en
plus, jamais à la place du message anglais.

### I-36 — Périmètre du parcours simple (L6-f)

**Question (A4).** Quelles sources l'assistant simple (§5.2, écrans 0 à
6, sans vocabulaire technique) prend-il en charge, et que devient
SPECS §26 ?

**Analyse.**
- Omeka S (L4), l'OAI-PMH générique (I-6, acquittement
  `verified_public_surface`) et les fichiers (I-8) se décrivent en termes
  métier : une adresse ou un fichier, des collections, des notices.
- ES, OpenSearch et Solr (D-1 : lecture directe seulement) exigent de
  nommer un index, des champs et leurs types : le vocabulaire que §5.1
  bannit du mode simple. Leurs exploitants sont des services
  informatiques, que l'assistant générique actuel (8 étapes) sert déjà.
- Les profils de L5 (Koha, PMB, AtoM, CollectiveAccess, SRU) ne sont pas
  qualifiés : sans profil, un entrepôt Koha est un OAI-PMH générique.
- SPECS.md est la spécification en vigueur (AGENTS.md). Son §26 décrit
  sept écrans « au minimum », dans un vocabulaire d'index (« liste
  index/collections »).
  - La configuration experte les tient tous, pour toute source.
  - Le parcours simple en tient le contenu (connexion, collections,
    mapping, profil d'exposition, accès, test) en langage métier.
  - Réécrire §26 sur les écrans 0 à 6 reviendrait à faire entrer §5.2 de
    la proposition V1 dans la spécification en vigueur, ce que seul le
    mainteneur peut faire en validant la proposition.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Simple : Omeka S, OAI-PMH générique, fichiers ; ES, OS, Solr en configuration experte ; chaque profil L5 rejoint le simple une fois qualifié** | §5.1 tenu ; rien de technique dans le simple |
| (b) Toutes les sources dans le simple | Vocabulaire d'index dans le simple, contraire à §5.1 |
| (c) Omeka S seul | OAI-PMH et fichiers, les cas les plus courants, passent par l'expert |

**Retenu : (a)**, avec une correction au plan : SPECS §26 est
**amendé, pas réécrit**.
- Écran 1 : ES, OS ou Solr détecté → explication et lien vers la
  configuration experte, jamais un échec.
- Un profil L5 qualifié au niveau A entre dans le parcours simple par le
  registre (§6.1), sans nouvel arbitrage.
- SPECS §26 reçoit une note : les sept écrans sont tenus par la
  configuration experte ; le parcours simple les couvre pour les sources
  reconnues, en langage métier (renvoi à la spécification V1, §5.2). La
  réécriture de §26 sur les écrans 0 à 6 attend la validation de la
  spécification V1.

**Raisons.** §5.1 interdit le vocabulaire d'index en mode simple ; les
sources qui l'exigent ont des exploitants techniques ; et la
spécification en vigueur ne change pas par un arbitrage d'exécution.

**Conséquences.** L6-f : chaque classe du corpus de détection mène à son
parcours (simple, expert, fiche INS-13) ; une URL ES mène à
l'explication et à l'expert, jamais au simple. SPECS §26 amendé, README
(parcours).

**Réviser si** le mainteneur valide la spécification V1 (réécrire alors
§26), ou si le panel (L8) montre des exploitants ES, OS ou Solr non
techniques.

### I-37 — Sélection des collections à l'écran 2 (L6-f)

**Question (A6).** La sélection des collections règle-t-elle ce que
Silene copie (moissonnage sélectif), ou ce qu'il publie d'une copie
complète ?

**Analyse.**
- *Moissonnage sélectif* (sets OAI, `item_set_id` d'Omeka S) :
  - en OAI-PMH, la plupart des entrepôts ne signalent pas comme supprimée
    dans un set une notice qui en sort. Une notice retirée d'une
    collection publiée (déplacée vers un set interne, devenue privée)
    resterait au miroir, et servie. Les gardes de visibilité (I-6, DP-9)
    supposent de voir l'appartenance courante de chaque notice ;
  - « notices sans collection » ne se moissonne pas par set ;
  - une notice dans plusieurs sets est vue plusieurs fois ;
  - élargir la sélection demande un nouveau moissonnage.
- *Copie complète, périmètre de publication* (L1,
  `app/publication/scope.py`) :
  - chaque moissonnage voit les sets courants de chaque notice : une
    sortie de collection est vue au passage suivant ;
  - changer la sélection change la publication sans recopie (nouvelle
    révision, I-32) ;
  - coût : la première copie est entière (charge sur la source, place) ;
    les suivantes sont incrémentales (`from`), d'une charge comparable.
- Ce qui est copié sans être publié est public à la source (Silene ne lit
  que la surface publique, I-6) : la copie complète n'expose rien de
  plus, elle garde davantage.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Moissonnage sélectif | Moins de charge et de place ; sorties de collection invisibles en OAI, donc servies |
| **(b) Copie complète ; la sélection est le périmètre de publication** | Sorties de collection vues ; aucune recopie ; première copie plus lourde |
| (c) Sélectif quand la source le permet, complet sinon | Deux sémantiques de visibilité selon la source |

**Retenu : (b)**, recommandation du planificateur.
- Rien de présélectionné (INS-05 : privé par défaut). Passage de
  l'écran 2 : au moins une collection, ou une collection vide
  explicitement acceptée (§5.2).
- « Notices sans collection » est une entrée comme les autres. Son
  compte, comme tout compte, n'est affiché que mesuré (API de la source,
  ou synchronisation) ; sinon « inconnu » (§13.1), jamais une
  soustraction de comptes par set.
- Avant la première copie : place estimée et vérifiée (INS-07, INS-12) ;
  un volume inconnu est affiché comme inconnu.
- En mode direct (I-5), la même sélection est le même périmètre,
  appliqué à la requête.

**Raisons.** La sûreté de la visibilité l'emporte sur la place : une
notice sortie d'une collection publiée doit cesser d'être servie, et
seul un moissonnage complet le garantit en OAI-PMH.

**Conséquences.**
- L6-f : écran 2 sur le périmètre de L1.
- Tests sur le bouchon OAI (deux sets) : une notice qui passe du set
  publié à l'autre cesse d'être servie après la synchronisation
  suivante ; changer la sélection ne lance aucun job de copie ; aucun
  compte « sans collection » déduit.
- TODO explicite : moissonnage sélectif en configuration experte pour
  les très gros entrepôts, après mesure (L8).

**Réviser si** la mesure de L8 montre une première copie inacceptable
pour une source réelle (charge ou place). Un moissonnage sélectif expert,
assorti d'un moissonnage complet périodique pour la visibilité, serait
alors à arbitrer.

### I-38 — Désinstallation du poste (L6-g)

**Question (A8).** INS-09 : « désinstallation avec choix de
conserver/exporter les données ou de les supprimer ; expliquer
l'impact ». Le MSI garde les données ; le `.pkg` macOS n'a pas de
désinstalleur. Où placer ce choix ?

**Analyse.**
- MSI : un dialogue de choix demande un modèle WiX dérivé de celui de
  Briefcase, et une désinstallation silencieuse (`/qn`) ne peut rien
  demander. Effacer les données depuis le MSI est faisable, mais sans
  export préalable.
- `.pkg` : macOS n'offre aucun désinstalleur ; un script fourni serait
  un outil en terminal, contraire à §5.1.
- Silene, lui, peut expliquer l'impact (clés, miroir, API), exporter
  (L6-c) et effacer, dans la langue choisie, avec confirmation.
- Effacer `SILENE_HOME` pendant que Silene tourne : sous Windows, les
  bases ouvertes ne se suppriment pas. Il faut arrêter le serveur
  d'abord ; le lanceur de bureau possède le processus et sait libérer
  bases et verrou (`release_store()`, I-29).
- Sur un serveur, effacer `/var/lib/silene`, l'unité et le compte
  demande root : c'est `uninstall.sh --purge`.
- Les données gardées contiennent des secrets (clé admin, clé HMAC OAI,
  identifiants de la source) : « garder » doit le dire.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Choix dans le désinstalleur du système | Modèle WiX dérivé ; rien sous macOS ; pas d'export |
| **(b) Le désinstalleur du système retire le programme et garde les données ; choix, export et effacement dans Silene (page « Retirer Silene »)** | Un seul lieu, traduit, avec export ; rien de nouveau à empaqueter |
| (c) Script de désinstallation macOS | Terminal ; contraire à §5.1 |

**Retenu : (b)**, recommandation du planificateur, précisée.
- Page « Retirer Silene » (mode simple), sur toute installation :
  - impact sur clés, miroir et API, dont les copies déjà faites par des
    tiers (§13.4) ;
  - les actions de L6-g (dépublier, révoquer, arrêter les jobs,
    supprimer le miroir), l'export d'une sauvegarde (L6-c) et de la
    configuration expurgée ;
  - l'emplacement des données, avec l'avertissement que les données
    gardées contiennent les identifiants de la source et les clés.
- « Effacer toutes les données de ce poste » n'existe que dans le
  lanceur de bureau (drapeau en mémoire, comme I-28) :
  - après une offre d'export et une confirmation tapée ;
  - le lanceur arrête le serveur, libère bases et verrou, efface son
    répertoire de données, affiche le résultat et sort ;
  - il n'efface que `desktop_home_dir()`, et seulement s'il y trouve la
    disposition d'une installation Silene ; un `SILENE_HOME` différent
    ou un lien symbolique font refuser l'effacement.
- Sur un serveur ou en mode utilisateur, la page donne la commande
  (`silene backup create`, puis `uninstall.sh --purge`, ou la suppression
  du répertoire) au lieu du bouton.
- Ensuite, le désinstalleur du système (Paramètres de Windows ; sous
  macOS, application à la corbeille et `pkgutil --forget`, documenté)
  retire le programme, et les données restent ou non selon le choix fait
  avant.

**Raisons.** Le choix d'INS-09 se fait là où l'on peut expliquer,
exporter et confirmer, dans la langue de l'utilisateur ; les
désinstalleurs des deux OS ne le permettent pas, et leur comportement
actuel (données gardées) est le défaut sûr.

**Conséquences.**
- L6-g : effacement par un service, déclenché par `app/desktop.py`.
- Tests : effacement refusé hors du lanceur, sans confirmation, ou sur
  un répertoire qui n'est pas celui du poste ; effacement réel par le
  lanceur `--headless` (répertoire vidé, processus terminé).
- `desktop-package.yml` : désinstallation qui garde les données, puis
  effacement fait depuis Silene.
- INSTALL et docs/first-launch.md : ordre des étapes, emplacement des
  données par OS.

**Réviser si** Briefcase permet un dialogue de désinstallation sur les
deux OS, ou si le panel (L8) montre des utilisateurs qui désinstallent
sans passer par la page.

### I-39 — Base d'état au retour arrière et à l'import (L6-b ; précise I-32)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur un constat de
la revue indépendante de L6.

**Question.** I-32 range les « chemins de stockage » parmi les champs
neutres du contrôle d'élargissement ; `storage.sqlite_path` figure donc
dans `NEUTRAL_FIELDS` (`app/publication/widening.py`). Un retour arrière
vers une révision k qui nomme une autre base d'état, ou un import (I-31)
d'un fichier qui en nomme une autre, bascule cette base sans aucune
confirmation. Faut-il garder le champ neutre, le compter comme plus
large, refuser le changement, ou autre chose ?

**Analyse.**
- *Ce que porte la base d'état* (`app/storage/migrations.py`) : les clés
  d'API (partenaires et admin, révocations comprises), les sessions de
  l'interface, les codes à usage unique de l'assistant, les jobs et
  l'arrêt des synchronisations (`jobs_halt`), les sources d'import,
  l'état de l'assistant, les événements d'usage. C'est l'état de
  l'installation, pas sa politique d'exposition.
- *Le champ n'est pas neutre.* Basculer vers une autre base existante :
  - rend valides des clés révoquées depuis, par l'action « révoquer » de
    la page « Retirer Silene » (L6-g) ou une par une, clés admin
    comprises, et peut-être des sessions ouvertes : c'est élargir *qui* a
    accès, que le classificateur ne voit pas ;
  - lève l'arrêt des synchronisations fait par la même page ;
  - fait perdre de vue les jobs, l'usage et les clés de l'état remplacé.

  Vers un chemin vide, la base est créée : toutes les clés partenaires
  disparaissent d'un coup, une panne d'accès que personne n'a demandée.
- *Une confirmation n'y suffit pas.* Elle porte sur des axes
  d'exposition ; ce que contient l'autre base (quelles clés y vivent
  encore) n'y figure pas et ne peut pas être comparé sans l'ouvrir. Une
  confirmation qui ne vérifie pas ce qu'elle laisse passer est celle
  qu'I-32 écarte déjà pour l'état de service (option b).
- *Un refus casse des retours arrière légitimes.* Le chemin change :
  - quand l'exploitant déplace la base (formulaire de configuration
    experte) : toute révision antérieure au déplacement ne pourrait plus
    servir de cible ;
  - à chaque restauration (I-33) : `switch_data` réécrit
    `storage.sqlite_path` vers la base remise en place, alors que les
    révisions venues de l'archive gardent le chemin de l'autre
    installation ;
  - à l'import de la graine : `examples/config.docker.yaml` et le
    manifeste k8s nomment un chemin absolu, `silene init` en écrit un
    autre (absolu, résolu), `examples/config.yaml` un relatif. Un même
    fichier peut s'écrire de deux façons.

  Refuser, c'est bloquer tous ces cas pour un champ que l'exploitant ne
  voulait pas changer.
- *Revenir à un état antérieur de l'installation* (clés, jobs) a déjà son
  chemin : la restauration d'une sauvegarde (I-33), qui suspend la
  publication et ne lève la suspension que par `resume()`. Un retour
  arrière de configuration n'a pas à en être une seconde, sans ces
  gardes.
- *Autres chemins de stockage :* le miroir (`SILENE_MIRROR_DB_PATH`), les
  secrets et `SILENE_HOME` ne sont pas dans `AppConfig` ;
  `backend.auth.*_file` relève de l'axe « source ». `storage.sqlite_path`
  est aujourd'hui le seul ; `SILENE_STATE_DB_PATH`, quand elle est posée,
  l'emporte sur lui.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder le champ neutre | Clés révoquées et arrêt des synchronisations défaits sans confirmation ; accès élargi en silence |
| (b) Plus large (axe `storage` ou `other`), sous confirmation | La confirmation ne dit rien des clés de l'autre base ; retour arrière d'une politique lié à un déplacement de données |
| (c) Refuser tout retour arrière ou import qui change le chemin | Explicite, mais plus de retour arrière au-delà d'un déplacement ou d'une restauration ; imports de graine refusés pour une écriture différente du même chemin |
| **(d) Chemin de l'active conservé, comme l'état de service ; avertissement quand la cible en nommait un autre ; le champ sort des neutres** | Aucune bascule de base par retour arrière ou import ; retours arrière toujours possibles ; déplacer la base reste un acte explicite |

**Retenu : (d).**
- *Champs d'installation :* `storage.sqlite_path` devient le premier
  champ d'une liste `INSTALLATION_FIELDS`, tenue dans
  `app/publication/widening.py` à côté de `NEUTRAL_FIELDS`. Un retour
  arrière et un import gardent la valeur de l'active pour ces champs,
  comme `carry_service_state` garde l'état de service (I-32). La
  révision n+1 a donc le contenu de k, hors état de service et hors
  champs d'installation.
- *Plus neutre :* `storage.sqlite_path` sort de `NEUTRAL_FIELDS`. Le
  classificateur ne le voit plus changer (il est conservé avant la
  comparaison) ; si une autre voie oubliait la conservation, l'écart
  tomberait dans l'axe `other`, plus large : jamais en silence.
- *Avertissement :* quand la cible nommait une autre valeur, brute, que
  l'active, la réponse (`warnings` du résultat, interface, `silene config
  rollback` et `import`) le dit, avec les deux chemins : « la base d'état
  reste <active> ; la révision k nommait <cible> ; un retour arrière ne
  déplace pas la base (I-39) ». Une ligne de journal
  `config_state_path_kept` l'accompagne. Ni erreur ni confirmation : rien
  n'est refusé, rien n'est caché.
- *Déplacer la base* reste un changement explicite du champ : formulaire
  de configuration experte (garde `409 jobs_unfinished` inchangée), ou
  `SILENE_STATE_DB_PATH`. *Revenir à un état antérieur* des clés et des
  jobs passe par une restauration (I-33).
- Tout champ ajouté à `AppConfig` qui désigne un emplacement de données
  que Silene possède (base, répertoire, magasin) rejoint
  `INSTALLATION_FIELDS`, jamais `NEUTRAL_FIELDS`.

**Raisons.**
- La base d'état porte qui a accès (clés, sessions) et ce qui est arrêté
  (synchronisations) ; ces états ont leurs propres opérations (créer,
  révoquer, arrêter, reprendre) et leur propre retour en arrière
  (restauration, I-33). Un retour arrière de configuration rejoue une
  politique, pas un état : même partage qu'I-32 entre mode d'accès et
  état de service.
- Une révocation ne se défait jamais par un effet de bord ; une
  confirmation qui ne peut pas montrer ce qu'elle rétablit n'est pas un
  garde.
- La conservation ne bloque aucun retour arrière légitime, au contraire
  du refus, et l'avertissement la rend visible (AGENTS.md : une erreur
  explicite plutôt qu'un repli silencieux ; ici, rien n'est refusé, et
  rien n'est tu).

**Conséquences.**
- L6-b, `app/publication/widening.py` :
  - `storage.sqlite_path` retiré de `NEUTRAL_FIELDS` ;
    `INSTALLATION_FIELDS = frozenset({"storage.sqlite_path"})` ajouté ;
  - une fonction `carry_installation_state(active, target)` (ou
    `carry_service_state` étendue) remet la valeur de l'active ;
    `history._under_service_state` l'applique au retour arrière et à
    l'import, avant `_check_widening` ;
  - le docstring du module ne cite plus les chemins de stockage parmi
    les neutres.
- `app/publication/history.py` : l'avertissement ci-dessus ajouté aux
  `warnings` de `_outcome` quand la valeur brute de la cible différait ;
  journal `config_state_path_kept`.
- Tests (`tests/security/test_v1_l6b_revisions.py`) :
  - `NEUTRAL_REVIEWED` perd `storage.sqlite_path` ; `WIDER_BY_DEFAULT` le
    gagne ; un `INSTALLATION_REVIEWED` égal à `INSTALLATION_FIELDS` ;
  - le scénario de la revue : clé partenaire créée, révision k avec une
    autre base contenant cette clé, clé révoquée par l'action de « Retirer
    Silene », retour arrière vers k → appliqué sans confirmation, base
    d'état inchangée (`store.db_path`), clé toujours refusée (401),
    avertissement présent, révision n+1 au chemin de l'active ;
  - même chose par `silene config import` d'un fichier qui nomme un autre
    chemin, et d'une graine qui nomme le même chemin autrement écrit
    (relatif contre absolu) : base inchangée dans les deux cas,
    avertissement présent puisque la valeur brute diffère ;
  - après une restauration (I-33) : retour arrière vers une révision de
    l'archive qui nomme le chemin de l'autre installation → base
    restaurée conservée ;
  - arrêt des synchronisations (`jobs_halt`) toujours en place après un
    retour arrière vers une révision à une autre base.
- Docs : INSTALL (le retour arrière et l'import ne déplacent pas la base
  d'état ; la déplacer par la configuration experte ou
  `SILENE_STATE_DB_PATH` ; revenir à d'anciennes clés par une
  restauration), CHANGELOG.

**Réviser si** un déploiement déclaratif doit déplacer la base par la
seule graine (I-31, « Réviser si ») : il faudrait alors un déplacement
explicite et outillé (copie des clés, contrôle des jobs), jamais une
bascule par import.

### I-40 — SRU générique : mode, niveau et visibilité (L5-a ; tranche I-5)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur les
arbitrages ouverts AO-1 et AO-2 du plan de L5.

**Question.** I-5 renvoyait le mode du SRU à L5 : miroir seulement, ou
direct quand les capacités suffisent ? Et quel niveau, quelle preuve de
visibilité pour un serveur SRU dont Silene ignore le logiciel ?

**Analyse.**
- *Contrat.* SRU 1.1 et 1.2 n'ont pas de facettes ; les tris dépendent
  du serveur (`sortKeys` en 1.1, `sortBy` CQL en 1.2, souvent absents) ;
  les index CQL changent d'un serveur à l'autre. §6.3 refuse le direct
  sans facettes pour le contrat complet, et traduire une requête
  publique en CQL sur des index hétérogènes ferait du QueryPolicyEngine
  un traducteur par serveur.
- *Extraction.* `cql.allRecords=1` et `startRecord` énumèrent une base,
  `numberOfRecords` permet de vérifier le compte. Les ensembles de
  résultats expirent (`resultSetTTL`) et peuvent être recalculés en
  cours de route : seul le compte final, comparé, rend l'énumération
  fiable. Le SRU n'a pas de datestamp exploitable : chaque
  synchronisation est complète.
- *Visibilité.* Le SRU ne connaît ni public ni privé. Silene ne voit que
  la surface anonyme, comme pour l'OAI générique (I-6). Le serveur SRU
  le plus répandu dans les petites bibliothèques, le Zebra de Koha, sert
  son index sans les règles de l'OPAC (bug 42952) : notices supprimées
  et notes internes y sont lisibles.
- *Attribution.* Un `explain` ne nomme pas le logiciel. Reconnaître un
  Zebra de Koha à un nom de base (`biblios`) serait conclure sur une
  seule chaîne (§6.2) et rassurerait à tort pour les autres serveurs
  d'index, qui ont le même défaut.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Miroir seulement ; B avec l'acquittement `verified_public_surface` ; configuration experte** | Contrat complet sur le magasin ; même règle que l'OAI générique ; le cas Koha nommé dans l'acquittement |
| (b) Direct quand les capacités suffisent | Pas de facettes, tris et CQL par serveur : contrat incomplet (§6.3) |
| (c) Miroir, plafonné à C | L'acquittement de C ne couvre jamais la visibilité (I-2) : C n'ajoute aucune sûreté, il retire le niveau qu'une qualification réelle justifie |
| (d) (a) plus une heuristique « Zebra de Koha » qui donne D | Attribution sur une chaîne ; fausse assurance pour les autres serveurs |

**Retenu : (a)**, recommandations du planificateur.
- **Mode.** `sru.yaml` passe à `modes: [mirror]`. Le direct est un TODO
  explicite après V1. I-5 : ligne SRU « miroir seulement ».
- **Énumération.** `explain` obligatoire (version, bases, index,
  schémas, `maximumRecords`) ; extraction par `cql.allRecords=1` et
  `startRecord`, bornée (pages, durée, `Retry-After`). Un serveur qui
  refuse `cql.allRecords`, ou un compte extrait différent de
  `numberOfRecords` à la fin, fait échouer le job sans rien retirer.
  Aucune autre requête « tout » n'est inventée : sans énumération
  fiable, D (§6.3, « Bloqué »), avec sa fiche d'assistance.
- **Schéma.** `recordSchema` choisi parmi ceux qu'annonce l'`explain`
  (MARCXML ou Dublin Core), jamais deviné ; schéma et espace de noms de
  chaque notice vérifiés (Zebra rend du MARCXML sans diagnostic).
- **Suppressions.** Par différence, en synchronisation complète
  seulement. Avec un index d'identifiant exact annoncé et choisi par
  l'opérateur, les absents sont redemandés avant tout retrait (comme
  Omeka S, L4) ; sans lui, la concordance des comptes suffit, et
  l'absent est retiré.
- **Collections.** Une source par base SRU ; la base est la collection
  (comme « un fichier par source fichier », I-6). Aucune autre base
  n'est lue.
- **Niveau.** Protocole générique, plafonné à B. `supported_ranges` sur
  la version SRU de l'`explain` : 1.1 ≤ v < 1.3 ; `tested_versions` aux
  lignes 1.1 et 1.2 sur Zebra 2.2.7. Un `explain` 2.0 est hors plage : C.
- **Visibilité.** Stratégie `verified_public_surface` (I-6), acquittement
  lié à la source (I-2). Son texte dit que tout ce que le serveur rend à
  une requête anonyme sera public, y compris ce que le catalogue masque
  à son OPAC, que des serveurs d'index (par exemple le Zebra de Koha,
  bug 42952) servent notices masquées et notes internes, et que pour
  Koha il faut passer par l'OAI-PMH (I-41).
- **Attribution.** Aucune : détection `protocol_recognized`, produit
  inconnu (TST-03).
- **Parcours.** Hors du parcours simple, comme ES, OS et Solr (I-36) :
  base, schéma et index sont du vocabulaire technique, et un protocole
  plafonné à B n'entre pas par la règle « profil qualifié A ». Une URL
  SRU dans l'assistant simple mène à l'explication et à la
  configuration experte.

**Raisons.** Le miroir est la seule façon de tenir le contrat complet
sur une source sans facettes ; la règle de visibilité est celle, déjà
décidée, de l'OAI générique ; et ni une heuristique ni un plafond C ne
protègent mieux que l'acquittement explicite qui nomme le cas dangereux.

**Conséquences.**
- L5-a : client et source `sru`, harnais Zebra, acceptation inchangée
  (compte égal à `numberOfRecords`, base `autre` jamais servie, canari
  jamais servi, schéma inattendu → échec sans retrait).
- Registre : `sru` en `certified` avec ses deux lignes ; `limits` et
  `sync_and_deletions` réécrits ; la matrice dit « miroir seulement,
  synchronisation complète, retrait par différence ».
- Tests : `cql.allRecords` refusé → D ; compte discordant → échec sans
  retrait ; CQL jamais reçu d'un appelant (contrat public inchangé).
- README, INSTALL (SRU en configuration experte), CHANGELOG.

**Réviser si** un serveur SRU 2.0 à facettes et une demande réelle
justifient le direct, ou si le panel (L8) amène des sources SRU tenues
par des non-techniciens.

### I-41 — SRU dans le profil Koha (L5-d, L5-e)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur l'arbitrage
ouvert AO-3.

**Question.** §2.2 donne à Koha « OAI-PMH ; SRU si activé et
approprié ». Le profil Koha doit-il lire le SRU ?

**Analyse.**
- Zebra et `z3950_responder` servent l'index sans logique OPAC (bug
  42952, « In Discussion » au 1er décembre 2026) : une notice supprimée
  par `OpacSuppression` et une note interne 952$x y sont lisibles.
- Filtrer côté Silene demanderait de refaire la logique de l'OPAC
  (`OpacSuppression`, règles `OpacHiddenItems`, sous-champs masqués par
  grille de catalogage) sans pouvoir lire la configuration de Koha en
  anonyme : une réimplémentation fragile d'une règle qui n'est pas la
  nôtre.
- L'OAI-PMH de Koha applique ces règles depuis 25.11.05 (bug 37713,
  I-42) et couvre tout le besoin du profil.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Profil Koha en OAI-PMH seulement ; preuve négative en CI** | Aucune fuite par le SRU ; une interface qualifiée |
| (b) SRU en seconde interface, avec acquittement | Fuite prouvée ; l'acquittement ne couvre jamais la visibilité (I-2) |
| (c) SRU filtré par Silene (942$n, 952) | Logique OPAC refaite sans la configuration de Koha ; incomplet par construction |

**Retenu : (a).**
- `koha.yaml` : interface `oai_pmh` seule ; `formats` ne cite plus le
  SRU ; `source_configuration` et la matrice disent pourquoi (bug 42952)
  et renvoient à l'OAI-PMH.
- L5-e garde le test négatif comme sentinelle : la notice supprimée et
  la note 952$x sont lisibles par le Zebra `publicserver` de l'instance
  CI. Le jour où il échoue sur une ligne testée, I-41 est à réviser.
- Silene ne pouvant reconnaître Koha derrière une URL SRU (I-40), il n'y
  a pas de « fiche d'un Koha en SRU » : c'est l'acquittement SRU
  générique qui nomme le cas, et la fiche d'assistance du profil Koha
  (INS-13) explique comment activer l'OAI-PMH (préférence `OAI-PMH`).

**Raisons.** La sûreté prime : une interface dont la fuite est prouvée
n'est pas « appropriée » au sens de §2.2.

**Conséquences.** L5-e : acceptation reformulée (voir le plan) ; L5-d :
aucune sonde SRU dans le profil ; matrice et README.

**Réviser si** Koha livre un SRU filtré par l'OPAC (bug 42952) dans une
ligne que Silene qualifie, et que le test négatif échoue sur cette ligne.

### I-42 — Versions de Koha qui fuient : plages dangereuses, sans repli (L5-d ; précise I-2)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur l'arbitrage
ouvert AO-4.

**Question.** I-2 propose le repli générique pour un profil reconnu mais
non éligible à A, avec l'exemple « Koha 24.11 reconnu : continuer en
OAI-PMH générique ». Or Koha avant 25.11.05 (24.11.x et 25.05.x
compris) sert en OAI les notices supprimées par `OpacSuppression` (bug
37713, corrigé en 25.11.05 et 26.05.00). Que faire d'une version qui
fuit, et d'une version inconnue ?

**Analyse.**
- Le repli générique lirait la même surface OAI : il publierait les
  notices masquées. L'exemple d'I-2 est précisément le cas dangereux.
- L'acquittement de C couvre un risque fonctionnel, jamais la
  visibilité, qui relève de D (I-2, §2.1 : « visibilité impossible à
  déterminer »).
- Une version inconnue d'un produit qui a des versions dangereuses ne
  permet pas d'exclure ces versions : la visibilité n'est pas
  déterminée. Pour Koha, l'OAI est servi par l'OPAC, à la même origine
  que ses actifs : la version manque seulement derrière un mandataire
  qui la masque ou un thème modifié.
- Koha 26.05 et suivantes contiennent le correctif : rien ne justifie de
  les bloquer, seulement de les traiter comme non testées.

**Options.**

| Option | Conséquence |
|---|---|
| (a) I-2 tel quel : repli générique pour tout Koha non A | Fuite sur toute version avant 25.11.05 |
| (b) `unsafe_ranges` → D sans repli ; version inconnue → C sans repli (planificateur) | Fuite fermée ; mais un C acquittable sur un risque de visibilité, ce qu'I-2 interdit |
| **(c) `unsafe_ranges` → D sans repli ; version inconnue d'un produit qui déclare des plages dangereuses → D sans repli** | Fuite fermée ; règle d'I-2 tenue ; action claire (mettre à jour, ou rendre la version lisible) |
| (d) Tout Koha hors `supported_range` en D | Bloque 26.05 et 26.11, corrigées |

**Retenu : (c)**, la recommandation du planificateur durcie pour la
version inconnue.
- **Registre.** `RegistryEntry` reçoit `unsafe_ranges` : plages fermées
  (`minimum`, `maximum_exclusive` ; `minimum` peut valoir `0`), chacune
  avec sa raison, son correctif et sa référence. Le validateur refuse
  qu'une plage dangereuse recoupe une `supported_range`.
- **Koha.** `0 ≤ v < 25.11.05` et `25.12 ≤ v < 26.05` (série de
  développement avant 26.05.00, par prudence) : « OpacSuppression n'est
  pas appliqué à l'OAI-PMH (bug 37713) ; mettre à jour Koha vers
  25.11.05 ou plus ».
- **Niveau** (`support_level`, avant toute autre règle de C) : une
  version dans une plage dangereuse → D ; une version inconnue pour un
  produit qui déclare des plages → D, « impossible d'exclure une version
  qui sert les notices masquées », avec le correctif et la façon de
  rendre la version lisible (I-43). Ni repli, ni acquittement, ni note
  « continuer en générique ».
- **Quel que soit le connecteur.** La règle porte sur le produit
  reconnu (`confirmé` ou `probable`), pas sur le connecteur choisi : un
  OAI générique configuré en expert sur une source détectée comme Koha
  25.11.04 est D aussi.
- **Repli.** I-2 est précisé : le repli générique n'est jamais proposé
  quand le niveau vient d'une plage dangereuse ou d'une version
  inconnue d'un produit qui en déclare. Koha 26.05 ou 26.11 (lisible,
  hors plage, sain) reste C avec repli générique B, comme I-2 le prévoit.
- **Koha non reconnu** (chemin réécrit par un mandataire) : OAI générique
  B, dont l'acquittement nomme le cas (« certains SIGB servent en OAI
  les notices masquées à l'OPAC, par exemple Koha avant 25.11.05 »).
  Risque résiduel documenté.
- **Exploitation.** Le contrôle périodique (MAP-05) recalcule le niveau :
  une version devenue illisible ou dangereuse suspend la publication.

**Raisons.** Une fuite prouvée par version ne s'acquitte pas, et
l'incertitude sur une fuite connue est une incertitude de visibilité,
donc D. La règle reste déclarative et vaut pour tout profil.

**Conséquences.**
- Code (L5-d) : modèle du registre, `app/connectors/levels.py` (règle D
  et suppression du repli), `compat_doc.py` (colonne « versions
  refusées », CON-01).
- Tests : fixtures Koha 25.11.04 et 25.05.x → D sans repli ; version
  illisible → D ; 26.11 → C avec repli ; OAI générique sur une source
  détectée Koha 25.11.04 → D ; validateur qui refuse un recouvrement.
- I-2 annoté ; INSTALL et la fiche Koha nomment la version minimale.

**Réviser si** Koha rétroporte le correctif du bug 37713 sur 25.05.x
(resserrer la plage par une PR avec fixture), ou si une fuite analogue
apparaît dans un autre profil (lui ajouter ses plages).

### I-43 — Preuve de version des profils applicatifs (L5-d, L5-f, L5-g, L5-h, L5-i)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur les
arbitrages ouverts AO-5 et AO-10, étendu à CollectiveAccess.

**Question.** Le niveau A exige une détection `confirmé` et une version
dans une ligne testée (I-2). Ni l'`Identify` de Koha ni celui d'AtoM ne
nomment le logiciel ; la méta `generator` de Koha n'a pas de version.
Comment prouver la version, et que faire si on ne le peut pas ?

**Analyse.**
- §6.2 interdit de conclure sur une seule chaîne d'une page HTML ;
  CON-04 autorise l'interface connue du profil.
- *Koha* : l'OAI répond sur `/cgi-bin/koha/oai.pl` (chemin propre à
  Koha) ; l'OPAC à la même origine sert ses actifs avec un suffixe de
  version (`_25.1111000`, `Koha::Template::Plugin::Asset`). Deux
  réponses, deux natures : une structure protocolaire sur un chemin
  propre, une version dans plusieurs URL d'actifs.
- *AtoM* : l'OAI répond sur `/;oai` (routage propre à AtoM) ; aucune
  marque de version connue à ce jour.
- *CollectiveAccess* : GraphQL authentifié ; une version lisible par le
  compte dédié reste à trouver.
- Une version déclarée par l'opérateur n'est pas une preuve ; une
  version déduite de fonctions présentes est fragile.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) `confirmé` exige deux preuves indépendantes à la même origine : la structure sur l'interface connue du profil, et une version lue dans une autre réponse ; sinon `probable`** | §6.2 et I-2 tenus ; A seulement avec une version prouvée |
| (b) Une seule preuve, version déclarée par l'opérateur | Une déclaration n'est pas une preuve ; A sans version réelle |
| (c) Version déduite des fonctions présentes | Fragile, invérifiable |
| (d) Assouplir I-2 pour AtoM (A sans version) | Contraire à la définition de A (« version réelle testée ») |

**Retenu : (a)**, recommandations du planificateur, généralisées.
- **Koha.** `Identify` valide sur `<base>/cgi-bin/koha/oai.pl`, et
  suffixe de version lu sur la page d'accueil de l'OPAC à la même
  origine, présent sur au moins deux actifs distincts avec la même
  valeur, décodé strictement (`MM.mmppbbb` → `MM.mm.pp`). Valeurs
  différentes ou indécodables : version inconnue (donc D, I-42). Deux
  requêtes dans le budget de sondes (I-3).
- **AtoM.** `Identify` valide sur `/;oai`, plus la preuve publique de
  version que L5-f cherche sur l'instance CI et inscrit au registre
  avec sa fixture. Une chaîne HTML (méta, suffixe d'actif) est admise
  comme seconde preuve, jamais comme seule.
- **CollectiveAccess.** Même règle ; la version peut être lue par le
  compte dédié (même origine, CON-05). L5-h la cherche.
- **Sans preuve de version** : le profil peut être livré et `certified`,
  mais la détection reste `probable`, version inconnue, donc C (I-2) et
  repli générique B s'il existe. Ce n'est pas assoupli : l'écart est
  consigné au rapport de L5 et soumis au mainteneur (BLOQUÉ (humain) :
  réduction de périmètre ou amendement d'I-2), et D-5, « Étiquetage
  honnête », s'applique (pas de 1.0).
- Les preuves vont dans `detection_evidence` (chemin, statut,
  signature, version), jamais les corps.

**Raisons.** Deux preuves de natures différentes sur la même origine
rendent une fausse confirmation improbable ; le niveau A garde son sens.

**Conséquences.**
- Registre : `signatures` multiples avec `evidence_required` (§6.1) ;
  la détection combine les preuves d'une même origine.
- Corpus négatif (I-3) : page d'OPAC au faux suffixe sans `Identify`,
  `Identify` sur le chemin de Koha sans OPAC (→ `probable`), actifs aux
  suffixes discordants, `/;oai` d'un autre logiciel.
- L5-f et L5-h : la recherche de preuve de version est un livrable du
  harnais, avec sa conclusion écrite.

**Réviser si** un logiciel publie sa version dans une réponse de
protocole (par exemple une `description` d'`Identify`), ou si le
mainteneur amende I-2 à la suite d'un écart.

### I-44 — Changements de visibilité sans datestamp (L5-d, L5-g)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur l'arbitrage
ouvert AO-6.

**Question.** Une règle `OpacHiddenItems` changée chez Koha, ou un
statut de publication changé chez AtoM, ne touche pas le datestamp de
la notice : l'incrémental ne le voit pas. Faut-il une règle propre ?

**Analyse.**
- I-6 et I-15 bornent déjà ce cas : réconciliation complète au plus
  toutes les 24 h (`visibility_max_age_hours`, qu'on ne peut que
  baisser), lancée à 75 % du délai, puis suspension.
- Une préférence système de Koha ne se lit pas en anonyme ; un statut
  AtoM non plus, hors de sa disparition de l'OAI.
- Chez Koha, 942$n modifie la notice, donc son datestamp : la
  suppression de l'OPAC passe par l'incrémental. `OpacHiddenItems` ne
  touche que les exemplaires, que le mapping Koha ne propose pas par
  défaut (I-46).
- Un délai plus court par profil multiplie la charge sur la source sans
  fermer la fenêtre.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) I-6 inchangé ; testé et documenté par profil** | Fenêtre de 24 h au plus, connue, réglable à la baisse |
| (b) Délai propre plus court (6 h) pour Koha et AtoM | Quatre fois la charge ; fenêtre réduite, pas fermée |
| (c) Ces sources en D | Bloque Koha et AtoM pour un cas borné |

**Retenu : (a).**
- Le registre (`visibility.notes`, `sync_and_deletions`) de Koha et
  d'AtoM nomme les changements qui attendent la réconciliation
  complète, et le délai.
- Koha : publier les exemplaires (952, 995) est un élargissement
  (I-32) ; l'écran qui le confirme dit que les règles
  `OpacHiddenItems` ne sont reprises qu'à la réconciliation complète.
- Tests : 942$n posé → retiré à l'incrémental suivant ; règle
  `OpacHiddenItems` changée → retrait au plus tard à la réconciliation
  complète ; AtoM publié puis brouillon → retrait à la synchronisation
  complète suivante.

**Raisons.** Le mécanisme existe, il est borné et réglable ; un délai
propre ajouterait de la charge et une seconde règle sans fermer le cas.

**Conséquences.** L5-d, L5-g : tests et textes ci-dessus ; INSTALL
(abaisser `visibility_max_age_hours` pour une fenêtre plus courte).

**Réviser si** les pilotes demandent une fenêtre plus courte, ou si un
profil expose un signal de changement lisible (date de préférence,
journal public).

### I-45 — Interface CollectiveAccess (L5-h, L5-i ; précise D-5)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur l'arbitrage
ouvert AO-7.

**Question.** D-5 retient GraphQL avec un compte dédié en lecture seule.
Le compte est forcément non public et peut lire le privé ; le filtre
`checkAccess` est fourni par le client ; le code de CA porte un `TODO`
sur le contrôle d'accès propre à GraphQL. Le fournisseur OAI de CA
filtre côté serveur, mais `privileged_networks` ouvre les codes privés
à un réseau. Garder GraphQL, ou passer à l'OAI ?

**Analyse.**
- *GraphQL* : le filtrage repose sur Silene. C'est déjà le modèle
  d'Omeka S (`o:is_public` relu partout, absence = privé), testé par
  canaris. Le risque propre est le secret : un compte qui lit le privé.
- *OAI de CA* : le filtre est côté serveur, mais Silene ne peut pas
  savoir si son adresse est dans `privileged_networks` ; dans une petite
  institution, Silene tourne souvent sur le réseau local, précisément
  celui qu'on déclare privilégié. Le mapping d'export est propre à
  chaque installation. Au mieux un OAI générique B.
- §2.2 : un export seul ne suffit pas pour revendiquer la reconnaissance
  de l'application.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) GraphQL, compte dédié en lecture seule, défense en profondeur ; A conditionné au rôle prouvé en lecture seule** | Filtre vérifiable par canaris ; secret à protéger |
| (b) Fournisseur OAI de CA | Fuite invisible par `privileged_networks` ; mapping par installation |
| (c) API JSON *legacy* | Authentifiée aussi ; sans gain |
| (d) Export autorisé | Pas de reconnaissance automatique (§2.2) |

**Retenu : (a)**, et l'alternative conditionnelle du planificateur est
tranchée d'avance.
- **Codes publics.** Par défaut `access = 1` seulement ; un autre code
  s'ajoute en configuration experte, comme élargissement (I-32).
- **Lecture.** `checkAccess` toujours envoyé ; `access` relu sur chaque
  objet, relation et représentation ; absence = privé. Une relation vers
  un objet non public est retirée entière (ni identifiant, ni libellé).
  Une réponse qui contient un objet hors des codes publics fait échouer
  le job sans rien activer ; la garde de fraîcheur (I-15) suspend si
  aucune synchronisation complète ne réussit dans le délai.
- **Lecture seule côté Silene.** Les documents GraphQL sont des
  constantes du code, et un test vérifie qu'aucun n'est une `mutation`.
  Silene n'essaie jamais d'écrire pour vérifier un rôle.
- **Rôle prouvé en CI.** Le harnais (jamais Silene) vérifie que le
  compte dédié est refusé sur `Edit`, `MetadataImport` et `Config`. Si
  le rôle en lecture seule ne s'obtient pas, le profil reste C : pas de
  bascule vers l'OAI de CA en V1.
- **Repli.** L'OAI générique B sur le fournisseur de CA reste possible,
  avec un acquittement qui nomme `privileged_networks` (l'adresse de
  Silene ne doit pas y figurer).
- **Secret.** Stocké comme les autres secrets ; HTTPS, ou boucle locale
  (I-3, CON-05) ; fiche d'assistance pour créer le rôle.

**Raisons.** Un filtre appliqué par Silene se prouve par canaris ; un
filtre serveur contournable par le réseau ne se prouve pas depuis
Silene.

**Conséquences.** L5-h : rôle en lecture seule et projection CA ;
L5-i : règles ci-dessus, test « aucune mutation », test « relation vers
un privé » ; registre `collectiveaccess.yaml` : interface `graphql`
(nouvelle valeur de `Protocol`), `credentials: basic_or_bearer` (jeton
JWT du compte dédié), `fallback: oai-pmh` gardé.

**Réviser si** CA livre un contrôle d'accès GraphQL côté serveur par
utilisateur (le `TODO`), ou si la CI montre qu'un rôle en lecture seule
est impossible.

### I-46 — Format de lecture et saveurs MARC de Koha (L5-b, L5-d ; amende D-5)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur les
arbitrages ouverts AO-8 et AO-9.

**Question.** Le profil Koha lit-il l'`oai_dc` ou le MARCXML ? Et D-5
prévoit une seule ligne Koha : faut-il qualifier MARC21 et UNIMARC ?

**Analyse.**
- L'`oai_dc` de Koha est une XSLT qui perd des données (sous-champs,
  zones locales) ; c'est le format du repli générique.
- Le MARCXML est complet ; la source `oaipmh_marcxml` existe (L3-d) ;
  un mapping de profil choisit ce qui est publié (L1, MAP-02).
- Les bibliothèques françaises sous Koha sont en majorité en UNIMARC.
  MARC21 et UNIMARC partagent l'espace de noms MARCXML : la saveur ne
  se lit pas au préfixe, seulement dans les notices (titre en 245 ou en
  200, guide).
- KTD sait lancer une instance UNIMARC : même image, autre saveur.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) MARCXML par `oaipmh_marcxml` et deux mappings de profil ; MARC21 et UNIMARC qualifiés sur la même ligne (deux jobs)** | Données complètes ; les deux parcs couverts |
| (b) `oai_dc` seulement | Pertes ; aucun gain sur le générique |
| (c) MARCXML, MARC21 seulement (D-5) | La majorité des Koha français hors A |

**Retenu : (a).**
- Préfixe choisi dans `ListMetadataFormats` par l'espace de noms
  `http://www.loc.gov/MARC21/slim`, jamais deviné par son nom.
- Saveur proposée d'après l'échantillon et confirmée à l'aperçu ; une
  saveur déclarée par l'opérateur qui contredit l'échantillon est une
  erreur explicite, jamais un choix silencieux.
- Mappings `koha-marc21-v1` et `koha-unimarc-v1`, sans zones
  d'exemplaire (952, 995) ni zones locales 9XX par défaut.
- `TestedVersion` reçoit un champ facultatif `variant` (`marc21`,
  `unimarc`) ; A exige que la saveur de la source soit une variante
  testée de la ligne, sinon B (dans la plage, non testé).
- Jobs `Koha 25.11.11 (marc21)` et `Koha 25.11.11 (unimarc)`, en
  parallèle, même image et mêmes pins.

**Raisons.** Le format complet sert la précision du mapping, et la
qualification doit couvrir le parc réel ; le coût est du temps
d'exécuteur, pas de la complexité.

**Conséquences.** D-5 amendée : une ligne Koha, deux saveurs. Projection
Koha du jeu en MARC21 et en UNIMARC (L5-b) ; modèle du registre (L5-d) ;
environ 20 minutes de plus en parallèle la nuit.

**Réviser si** le job UNIMARC échoue pour des raisons propres au
harnais de KTD de façon répétée (I-48), ou si Koha change son MARCXML
OAI.

### I-47 — PMB : une tentative scriptée bornée (L5-j ; précise D-5)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur l'arbitrage
ouvert AO-11.

**Question.** D-5 ne voit aucun chemin automatisable pour PMB 8.1.
Faut-il tenter une installation scriptée ?

**Analyse.**
- Aucune image maintenue : `quinot/pmb` et `ced42/pmb-docker` ont plus
  de deux ans et des versions antérieures.
- L'installation et l'entrepôt OAI se configurent par formulaires ;
  Omeka S s'installe déjà par POST scriptés (L4).
- Sans PMB en A, aucune 1.0 (D-5) : une tentative bornée vaut son coût.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Aucune tentative | BLOQUÉ (humain) sans essai |
| **(b) Une tentative bornée, à conditions préalables** | Coût borné ; A possible pour PMB |
| (c) Tentatives répétées, ou images tierces | Coût ouvert ; versions et provenance non sûres |

**Retenu : (b).**
- **Conditions, vérifiées avant d'écrire le harnais :** archive
  officielle de PMB 8.1 à une adresse publique de l'éditeur, sans
  compte ; licence qui permet le téléchargement en CI ; SHA-256
  épinglé par le harnais au premier téléchargement et vérifié ensuite.
  Une condition manque : pas de tentative, BLOQUÉ (humain) directement.
- **Tentative :** un sous-lot, L5-j0 (PHP 8.3, service `mariadb:11.4`,
  installation et connecteur sortant OAI par formulaires scriptés,
  projection PMB du jeu en UNIMARC). Un échec : BLOQUÉ (humain), sans
  second essai. Les pannes d'infrastructure ne comptent pas (I-48).
- **Réussite :** PMB suit le chemin des autres profils (I-43 pour la
  version).
- Jamais d'image tierce.

**Raisons.** Une tentative unique, aux conditions vérifiées d'abord,
borne le coût et peut débloquer un profil obligatoire.

**Conséquences.** L5-j précédé de L5-j0 ; table « Ce qui reste bloqué »
précisée.

**Réviser si** l'éditeur publie une image ou une archive épinglable, ou
si un partenaire fournit une instance ou un export d'entrepôt.

### I-48 — Échecs de harnais, repli de Koha et certification de l'OAI générique (L5-b, L5-c, L5-f, L5-h ; précise D-5)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur l'arbitrage
ouvert AO-12.

**Question.** D-5 fixe la règle des deux échecs pour AtoM et CA
seulement. Que vaut-elle pour Koha, quel repli si KTD échoue, et
qu'advient-il de l'OAI générique, que L5-c ne certifie que sur Koha ?

**Analyse.**
- KTD dépend d'une étiquette reconstruite chaque mois, de GitLab
  (`koha-misc4dev`) et de Docker Hub.
- Le dépôt apt de Koha ne garde que la dernière construction de 25.11.
  Mettre des `.deb` en cache GitHub est fragile (éviction), et les
  republier ailleurs redistribuerait des binaires GPL-3 avec leurs
  obligations de sources.
- Le repli « générique B » de D-5 pour AtoM, CA et PMB suppose un OAI
  générique `certified` : si seul Koha le certifie, un échec de Koha
  retire aussi ce repli à trois profils.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Deux tentatives pour Koha aussi, la seconde par KTD corrigé ou par `koha-common` à la version exacte ; OAI générique certifié par tout dépôt OAI réel de la CI** | Coût borné ; plus de point unique de défaillance |
| (b) Tentatives KTD sans limite | Coût ouvert |
| (c) `.deb` mis en cache ou republiés (planificateur) | Éviction ; redistribution GPL |

**Retenu : (a).**
- **Échec** : un sous-lot de harnais dont la PR n'obtient pas une
  instance peuplée en CI. Ne comptent pas : limite de tirage (I-49),
  panne de GitHub ou de GitLab, digest purgé ; on relance ou on met à
  jour l'épinglage.
- **Koha** : tentative 1 par KTD ; tentative 2 par KTD corrigé ou par
  `koha-common` installé à la version exacte (`25.11.11-1`) depuis le
  dépôt officiel, clé épinglée par empreinte. Version absente du dépôt :
  le job échoue avec ce message, et une PR met à jour l'épinglage (et
  requalifie). Aucun binaire en cache ni republié.
- Après deux échecs : BLOQUÉ (humain), une instance Koha ; profil
  Koha C.
- **OAI générique.** La suite `tests/qualification/oai_generic` tourne
  dans chaque job qui lance un dépôt OAI réel (Koha, AtoM, fournisseur
  OAI de CA). Le premier qui passe certifie `oai-pmh` (B) ; chacun
  ajoute sa ligne. Si aucun ne passe, l'OAI générique reste C : le repli
  de D-5 n'existe pas, écart consigné.
- **Versions mouvantes.** Les épinglages (digest, commits, tag, version
  du paquet) se mettent à jour par PR ; `tested_versions` garde la
  version exacte ; A est accordé par ligne (I-2), avec la borne basse
  de sûreté d'I-42.

**Raisons.** La même règle pour tous les harnais, un repli qui ne
redistribue rien, et un repli générique qui ne dépend plus d'un seul
logiciel.

**Conséquences.** L5-b, L5-c (critère de certification élargi), L5-f,
L5-h ; table « Ce qui reste bloqué » : Koha ajouté.

**Réviser si** KTD publie des étiquettes immuables par version, ou si
Koha garde ses anciennes constructions dans son dépôt apt.

### I-49 — Images Docker Hub en CI (L5-b, L5-f, L5-h)

Arbitrage : agent d'analyse mandaté, 15 décembre 2026, sur l'arbitrage
ouvert AO-13.

**Question.** Les tirages anonymes de Docker Hub sont limités, et le bac
à sable l'a constaté sur `koha/koha-testing`. Faut-il un jeton
Docker Hub, un miroir, autre chose ?

**Analyse.**
- Un digest garantit le contenu, quel que soit le registre qui le sert :
  un miroir est sûr si le digest est le même.
- Republier les images tierces dans le GHCR du projet redistribuerait
  des logiciels GPL et AGPL avec leurs obligations de sources.
- Un jeton est un secret à créer par un humain, inutile si la limite
  n'est jamais atteinte.

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Tirage par digest, reprises bornées, connexion seulement si un jeton existe ; jeton demandé seulement après un échec constaté** | Aucun secret tant qu'il ne sert pas ; échec distingué |
| (b) Jeton tout de suite | Secret peut-être inutile |
| (c) Copie des images dans le GHCR du projet | Redistribution, provenance |

**Retenu : (a)**, recommandation du planificateur.
- Toute image tierce par digest (`image@sha256:…`), services compris ;
  un miroir (`mirror.gcr.io`) est admis pour le même digest.
- Trois tentatives de tirage, avec attente croissante. Un
  `toomanyrequests` termine le job « non lancé (limite de tirage) » : le
  rapport JSON le dit, aucune version n'est inscrite, et ce n'est pas un
  échec de harnais (I-48).
- Étape `docker login` seulement si le secret `DOCKERHUB_TOKEN` existe
  (jeton en lecture seule des dépôts publics), sautée sinon.
- Déclenchement sur PR : un chemin propre à un profil lance ses jobs ;
  un chemin commun (`app/connectors/**`, `app/sync/**`, `app/store/**`,
  etc.) les lance tous ; tous la nuit et à la release (D-5).

**Raisons.** Pas de secret sans besoin constaté ; un digest rend le
choix du registre neutre pour la sûreté.

**Conséquences.** `qualification.yml` (L5-b, L5-f, L5-h) ; table « Ce
qui reste bloqué » : jeton conditionnel.

**Réviser si** deux runs de nuit consécutifs finissent « non lancé
(limite de tirage) » (le jeton devient nécessaire), ou si la politique
de Docker Hub change.

### I-50 — Archive PMB injoignable depuis la CI : cache épinglé (L5-j0 ; précise I-47, I-48)

Arbitrage : agent d'analyse mandaté, 16 décembre 2026, sur le point
laissé au mainteneur par L5-j0 (« un cache de l'archive épinglée ou un
miroir serait à décider »).

**Question.** Le job `PMB 8.1` télécharge `pmb8.1.1.8.zip` (116 Mo)
depuis forge.sigb.net. Deux runs sur quatre n'ont pas joint la forge
(443 et 80 en délai dépassé, GitHub joignable) : sortie 75, « non
exécuté », job et workflow rouges. Une PR n'est fusionnée qu'au vert, et
la relance est refusée (403) : chaque run rouge coûte un commit.

**Analyse.**
- Les reprises existent déjà (4114354 : trois essais, connexion bornée à
  30 s, attentes de 30 puis 60 s). Le run 49837594292 les avait et a
  échoué : la coupure dure plus que quelques minutes. Les allonger
  ajoute du temps à chaque échec sans preuve qu'elles aboutiraient.
- L'objection d'I-48 vise un cache **seule source** : le dépôt apt de
  Koha ne garde que la dernière construction, une éviction perdrait la
  version épinglée. Ici la forge garde l'archive à une adresse stable :
  le cache accélère, l'éviction ramène seulement au téléchargement
  d'aujourd'hui. L'objection ne s'applique pas.
- Rien n'est republié : le cache d'Actions est privé au dépôt, à la
  différence d'un miroir public (redistribution, I-48, I-49).
- Le SHA-256 épinglé fait foi quelle que soit la source, comme le digest
  d'I-49. Une clé de cache est immuable : l'enregistrer seulement après
  vérification, sinon une entrée fausse ferait retélécharger jusqu'à
  son éviction.
- Le run de nuit, sur la branche par défaut, garde l'entrée vivante
  (éviction après sept jours sans accès) et la rend lisible par toutes
  les PR ; un premier téléchargement réussi dans une PR sert ses commits
  suivants.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Cache seul | Retire le reste des reprises : rien à gagner |
| (b) Reprises plus longues | Déjà en place, insuffisantes (run 49837594292) |
| **(c) Cache clé = SHA-256, reprises actuelles gardées** | Un téléchargement réussi sert les runs suivants ; même preuve |
| (d) Statu quo, miroir au mainteneur | BLOQUÉ (humain) pour une panne que le dépôt peut absorber |
| (e) Sortie 75 neutre | Rejetée : une preuve sautée paraîtrait verte |

**Retenu : (c).**
- Clé `pmb-archive-sha256-<SHA-256>`, lue dans `pmb.sh` par une étape
  du job (pas de seconde copie de l'épinglage) ; correspondance exacte,
  sans `restore-keys`. Chemin : celui que `pmb.sh` lit déjà,
  `$RUNNER_TEMP/silene-qualification/pmb/pmb<version>.zip`.
- `actions/cache/restore` avant l'installation ; `actions/cache/save`
  juste après, seulement si l'installation a réussi (archive vérifiée)
  et sans entrée trouvée. Actions épinglées par SHA complet (v5.1.0).
- `pmb.sh` vérifie le fichier restauré comme un téléchargement. Il dit
  d'où vient l'archive. Un fichier qui ne correspond pas est signalé,
  effacé, puis retéléchargé et vérifié : jamais utilisé.
- Sortie 75 inchangée et rouge (rejet de (e)). Vert = suite PMB passée
  sur l'archive épinglée, quelle qu'en soit la source.

**Raisons.** Le cache supprime la dépendance réseau de chaque run sans
toucher à la preuve : mêmes octets, même vérification, même suite.

**Conséquences.** `qualification.yml` (job `PMB 8.1`) et `pmb.sh`
(`fetch_archive`) ; README de la qualification, CHANGELOG, `app/TODO.md`
et L5-j0 au plan : le cache n'est plus « à décider ». Reste rouge : un
cache froid (nouvel épinglage, éviction) pendant une coupure de la forge.

**Réviser si** deux runs de nuit consécutifs finissent « non exécuté »
cache froid (un miroir devient nécessaire, au mainteneur), ou si
l'éditeur retire l'archive de la forge.

### Arbitrages de clôture de L8 (I-51 à I-59)

Arbitrage : agent d'analyse mandaté, 16 décembre 2026, sur les
propositions et écarts ouverts du « Bilan L8 » du
[plan](./plan-v1.md) (P-1 à P-3, avis de dépendances, p95 à froid,
OpenAPI, TST-10, TST-20). Aucun ne demande d'humain : la boucle les
applique en sous-lots L8-k à L8-o, dans cet ordre (sécurité d'abord) :

| Sous-lot | Décisions | Contenu |
|---|---|---|
| L8-k | I-54, I-55 | Verrous montés, `pre-commit` hors de `dev`, `pip-audit` en CI |
| L8-l | I-53 | Plafond de concurrence, disjoncteur, nouvelles tentatives, budget |
| L8-m | I-58 | Garde de destination, certificat invalide |
| L8-n | I-59 | TLS réel derrière nginx |
| L8-o | I-51, I-52, I-56, I-57 | Porte de performance, guides (limites), OpenAPI |

Chaque sous-lot suit le protocole de la boucle (test d'abord, ruff,
format, mypy, pytest ; suite sur moteurs réels pour L8-k et L8-l, qui
touchent le chemin HTTP des adaptateurs ; suite navigateur pour L8-k,
qui change starlette). Le dossier de livraison est mis à jour à la fin.

### I-51 — Porte de performance sur les PR (L8-a, L8-o ; P-1 ; précise I-14)

**Question.** L8-a a ajouté au job de nuit d'I-14 un job `gate` dans
`perf.yml` : 50 000 notices, 120 s, `--enforce`, sur les seules PR dont
les chemins touchent la lecture du magasin. Le garder, changer sa
portée, ou le retirer ?

**Analyse.**
- I-14 exclut des PR la mesure de référence (250 000 notices, 10 min) ;
  la porte est une autre mesure, réduite. Elle ne contredit pas I-14.
- Marge : en local, p95 à chaud 28 ms (simple) et 50 ms (facettes) pour
  des cibles de 500 ms et 1 s ; mémoire 111 Mo pour un budget de 2 Gio.
  Un facteur 10 à 20 : le bruit d'un runner partagé ne la rend pas
  rouge, une régression d'ordre de grandeur (comme le `bm25` corrélé de
  L3-f, p95 > 27 s) si.
- La liste de chemins est tenue à la main et incomplète : le chemin de
  lecture importe aussi `app/sync/projection.py`, `app/sync/task.py`
  (`index_spec`), `app/adapters/base.py`, `app/config/`,
  `app/connectors/`, `app/schemas/`, `app/storage/` ; le banc installe
  depuis `requirements-dev.txt` (`lock-constraints.sh`), absent de la
  liste. Une PR qui ralentit la lecture par un de ces modules passe sans
  mesure, en silence : c'est le repli silencieux qu'AGENTS.md proscrit.
- Coût : un runner, moins de 10 min, en parallèle de la CI existante.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder tel quel | Trous de couverture silencieux, liste à entretenir |
| **(b) Garder, sur toute PR vers `main` sauf documentation seule** | Plus de trou ; quelques minutes de runner de plus par PR |
| (c) Liste calculée par un test (clôture des imports) | Juste, mais `app.public_api` importe presque tout : revient à (b), en plus complexe |
| (d) Retirer, nuit seule | Régression vue après fusion seulement |

**Retenu : (b).**
- `perf.yml`, déclencheur `pull_request` : `paths` remplacé par
  `paths-ignore` : `docs/**`, `**/*.md`, `LICENSE`. Le reste du job
  `gate` est inchangé (échelle, `--enforce`, surcharge, étiquette).
- Le job `nightly` reste hors PR (I-14).
- Test (dans `tests/unit/test_perf.py`) : le déclencheur `pull_request`
  n'a pas de `paths`, et `paths-ignore` ne contient que des chemins de
  documentation.

**Raisons.** Une porte qui saute en silence ne prouve rien ; la marge
mesurée la rend sûre à lancer souvent.

**Conséquences.** `perf.yml`, son en-tête ; plan (Bilan L8, P-1 tranchée).

**Réviser si** la porte échoue deux fois sans régression réelle (bruit
du runner) : ramener l'échelle ou la durée, jamais relâcher les cibles.

### I-52 — Budgets mémoire et magasin (L8-a, L8-o ; P-2)

**Question.** `app/perf/bench.py` fixe la mémoire de pointe du serveur
à ¼ des 8 Gio du poste de référence (2 Gio) et la taille du magasin à
⅓ des 10 Gio libres (3,33 Gio). Ces budgets sont-ils justes au regard
de la spec ?

**Analyse.**
- La spec (§15.1) ne chiffre ni mémoire ni disque : elle demande un
  « rapport cache chaud/froid et mémoire » et décrit le poste (8 Gio,
  10 Gio libres). Les budgets sont donc dérivés, pas lus ; ils ont le
  statut des cibles du §15.1, « propositions de recette à valider avec
  le mainteneur ».
- Magasin : un seul fichier `mirror.sqlite3` ; une synchronisation
  complète construit la génération nouvelle à côté de l'active, dans le
  même fichier (`app/store/mirror.py`), puis purge l'ancienne : le
  fichier double. Une sauvegarde en fait une copie de plus. Trois fois
  la taille au repos est le bon multiplicateur ; le banc mesure bien la
  taille au repos d'une génération.
- Mémoire : ¼ laisse au système, au navigateur de l'interface et à une
  source locale (Omeka S, Koha sur le même poste) le reste. La mesure
  porte sur le processus serveur (`VmHWM`), pas sur le lanceur de
  bureau : c'est le bon périmètre pour un budget de Silene.
- Mesures de nuit (run 49810860971, 250 000 notices) : 234 Mio, soit
  11 % du budget ; magasin 755 Mo, 22 %. Ni trop serrés (faux rouge), ni
  inatteignables.
- La porte des PR (50 000 notices) garde les budgets absolus : elle ne
  les prouve pas à l'échelle, la nuit le fait. Extrapoler la taille par
  règle de trois serait une approximation de plus ; inutile.
- Les guides ne disent nulle part qu'il faut trois fois la taille du
  magasin sur le disque (vérifié : `docs/guide/*/operations.md`,
  `quickstart.md`) : la limite existe sans être documentée (C6).

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Confirmer les deux budgets, déclarés dérivés, et documenter la règle de place** | Rien à recoder ; la règle devient visible |
| (b) Les resserrer près des mesures | Détecte des régressions, mais fixe un chiffre que la spec ne demande pas |
| (c) Les retirer du verdict | Plus de garde sur un poste à 8 Gio |

**Retenu : (a).**
- Constantes inchangées. Le commentaire de `bench.py` et le rapport
  disent « budget dérivé du poste de référence, à valider avec les
  cibles (L8-i) ».
- Guides FR et EN (`operations.md`, section des limites ; `quickstart.md`,
  prérequis) : prévoir sur le disque de `SILENE_HOME` trois fois la
  taille du magasin (génération reconstruite à côté de l'active, plus
  une sauvegarde) ; ordre de grandeur mesuré : 755 Mo pour 250 000
  notices synthétiques.

**Raisons.** Les deux budgets découlent de l'environnement que la spec
décrit, avec un multiplicateur que le code justifie ; les resserrer
inventerait une exigence.

**Conséquences.** `app/perf/bench.py` (commentaire, libellé du
rapport), guides FR/EN (le test de structure de L8-c reste vert : même
titres dans les deux langues), plan (P-2 tranchée).

**Réviser si** le mainteneur change le poste de référence (L8-i) ; si
la reconstruction passe dans un fichier séparé ou si les sauvegardes
sont compressées ou chiffrées (le multiplicateur change) ; si une
mesure sur le poste de référence dépasse la moitié d'un budget.

### I-53 — Charge vers la source : plafond de concurrence et disjoncteur (L8-l ; P-3 ; SEC-13)

**Question.** Aucun plafond de concurrence ni disjoncteur n'existe vers
la source en mode direct. « Pas plus de recherches à la source que
d'appelants » (L8-b) n'est vrai que pour une source qui abandonne une
recherche quand Silene ferme la connexion : Elasticsearch et OpenSearch
le font, Solr peut-être pas. Faut-il les construire en V1, ou documenter
la limite avec un TODO ?

**Analyse.**
- La spec en fait une exigence, pas une option : SEC-13 (« exigence
  obligatoire ») nomme « concurrence, budget global, circuit breaker et
  retries bornés » ; §9.2 donne en exemple « 5 requêtes concurrentes
  vers la source, timeout 5 s et budget global 10 s » ; §15.1 « Charge
  source » : « jamais au-delà des plafonds configurés de concurrence ».
  Sans plafond, cette ligne est invérifiable : il n'y a rien à ne pas
  dépasser. SPECS §30.1 recommande aussi un disjoncteur simple.
- AGENTS.md : « backend safety » d'abord ; l'actif protégé est la
  disponibilité du catalogue de l'institution (§9.1).
- Le code (`app/adapters/http_engine.py`) borne les tentatives
  (`max_retries`) et leur durée (`retry_deadline_seconds`), mais :
  1. rien ne borne les appels simultanés, sinon le pool de fils d'anyio
     (40) et le pool de `httpx` (100) ;
  2. un délai de lecture dépassé est retenté (`httpx.TimeoutException`
     est « transitoire ») : contre une source qui n'abandonne pas, chaque
     appelant laisse jusqu'à `max_retries + 1` recherches en cours ;
  3. la limite de durée n'est vérifiée qu'entre deux tentatives : une
     tentative commencée juste avant l'échéance dure encore
     `timeout_seconds` (pire cas 30 + 15 s par défaut) ;
  4. une source en panne reçoit, de chaque appelant, toutes ses
     tentatives, sans pause.
- Le quota public borne le débit, pas la concurrence (tout le quota
  d'une fenêtre peut arriver dans la même seconde), et rien ne borne les
  clés partenaires ni l'administration.
- Seul le mode direct (Elasticsearch, OpenSearch, Solr, tous par
  `HttpEngineAdapter`) est concerné. Le moissonnage du miroir lit chaque
  source par un seul job à la fois (`409 source_busy`), page après page,
  avec des reprises bornées (`app/sync/harvest.py`) ; les sondes de
  l'assistant ont le budget de CON-03 (4 simultanées).
- Une limite de temps côté moteur (`timeAllowed` de Solr, `timeout`
  d'Elasticsearch) renvoie des résultats partiels avec un drapeau :
  le contrat (total exact) obligerait à les traiter en erreur, et la
  limite reste indicative côté moteur. Le disjoncteur et l'absence de
  nouvelle tentative suffisent à borner le travail abandonné.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Documenter la limite, TODO après V1 | SEC-13 et « Charge source » non remplies ; une V1 qui peut saturer le catalogue qu'elle protège |
| (b) Plafond de concurrence seul | Borne Silene, pas la source qui n'abandonne pas : chaque délai dépassé libère une place pendant que la recherche continue |
| **(c) Plafond, disjoncteur simple, pas de nouvelle tentative après un délai de lecture, budget global plafond réel** | Travail en cours à la source borné, même sans abandon ; échec explicite 503 |
| (d) (c) plus limite de temps côté moteur | Résultats partiels à rejeter ; requêtes changées pour un gain marginal |

**Retenu : (c).**
- **Configuration** (`BackendConfig`, mode expert ; un bloc `mirror`
  refuse une valeur autre que la valeur par défaut, comme `url` et
  `index`, I-15) :
  - `max_concurrent_requests: int = 5` (1 à 50) ;
  - `circuit_breaker.failure_threshold: int = 5` (1 à 100) ;
  - `circuit_breaker.open_seconds: float = 30` (1 à 600).
  `timeout_seconds` (15) et `retry_deadline_seconds` (30) gardent leurs
  valeurs : la spec donne 5 s et 10 s en exemple « à ajuster aux tests
  de capacité » ; les changer est hors de cette décision.
- **Plafond.** Un sémaphore par adaptateur (donc par source et par
  révision active) dans `HttpEngineAdapter._request`, tenu pendant tout
  l'appel, tentatives et attentes comprises. Une place s'attend au plus
  1 s (constante), puis l'appel échoue sans toucher la source :
  `ConnectorError` de genre nouveau `saturated`, 503
  `backend_saturated` avec `Retry-After: 1`. Toutes les lectures
  passent par là : recherche, notice, facettes, OAI direct, `readyz`,
  aperçu de l'administration. Un aperçu qui lit le serveur de la source
  servie attend une place parmi celles de l'adaptateur servi ; la sonde
  d'un candidat sur un autre serveur garde son propre plafond (précisé
  par la seconde revue de L8, constat F3).
- **Disjoncteur** (même adaptateur ; fermé, ouvert, mi-ouvert) :
  - compte les échecs consécutifs de genre `unavailable` (transport,
    délai, 5xx et 429 après tentatives) ; ni les 4xx
    (`backend_rejected_request`), ni les refus `saturated` ;
  - au seuil, il s'ouvre : chaque appel échoue aussitôt en 503
    `backend_unavailable`, `Retry-After` = secondes d'ouverture
    restantes (arrondies au-dessus), sans requête à la source ;
    `/v1/readyz` répond non prêt sans appeler la source ;
  - après `open_seconds`, un seul appel d'essai passe (les autres sont
    refusés comme ouvert) : réussi, il referme et remet le compte à
    zéro ; échoué, il rouvre ;
  - l'échec est compté avant que la place du plafond soit rendue.
- **Nouvelles tentatives.** `httpx.ReadTimeout` et `httpx.WriteTimeout`
  ne sont plus retentés (la requête a pu atteindre la source, qui peut
  continuer) ; restent retentés : `ConnectTimeout`, `ConnectError`,
  `PoolTimeout`, `RemoteProtocolError`, `ReadError`, et les réponses 429
  et 5xx transitoires.
- **Budget global.** Chaque tentative reçoit le délai
  `min(timeout_seconds, temps restant de retry_deadline_seconds)` ;
  aucune ne commence le budget épuisé. Pire cas d'un appel :
  `retry_deadline_seconds` plus 1 s d'attente de place. *Revu (seconde
  revue de L8, F11)* : la borne vaut pour chaque attente d'une tentative
  (place dans le pool, résolution du nom et connexion, toutes ses
  adresses ensemble, envoi, chaque lecture), coupée à ce qui reste du
  budget à son début ; les attentes s'additionnent, et une source qui
  envoie lentement mais sans s'arrêter peut faire durer un appel
  au-delà du budget. La résolution (`getaddrinfo`) est bornée par le
  délai de connexion.
- **Plusieurs workers.** Plafond par processus : le plafond effectif
  vers la source est `workers × max_concurrent_requests`. Il est écrit
  au journal au démarrage et affiché à côté du réglage (« valeur
  effective », §9.2) ; README et INSTALL le disent.
- **Observabilité** (SEC-13, « coût source observable ») : jauges
  `silene_backend_inflight` et `silene_backend_circuit_open` (0 ou 1),
  publiées par le seul adaptateur servi, jamais par une sonde de la
  console (seconde revue de L8, F3) ; compteur
  `silene_backend_refusals_total{reason="saturated"|"circuit_open"}`.
- **Erreurs.** `backend_saturated` entre dans le catalogue de la
  console et dans les deux catalogues des guides (test de L8-c).
- **Tests** (`tests/security/test_v1_l8l_source_load.py`, vrai uvicorn
  et moteur de substitution de L8-b, auquel on ajoute un mode qui
  n'abandonne pas, à la manière de Solr) :
  1. 16 clients, moteur lent qui abandonne : jamais plus de
     `max_concurrent_requests` recherches ouvertes à la source ; les
     appels en trop reçoivent 503 `backend_saturated` avec
     `Retry-After` et n'atteignent pas la source ;
  2. moteur qui n'abandonne pas et plus lent que le délai : jamais plus
     de `max_concurrent_requests + failure_threshold` recherches
     ouvertes à la source ; puis aucune requête pendant
     `open_seconds` ; puis un seul essai ; un essai réussi referme ;
  3. un délai de lecture dépassé donne une seule tentative (le test
     `test_a_source_slower_than_the_timeout_gives_a_bounded_503` de
     L8-b passe à `len(attempts) == 1`) ; une connexion refusée est
     retentée ;
  4. une réponse 4xx ne compte pas pour le disjoncteur ;
  5. durée d'un appel au plus `retry_deadline_seconds + 1` s ;
  6. configuration : bornes, refus dans un bloc `mirror` ;
  plus des tests unitaires de l'automate du disjoncteur à horloge
  simulée. Suite sur moteurs réels (ES 8.15, OS 2.19, Solr 9.11 et
  10.1) : l'adaptateur change.

**Raisons.** SEC-13 est obligatoire et « Charge source » n'est
vérifiable qu'avec un plafond configuré. Le plafond seul ne protège pas
une source qui n'abandonne pas ; le disjoncteur et l'arrêt des
nouvelles tentatives après un délai bornent le travail abandonné sans
toucher aux requêtes envoyées.

**Conséquences.** `app/adapters/http_engine.py`, `app/config/models.py`,
`app/connectors/errors.py` (genre `saturated`), `app/metrics/`,
`app/publication/widening.py` (les trois champs sont neutres : ils ne
publient rien), catalogue d'erreurs, README (table de configuration),
INSTALL (plusieurs workers), guides FR/EN (limites, dépannage),
CHANGELOG, `app/TODO.md`, dossier (ligne « Charge source », SEC-13).
Un appel de l'administration partage le plafond de la source : sous
charge publique, un aperçu peut recevoir `backend_saturated` ; le quota
public reste la première barrière. Une nouvelle révision crée un
adaptateur neuf : le disjoncteur repart fermé.

**Réviser si** les mesures du poste de référence (L8-i) montrent des
refus `backend_saturated` sous la charge de recette (5 req/s) : relever
la valeur par défaut, pas retirer le plafond ; ou si un moteur réel de
la CI ne libère pas sa recherche à la déconnexion au point de dépasser
la borne du test 2.

### I-54 — Avis de sécurité des dépendances verrouillées : montée de version (L8-k)

**Question.** `pip-audit` signale neuf avis sur les versions
verrouillées : starlette 1.0.0 (cinq, corrigés en 1.3.1), anyio 4.13.0
(deux), idna 3.13 et certifi 2026.4.22. La PR Dependabot n° 34 ne couvre
que starlette et idna. L8 a laissé la montée au mainteneur. La boucle
la fait-elle ?

**Analyse.**
- Rien ici n'exige un humain : ni coût, ni compte, ni décision de
  contrat. Monter des dépendances épinglées vers des versions corrigées
  est un travail de boucle, prouvé par la CI.
- Vérifié le 16 décembre 2026 dans un environnement jetable (Python
  3.11, pip-tools, `pip-audit` 2.10.1, base PyPI ; même résultat avec
  OSV) :
  - les neuf avis sont confirmés sur `requirements.txt` :
    PYSEC-2026-161, -2280, -2281, -248, -249 (starlette),
    PYSEC-2026-4024 et -4025 (anyio), PYSEC-2026-215 (idna),
    PYSEC-2026-4320 (certifi) ;
  - `pip-compile --upgrade-package` sur les quatre ne change que ces
    quatre lignes de `requirements.txt` ; fastapi 0.136.1 accepte
    starlette 1.3.1 (`starlette>=0.46.0`) ; `pip check` propre ;
  - avec ces versions, `pytest` hors navigateur, moteurs réels et
    qualification : 3365 réussis, 4 sautés ; `pip-audit` : aucun avis
    sur `requirements.txt` ;
  - `requirements-dev.txt` porte en plus 55 avis sur deux paquets que
    seul `pre-commit` amène : `virtualenv` 21.2.4 (19 avis ; sans avis à
    partir de 21.14.13) et `filelock` 3.29.0 (36 avis ; sans avis à
    partir de 4.3.0). Or `filelock` 4.3.0 exige
    Python 3.11 : le verrou, compilé en 3.11, ferait échouer
    l'installation du job de tests 3.10 (`lock-constraints.sh`).
    `pre-commit` ne sert pas en CI (aucun workflow ne l'appelle) ; seul
    `CONTRIBUTING.md` le cite, pour le poste du développeur.
- starlette 1.3.1 émet un `StarletteDeprecationWarning` (le
  `TestClient` sur `httpx` est déprécié au profit de `httpx2`) :
  avertissement de test seulement, sans effet sur l'application.
- Corriger tout de suite plutôt qu'attendre la PR n° 34 : elle laisse
  anyio (4.14.1) et certifi (2026.6.17) sous les versions corrigées.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Laisser au mainteneur | C7 reste ouverte sur un point que la boucle sait fermer |
| (b) Fusionner la PR n° 34 | Deux avis d'anyio et celui de certifi restent ouverts |
| **(c) La boucle monte les quatre paquets aux plus petites versions corrigées ; `pre-commit` sort de `dev`** | Verrous sans avis, 3.10 compris ; preuve par la CI complète |
| (d) Monter tout aux dernières versions | Changement plus large que le besoin ; Dependabot s'en charge ensuite |

**Retenu : (c).**
- **Versions exactes** (plus petites versions corrigées, vérifiées) :
  starlette 1.0.0 → **1.3.1** ; anyio 4.13.0 → **4.14.2** ; idna 3.13
  → **3.15** ; certifi 2026.4.22 → **2026.10.18**.
- **`pyproject.toml`** : `pre-commit>=3.8.0` quitte `dev` pour un extra
  `hooks` (non verrouillé, comme `otel`, `redis`, `desktop`) ;
  `scripts/setup.sh` (cible `make setup`) installe `.[dev,hooks]` ;
  `CONTRIBUTING.md` le dit. Sortent ainsi du verrou de
  développement : cfgv, distlib, identify, nodeenv, pre-commit,
  python-discovery, virtualenv.
- **Verrous**, avec Python 3.11 et pip-tools (en-tête inchangé) :
  ```
  pip-compile --generate-hashes --strip-extras --output-file=requirements.txt pyproject.toml \
    --upgrade-package starlette==1.3.1 --upgrade-package anyio==4.14.2 \
    --upgrade-package idna==3.15 --upgrade-package certifi==2026.10.18
  pip-compile --extra=dev --generate-hashes --strip-extras --output-file=requirements-dev.txt pyproject.toml \
    --upgrade-package starlette==1.3.1 --upgrade-package anyio==4.14.2 \
    --upgrade-package idna==3.15 --upgrade-package certifi==2026.10.18 \
    --upgrade-package filelock==4.3.0
  ```
  Le verrou de développement est régénéré une fois, après l'ajout des
  dépendances d'I-55 et d'I-57 ; `filelock` y revient par `pip-audit`
  (`cachecontrol`), à 4.3.0, seulement en Python 3.11 et plus (marqueur
  d'I-55). Résultat vérifié : aucun avis sur les deux verrous ; la
  résolution Python 3.10 du verrou (sans les paquets à marqueur)
  aboutit.
- **Preuve** : ruff, format, mypy, pytest 3.10 à 3.13, suite
  navigateur (formulaires et `Host` touchés par les correctifs de
  starlette), suite sur moteurs réels (chemin HTTP), docker-e2e,
  `check-lockfiles.sh`. Le Dockerfile et l'archive serveur installent
  `requirements.txt` par empreinte : rien d'autre à changer.
- La PR Dependabot n° 34 devient caduque ; Dependabot la ferme ou la
  rebase de lui-même. Les montées suivantes restent à Dependabot, sous
  la porte d'I-55.

**Raisons.** Les correctifs existent, s'installent avec la version de
FastAPI en place et passent la suite : les garder ouverts laisserait C7
en défaut sans raison. Sortir `pre-commit` du verrou retire 55 avis
qu'aucun job ne justifie et que Python 3.10 ne peut pas corriger.

**Conséquences.** `pyproject.toml`, `requirements.txt`,
`requirements-dev.txt`, `scripts/setup.sh`, `CONTRIBUTING.md`, CHANGELOG, dossier de
livraison (section « Vulnérabilités connues des dépendances » : avis
corrigés, versions ; C7 reste « non prouvé » tant que l'audit externe,
L8-g, manque).

**Réviser si** un correctif de starlette casse le contrat
(`tests/snapshots/openapi_paths.json`) ou la suite navigateur : épingler
la plus haute version qui passe et consigner l'avis restant par une
exception d'I-55 ; ou si l'avertissement `httpx2` devient une erreur
dans une version suivante.

### I-55 — Analyse des avis de dépendances en CI (L8-k)

**Question.** Aucun job ne vérifie les avis publiés sur les
dépendances verrouillées. Faut-il une étape `pip-audit`, et avec quelle
politique d'échec ?

**Analyse.**
- §18 : « pas de vulnérabilité critique/élevée non traitée affectant la
  promesse de sécurité ». Sans analyse en CI, C7 ne se prouve qu'à la
  main, une fois.
- Les gravités publiées sont souvent absentes ou tardives ; un filtre
  par gravité ferait passer un avis non noté. Le verrou d'exécution est
  petit (une trentaine de paquets) : tout avis y est traitable.
- Un avis publié rend la CI rouge sans changement du dépôt ; c'est le
  but, mais il faut un chemin quand aucun correctif n'existe.
- `pip-audit` amène `filelock` (≥ 4.3.0 sans avis, Python 3.11 et plus)
  : l'ajouter à `dev` sans marqueur casserait le job 3.10.
- `ci.yml` ne tourne que sur PR et `main`, mais `release.yml` l'appelle
  (`workflow_call`) et en fait une porte (`gates`) : un job dans
  `ci.yml` garde aussi la release. Pour la nuit, un workflow appelable
  séparé évite de relancer toute la CI.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Pas d'analyse, Dependabot seul | Dependabot n'empêche aucune fusion ni release |
| (b) Analyse informative (`continue-on-error`) | Vert malgré un avis : repli silencieux |
| (c) Bloquant sur gravité haute ou critique seulement | Un avis sans gravité publiée passe |
| **(d) Bloquant sur tout avis, deux verrous, exception par décision seulement** | C7 vérifiée à chaque PR et release ; un chemin explicite sans correctif |

**Retenu : (d).**
- **Outil.** `pip-audit>=2.10.1; python_version >= '3.11'` dans `dev`
  (verrou : 2.10.1). Sur 3.10 il n'est pas installé ; le job d'analyse
  tourne en 3.12.
- **Workflow** `.github/workflows/audit.yml` : `workflow_call`,
  `schedule` (une fois par nuit, minute non ronde), `workflow_dispatch` ;
  permissions `contents: read` ; actions épinglées par SHA. Un job
  « Dependency advisories » : installation par `lock-constraints.sh`
  comme les autres jobs, puis
  ```
  pip-audit --strict --disable-pip --no-deps --progress-spinner off -r requirements.txt
  pip-audit --strict --disable-pip --no-deps --progress-spinner off -r requirements-dev.txt
  ```
  sans `continue-on-error`. `ci.yml` l'appelle par un job `audit`
  (`uses: ./.github/workflows/audit.yml`) : PR, `main` et, par
  `release.yml`, chaque release.
- **Exceptions.** Seulement par `--ignore-vuln <ID>` dans `audit.yml`,
  et seulement si l'avis n'a pas de version corrigée installable ; chaque
  identifiant ignoré est cité par une décision de ce fichier avec sa
  raison et une date de réexamen d'au plus 30 jours. La boucle ne
  l'ajoute pas d'elle-même : un arbitrage le tranche (protocole, point 5).
- **Test** (`tests/security/test_v1_l8k_audit.py`) : `audit.yml` lance
  les deux commandes avec `--strict`, sans `continue-on-error` ;
  `ci.yml` l'appelle ; chaque `--ignore-vuln` est cité dans
  `docs/decisions-v1.md`.
- Dependabot reste en place pour proposer les montées.

**Raisons.** La promesse de sécurité ne vaut que si une release ne peut
pas partir avec un avis connu ; un échec explicite vaut mieux qu'un vert
trompeur.

**Conséquences.** `audit.yml`, `ci.yml`, `pyproject.toml`, verrou de
développement (I-54), README et SECURITY.md (politique), CHANGELOG,
dossier (C7 : « analyse des dépendances en CI » retiré de ce qui manque).
Une PR sans rapport peut devenir rouge le jour où un avis paraît : la
boucle monte alors le paquet (comme I-54) avant de poursuivre.

**Réviser si** les avis sur le verrou de développement bloquent la
boucle plus d'une fois par mois sans correctif disponible : passer ce
verrou en informatif sur les PR, bloquant la nuit et en release.

### I-56 — p95 à froid sur 250 000 notices (L8-a, L8-o)

**Question.** Cache système vidé, les 50 premières requêtes du job de
nuit ont un p95 de 9,9 s (simple) et 20,6 s (facettes). Faut-il agir,
ou accepter ?

**Analyse.**
- La cible du §15.1 porte sur le régime établi : « p95 ≤ 500 ms […] à
  5 requêtes/s sur 10 min » ; pour le froid, la spec demande un
  rapport, pas une cible. Le banc le rapporte à part.
- La mesure vient d'un runner GitHub, cache vidé par `drop_caches`, sur
  un disque de nuage ; le poste de référence a un SSD local. Elle
  surestime le cas visé, sans qu'on sache de combien.
- Le coût est la lecture initiale du fichier (755 Mo) : il touche la
  première recherche après un redémarrage de la machine, pas le service
  courant. Un préchauffage (lecture du fichier au démarrage) déplacerait
  ce coût sans preuve qu'il manque sur un SSD.
- La limite n'est écrite dans aucun guide (C6 : « limites »).

**Options.**

| Option | Conséquence |
|---|---|
| **(a) Accepter sans cible ; rapporter ; documenter la limite** | Rien à recoder ; la limite est dite |
| (b) Préchauffer le magasin au démarrage | Code de plus pour un problème non mesuré sur SSD |
| (c) Cible à froid dans `--enforce` | Exigence absente de la spec ; rouge sur runner par construction |

**Retenu : (a).**
- Le banc garde la phase à froid, rapportée, hors verdict.
- Guides FR et EN (`operations.md`, limites ; `troubleshooting.md`) :
  après un redémarrage de la machine, les premières recherches lisent
  le magasin sur le disque et peuvent prendre plusieurs secondes sur un
  grand catalogue ; le régime normal revient ensuite.
- La campagne du poste de référence (L8-i) mesure aussi le froid.

**Raisons.** La spec ne fixe pas de cible à froid ; agir sur une mesure
de disque de nuage serait optimiser le mauvais environnement.

**Conséquences.** Guides FR/EN, dossier (ligne « Performance » : renvoi
à cette décision). Aucun code.

**Réviser si** la mesure à froid sur le poste de référence (L8-i)
dépasse 5 s au p95 avec facettes, ou si le panel (L8-e) bute sur la
première recherche : ouvrir un sous-lot de préchauffage.

### I-57 — OpenAPI validé par un validateur indépendant (L8-o ; TST-24)

**Question.** §15.1 « Conformité » demande un « OpenAPI validé » et
§15.4 « au moins une suite de référence indépendante de
l'implémentation ». Le document n'est vérifié que par l'instantané de
ses chemins. L8 n'a pas ajouté de validateur, faute de décision sur une
dépendance de développement nouvelle. Ajouter, ou accepter l'écart ?

**Analyse.**
- Une dépendance de développement n'entre ni dans l'image, ni dans
  l'archive, ni dans les installateurs ; §16 vise les « dépendances
  lourdes » du produit.
- Vérifié le 16 décembre 2026 : `openapi-spec-validator` 0.9.0 valide
  sans erreur le document `/v1/openapi.json` (OpenAPI 3.1.0) d'une
  instance ; ses dépendances sont sans avis (`pip-audit`). Plusieurs
  (`lazy-object-proxy` 1.13.1, `rpds-py`, `pydantic-settings`) exigent
  Python 3.11 aux versions que le verrou retient : même marqueur qu'I-55.
- Valider le document seul ne dit pas que le service s'y conforme ;
  `openapi-schema-validator`, amené par le même paquet, valide des
  réponses réelles contre leurs schémas.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Accepter l'écart | TST-24 et « Conformité » restent partiels pour une ligne de test |
| **(b) `openapi-spec-validator` en dev (Python 3.11 et plus) ; document et réponses validés** | Preuve indépendante ; saut explicite en 3.10 seulement |
| (c) Banc par propriétés (schemathesis) | Plus large, bien plus lourd ; hors besoin |

**Retenu : (b).**
- `pyproject.toml`, `dev` : `openapi-spec-validator>=0.9.0;
  python_version >= '3.11'` (verrou : 0.9.0, régénéré avec I-54 et
  I-55).
- `tests/contract/test_openapi_validator.py` :
  `pytest.importorskip("openapi_spec_validator", reason="Python 3.11+")` ;
  - `validate()` sur `/v1/openapi.json` en mode direct (Elasticsearch
    de substitution) et en mode miroir ;
  - réponses réelles validées contre le schéma de leur opération et de
    leur code : `GET /v1/search` (200 et une 400), `GET
    /v1/records/{id}` (200 et 404), facettes, une erreur 503 ; un
    écart fait échouer le test.
- Le saut n'a lieu qu'en 3.10 ; les jobs 3.11 à 3.13 l'exécutent.

**Raisons.** Une ligne de dépendance de développement ferme un critère
de conformité et un scénario bloquant ; rien ne justifie de l'accepter
ouvert.

**Conséquences.** `pyproject.toml`, verrou de développement, test,
dossier (TST-24 et ligne « Conformité » : « fait »), CHANGELOG. Si un
schéma réel diverge, le corriger est un changement de contrat : il
entre au CHANGELOG et dans l'instantané.

**Réviser si** le validateur cesse de suivre OpenAPI 3.1, ou si une
version de FastAPI produit un document qu'il refuse à tort.

### I-58 — Sortie réseau vers les sources : garde de destination et certificat invalide (L8-m ; TST-10, SEC-11)

**Question.** TST-10 est partiel : les redirections ne sont jamais
suivies et les secrets sont liés à l'origine, mais aucune adresse n'est
filtrée et aucun certificat invalide n'est testé. Agir en V1, ou
accepter ?

**Analyse.**
- SEC-11 est une exigence obligatoire : « résolution DNS et validation
  de destination à chaque nouvelle connexion/redirection ; adresses
  internes permises seulement dans le périmètre explicitement configuré
  par l'admin ». TST-10 est un scénario bloquant (« SSRF, redirections,
  DNS, cert invalide »).
- Aucune URL publique n'est suivie ; les URL viennent de
  l'administrateur (moteur, sources, assistant). Le risque restant est
  qu'un nom de source qui résolvait vers une adresse publique résolve
  plus tard vers une adresse interne (DNS rebinding) ou vers une adresse
  de métadonnées de nuage, et que Silene y envoie ses requêtes et ses
  identifiants.
- Les sources légitimes sont souvent internes : poste local (Omeka S sur
  `localhost`), Docker (`http://elasticsearch:9200`), intranet à DNS
  séparé (un nom public qui résout en `10.x`). Une liste d'interdits
  sur les adresses privées casserait ces cas ; un réglage de plus
  casserait le parcours sans YAML.
- Saisir l'URL est l'acte explicite de l'administrateur ; la classe
  d'adresse de sa première résolution en est le périmètre. Les adresses
  de lien local (dont 169.254.169.254) ne sont jamais une source
  légitime.
- Huit endroits créent un `httpx.Client` vers une source
  (`http_engine.py`, `connectors/detection.py`,
  `admin_ui/setup_service.py`, `admin_ui/assistant/detect.py`,
  `admin_ui/assistant/collections.py`, `importers/oaipmh.py`,
  `mapping/sample.py`, `sync/task.py`) ; les autres visent Silene
  lui-même (`network/probe.py`, `perf/`), GitHub
  (`admin_api/releases.py`) ou la boucle locale (`update/install.py`).
- Un certificat invalide fait échouer la poignée de main TLS avant tout
  en-tête : aucun identifiant ne part ; reste à le prouver et à vérifier
  que le diagnostic est expurgé.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Accepter TST-10 partiel | SEC-11 obligatoire non remplie |
| (b) Interdire les adresses privées sauf réglage explicite | Casse le poste local, Docker et les intranets ; un réglage de plus dans le parcours simple |
| **(c) Garde à chaque connexion : lien local et adresses spéciales toujours refusés ; classe interne ou publique fixée à la première résolution, passage du public à l'interne refusé** | SEC-11 remplie sans toucher au parcours ; DNS rebinding bloqué |

**Retenu : (c).**
- **Module** `app/network/egress.py` : une fabrique `source_client(...)`
  qui rend un `httpx.Client` (`follow_redirects=False`, comme
  aujourd'hui) dont le transport `httpcore` a un « network backend »
  enveloppé : à chaque connexion TCP neuve, il résout le nom
  (`getaddrinfo`), vérifie chaque adresse, et se connecte à l'adresse
  vérifiée (pas de seconde résolution, donc pas d'écart entre contrôle
  et usage) ; TLS garde le nom d'origine (SNI, vérification).
- **Toujours refusé** : adresses non spécifiées, lien local
  (169.254.0.0/16, fe80::/10), multidiffusion, diffusion, réservées
  (240.0.0.0/4), `fd00:ec2::254`, et leurs formes IPv4 dans IPv6.
- **Classe interne** (boucle locale, RFC 1918, 100.64.0.0/10,
  fc00::/7) ou publique : fixée à la première résolution réussie de
  chaque client (un adaptateur vit une révision ; un client de job vit
  un job). Ensuite, une résolution publique → interne est refusée ;
  l'inverse est admis.
- **Refus** : `ConnectorError` `unavailable` de raison
  `destination_refused` ; public : 503 `backend_unavailable` sans
  détail (règle existante des 5xx) ; administration : la raison et la
  classe, sans identifiant ni corps. L'assistant dit « source sur le
  réseau local » quand la première résolution est interne (information,
  pas question).
- **Les huit clients de source** passent par la fabrique ; un test
  statique (AST) refuse tout `httpx.Client(` de `app/` hors de la
  fabrique et d'une liste fermée : `network/probe.py`, `perf/`,
  `admin_api/releases.py`, `update/install.py`.
- **Tests** (`tests/security/test_v1_l8m_egress.py`) : résolveur
  simulé public puis `127.0.0.1` → refus, aucune connexion ouverte ;
  `169.254.169.254` et `[fe80::1]` → refus même en première résolution ;
  `localhost` et un nom résolvant `10.0.0.5` dès la première fois →
  admis ; serveur TLS local à certificat auto-signé avec authentification
  `basic` configurée → refus, le serveur ne reçoit aucun en-tête
  `Authorization`, diagnostic sans secret ni URL complète ; redirection
  toujours non suivie (test existant gardé).
- Suite sur moteurs réels (le transport des adaptateurs change) et
  qualification (sources en conteneurs : classe interne dès la
  première résolution).

**Raisons.** C'est la lecture littérale de SEC-11 : la destination est
validée à chaque connexion, et l'interne n'est admis que dans le
périmètre que l'administrateur a saisi, sans réglage de plus.

**Conséquences.** `app/network/egress.py`, les huit fabriques de
clients, catalogue d'erreurs (raison `destination_refused`), README
(sécurité), SECURITY.md, guides (dépannage), CHANGELOG, dossier (TST-10
« fait »). Reste hors de cette décision : une CA privée configurable
(SEC-10) ; aujourd'hui `SSL_CERT_FILE` remplace le magasin de
certificats par défaut.

**Réviser si** une installation légitime voit sa source passer d'une
adresse publique à une adresse interne (migration vers l'intranet) :
une nouvelle révision refixe la classe ; si cela ne suffit pas, ajouter
une action « reconnaître la source comme interne » dans l'interface.

### I-59 — TLS réel derrière un proxy inverse en CI (L8-n ; TST-20)

**Question.** TST-20 (« publication serveur TLS derrière reverse
proxy : URL correcte, HTTPS vérifié, sécurité admin, readiness réelle »)
est partiel : aucun TLS réel en CI. Agir, ou accepter ?

**Analyse.**
- Tout se fait sur un runner, sans tiers : nginx s'installe par apt,
  une CA jetable et un certificat se créent par `openssl` dans le test.
- Silene génère déjà les gabarits nginx, Caddy et Apache
  (`app/network/snippets.py`) : les faire servir pour de vrai prouve à
  la fois TST-20 et le gabarit donné à l'utilisateur.
- Le motif d'un test obligatoire en CI et sautable en local existe
  (`SILENE_TEST_BROWSER=required`, `tests/browser/conftest.py`) : pas
  de saut masqué (§15.4).

**Options.**

| Option | Conséquence |
|---|---|
| (a) Accepter TST-20 partiel | Scénario bloquant sans preuve alors qu'elle ne coûte qu'un job |
| **(b) nginx réel en CI, gabarit généré, CA jetable** | TST-20 prouvé ; gabarit nginx vérifié |
| (c) nginx, Caddy et Apache | Trois fois le coût ; nginx suffit à TST-20 |

**Retenu : (b).**
- `tests/integration/test_tls_reverse_proxy.py`, marqué par
  `SILENE_TEST_TLS_PROXY` : sauté en local si nginx ou openssl manque,
  échec si la variable vaut `required`.
- Le test crée une CA et un certificat pour `silene.test` (SAN DNS),
  rend le gabarit `snippets.nginx(base_url, upstream)`, n'y remplace
  que les deux chemins `ssl_certificate*` (après avoir vérifié qu'ils y
  sont), lance nginx sans privilège sur un port haut (`-p`, `-c`) devant
  un uvicorn de Silene publié (`trusted_proxies` = 127.0.0.1, URL
  publique `https://silene.test:<port>`). Le client se connecte à
  127.0.0.1 avec `sni_hostname` `silene.test`, CA jetable vérifiée.
- Vérifie : liens absolus, `Location` et `baseURL` OAI en
  `https://silene.test:<port>` ; HSTS sur HTTPS seulement (I-18) ;
  cookie de session admin `Secure`, `HttpOnly`, `SameSite` ; `Host`
  inconnu refusé à travers le proxy ; `X-Forwarded-*` d'un pair non
  fiable ignorés ; `/v1/readyz` 200 publié, 503 quand la publication
  est suspendue ; un client sans la CA échoue (TLS vraiment vérifié).
- `ci.yml` : job `tls-proxy` (ubuntu-24.04, `sudo apt-get install -y
  nginx`, `SILENE_TEST_TLS_PROXY=required`, seulement ce fichier).

**Raisons.** Le scénario est automatisable entièrement ; le laisser
partiel serait un écart choisi, pas subi.

**Conséquences.** Test, `ci.yml`, CHANGELOG, dossier (TST-20 « fait »
pour nginx ; Caddy et Apache restent des gabarits non exécutés, dit tel
quel dans INSTALL).

**Réviser si** un utilisateur signale un gabarit Caddy ou Apache faux :
étendre le job au serveur en cause.

### Arbitrages de la revue de L8 (I-60, I-61)

Arbitrage : agent d'analyse mandaté, 17 décembre 2026, sur deux
questions de conception soulevées par la revue indépendante de L8 (garde
de destination de L8-m, charge vers la source de L8-l). Aucune ne demande
d'humain : la boucle les applique en deux sous-lots, dans cet ordre
(sécurité d'abord) :

| Sous-lot | Décisions | Contenu |
|---|---|---|
| L8-p | I-60 | Périmètre de sortie déclaré, refus dans les deux sens |
| L8-q | I-61 | Part par sujet, disjoncteur et délais de lecture, coût des requêtes ES et OS |

Chaque sous-lot suit le protocole de la boucle (test d'abord, ruff,
format, mypy, pytest ; suite sur moteurs réels pour les deux, qui
touchent le transport ou les requêtes des adaptateurs ; suite navigateur
pour L8-p, qui ajoute une question à l'assistant).

### I-60 — Périmètre de sortie déclaré, plus appris par client (L8-p ; SEC-11 ; précise I-58)

**Question.** La garde d'I-58 fixe la classe d'un nom (interne ou
publique) à sa première résolution *dans chaque client*
(`DestinationGuard._classes.setdefault`, `app/network/egress.py`), et
chaque `source_client()` crée une garde neuve. Or un client se recrée à
chaque démarrage, révision de configuration, job de synchronisation et
détection. Qui tient la zone DNS d'une source publique peut répondre une
adresse interne à la première résolution d'un client neuf : le nom est
fixé « interne », admis, et les identifiants de la source partent vers
l'hôte interne. Comment le périmètre doit-il être déclaré et gardé, sans
compliquer le cas courant (moteur local en boucle locale ou nom
d'intranet) ?

**Analyse.**
- SEC-11 : « adresses internes permises seulement dans le périmètre
  explicitement configuré par l'admin ». Une classe apprise de la
  première réponse DNS n'est pas configurée par l'administrateur : elle
  l'est par qui répond au DNS à ce moment. I-58 la tenait pour l'acte
  explicite ; le constat montre que ce n'est vrai qu'une fois par client,
  et les clients sont nombreux et éphémères. Le défaut est réel, pas
  théorique : une révision ou un redémarrage suffit à le rejouer.
- Une classe apprise puis gardée sur disque (révision, fiche de source)
  déplace le problème sans le résoudre : la première résolution de la
  détection reste celle de l'attaquant.
- La plupart des sources internes se reconnaissent **au nom tapé**, sans
  DNS public : adresse littérale (`127.0.0.1`, `10.0.0.5`, `[::1]`),
  `localhost` et `*.localhost`, nom sans point (service Docker ou
  Compose : `elasticsearch`, `solr` ; poste Windows), noms réservés à
  l'usage privé et jamais délégués dans le DNS public : `.local`
  (RFC 6762), `.internal` (réservé par l'ICANN en 2024), `.home.arpa`
  (RFC 8375). Un nom sans point passe par les domaines de recherche de la
  machine, que l'établissement tient. Les tests de qualification et les
  installations Docker de la documentation entrent tous dans ce cas.
- Reste un seul cas qui demande l'administrateur : un nom pleinement
  qualifié, d'apparence publique, qui résout vers une adresse interne
  (intranet à DNS séparé : `catalogue.bib-ville.fr` → `10.1.2.3`, ou
  `.lan`, `.corp`, qui ne sont pas réservés). C'est exactement la forme
  de l'attaque : Silene ne peut pas les distinguer, seul l'administrateur
  le peut.
- Le sens interne → public, admis par I-58, n'est pas sans risque pour un
  nom confirmé interne : une réponse publique enverrait les identifiants
  hors de l'établissement (DNS interne détourné, poste portable hors du
  réseau qui interroge un DNS public). Refuser l'écart dans les deux sens
  est la lecture prudente. Un intranet à double pile répond souvent une
  adresse IPv4 privée et une IPv6 globale pour le même hôte : refuser
  toute la réponse le casserait ; ne garder que les adresses internes
  suffit.
- Une classe tirée de la configuration ne dépend plus de l'histoire du
  client : démarrage, révision, job et détection donnent la même
  réponse, et l'état mutable de la garde (`_classes`, verrou) disparaît.
- Les sources sont gardées à deux endroits : le moteur direct dans
  `backend` (révision de configuration, `app/config/revisions.py`) ; les
  sources d'import et de miroir dans la table `import_sources` (état,
  `app/storage/sqlite_store.py`), lue par les importeurs et par
  `MirrorSyncTask` (`app/sync/task.py:194`, qui ouvre aujourd'hui son
  client sans rien savoir de la source).
- Le projet n'a jamais été déployé (AGENTS.md) : aucune configuration
  réelle à reprendre ; la cohérence prime.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder I-58, documenter | SEC-11 non remplie : périmètre fixé par le DNS, rejouable à chaque client neuf |
| (b) Proposition de la revue : classe de la première résolution enregistrée à la validation, imposée ensuite | Refus dans les deux sens, mais la première résolution (détection) reste celle de l'attaquant ; une question à chaque source, même `localhost` |
| **(c) Classe attendue tirée du nom tapé ; seul un nom qualifié qui mène à une adresse interne demande une confirmation, gardée avec la source ; tout écart refusé dans les deux sens** | SEC-11 littérale ; aucune question pour la boucle locale, Docker et les noms réservés ; une question, une fois, pour l'intranet à DNS séparé |
| (d) Liste d'hôtes ou de réseaux internes autorisés, saisie à part | Un réglage de plus, en CIDR ; contraire au parcours sans YAML |

**Retenu : (c).**
- **Classe attendue** (fonction pure `expected_class(host, address_scope)`
  dans `app/network/egress.py`, sans DNS) :
  - adresse littérale : sa classe (`refused` : refusée dès la
    validation de la configuration) ;
  - `localhost`, `*.localhost`, nom sans point, suffixes `.local`,
    `.internal`, `.home.arpa` (liste fermée, en constante) : `internal` ;
  - tout autre nom : `internal` si l'administrateur l'a confirmé
    (`address_scope: internal`), sinon `public`.
- **Garde sans état** (`DestinationGuard`, plus de `setdefault` ni de
  `_classes`), à chaque connexion TCP neuve, comme I-58 :
  - une adresse de classe `refused` dans la réponse : refus
    (`why: special_address`), même sous `internal` ;
  - attendu `public`, une adresse interne dans la réponse : refus
    (`why: internal_not_confirmed`) ; cela couvre la première résolution
    comme le rebinding ;
  - attendu `internal` : seules les adresses internes de la réponse sont
    essayées, dans l'ordre du résolveur ; aucune : refus
    (`why: public_not_expected`).
  Le refus reste `DestinationRefused` (`unavailable`, raison
  `destination_refused`) : public 503 `backend_unavailable` sans détail ;
  administration : la raison `why` et la classe, sans identifiant ni
  corps (I-58).
- **Fabrique** : `source_client(*, perimeter: Perimeter, ...)`,
  `perimeter` **obligatoire** (pas de valeur par défaut : aucun appelant
  ne peut l'oublier). `Perimeter` est l'ensemble figé des noms confirmés
  internes ; `Perimeter.of(url, address_scope)` le construit (le nom de
  l'URL si `internal`, sinon vide). Un autre hôte que celui de la source
  (lien absolu renvoyé par une source) a sa classe tirée du nom seul.
  `address_class(client, host)` rend la classe attendue (l'assistant dit
  toujours « source sur le réseau local », information, pas question).
- **Où c'est gardé** :
  - moteur direct : `BackendConfig.address_scope: Literal["auto",
    "internal"] = "auto"` (mode expert), dans la révision. Refusé hors
    `auto` dans un bloc `mirror` (même règle que `url`, I-15) ; refusé
    avec une adresse littérale publique (contradiction) ; neutre pour
    `app/publication/widening.py` (ne publie rien) ; changer
    `address_scope` sans changer l'origine ne demande pas de nouveaux
    identifiants (`credential_binding.py` inchangé) ;
  - sources d'import et de miroir : colonne `address_scope TEXT NOT NULL
    DEFAULT 'auto'` de `import_sources` (migration nouvelle),
    champ de `ImportSource`, de l'API d'administration des sources et du
    formulaire ; `MirrorSyncTask`, `importers/oaipmh.py` et les
    connecteurs de miroir construisent le client avec
    `Perimeter.of(source.url, source.address_scope)` ; la fabrique par
    défaut de `MirrorSyncTask` lit la source du job.
- **Ce que demande l'interface.** Rien au départ. Avant tout contact
  avec la source (test de connexion de l'assistant, détection, aperçu,
  enregistrement d'une source), Silene résout le nom seulement
  (`egress.preflight(url, address_scope)` → `ok`, `needs_confirmation`
  ou `refused`, sans connexion TCP). Sur `needs_confirmation` (nom
  qualifié, `auto`, réponse interne), l'assistant pose une question, une
  seule fois : « Cette adresse mène à une machine du réseau interne de
  l'établissement. Est-ce bien votre serveur ? » — « Oui, c'est notre
  serveur interne » (le brouillon prend `address_scope: internal`,
  enregistré avec la révision ou la source) ou « Non, corriger
  l'adresse ». Aucune requête, donc aucun identifiant, ne part avant la
  réponse. La console (page du moteur, formulaire de source) montre une
  case « Serveur du réseau interne (intranet) » dans les réglages
  avancés, avec le même contrôle à l'enregistrement.
- **Détection avant qu'une source existe** : même règle, avec le
  `address_scope` du brouillon (`auto` au départ) ; la question ci-dessus
  la précède.
- **Configurations existantes** : aucune reprise de valeur (jamais
  déployé). `auto` couvre la boucle locale, les adresses littérales,
  Docker et les noms réservés. Une configuration dont le nom qualifié
  résout en interne est refusée avec `internal_not_confirmed` :
  `/v1/readyz` non prêt, journal `source_internal_not_confirmed` au
  démarrage (pré-vol), et le tableau de bord de la console propose
  l'action « C'est notre serveur interne », qui enregistre une révision
  avec `address_scope: internal`. CHANGELOG : rupture signalée.
- **Tests** (`tests/security/test_v1_l8p_perimeter.py`, résolveur
  simulé et serveur local qui note chaque connexion et chaque en-tête) :
  1. nom qualifié `auto` dont la *première* résolution est `10.0.0.5` :
     refus, aucune connexion, aucun `Authorization` reçu ; rejoué avec un
     client neuf à chaque fois (démarrage, révision, job, détection) ;
  2. même nom avec `internal` : admis ; réponse `10.0.0.5` et
     `203.0.113.5` : seule `10.0.0.5` est contactée ; réponse publique
     seule : refus `public_not_expected`, aucun en-tête reçu ;
  3. `auto` admis sans question : `localhost`, `elasticsearch`,
     `es.internal`, `nas.local`, `x.home.arpa`, `10.0.0.5`, `[::1]` ;
  4. nom public, puis résolution interne : refus (rebinding, gardé) ;
  5. `169.254.169.254`, `[fe80::1]`, `fd00:ec2::254` refusés même sous
     `internal` ;
  6. configuration : `address_scope` hors `auto` refusé dans un bloc
     `mirror` et avec une adresse littérale publique ;
  7. migration de `import_sources` ; `MirrorSyncTask` et l'importeur
     OAI construisent leur client avec le périmètre de la source ;
  8. assistant : `needs_confirmation` affiche la question, le moteur de
     substitution ne reçoit rien avant la réponse ; après « Oui », la
     révision porte `address_scope: internal` (suite navigateur) ;
  9. le test statique (AST) d'I-58 est gardé ; un appel à
     `source_client` sans `perimeter` ne passe pas mypy.
  Les tests d'I-58 qui supposaient la fixation par première résolution
  (« `10.0.0.5` dès la première fois → admis » pour un nom qualifié)
  passent à la règle nouvelle. Suite sur moteurs réels (transport des
  adaptateurs) et qualification (sources en conteneurs : noms sans
  point, donc `internal` sans question).

**Raisons.** Le périmètre devient ce que l'administrateur a tapé ou
confirmé, pas ce que le DNS a répondu le premier ; c'est la lecture
littérale de SEC-11. Le cas courant (boucle locale, Docker) ne voit
aucune question ; le seul cas ambigu en voit une, une fois, avant
qu'aucun identifiant ne parte.

**Conséquences.** `app/network/egress.py` (classe attendue, garde sans
état, `Perimeter`, `preflight`), les huit appels à `source_client`,
`app/config/models.py`, `app/storage/migrations.py` et
`sqlite_store.py`, `app/sync/task.py`, `app/importers/oaipmh.py`,
assistant et console (question, case, action du tableau de bord),
messages FR/EN (`internal_not_confirmed`, `public_not_expected`),
catalogue d'erreurs, README (table de configuration, sécurité), INSTALL
(intranet à DNS séparé), SECURITY.md, guides FR/EN (dépannage),
CHANGELOG, dossier (TST-10, SEC-11). I-58 reste en vigueur pour tout le
reste (fabrique unique, adresses spéciales, connexion à l'adresse
vérifiée, certificat invalide).

**Réviser si** un réseau légitime répond, pour un nom confirmé interne,
uniquement des adresses IPv6 globales (intranet IPv6 seul) : ajouter une
déclaration de préfixe, pas lever le refus ; ou si un suffixe d'usage
privé est réservé à son tour (l'ajouter à la liste fermée).

### I-61 — Part de chaque appelant public vers la source (L8-q ; SEC-13, §9.2 ; précise I-53)

**Question.** Le plafond d'I-53 (5 appels par défaut) est global par
adaptateur, sans part par appelant (`app/adapters/http_engine.py`,
`_guarded`). Cinq recherches lentes simultanées d'une seule adresse le
remplissent : tous les autres reçoivent `503 backend_saturated`. Et un
délai de lecture dépassé compte comme échec du disjoncteur : cinq
recherches qui dépassent `timeout_seconds` l'ouvrent 30 s pour tous. Le
quota public limite un débit, pas une concurrence : l'attaque se rejoue
bien en dessous de 60 requêtes par minute. Faut-il une part par sujet,
changer ce que compte le disjoncteur, ou les deux ?

**Analyse.**
- §9.2 : « Les limites s'appliquent globalement et par sujet, y compris
  derrière proxy. » I-53 n'a posé que la limite globale ; la limite par
  sujet manque, et c'est elle qui manque à l'attaque.
- Le sujet existe déjà : `key:<key_id>` pour une clé, sinon
  `ip:<adresse du client>` (`app/auth/dependencies.py`), l'adresse étant
  celle que donne `X-Forwarded-For` seulement depuis un proxy déclaré
  dans `network.trusted_proxies` (`app/network/middleware.py`). Il est
  fiable derrière proxy. Faiblesse : une adresse IPv6 complète est un
  sujet ; qui tient un /64 en a 2^64. Regrouper l'IPv6 par /64 vaut pour
  la part comme pour le quota.
- Une part de 2 par sujet sous un plafond de 5 : un sujet seul ne remplit
  plus le plafond ; il en faut trois. Une page publique peut lancer une
  recherche et des facettes en parallèle : 2 suffit ; au-delà, un refus
  immédiat est un signal clair (429, pas 503 : c'est la limite du sujet,
  pas la saturation de la source).
- Ne plus compter les délais de lecture ôterait au disjoncteur le seul
  frein au travail abandonné d'une source qui ne lâche pas (Solr, I-53,
  test 2). Ce serait céder la sûreté de la source (AGENTS.md) à la
  disponibilité. Mais un délai dépassé par un seul sujet dit surtout
  « cette requête coûte cher », pas « la source va mal » ; une source en
  détresse fait dépasser les délais de plusieurs sujets, ou échoue
  franchement (transport, 5xx). Le compte « consécutif » d'I-53 est déjà
  remis à zéro par tout succès : l'attaque ne marche que sur une
  instance peu fréquentée, où aucun succès ne s'intercale, mais elle y
  marche avec une seule adresse.
- Exiger au moins deux sujets dans la série pour qu'un délai de lecture
  ouvre le disjoncteur : un sujet seul ne l'ouvre plus. Son travail
  abandonné reste borné par sa part (2 appels en cours, au plus 2
  recherches abandonnées par `timeout_seconds`), du même ordre que le
  cycle d'I-53 (5 recherches puis 30 s fermé). Les échecs francs ouvrent
  comme avant, d'un seul sujet.
- Le coût des requêtes : Solr reçoit le texte échappé mot à mot (ni
  joker, ni flou, ni proximité). Elasticsearch et OpenSearch reçoivent
  `simple_query_string` avec ses drapeaux par défaut (`ALL`) : `a*`,
  `mot~2`, `"a b"~10` y sont des opérateurs, multipliés par 512
  caractères. Ce sont les seuls amplificateurs de coût que le public
  commande ; ils ne sont promis nulle part et Solr ne les a pas : les
  retirer borne le coût et rend la grammaire publique identique d'un
  moteur à l'autre (« backend-agnostic »). Cela ne rend pas les délais
  rares sur une source sous-dimensionnée (facettes à froid) : c'est un
  complément, pas un substitut à la part par sujet.
- Le plafond, la part et le disjoncteur sont par processus, sans Redis
  (§9.2 : « pas de dépendance Redis obligatoire en instance simple ») ;
  avec plusieurs workers, la part effective est `workers ×
  public_max_inflight`, comme le plafond d'I-53.

**Options.**

| Option | Conséquence |
|---|---|
| (a) Garder I-53 | Un client anonyme refuse le service à tous, rejouable sous le quota |
| (b) Ne plus compter les délais de lecture | Disponibilité gagnée, travail abandonné d'une source qui ne lâche pas sans frein : sûreté cédée |
| (c) Part par sujet seule | Le plafond n'est plus remplissable d'un sujet, mais deux appels lents d'un sujet ouvrent encore le disjoncteur sur une instance calme |
| **(d) Part par sujet, délais de lecture d'un seul sujet sans effet sur l'ouverture, opérateurs coûteux retirés d'ES et OS** | Un sujet seul ne refuse plus le service ; la source reste protégée des échecs francs et des délais venus de plusieurs sujets |

**Retenu : (d).**
- **Sujet** : une fonction `public_subject(request, identity)` (dans
  `app/auth/dependencies.py`), seule source du sujet pour le quota et la
  part : `key:<key_id>`, sinon `ip:<adresse>` (IPv4 entière, IPv6
  ramenée à son /64 : `ip:2001:db8:1:2::/64`), sinon `anonymous`. Le
  sujet est aussi posé dans une `ContextVar` (`app/auth/subject.py`)
  pour que l'adaptateur le lise ; un appel sans sujet public
  (administration, jobs, `/v1/readyz`) a le sujet `system`.
- **Part par sujet** : `RateLimitConfig.public_max_inflight: int = 2`
  (1 à 20). Refus de configuration en mode direct si
  `public_max_inflight > max(1, backend.max_concurrent_requests - 1)` :
  la part laisse toujours une place aux autres (sauf plafond de 1).
  Limiteur en mémoire `app/rate_limit/inflight.py`
  (`InflightLimiter.acquire(subject) -> bool`, `release(subject)`,
  entrée supprimée à zéro, verrou). Pris dans
  `authorize_public_caller` après le quota (un refus compte au quota),
  sans attente ; rendu par le middleware public de `app/main.py` une
  fois la réponse entièrement envoyée, corps en flux compris, dans un
  `finally`. Vaut pour toutes les routes `/v1/*` qui passent par
  `authorize_public_caller` (recherche, notice, facettes, suggestions,
  OAI), en direct comme en miroir ; ni `/v1/livez`, ni `/v1/readyz`, ni
  l'administration. Refus : 429 `concurrency_exceeded`,
  `Retry-After: 1`, aucune requête à la source ; compteur
  `silene_public_concurrency_refusals_total` (sans étiquette de sujet).
  Le quota (`InMemoryRateLimiter` et Redis) prend le même sujet (IPv6
  par /64).
- **Disjoncteur** (`app/adapters/circuit.py`) : l'issue d'un appel
  devient `success`, `neutral`, `failure` (transport, connexion, 5xx et
  429 après tentatives) ou `timeout` (délai de lecture ou d'écriture
  dépassé, non retenté depuis I-53). `record(ticket, outcome, subject)` ;
  la série en cours garde son compte, un drapeau « échec franc » et
  l'ensemble des sujets de ses `timeout`. Elle ouvre quand
  `compte >= failure_threshold` **et** (échec franc dans la série **ou**
  au moins deux sujets distincts parmi ses `timeout`). Un succès remet
  tout à zéro. L'appel d'essai (mi-ouvert) rouvre sur `failure` comme
  sur `timeout`, quel qu'en soit le sujet (inchangé). `_counted` lit le
  sujet dans la `ContextVar` et distingue `timeout` par le type de
  l'exception (`httpx.ReadTimeout`, `httpx.WriteTimeout`), porté par la
  `ConnectorError` comme attribut interne, jamais sérialisé.
- **Coût des requêtes** : Elasticsearch et OpenSearch envoient
  `simple_query_string` avec `"flags": "AND|OR|NOT|PHRASE|PRECEDENCE|WHITESPACE|ESCAPE"`
  (plus de `PREFIX`, `FUZZY`, `NEAR`, `SLOP`) : `*` et `~` y deviennent du
  texte, comme dans Solr. Les suggestions (`match_phrase_prefix`) ne
  changent pas. `timeout_seconds` et `retry_deadline_seconds` gardent
  leurs valeurs (I-53).
- **Erreurs** : `concurrency_exceeded` (429) entre dans le catalogue de
  la console, les deux catalogues des guides (test de L8-c) et
  l'OpenAPI des routes publiques.
- **Tests** (`tests/security/test_v1_l8q_fair_share.py`, vrai uvicorn et
  moteur de substitution de L8-b, sujets distincts par clés ou par
  `X-Forwarded-For` depuis un proxy déclaré) :
  1. un sujet, 6 recherches lentes simultanées : au plus 2 atteignent la
     source, les autres reçoivent 429 `concurrency_exceeded` avec
     `Retry-After: 1` ; un autre sujet reçoit 200 pendant ce temps ;
  2. un sujet, recherches plus lentes que le délai, au-delà de
     `failure_threshold` : le disjoncteur reste fermé, un autre sujet
     reçoit 200 (moteur lent pour un seul `q`) ;
  3. délais dépassés venus de deux sujets jusqu'au seuil : ouverture
     (comportement d'I-53) ; connexions refusées d'un seul sujet :
     ouverture ;
  4. deux adresses du même /64 partagent la part et le quota ; deux
     adresses avec la même clé aussi ; un `X-Forwarded-For` d'un pair non
     déclaré est ignoré ;
  5. la place est rendue après une réponse en flux (OAI) et après une
     erreur ;
  6. configuration : bornes, refus de la part qui égale le plafond ;
  7. Elasticsearch et OpenSearch : `q=mot~2` et `q=a*` cherchent le
     texte littéral (test de compilation, et suite sur moteurs réels) ;
  plus des tests unitaires de l'automate (sujets, échec franc, remise à
  zéro) à horloge simulée. Les tests d'I-53 (16 clients d'une même
  adresse) passent à des sujets distincts : leur borne
  (`max_concurrent_requests + failure_threshold` recherches ouvertes)
  reste vraie. Suite sur moteurs réels (requêtes ES et OS changées).

**Raisons.** §9.2 demande la limite par sujet, qui manquait. Garder les
délais de lecture dans le disjoncteur dès que plusieurs sujets les
subissent conserve la protection de la source qui ne lâche pas (sûreté
d'abord), tandis qu'un sujet seul ne peut plus que se ralentir lui-même.
Retirer les opérateurs coûteux d'ES et OS borne le coût sans rien
retirer de promis, et aligne les trois moteurs.

**Conséquences.** `app/auth/dependencies.py`, `app/auth/subject.py`,
`app/rate_limit/inflight.py`, `app/rate_limit/limiter.py` et
`redis_limiter.py` (sujet IPv6 /64), `app/main.py` (rendu de la place),
`app/adapters/circuit.py`, `app/adapters/http_engine.py`,
`app/adapters/elasticsearch/adapter.py` (OpenSearch hérite ou suit),
`app/config/models.py`, `app/metrics/`, catalogue d'erreurs, OpenAPI,
README (table de configuration, grammaire de `q`), INSTALL (part
effective avec plusieurs workers), guides FR/EN (429
`concurrency_exceeded`, opérateurs), CHANGELOG (rupture : `*` et `~`
littéraux sur ES et OS), `app/TODO.md`, dossier (SEC-13, « Charge
source »). Risque restant, écrit dans les guides et le TODO : trois
sujets ou plus (plusieurs adresses IPv4, plusieurs /64) remplissent
encore le plafond, et deux sujets peuvent encore ouvrir le disjoncteur
par des délais dépassés ; une attaque distribuée relève d'un pare-feu
applicatif devant Silene, hors V1.

**Réviser si** un partenaire légitime, servant beaucoup d'usagers par
une seule clé, bute sur `concurrency_exceeded` : ajouter une part par
clé (comme le quota par clé), pas relever la valeur anonyme ; ou si les
mesures du poste de référence (L8-i) montrent des 429
`concurrency_exceeded` sous la charge de recette ; ou si un utilisateur
réclame la troncature (`*`) sur ES ou OS : la rendre par une grammaire
publique bornée commune aux trois moteurs (longueur minimale du
préfixe), pas en rouvrant les drapeaux.

---

## Ce qui reste bloqué sur un humain

| Besoin | Lot | Effet tant qu'il manque |
|---|---|---|
| Certificat Windows : candidature SignPath Foundation, puis projet SignPath, jeton dans l'environnement `release` et variables d'activation (I-25) ; repli Trusted Signing | L7 | MSI en préversion non signée |
| Apple Developer ID (99 USD par an), secrets dans l'environnement `release` et variable d'activation (I-25) | L7 | `.pkg` en préversion non signée |
| Secrets de signature dans l'environnement `release` seulement, jamais au niveau du dépôt, et pas avant la fusion de L7-e ; aucun tag avant cette fusion (I-30) | L7-e | Créés plus tôt ou au niveau du dépôt, ils iraient au job `desktop`, sans approbation |
| Confirmer que `LICENSE` (Apache-2.0) fait foi (I-27) | L7-e | Aucun : les déclarations s'alignent sur `LICENSE` ; changer de licence resterait au mainteneur |
| Environnement `release` : relecteur requis, tags `v*` seulement (I-22) | L7-c | Tout run de tag échoue à `plan`, rien n'est publié |
| Releases immuables activées dans les réglages du dépôt (I-21) | L7-c | Les fichiers d'une release publiée restent modifiables par un compte en écriture |
| Paquet GHCR rendu public après la première publication (I-23) | L7-c | TST-19 de la release suivante échoue |
| Miroir de l'archive PMB 8.1.1.8, seulement si deux runs de nuit consécutifs finissent « non exécuté » avec un cache vide (I-50) ; la tentative scriptée a abouti (L5-j0, I-47) | L5 | Job PMB non exécuté ; la ligne PMB du générique OAI-PMH n'est plus revalidée |
| Révision d'I-45 pour CollectiveAccess 2.0.12 : aucun rôle en lecture seule n'est prouvable (le point GraphQL d'édition accepte le compte) et le compte ne lit aucune version (I-43) ; Koha, AtoM et CA ont leur instance en CI, AtoM sa preuve de version (L5-f à L5-i) | L5-i | CollectiveAccess au niveau C ; pas de 1.0 (D-5) |
| Jeton Docker Hub en lecture seule (secret `DOCKERHUB_TOKEN`), seulement si deux runs de nuit consécutifs finissent « non lancé (limite de tirage) » (I-49) | L5 | Jobs Koha et AtoM non lancés ; aucune version inscrite |
| Utilisateur non technique observé (critère L4), panel d'au moins 10 personnes, lecteur d'écran | L4, L6, L8 | Critères marqués BLOQUÉ (humain) ; le reste du lot avance |
| Corpus réel par profil, poste de référence (dont la validation des budgets d'I-52 et la mesure à froid d'I-56), audit de sécurité indépendant | L8 | Recette incomplète ; releases `1.0.0-rc.N` seulement |
| Tags de release, validation de la spec V1 (dont l'écart du poste Linux sans démarrage en un clic, I-26, la lecture de « rétention bornée », I-34, et la réécriture de SPECS §26, I-36) et du libellé AGENTS.md sur le chemin d'écriture | tous | La boucle fusionne les PR dont la CI est verte (consigne du mainteneur, commit de fusion), ne publie pas |
