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
| D-5 | Omeka S 4.2.1 et 4.1.1, Koha 25.11, AtoM 2.10.2 et CollectiveAccess 2.0.12 en CI ; PMB 8.1 sans instance | L4, L5 | Instance PMB ; AtoM et CA si le harnais échoue |
| D-6 | Linux livré sans budget ; Windows et macOS en préversions non signées | L7 | Signature Windows, notarisation Apple, tags de release |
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
| I-19 | Restauration manuelle : publication suspendue au démarrage suivant ; retour arrière d'une mise à jour exempté | L7-b | — |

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
| SRU | Décidé en L5 selon le résultat de qualification ; en direct seulement si l'extraction exhaustive est fiable |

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
les révisions de configuration (I-11). La suspension s'inscrit alors
comme une révision au moment de la restauration, sans marqueur. Réviser
aussi si les pilotes jugent la reprise après restauration trop lourde :
on exempterait alors une archive postérieure au dernier `full` et au
dernier changement de configuration.

---

## Ce qui reste bloqué sur un humain

| Besoin | Lot | Effet tant qu'il manque |
|---|---|---|
| Certificat Windows (candidature SignPath ou budget Trusted Signing) | L7 | MSI en préversion non signée |
| Apple Developer ID (99 USD par an) | L7 | `.pkg` en préversion non signée |
| Instance PMB 8.1 ou export d'entrepôt | L5 | PMB en générique B, profil C |
| Instance AtoM ou CA si le harnais CI échoue deux fois | L5 | Générique B, profil C |
| Utilisateur non technique observé (critère L4), panel d'au moins 10 personnes, lecteur d'écran | L4, L6, L8 | Critères marqués BLOQUÉ (humain) ; le reste du lot avance |
| Corpus réel par profil, poste de référence, audit de sécurité indépendant | L8 | Recette incomplète ; releases `1.0.0-rc.N` seulement |
| Fusion des PR, tags de release, validation de la spec V1 et du libellé AGENTS.md sur le chemin d'écriture | tous | La boucle prépare, ne fusionne ni ne publie |
