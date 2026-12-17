# Plan de réalisation V1

Ce plan découle de l'[audit de conformité](./audit/conformite-v1.md) et suit le §16 de la [spécification V1](./specs/silene-v1.md). La spec reste une **proposition** tant que le mainteneur ne l'a pas validée. Les lots L0-bis et L1 ne dépendent d'aucune décision ouverte et peuvent démarrer ; les autres attendent les décisions signalées.

Règles communes à tous les lots (annexe A) :
- une PR distincte par lot, ou par sous-lot quand le lot est gros ;
- tout est vérifié : ruff, format, mypy, pytest, suite sur moteurs réels et docker-e2e quand le lot touche le backend ;
- un rapport d'écarts à la fin de chaque lot ;
- une revue indépendante ciblée ;
- aucune fusion automatique, aucune donnée réelle publiée.

Le projet n'ayant jamais été déployé, les ruptures de contrat ne coûtent rien : on privilégie la cohérence (AGENTS.md).

## Vue d'ensemble

| Lot | Contenu | Dépend de | Décisions | Taille |
|---|---|---|---|---|
| L0-bis | Corrections non ambiguës relevées par l'audit | — | — | S |
| L1 | Politique de publication et frontière de visibilité | L0-bis | D-3, D-4 (pour le mode direct) | L |
| L2 | Contrats connecteurs, registre, détection, niveaux A–D | L1 | D-7 | L |
| L3 | Magasin détenu par Silene (FTS5), synchronisation, suppressions | L1, L2 | D-1, D-2 | XL |
| L4 | Tranche verticale Omeka S de bout en bout | L1–L3 | D-5 (instance Omeka S) | L |
| L5 | Koha, PMB, AtoM, CollectiveAccess, SRU | L2–L4 | D-5, I-40 à I-49 | XL, bloqué sans instances |
| L6 | Assistant FR/EN, exploitation, sauvegarde, dépublication | L4 (en partie dès L1) | — | L |
| L7 | Distribution : installateurs, serveur, OCI, mise à jour | en parallèle dès L2 | D-6 | L, bloqué en partie sans budget |
| L8 | Recette : panel, corpus, performance, sécurité indépendante | L0–L7 | D-5, panel | XL, bloqué sans ressources externes |

## L0-bis — Corrections non ambiguës

**Objectif :** fermer les écarts de sécurité et de correction que l'audit a trouvés sur le périmètre existant, avant d'y construire quoi que ce soit.

- [x] CSV : neutraliser les cellules commençant par `= + - @` (tabulation, retour chariot) dans `/v1/search?format=csv` (SEC-16) — `915b3e5`
- [x] `Cache-Control: no-store` sur `/admin/*` et l'UI admin (API-01) — `915b3e5`
- [x] La clé admin n'est plus acceptée comme clé partenaire sur l'API publique (SEC-07) — `915b3e5`
- [x] Les secrets backend saisis dans l'assistant ne sont plus stockés dans `setup_drafts` : ils sont écrits directement en fichier annexe 0600 et le brouillon n'en garde qu'une référence (SEC-09) — `915b3e5`
- [x] L'URL à usage unique n'est plus écrite dans `launcher.log` ni dans le journal d'accès ; `silene start` n'affiche plus la clé admin, seulement le chemin du fichier (INS-04) — `915b3e5`
- [x] `hmac.compare_digest` pour le jeton `/metrics` (SEC-08) — `915b3e5`
- [x] `detect()` exige une signature Elasticsearch ou OpenSearch (`version.number`, `tagline` ou `distribution`) ; l'adaptateur OpenSearch refuse un Elasticsearch, et inversement (PRD-02) — `915b3e5`
- [x] `Retry-After` sur tous les 503 publics (§11.5) — `915b3e5`
- [x] Liens : refuser userinfo et schémas autres que http(s) en mode `direct` comme en `url_passthrough` ; `/v1/manifest` ne redirige que vers une URL validée (§7.2, proxy IIIF) — `915b3e5`
- [x] `date_parser` conserve le texte source (`display`) et ne remplit les bornes que pour une date interprétable (`1850` → 1850-01-01 / 1850-12-31) (§7.2) — `915b3e5`
- [x] `defusedxml` dans les `requires` Briefcase, avec un test qui compare ces `requires` aux imports de `app.main` (INS-01) — `915b3e5`
- [x] Readiness : `readyz` anonyme, corps minimal, 503 si le backend est injoignable ou le cluster rouge ; sonde de readiness k8s sur `readyz`, healthcheck Docker sur `livez` (voir le bilan) (OPS-05) — `915b3e5`
- [x] Supprimer l'alerte `SileneRetentionStalled` (`vector(0)`), ou la brancher sur une vraie métrique — `915b3e5, test 482691e`
- [x] mypy strict (`disallow_untyped_defs = true`), comme le demande AGENTS.md — `e426ccf`
- [x] Documentation réalignée sur le code : métriques du README, versions de SECURITY.md, commentaire k8s, redaction des logs, `docs/first-launch.md` (le contournement SmartScreen/Gatekeeper présenté comme un pis-aller assumé, pas comme le parcours normal) — `482691e`

**Critère d'acceptation :** chaque case a un test de non-régression qui échoue sans le correctif ; la CI complète est verte.

**Bilan L0-bis.** Tests dans `tests/security/test_v1_l0bis.py`, plus `test_the_other_backend_type_is_refused` dans la suite sur moteurs réels. Vérifié : chaque test échoue sur le code d'avant le lot (`3bbac74`), sauf les cas qui étaient déjà refusés (`javascript:`, `url_passthrough`), gardés comme témoins. Trois écarts assumés :
- `detect()` s'appuie sur `version.number` et `version.distribution`, pas sur `tagline`, que l'on peut modifier ;
- le test Briefcase compare les `requires` aux `dependencies` du `pyproject`, la liste qui fait foi, plutôt qu'aux imports de `app.main` ;
- le healthcheck Docker reste sur `livez` : une panne du backend ne doit pas marquer le conteneur malade. La readiness Kubernetes est sur `readyz` (SPECS §11.4).

**Revue indépendante L0-bis** (relecture du diff par un agent distinct, sans accès à mes conclusions) : 9 constats, tous corrigés dans `f9d0002` avec un test chacun. Les quatre importants : `date_parser` plantait sur l'année `0000` ; un objet `links` entier, `rights.uri` et les URL de `media` échappaient au contrôle des liens ; `readyz` lisait la santé du cluster entier (une panne d'un autre index ou l'absence du privilège `monitor` retirait Silene du service) et n'était pas protégé contre un afflux de sondes ; la doc renvoyait à `/admin/v1/status` pour un détail qui n'y était pas.

## L1 — Politique de publication

**Objectif :** une frontière de publication unique, appliquée **avant** toute requête au backend, sur toutes les surfaces. C'est le préalable de tout nouveau connecteur (§16).

Contenu :
- **Bloc `publication` dans la configuration (§8.2) :**
  - `status` : `unpublished`, `private`, `partners` ou `public`, avec `unpublished` par défaut ;
  - `revision` ;
  - `scope`, le prédicat documentaire ;
  - `visibility.strategy` et `unknown: deny` ;
  - matrice champ × usage : affichage, recherche, filtre, facette, tri, suggestion.
- **Ce que remplace ce bloc :**
  - `auth.public_mode` ;
  - les listes `allowed_facets`, `allowed_sorts`, `allowed_include_fields` et `query_fields`, qui deviennent des vues dérivées de la matrice ;
  - `allow_raw_fields`, supprimé.
- **Types forts.** `PublicationScope` et `AuthorizedQuery` ne sont produits que par le moteur de politique, et les adaptateurs n'acceptent que `AuthorizedQuery`. Le test live de l'assistant passe par le même chemin (INS-12).
- **Surfaces couvertes :** search, records (404 si hors périmètre), facets, suggest (lu via le mapper), collections, schema, CSV, JSON-LD, OAI (jetons liés à la révision de publication), manifest.
- **Un champ non publié ne peut servir ni de facette, ni de filtre, ni de tri, ni de recherche**, même si l'option le liste.
- **Dépublication d'urgence (SEC-05) :** un état `suspended` qui coupe toutes les surfaces publiques en une action, depuis l'UI et l'API. L'OAI devient indisponible tant que la suppression n'est pas propagée.
- **Clés de partenaires avec capacités :** recherche, moissonnage OAI, CSV ; quotas par clé (§1.3).
- **Une seule validation pour l'UI et l'API admin :** `PUT /admin/v1/config` passe par le même service que la publication de l'assistant (§12.1).

**Critères d'acceptation :**
- **TST-07.** Matrice canari automatisée, une notice privée et un champ canari, sur chaque surface et chaque format, contre de vrais Elasticsearch et OpenSearch : 0 fuite. La matrice couvre aussi les totaux, les compteurs de facettes, les suggestions et le 404.
- **TST-08.** Retrait de visibilité en cours de session : la notice disparaît de toutes les surfaces à la requête suivante, et les ETags changent.
- **TST-21.** Un nouveau champ dans la source n'est jamais publié sans approbation.
- Une installation vierge répond 503 `unpublished` sur l'API publique et ne contacte pas le backend (INS-05).

**Décisions :**
- **D-3**, la définition d'une collection. Recommandation : un alias ou un prédicat de champ, déclarés dans `scope`.
- **D-4**, la preuve en mode direct. Recommandation : le prédicat `scope` compilé dans chaque requête suffit comme preuve technique. Un compte backend restreint est recommandé mais non vérifiable automatiquement.

**Budget de complexité :** un module `app/publication/` (politique, compilation du périmètre, état), sans nouvelle dépendance.

**Réalisation L1** (branche `claude/v1-l1`) :
- [x] Bloc `publication` (`status`, `resume_status`, `revision`, `scope` avec visibilité et collections, matrice `fields`, `anonymous_capabilities`) ; `unpublished` par défaut ; les anciennes options sont supprimées et les listes autorisées dérivent de la matrice — `795ddce`
- [x] Types forts `PublicationScope`, `AuthorizedQuery`, `AuthorizedSuggestion`, émis par la seule `PublicationPolicy` ; les adaptateurs ES/OS n'acceptent qu'eux et compilent le périmètre dans chaque requête (D-4) ; lecture de notice par recherche bornée au périmètre — `795ddce`
- [x] Surfaces : search, records, facets, suggest (lu via le mapper, champ affiché obligatoire), collections, schema, CSV, JSON-LD, OAI (portée, révision dans les jetons), manifest — `795ddce, 54796dc`
- [x] Suspension d'urgence (API et bouton du tableau de bord) et reprise — `795ddce`
- [x] Capacités et quota par clé (`search`, `csv`, `oai`, `preview`) — `795ddce`
- [x] Chemin d'application unique (`app/publication/service.py`) pour l'API admin, l'import, le formulaire et l'assistant, avec vérification de l'index — `795ddce`
- [x] Assistant : étapes *Access* et *Fields*, test live via la politique candidate (INS-12) — `795ddce`
- [x] Tests : `tests/security/test_v1_l1_publication.py` (INS-05, SEC-01/02/03/05, D-4, TST-08, TST-21) — `54796dc` ; canaris sur vrais Elasticsearch 8.15 et OpenSearch 2.19, `tests/real_backend/test_publication_canary.py` (TST-07, TST-08, TST-21, INS-05) — `aa271cf`
- [x] Documentation : README, INSTALL, CHANGELOG, SPECS §19.3, §21.3, §24 — `270614a`

**Bilan L1.** Suite complète verte (ruff, format, mypy, pytest) ; suite sur moteurs réels verte sur Elasticsearch 8.15 et OpenSearch 2.19, canaris compris. Le critère INS-05 est vérifié deux fois : sans appel à l'adaptateur (tests unitaires) et sans hausse de `query_total` dans les statistiques de l'index (moteurs réels). Écarts assumés :
- `visibility.unknown: deny` n'est pas une option : le refus par défaut est câblé (un statut qui sert des notices exige une visibilité déclarée, SEC-01) ;
- `query_fields` reste la table de traduction nom public → champ backend, mais ne peut traduire que des noms qu'un usage approuvé requiert ; champs de recherche et de suggestion dérivent de la matrice ;
- un usage non approuvé répond `400 forbidden`, comme le reste du moteur de politique, plutôt que 403 ;
- le quota d'une clé est un nombre de requêtes par fenêtre de limitation, pas un couple minute/jour ;
- l'accès en statut `private` passe par une capacité `preview` dédiée ;
- la révision est gérée par le serveur : une valeur soumise est ignorée ;
- la vérification de l'index n'a lieu que si la configuration sert des notices et qu'un élément pertinent a changé (publication, backend, mapping, `query_fields`, OAI) ;
- la propagation des suppressions vers l'OAI (enregistrements `deleted`) relève de L3/L6 : en L1, la suspension rend l'OAI indisponible comme le reste ;
- les sources d'un champ approuvé (toutes les `sources` d'un `first_non_empty`, les `allowed_fields` d'un `template`) comptent comme ce champ pour la recherche, même quand une seule est affichée ;
- la page d'accueil `/` et les sondes (`readyz`) interrogent la disponibilité du moteur même sur une installation non publiée : elles ne lisent aucune notice ;
- les types de périmètre empêchent l'erreur, pas la malveillance : un code Python qui importe `_ISSUER` ou appelle `dataclasses.replace` peut en forger un. La garantie repose sur la revue (aucun module hors `app/publication/` ne le fait) ;
- les jetons de reprise OAI sont signés, pas chiffrés : ils portent la valeur de départage (l'identifiant) du dernier enregistrement, déjà publique.

**Revue indépendante L1** (relecture du diff par un agent distinct, sans accès à mes conclusions) : 4 constats importants et 4 mineurs, corrigés dans `c19c9af` avec un test chacun, qui échoue sans le correctif :
- un champ non affiché pouvait servir de facette, de filtre, de tri ou de recherche et fuiter par les compteurs : tout usage exige désormais l'affichage ;
- une modification vérifiée contre l'index pendant une suspension d'urgence l'annulait en s'appliquant : la bascule est un compare-and-swap (`409 conflict`) ;
- une réponse autorisée par la capacité d'une clé portait `Cache-Control: public` : toute requête avec clé est `private` ;
- la première clé de l'assistant ne pouvait pas lire une publication privée : elle reçoit `preview`, et la page des clés modifie capacités et quota ;
- le test live de l'assistant n'utilisait pas les champs de recherche ni le départage du candidat ;
- `q=` sans champ de recherche approuvé donnait un 500 ;
- `/v1/auth/whoami` et un `/v1/oai` désactivé échappaient à la porte de publication ;
- un statut `suspended` sans `resume_status` ne pouvait pas reprendre ; `query_fields.fields.date` était refusé à tort.
Retenus comme écarts assumés (ci-dessus) : sources des champs composés, jetons OAI, forge volontaire des types de périmètre, sonde de la page d'accueil.

## L2 — Contrats connecteurs

**Objectif :** des contrats typés qui permettent d'ajouter un moteur ou un logiciel sans toucher aux routes.

Contenu :
- **Interfaces séparées :**
  - `ReadAdapter`, avec `SearchPage`, `Capabilities` et `RecordResult` typés ; plus aucune lecture de `hits.hits` hors des adaptateurs ;
  - `HarvestAdapter`, avec session, fenêtre et checkpoint ;
  - `OwnedIndexWriter`, avec `apply` et `activate`, absent des connecteurs directs.
- **Taxonomie d'erreurs fermée (§3.3)**, incluant « sécurité indéterminée ».
- **Registre versionné des profils (CON-01, CON-02, §6.1)**, sous forme de fichiers déclaratifs avec schéma ; pas de code téléchargé.
- **Détection (§6.2)** :
  - signatures par produit et par version ;
  - classes `confirmé`, `probable`, `protocole reconnu`, `inconnu` ;
  - preuves conservées ;
  - budget de sondes de CON-03 : 16 requêtes, 4 en parallèle, 2 s par requête, 10 s au total ;
  - HTTPS par défaut ;
  - identifiants refusés en HTTP clair, sauf en loopback (CON-05).
- **Niveaux A–D (§2.1)** affichés ; C et D bloquent la publication.
- **Capacité absente (CON-06)** : le paramètre disparaît de `/v1/schema` et de l'OpenAPI de l'instance, et l'appel renvoie une erreur typée, jamais un 200 vide.
- **Solr** en adaptateur direct, si D-7 le place ici.

**Critères d'acceptation :**
- les contrats sont testés sur chaque moteur réel ;
- détection : 0 faux positif sur un corpus de réponses (ES, OS, Solr, OAI, SRU, pages HTML, JSON arbitraire) ;
- aucun paramètre de capacité absente ne renvoie de 200.

Sous-lots (boucle autonome) :
- [x] **L2-a** contrats `ReadAdapter` / `HarvestAdapter` / `OwnedIndexWriter`, `SearchPage`, `HarvestPage`, `Capabilities`, taxonomie fermée `ConnectorError` (7 sortes) ; aucune lecture de `hits` / `_source` / `aggregations` hors des adaptateurs (test AST) ; contrats testés sur ES 8.15 et OS 2.19 réels. — 852dc8e
- [x] **L2-0** (décisions D-2, D-8, DP-9, DP-11) : gel des imports (`bulk_index` hors du protocole, `container.ingest` supprimé, exécution en `409 imports_unavailable`) ; vérification de version opt-in (`maintenance.release_check`) ; `/metrics` toujours protégé ; DP-9 documenté et acquittement de l'assistant pour l'OAI en mode direct. — 6b4e446, 972f705
- [x] **L2-b** registre déclaratif et versionné des profils (CON-01, CON-02), schéma, doc de compatibilité générée. — 5032613
- [x] **L2-c** détection (§6.2) : signatures, classes, preuves, budget CON-03, HTTPS par défaut, CON-05 ; corpus sans faux positif. — 7fe9ba9
- [x] **L2-d** niveaux A–D affichés ; C et D bloquent la publication. — 16a7d2e
- [x] **L2-e** CON-06 : capacité absente retirée de `/v1/schema` et de l'OpenAPI, appel en erreur typée. — 3508d75
- [x] **L2-f** DP-10 : avertissement d'alias multi-index à la vérification de publication. — 7d7a3ce
- [x] **L2-g** DP-12 : `RequestContext` figé par requête, `publication_epoch` et revalidation finale (`503 publication_changed`). — 012cd5b
- Solr passe en **L2-S**, après L4 (D-7).
- [x] **Correctifs de la revue indépendante L2** (13 constats, tous traités). — 921c331

**Bilan L2.** Suite complète verte (ruff, format, mypy, pytest : 1293 réussis, 66 sautés) ; doc de compatibilité à jour (`python -m app.connectors.registry --check`) ; suites sur moteurs réels vertes sur Elasticsearch 8.15.3 et OpenSearch 2.19.8 (66 tests chacune). Écarts assumés :
- le `RequestContext` de DP-12 est un `ContainerState` figé (configuration, politique, adaptateur, mapper, époque) posé par un middleware sur `/v1/*`, et non un objet passé de route en route ;
- l'époque de publication bouge à tout changement du bloc de publication et à toute suspension, révocation, rotation ou restriction de clé, pas seulement quand l'effet restreint réellement ce qu'un appelant voit (prudence : un `503 publication_changed` de trop plutôt qu'une réponse sous l'ancienne politique) ;
- le contrôle périodique du niveau (MAP-05) attend l'exécuteur de travaux de L3 (I-4) : en L2, seuls le bouton *Vérifier la source* et `POST /admin/v1/support-level/check` le déclenchent ;
- l'acquittement expert d'un niveau C passe par la configuration (`publication.level_override`) ; son écran relève de L6 ;
- le niveau A n'est atteignable par aucune source livrée : aucun profil applicatif n'est encore certifié (L4 pour Omeka S) ;
- les capacités sont mesurées une fois par adaptateur (nouvel essai 30 s après un échec), pas à chaque requête ;
- une capacité absente répond `400 unsupported_operation`, comme les autres refus du moteur de politique ;
- Solr passe en L2-S, après L4 (D-7) ;
- compte sans `monitor` (arbitrage I-2 du 2026-12-15) : la lecture de `index.version.created` est une requête `_settings` à part, et non fusionnée avec celle de `max_result_window` ; même privilège, mais une sonde de plus, et seulement quand la racine répond 403 ;
- aucune suite réelle n'active la sécurité des moteurs : le compte au moindre privilège est testé sur des doubles (403 sur la racine) et le décodage de `index.version.created` sur les deux moteurs réels.

Revue indépendante (Opus) : 5 constats importants et 8 mineurs, tous corrigés dans 921c331 :
1. compte au moindre privilège noté D, et identifiants révoqués jamais suspendus ; arbitré (I-2) ;
2. course entre l'état figé et l'époque ;
3. l'OpenAPI exposait le contrat et sondait le backend pour tout appelant ;
4. la sonde de l'assistant envoyait des identifiants en HTTP clair ;
5. l'acquittement C n'était pas lié à la source ;
6. un connecteur non qualifié était noté B ;
7. `reassess` pouvait suspendre une configuration changée entre-temps ;
8. la vérification du tableau de bord bloquait la boucle d'événements ;
9. un budget de sondes fractionnaire faisait échouer la détection ;
10. les preuves de l'assistant étaient synthétisées sans passer par les détecteurs ;
11. des tests manquaient ;
12. la docstring de `reassess` était fausse ;
13. la documentation était en retard.

## L3 — Magasin détenu par Silene

**Objectif :** le mode miroir de §10, et le moteur local qui rend le poste autonome.

Contenu :
- **SQLite FTS5 (SYN-01)** :
  - générations ;
  - activation atomique ;
  - verrou d'instance ;
  - migrations versionnées.
- **Jobs (§10.2)** :
  - états `queued` → `running` → `validating` → `ready` → `activated`, plus pause et annulation ;
  - checkpoints durables ;
  - un seul job d'écriture par source ;
  - jobs interrompus détectés au redémarrage ;
  - exécution asynchrone consultable (§12.1).
- **Synchronisation** :
  - clé `(source, id)` (SYN-03) ;
  - incrémental OAI `from`/`until` avec recouvrement et Retry-After (SYN-04) ;
  - suppressions et tombstones, `deletedRecord` respecté (SYN-05, SYN-06) ;
  - compteurs lus / acceptés / exclus / invalides / supprimés ;
  - quarantaine des notices invalides (MAP-04).
- **Importeurs reciblés** vers le magasin selon D-2 ; plus aucune écriture dans l'index Elasticsearch ou OpenSearch lu.
- **OAI sortant** : `deletedRecord=persistent` quand le magasin garde les tombstones.

**Critères d'acceptation :**
- TST-16 (synchronisation interrompue, reprise, doublons, tombstones) ;
- performance du §15.1 mesurée sur le corpus de référence, avec un rapport ;
- une génération à moitié écrite n'est jamais visible.

**Décisions :**
- **D-1.** Recommandation : FTS5 par défaut sur le poste local ; Elasticsearch et OpenSearch en mode direct pour les institutions qui en ont déjà un.
- **D-2.** Recommandation : recibler les importeurs.

Sous-lots (boucle autonome) :
- [x] **L3-a** magasin FTS5 (D-1) : `app/store/`, schéma versionné par `user_version` (migrations en avant, schéma plus récent refusé), générations et activation atomique, fichiers 0600 dans un dossier 0700, contrôles SQLite ≥ 3.37 et FTS5, verrou d'instance, refus d'un `SILENE_HOME` sur partage réseau, `silene selfcheck --json`. — 1d36511
- [x] **L3-b** adaptateur miroir : `ReadAdapter` (recherche, notice, facettes, suggestions, énumération) avec la traduction SEC-12, et `OwnedIndexWriter` (écriture par page, quarantaine, collision de `public_id`, tombstones avec le garde-fou anti-fuite d'I-7). — 46d050c
- [x] **L3-c** exécuteur de jobs (I-4) : états du §10.2, persistance, pause et annulation coopératives, job `running` au démarrage → `failed (interrupted)`, `202 {job_id}` et `GET /admin/v1/jobs/{id}`, filigrane bas (DP-9). — 193b926
- [x] **L3-d** sources et synchronisation (D-2, I-8) : blocs `sources` et `mirror` à la place d'`imports` ; moissonneur OAI générique (`from`/`until` avec recouvrement, `deleted`, `Retry-After`, cycles de jetons, sets) ; checkpoints, compteurs, quarantaine (MAP-04) ; sources fichiers (CSV, Dublin Core XML, MARCXML, MARC, LIDO, EAD) en remplacement intégral ou en ajout/mise à jour, téléversement ; planificateur client de l'exécuteur. — 9307c7e
  Écarts : (1) le bloc `mirror` existe, mais les sources restent dans la table `import_sources` de la base d'état (pas de bloc `sources` dans la configuration) : elles se créent et se planifient depuis l'interface, ce qui garde le parcours actuel ; (2) le téléversement prend le corps brut de la requête (`?source=&format=&mode=`), pas un formulaire multipart, pour ne pas ajouter `python-multipart` ; (3) une source fichier déclarée avec un chemin serveur répond `409 upload_required` : un fichier se synchronise par téléversement ; (4) `import_runs` est supprimée (migration 16), l'historique d'une source est la liste de ses jobs ; (5) le mapping appliqué aux notices moissonnées est celui de la configuration : les importeurs produisent leur forme propre (`creators`, `subjects`…), que l'assistant devra proposer de mapper (L4, auto-mapping).
- [x] **L3-e** câblage du miroir : l'API publique sert le magasin, OAI sortant `deletedRecord=persistent` avec datestamps de commit (I-7, DP-9), fraîcheur de visibilité de 24 h et suspension au-delà (I-6).
  Arbitrage I-15 (sous-agent Opus). Étapes :
  - [x] lecture des notices stockées filtrée par la publication en vigueur, portée par `@collection`, datestamps stables et datés à l'activation ; requêtes OAI du magasin. — bcf3ac8, 98dc9ab
  - [x] **L3-e1** mode `backend.type: mirror` (bloc sans URL ni index ni identifiants, `mirror.enabled` supprimé, adaptateur miroir, `readyz` sans moteur, `409 mirror_empty`, réglages OAI du mode direct). — bf8d886
  - [x] **L3-e2** empreinte de projection par génération, garde de lecture (`503 publication_rebuilding`), reconstruction locale ou resynchronisation lancée d'office, `409 resync_required`. — 5e09135
  - [x] **L3-e3** fraîcheur de visibilité (`visibility_checked_at`, `full` à 75 % du délai, suspension automatique, reprise refusée `409 visibility_stale`, fichiers exemptés). — 5e09135
  - [x] **L3-e4** OAI sortant sur le magasin (`deletedRecord=persistent`, sets = collections, tombstones dans toutes les listes, borne `min(until, maintenant)` avec attente de la transaction ouverte). — 0f05d31
  - [x] **L3-e5** sources : téléversement vers une source déclarée, suppression qui retire sa génération, collision de `public_id` entre sources en quarantaine. — 1cf2cd1
  Écarts : (1) l'écart (2) de L3-d est dépassé : le téléversement prend `?source_id=&mode=`, le format, la saveur MARC et l'encodage CSV venant de la source déclarée (nouveau type `dc_xml_file`, une source fichier n'a plus de chemin) ; (2) une source supprimée pendant que Silene lit un moteur garde ses générations jusqu'au retour en mode miroir, où la maintenance les retire (tombstones compris) ; (3) les erreurs de validation des requêtes ne renvoient plus la valeur soumise (le gestionnaire échouait sur l'exception d'un validateur) ; (4) le code `store_busy` (503) nomme l'attente dépassée d'une transaction ouverte.
- [x] **L3-f** AGENTS.md réaligné (seule écriture : le magasin de Silene) ; générateur de 250 000 notices, rapport de performance et job CI de nuit (I-14) ; TST-16. — 4c136e7, f2e25d9, cc23a4d
  Écarts : (1) le banc est `python -m app.perf` (dans le paquet, typé et testé) ; le rapport enregistré (`docs/perf/mirror-250k-2026-12.md`) vient d'un conteneur à 4 vCPU, 2 min de charge et non 10 : la mesure de référence reste humaine (L8) ; (2) la première mesure a trouvé un classement `bm25` en sous-requête corrélée (p95 > 27 s), corrigé dans le même sous-lot ; (3) les points d'entrée d'import hérités qui écrivaient dans un moteur (`run_import`, `ingest*`) sont supprimés, leurs limites de pages et de durée (P3.9) passent à `harvest_pages` ; (4) à froid, une recherche à facettes sur un mot présent dans presque tout le corpus reste lente (p95 ≈ 3 s) : le total et les facettes sont exacts.

**Bilan L3.** Suite complète verte (ruff, format, mypy, pytest : 1487 réussis, 66 sautés, couverture 90,4 % après les corrections de revue) ; suites sur moteurs réels vertes sur Elasticsearch 8.15.3 et OpenSearch 2.19.8 (66 tests chacune) ; doc de compatibilité régénérée (magasin, fichiers et OAI-PMH en `experimental`). Critères d'acceptation :
- TST-16 : synchronisation coupée en pleine moisson reprise au checkpoint, compteurs justes et sans doublon, génération à moitié écrite jamais visible ; incrémental répété sans effet ; tombstones réservés aux identifiants servis (`tests/security/test_v1_l3_sync.py`) ;
- performance §15.1 mesurée sur 250 000 notices synthétiques avec rapport (`docs/perf/mirror-250k-2026-12.md`) : p95 à chaud 88 ms (simple) et 201 ms (facettes), 0 erreur, sur un conteneur à 4 vCPU ; la mesure sur le poste de référence reste **BLOQUÉ (humain)** (L8) ;
- une génération à moitié écrite n'est jamais visible (activation atomique, tests L3-a et TST-16).

Écarts assumés (en plus de ceux notés par sous-lot) :
- le mode miroir se choisit par `backend.type: mirror` (I-15) : une instance lit soit un moteur, soit son magasin, jamais les deux ; les imports n'existent qu'en mode miroir ;
- l'OAI sur le magasin rend tout le point d'accès indisponible (503) pendant une reconstruction ou une suspension, plutôt qu'une liste partielle ;
- le total et les facettes restent exacts : une requête à froid sur un mot quasi universel coûte environ 3 s à 250 000 notices ;
- les tests du banc lancent un vrai `uvicorn` (quelques secondes) pour couvrir le chemin complet.

Revue indépendante (Opus, plage `61527d4..b092639`) : 6 constats importants, 6 mineurs, tous corrigés (4538dbb) :
- importants :
  - un rechargement de configuration reconstruisait l'exécuteur de jobs pendant un job (job marqué interrompu, exécutable deux fois) : un exécuteur par processus, reprise au démarrage une seule fois ;
  - un datestamp pouvait reculer quand un incrémental modifiait une notice pendant la construction d'un complet : l'activation ne garde un datestamp que si la génération précédente le montre encore, et une source ayant un job inachevé ou reprenable en refuse un autre (`409 source_busy`, aussi pour le téléversement) ;
  - le filigrane d'écriture était effacé avant le COMMIT ;
  - fuite : `served_ids` se remplissait hors publication, donc une notice privée puis exclue devenait un tombstone public ; désormais seul ce qui devient visible pendant que la publication est ouverte est « servi » ;
  - fuite : un `upsert` de fichier continuait de servir une notice devenue privée : l'exclusion vaut suppression dans tous les modes (précision d'I-8 consignée) ;
  - la reconstruction locale paginait par OFFSET : pagination par rowid ;
- mineurs : identifiant public changé sans tombstone (tombstones par `public_id`), reprise lue dans la base d'état au lieu du magasin, lectures hors instantané (500 possible après une purge), `setSpec` absent des en-têtes OAI, empreinte confondant `True` et `"True"`, `stop()` sans pause, fichiers téléversés orphelins, suppression de source en course avec l'ordonnanceur, `Retry-After` manquant sur `store_busy`, `store_corrupt` non documenté, LIKE lent, page OAI recomptée à chaque reprise, `mirror.max_records` par génération.

Mesures après correction, à 250 000 notices : la transaction d'activation dure environ 3 s ; la purge de l'ancienne génération (54 s) se fait par lots après la bascule, sans bloquer les lectures ; une page OAI reprise passe d'environ 0,45 s à environ 18 ms avec les deux index ajoutés. Choix fait pendant les corrections : un job interrompu peut être annulé, pour libérer sa source sans le reprendre.

PR [#40](https://github.com/maribakulj/mini-GLAM-API/pull/40) vers `main` : CI GitHub verte sur ses 11 jobs (tests 3.10 à 3.13, lint et types, intégration ES 7.17, ES 8.15, OS 1.3, OS 2.19, Docker de bout en bout, verrous de dépendances) ; fusionnée le 2026-12-15 avec les PR #35 à #43, dans l'ordre.

## L4 — Tranche verticale Omeka S

**Objectif :** prouver toute la chaîne sur un vrai logiciel avant d'élargir (annexe A).

Contenu :
- profil Omeka S (API REST publique), miroir par défaut ;
- détection confirmée ;
- auto-mapping avec échantillonnage de valeurs (MAP-01, §7.1) ;
- aperçu avant/après sur de vraies notices ;
- assistant simplifié ;
- installation locale.

**Critères d'acceptation :**
- parcours réel bout en bout contre une instance Omeka S en conteneur, en CI, avec ressources privées : 0 fuite ;
- un utilisateur non technique observé ;
- pas de fausse réussite.

**Décision :** D-5, la version d'Omeka S et un jeu de données de test publiable.

Sous-lots :
- [x] **L4-a** (b91cbca) Jeu `silene-synthetic-v1` (`scripts/qualification/make_dataset.py --seed 20261214`, CC0, canaris `SILENECANARY…`) et harnais Omeka S (installation scriptée de 4.2.1 et 4.1.1 sur PHP + MariaDB, clé d'amorçage pour le seul peuplement, projection Omeka : item privé, valeur privée, média privé, jeu d'items privé) ; workflow `qualification.yml` ; fixtures enregistrées depuis l'instance.
- [x] **L4-b** (9d701f3, b6f5aea) Connecteur Omeka S : signature `omeka_s_rest_signature` (détection confirmée, version par l'en-tête `Omeka-S-Version`), source `omeka_s` lue en anonyme sur l'API REST (items, jeux d'items, médias publics), pagination bornée, synchronisation complète vers le magasin (suppressions par absence), visibilité `public_api_scope`, profil de mapping `omeka-s-dcterms-v1`.
- [x] **L4-c** (8d05cd3) Auto-mapping par échantillon (MAP-01, MAP-02) : profil puis heuristiques, catégories `profil vérifié` / `heuristique forte` / `ambigu` / `absent`, aucun champ approuvé d'office ; aperçu avant/après sur de vraies notices.
- [x] **L4-d** (7e94bb8) Assistant simplifié Omeka S (adresse → détection → aperçu → publication) et installation locale documentée.
- [x] **L4-e** (e3ca86f, 8191ecf, a464262) Qualification : `pytest -m qualification tests/qualification/omeka_s` contre l'instance (0 canari exposé sur toutes les surfaces, bascule de visibilité TST-08, suppression TST-16), rapport JSON, `tested_versions` du registre.
- Écarts L4-a/L4-b :
  - Omeka S 4.2.1 et 4.1.1 tournent sur PHP 8.3 (bac à sable et CI) : la contrainte « PHP 8.4 seulement depuis 4.2 » notée dans D-5 ne s'est pas vérifiée ;
  - l'instance a révélé trois faits qui orientent le connecteur : `o:title` montre un premier titre privé (jamais lu : le titre vient des valeurs `dcterms:title` publiques) ; la recherche plein texte d'Omeka révèle l'existence de valeurs privées (Silene ne relaie jamais une recherche à Omeka, il synchronise) ; Omeka ignore `offset`/`limit` (pagination par `page`/`per_page`) ;
  - une suppression à la source pendant une lecture décalerait les pages et ferait manquer une notice, que la génération complète supprimerait : chaque page porte `Omeka-S-Total-Results`, et une lecture dont le compte bouge échoue (`409 source_changed`) ; garde insuffisante, remplacée après revue (voir « Écarts revue L4 ») ;
  - ni les médias ni les liens entre ressources ne sont publiés en V1 (un lien vers une ressource privée disparaît en anonyme, mais un titre lié peut être privé ; les vignettes n'ont pas été vérifiées sur des fichiers).
- Écarts L4-c :
  - « appliquer » relit un échantillon frais : refuser un champ obligatoire dont le chemin est vide n'a pas d'autre preuve honnête ;
  - un champ ambigu n'est jamais prérempli (MAP-02 : préremplissage en confiance haute seulement) ;
  - les notices hors du périmètre publié ne sont ni profilées ni montrées (`before: null`), seulement comptées ;
  - le profil `oai-dc-v1` nommé par le registre n'est pas livré : une source OAI-PMH n'a que les heuristiques ;
  - l'échantillon prend les N premières notices, sans diversification par type ou collection (§7.1, étape 2) ;
  - le mapping reste global à la configuration : appliqué depuis une source, il vaut pour toutes.
- Écarts L4-d :
  - l'ordre est adresse → détection → informations à afficher → copie → publication : le magasin ne garde que les champs approuvés (I-15), une copie faite avant le choix serait refaite aussitôt (empreinte changée) ; l'aperçu lit un échantillon frais sans copie préalable, et la seule copie suit le choix ;
  - l'assistant refuse aussi une configuration miroir déjà publiée sans sa source, ou qui déclare d'autres sources (`409 other_sources_declared`) : le mapping est global, une autre source serait projetée avec celui d'Omeka S ; revenir avec la même adresse reprend la même source ;
  - un champ coché est approuvé pour l'affichage et, pour titre, description, créateurs, contributeurs et sujets, pour la recherche (chercher dans un champ affiché ne révèle rien de plus) ; ni filtre, ni facette, ni tri, ni suggestion : le mode expert les garde ;
  - seuls les champs préremplis par la proposition (`profil vérifié`, `heuristique forte`) sont proposés ; un champ ambigu est seulement nommé, son choix reste au mode expert (page Mapping) ;
  - l'accès reprend les trois statuts du modèle L1 (privé par défaut, partenaires, public), sans création de clé : la page finale renvoie à la page des clés pour un statut privé ou partenaires ;
  - publier exige une copie conforme à la configuration en vigueur (`409 sync_pending`) et au moins un item (`409 mirror_empty`) : `_require_published_store` n'exige qu'une génération active.
- Écarts L4-e :
  - suite locale verte sur 4.2.1 (5 réussis, TST-16 sauté) et 4.1.1 (6 réussis avec `SILENE_QUAL_DESTRUCTIVE=1`) ; contrôle préalable : l'API anonyme d'Omeka montre bien 13 canaris (10 `internal_note`, 3 `o:title`), aucun ne sort de Silene sur environ 1 424 réponses ;
  - Omeka S 4.1.1 répond `500` à `DELETE /api/items/{id}` pour un item avec médias, bien que l'item soit supprimé : le harnais vérifie la suppression par un `GET` avec clé (`404`) ;
  - une notice sans jeu d'items public sort avec `"collection": {}` (bloc vide du mapping générique) : cosmétique, sans fuite, laissé à la revue de fin de lot ;
  - le workflow n'avait jamais démarré sur GitHub (contexte `runner` interdit dans l'`env` d'un job ; corrigé en 8191ecf, vérifié par actionlint) ;
  - premier passage en CI sur la PR #41 (exécution 49451394445) : 6 réussis sur 6 pour 4.2.1 et 4.1.1, TST-16 compris ; le registre certifie Omeka S `4.1 ≤ v < 4.3`.
- Écarts revue L4 (revue indépendante du lot ; corrections) :
  - **retrait par absence** : la garde « compte inchangé et lu = compte » laissait passer un item supprimé sur une page déjà lue et un autre ajouté pendant la lecture (compte identique, pages décalées d'un cran, un item public sauté puis retiré avec pierre tombale). Désormais, avant l'activation d'une synchronisation complète Omeka S, chaque notice servie par la génération active et absente de la nouvelle est redemandée par identifiant, en anonyme (`GET /api/items?id[]=…`, 50 par requête : le filtre `id[]` existe sur 4.1.1 et 4.2.1, vérifié sur les deux instances, et un item privé ou supprimé en est simplement absent). Un item encore montré est ajouté à la nouvelle génération (aplati et projeté comme les autres) : échouer aurait rendu toute copie d'un site actif impossible, alors que l'item est la preuve directe qu'il est public. Un item absent de la réponse confirme le retrait. Une réponse qui contient un identifiant non demandé (filtre ignoré) fait échouer le job (`backend_unavailable`), sans rien retirer. Bornes explicites : 100 000 notices vérifiées au plus (`409 source_changed` au-delà, rien n'est retiré) et une heure (`backend_unavailable`). La vérification se fait dans le chemin Omeka de `MirrorSyncTask` (`_omeka_pages` puis `omeka.still_public`), après l'écriture de toutes les pages et avant la validation : la génération n'est activée, et les pierres tombales posées, qu'ensuite. Un job repris pendant la vérification ne relit aucune page (position `done`, point de reprise `check`) ;
  - un item sauté qui n'était pas encore publié (ajouté ou rendu public pendant la lecture) n'apparaît qu'à la copie suivante : sans conséquence, rien n'est retiré à tort ; un item lu puis supprimé pendant la lecture reste jusqu'à la copie suivante, comme pour tout instantané ;
  - **contrôle du compte** : « le compte bouge » n'est plus une erreur pour les items (un site actif ferait échouer toute longue lecture) ; la vérification ci-dessus suffit à la correction. Reste, pour les items, « les pages lues totalisent le compte annoncé par la dernière page » : avec une pagination par décalage cohérente, cette égalité tient même quand le site change (chaque suppression avant la position fait sauter un item, chaque ajout avant elle en fait relire un), et son échec signale une API incohérente. Les jeux d'items et les classes gardent le contrôle strict (compte inchangé) : listes courtes, lues en quelques secondes, et un jeu manqué changerait la projection des items lus sans qu'aucune vérification ne le voie. Le message de `source_changed` dit désormais que rien n'est retiré et que l'opérateur relance la synchronisation (SPECS) ;
  - **détection** : la sonde du registre passe de `/api/items?limit=1` à `/api/items?per_page=1` (Omeka ignore `limit` et rendait sa page par défaut, 25 items, au-delà du plafond de 256 Kio) ; une liste coupée au plafond est jugée sur son premier item (structure + en-tête : confirmé ; structure seule : probable), et sur l'en-tête `Omeka-S-Version` seul quand ce premier item est lui-même coupé (confirmé) ;
  - **valeurs** : lues par leur forme, quel que soit le module : `@id` = URI (libellé, sinon l'URI ; `customvocab:` d'URI, `valuesuggest:` et `valuesuggestall:`), `@value` = littéral (terme `customvocab:`, texte libre `valuesuggest:`) ; toute valeur de type `resource*` ou portant `value_resource_id` reste écartée (le titre lié peut être privé), comme `is_public: false` ;
  - **échantillon** : un seul délai (120 s) pour tout l'échantillon, passé aux lectures et à `harvest.fetch`, qui n'attend pas un `Retry-After` finissant au-delà (`503 backend_unavailable` aussitôt) ; un échantillon Omeka S ne liste plus tous les jeux d'items : il demande par identifiant les jeux et classes cités par les items lus ;
  - **statut de `backend_unavailable`** : les importeurs et la synchronisation le rendent en `502` (la source lue ne répond pas, l'erreur est inscrite sur le job ou rendue par l'API d'administration), en `503` quand la source fait attendre au-delà des bornes ; SPECS §24.2 le documente plutôt que de changer tout le code des importeurs ;
  - **adresse d'une source `omeka_s`** (API d'administration et page des imports) : normalisée comme dans l'assistant (`…/api`, `…/api/items` ramenés à l'installation, schéma `https` par défaut), refusée avec identifiants, requête ou fragment (`422` côté API, `400` côté page), sans aucun appel réseau ; une adresse de site public `…/s/<site>` est gardée telle quelle (seul l'assistant, qui détecte, peut choisir entre les deux) ;
  - **workflow de qualification** : déclenché aussi par `app/sync/**`, `app/store/**`, `app/mapping/**`, `app/mappers/**`, `app/admin_ui/omeka*`, `app/public_api/**` et `app/adapters/mirror/**` (le balayage des canaris lit les surfaces publiques) ;
  - **tests sur fixtures enregistrées** : les cas valeur privée, média privé, média principal privé, lien vers un item privé et jeu privé ne contiennent aucun canari en anonyme (Omeka les masque déjà) ; ils vérifient désormais ce fait précis (valeur, média, lien ou jeu absents de la réponse, média et jeu privés en `404`) et que Silene ne lit rien à leur place ; le cas du premier titre privé vérifie que le canari est dans `o:title` et absent du document lu ;
  - suite de qualification relancée sur les deux instances (sans `SILENE_QUAL_DESTRUCTIVE`) : 5 réussis, TST-16 sauté, pour 4.2.1 et 4.1.1 ; TST-08 y exerce la vérification par identifiant (items rendus privés : redemandés, absents, retirés).
- **BLOQUÉ (humain)** : l'observation d'un utilisateur non technique (panel, L8).

**Bilan L4.** Suite complète verte (ruff, format, mypy, pytest : 1627 réussis, 72 sautés, couverture 90,95 % après les corrections de revue) ; suites sur moteurs réels vertes sur Elasticsearch 8.15 et OpenSearch 2.19 (66 tests chacune, la détection ayant changé) ; qualification Omeka S verte en CI sur 4.2.1 et 4.1.1 (6 tests sur 6 chacune, TST-16 compris, exécution 49451394445) et en local après les corrections de revue ; registre : Omeka S certifié `4.1 ≤ v < 4.3`. Critères d'acceptation :
- parcours réel bout en bout contre une instance Omeka S en CI, avec ressources privées : 0 fuite sur environ 1 424 réponses par version (toutes les surfaces publiques, en-têtes compris) et dans le magasin ; l'assistant a aussi été déroulé sur les deux instances (220 items copiés, seuls les champs choisis servis) ;
- pas de fausse réussite : publier exige une copie conforme et non vide, une lecture douteuse échoue explicitement sans rien retirer, une suspension n'est jamais levée par l'assistant ;
- l'observation d'un utilisateur non technique reste **BLOQUÉ (humain)** (L8).

Revue indépendante (Opus, plage `origin/claude/v1-l3...claude/v1-l4`) : aucune fuite trouvée ; 3 constats importants, 7 secondaires, tous corrigés (b62e048, f420528) :
- importants :
  - un ajout et une suppression pendant une lecture paginée se compensaient dans le total : un item encore public pouvait être sauté puis retiré avec pierre tombale (reproduit) ; les absents sont désormais redemandés par identifiant avant l'activation (voir « Écarts revue L4 ») ;
  - la sonde de détection `?limit=1` (ignoré par Omeka) pouvait dépasser la taille lue et faire répondre « pas Omeka S » : sonde `?per_page=1`, en-tête `Omeka-S-Version` suffisant sur un corps tronqué ;
  - l'assistant levait une suspension d'urgence en publiant : refus `409 publication_in_service` ;
- secondaires : workflow de qualification non déclenché par les changements du lecteur, du magasin, du mapping ou de l'API publique ; tests de fixtures qui ne prouvaient rien (remplacés par les faits qu'Omeka cache en anonyme) ; durée d'échantillon non bornée globalement (une échéance unique, `Retry-After` plafonné) ; types de valeur perdus en silence (lecture par forme) ; échec à tort quand les champs changent pendant une copie, et rafraîchissement sans fin d'un job `ready` ; troisième lecture du site sur un choix refusé ; documentation (budget de détection, `source_changed`, statut de `backend_unavailable` côté import) ; URL `omeka_s` non normalisée hors assistant.

Écarts assumés et restes :
- si le processus meurt pendant l'activation même, un job reste `ready` sans erreur et la page de copie de l'assistant se rafraîchit jusqu'au redémarrage (reprise des jobs au démarrage) ;
- une notice sans jeu d'items public sort avec `"collection": {}` (bloc vide du mapping générique, cosmétique, sans fuite) ;
- le profil `oai-dc-v1` n'est pas livré et l'échantillon n'est pas diversifié (L4-c) ;
- médias, vignettes et liens entre ressources Omeka ne sont pas publiés en V1.

PR [#41](https://github.com/maribakulj/mini-GLAM-API/pull/41) vers `main` : CI GitHub verte sur ses 13 jobs (les 11 de la CI et la qualification Omeka S 4.2.1 et 4.1.1) ; fusionnée le 2026-12-15 avec les PR #35 à #43, dans l'ordre.

## L2-S — Solr en adaptateur direct

**Objectif :** Solr 9.11 et 10.1 en lecture directe, aux mêmes contrats que Elasticsearch et OpenSearch (D-7, §2.3, §15.1).

Contenu (D-7) :
- lecture directe seulement, parseur `edismax` avec `qf`, `q.op=AND` et `defType` fixés par Silene ; aucun paramètre Solr transmis ; *local params* (`{!`) neutralisés par échappement ;
- périmètre par des `fq` construits depuis les `Clause` typées, parseur `term`, une valeur par clause ;
- OAI sur Solr par `cursorMark`, jamais par un `start` profond ;
- détection par `/solr/admin/info/system` ;
- versions 9.11.0 et 10.1.0 en matrice CI (images `solr` officielles) ; dans le bac à sable, archive Apache et Java locaux.

**Critères d'acceptation :**
- contrats testés sur Solr 9.11 et 10.1 réels (suite `tests/real_backend` commune aux moteurs) ;
- 0 faux positif de détection sur le corpus ;
- fuzzing TST-11 et SEC-12 sans paramètre Solr transmis ni *local param* interprété.

Sous-lots :
- [x] **L2-S-a** (c032572) Solr 9.11.0 et 10.1.0 dans le bac à sable (archives Apache, Java local) et en CI (images officielles) ; jeu de la suite réelle indexé dans Solr par le harnais de test (jamais par Silene) ; adaptateur `solr` : recherche, notice, facettes, tris, suggestions, plages de dates, `fq` typés, OAI par `cursorMark`, capacités, erreurs classées ; suite `tests/real_backend` verte sur les deux versions.
- Écarts L2-S-a :
  - sans texte, la requête est `defType=lucene` avec `q=*:*` (edismax refuse `*:*`) ; un texte fait seulement d'espaces ajoute un `fq` qui ne trouve rien ;
  - les filtres de date et d'existence sont des plages `{!lucene}` construites par Silene, pas le parseur `term` ; aucun texte d'utilisateur n'y entre ;
  - plusieurs valeurs dans une clause forment un OU `{!bool should=$…}` sur des sous-requêtes `term` passées par référence de paramètre, une valeur chacune ;
  - pas de recherche par phrase : les guillemets sont échappés ;
  - `mm=100%`, `uf=-*` (aucun qualificatif de champ, même si l'échappement en manquait un) et `echoParams=none` sont fixés en plus de ce que liste D-7 ;
  - Solr n'a pas de fenêtre de résultats : Silene applique la sienne (10 000), vérifiée avant tout envoi ;
  - `backend.url` est la racine du serveur, sans `/solr` ; une clé d'API (`auth.mode: api_key`) est refusée pour Solr ;
  - suite réelle : 77 réussis, 10 réservés à ES/OS avec leur raison (`_id`, `date_nanos`, `max_result_window`, alias…), 1 xfail strict jusqu'au profil de registre (L2-S-b), sur Solr 9.11.0 et 10.1.0 ; ES 8.15 et OS 2.19 : 74 réussis ;
  - `capability_check` ne tenait pas compte des champs multivalués pour les tris : traité en L2-S-b (Solr ne les refuse pas, il trie en silence sur la plus petite ou la plus grande valeur).
- [x] **L2-S-b** (be07d86) Détection `/solr/admin/info/system`, profil de registre (qualification et plages), niveaux, assistant et doc (README, INSTALL, CHANGELOG, compatibilité).
- Écarts L2-S-b :
  - plages fermées `9.11 ≤ v < 10` et `10.1 ≤ v < 11` : de la mineure testée à la majeure suivante, comme ES et OS ; 10.0, sous la mineure testée, est hors plage (C) ; preuve CI : *Integration (Solr 9.11)* et *(Solr 10.1)* vertes sur ba5e732 (77 réussis, 10 sautés, 1 xfail chacune), c032572 n'ayant pas été poussé seul ;
  - détection : la forme entière de `/solr/admin/info/system` est exigée (`responseHeader.status` 0, `mode` `std` ou `solrcloud`, `solr-spec-version` et `lucene-spec-version`) ; un `solr-spec-version` illisible donne `probable` ; le corpus remplace la réponse Solr documentée par celles, enregistrées, de 9.11.0 et 10.1.0 ;
  - un compte sans `config-read` (refus sur `/solr/admin/info/system`) est D, faute de version vérifiable : Solr n'a pas l'équivalent de `index.version.created` ; l'exigence est écrite dans le registre ;
  - contrairement à ce que notait L2-S-a, Solr 9.11 et 10.1 **acceptent** un tri sur un champ multivalué (docValues ou index non inversé) et trient sur la plus petite valeur (croissant) ou la plus grande (décroissant), sans erreur ; Silene le refuse quand même (problème bloquant `multi_valued`) pour un tri, le départage et le datestamp OAI, plutôt qu'un ordre silencieux ; la suite réelle le constate ;
  - Solr renvoie une facette vide, sans erreur, sur un champ sans docValues ni index inversible : le contrôle bloque (`solr_not_sortable`, message propre à Solr) ; un filtre ou le prédicat de visibilité ne demandent qu'un champ non tokenisé interrogeable (`exact`), docValues ou non ;
  - la découverte sonde `localhost:8983` à `/solr/admin/info/system` (le port seul décide : une entrée `hôte:8983` de `SILENE_DISCOVERY_HOSTS` est sondée en Solr) et dépense désormais le budget CON-03 (requêtes, parallélisme, délai, échéance), ce qu'elle ne faisait pas ;
  - `silene check-backend` affiche aussi le produit et la version (`engine`) et échoue sur une version hors 9.x et 10.x ; un 403 sur la racine ES/OS (sans `monitor`) n'y est pas un échec ;
  - suites réelles : Solr 9.11.0 et 10.1.0, 79 réussis et 10 sautés chacune (plus de xfail) ; ES 8.15 et OS 2.19, 74 réussis et 15 sautés.
- [x] **L2-S-c** (f3be5ec, 2de64da) Fuzzing TST-11 / SEC-12 propre à Solr (local params, syntaxe Lucene, paramètres) ; revue indépendante et corrections.
- Écarts L2-S-c (fuzzing) :
  - le fuzzing est un générateur aléatoire à graine fixe et un corpus choisi (`tests/_fuzz.py`), pas `hypothesis`, absent des dépendances de développement ; il est déterministe, et un cas en échec se rejoue tel quel ;
  - deux défauts trouvés et corrigés dans `app/adapters/solr/adapter.py` : (1) Solr développe les macros `${nom}` et `${nom:défaut}` dans tout paramètre avant de l'analyser, valeurs du parseur `term` comprises : `/v1/records/${x:pub-0}` rendait `pub-0` sous un identifiant qui n'est pas le sien, et une valeur de filtre `${silene_q0}` faisait boucler Solr jusqu'au refus (502) ; Silene envoie désormais `expandMacros=false`, ce que D-7 ne listait pas ; (2) une chaîne de requête au-delà des 8 Kio de Jetty (beaucoup de longues valeurs de filtre, dans les limites de Silene) était un `502 backend_rejected_request` ; un `414` ou `431` de Solr est désormais un `400 unsupported_operation` pour l'appelant ;
  - conséquence de (1) : avec `expandMacros=false`, Solr 9.11 et 10.1 ignorent sans erreur le raccourci `json.facet` (toutes les facettes revenaient vides) ; les facettes passent par le paramètre `json` (`{"facet": …}`) de l'API JSON Request ;
  - une limite de taille côté Silene n'a pas été ajoutée : le seuil est celui du serveur Solr (`solr.jetty.request.header.size`), qu'une institution peut relever ; un gestionnaire `/select` qui force `expandMacros`, `defType`, `qf`, `q.op`, `mm` ou `uf` dans ses `invariants` passerait outre Silene : INSTALL le signale, aucune sonde ne le détecte ;
  - le `TestClient` de Starlette décode deux fois le chemin (`unquote` d'un chemin déjà décodé) : les tests d'identifiants l'admettent ; l'essai sous Uvicorn réel et derrière un proxy inverse demandé par TST-11 reste hors de ce sous-lot ;
  - suites réelles : Solr 9.11.0 et 10.1.0, 86 réussis et 10 sautés chacune ; ES 8.15 et OS 2.19, 79 réussis et 17 sautés (les deux tests propres à Solr de `test_fuzz.py` en plus) ; la revue indépendante reste à faire.
- Écarts revue L2-S (revue indépendante de cab7ce1, corrections sur f3be5ec) :
  - (1, majeur) chaque requête Solr était un `GET` aux paramètres dans l'URL, que Jetty refuse au-delà d'environ 8 Kio : dix valeurs de filtre de 256 lettres accentuées, cinquante de 256 lettres ASCII ou un périmètre d'une centaine de collections faisaient échouer recherche, facettes, notices et OAI ; les recherches sont désormais un `POST` sur `/select` au corps `application/x-www-form-urlencoded` (mêmes paramètres, facettes `json`, `cursorMark`, `expandMacros=false`, vérifiés sur Solr 9.11 et 10.1), les sondes (schéma, Luke, informations et statut) restent en `GET` ; c'est toujours une lecture : la permission `read` de Solr couvre `/select` quelle que soit la méthode (vérifié sur un Solr 9.11 jetable avec authentification de base et autorisation par règles : un compte au rôle de `read` obtient 200 en `POST` comme en `GET`, un compte sans ce rôle 403 dans les deux cas, `/update` 403) ; l'invariant du fuzzing devient « lecture seule : `GET` pour les sondes, `POST` vers `/select` seulement, sans paramètre dans l'URL, jamais `/update` ni une action d'administration qui écrit » ;
  - limites restantes : le corps de formulaire (`formdataUploadLimitInKB`, 2 Mio par défaut, réponse 400 « exceeds upload limit », ou 413) et `maxBooleanClauses` (1024 termes par requête, réponse 500 « maxClauseCount »), constatée sur les deux Solr réels : trente collections de cinquante valeurs, valides pour Silene, échouaient partout ; les deux donnent `400 unsupported_operation` au message neutre (le périmètre peut en être la cause), un `414` ou un `431` n'a plus de traitement propre ; le contrôle de capacités lance une recherche `rows=0` sous tout le périmètre (`probe_scope`, Solr seulement, une fois les champs validés) et bloque la publication (`scope_too_large`) ; Elasticsearch et OpenSearch ne sont pas sondés (filtres `terms`, dans leurs limites) ;
  - (2) le test réel `test_macro_syntax_is_a_plain_id` couvre déjà `/v1/records/${x:pub-0}` (404) et un filtre `${x:book}` (rien) sur tous les moteurs ; D-7 reçoit une précision datée pour `expandMacros=false`, son texte restant inchangé ;
  - (3) un `cursorMark` de plus de 1024 caractères (identifiant ARK ou URI d'environ 800 caractères) cassait l'OAI (`502 invalid_data`) : le plafond est `MAX_CHECKPOINT_TEXT` (1200, `app/connectors/contracts.py`), ce qu'un jeton de reprise porte encore avec tous ses autres champs au plus large ; le corps du jeton peut occuper ses 2048 caractères (il était borné à 1800) ; au-delà (deux longues valeurs de tri, départage distinct de l'uniqueKey), erreur typée `500 invalid_configuration` qui nomme la cause, et le fournisseur refuse d'émettre un jeton qu'il refuserait ensuite ; pas de refus à la publication : la longueur est une donnée, pas une propriété du schéma, et une agrégation sur toutes les valeurs coûterait plus qu'elle n'apporte ; README conseille l'uniqueKey comme départage ;
  - (4) `system_info` et `describe` exigent la forme entière que la détection exige (`solr_system_finding`, partagé avec `detect_solr`) ;
  - (5) sans `config-read`, `alias_layout` rend « non vérifié » et `health` l'état de préparation du cœur avec une note, au lieu d'interrompre le contrôle ;
  - (6) la doc ne dit plus qu'une facette sur un champ texte est vide : Solr la rend mot par mot (constaté sur 9.11 et 10.1), et le contrôle la refuse toujours ;
  - (7) suggestions : sur un champ non tokenisé, préfixe littéral de toute la valeur (parseur `prefix`, après le bloc de *local params* écrit par Silene, comme `term`, macros coupées), l'équivalent de `match_phrase_prefix` sur un `keyword` ; choisi plutôt qu'une plage `[préfixe TO préfixe\uffff]`, qui demanderait d'échapper la valeur ; sur un texte tokenisé, `edismax` inchangé (mots tous requis, ni contigus ni ordonnés), écart documenté ; le type du champ est lu une fois dans le schéma ;
  - (8) les facettes `terms` demandent `refine: true` (comptes exacts entre éclats SolrCloud, sans effet sur un cœur) ;
  - (9) noms de champ, bornes de moissonnage, bornes de date et `cursorMark` sont comparés en entier (`fullmatch`) : un saut de ligne final est refusé ;
  - (10) les collections lues dans `LISTALIASES` sont vérifiées comme noms Solr avant d'entrer dans une URL ; un nom invalide rend l'alias « non vérifié » sans rien lire derrière ;
  - tests : `tests/security/test_v1_l2s_review.py`, l'invariant `tests/_solr_wire.py` ; suites réelles : Solr 9.11.0 et 10.1.0, 93 réussis et 10 sautés chacune ; ES 8.15 et OS 2.19, 83 réussis et 20 sautés.

**Bilan L2-S.** Suite complète verte (ruff, format, mypy, pytest : 1861 réussis, 109 sautés, couverture 91,15 %) ; suites sur moteurs réels vertes sur Solr 9.11.0 et 10.1.0 (93 réussis, 10 réservés à ES/OS avec leur raison) et sur Elasticsearch 8.15 et OpenSearch 2.19 (83 réussis) ; CI GitHub avec Solr 9.11 et 10.1 en conteneur ; registre : Solr certifié `9.11 ≤ v < 10` et `10.1 ≤ v < 11`. Critères d'acceptation :
- contrats testés sur Solr 9.11 et 10.1 réels, par la suite commune aux moteurs ;
- détection : 0 faux positif sur le corpus, enrichi de huit leurres Solr ;
- fuzzing TST-11 / SEC-12 : aucun paramètre Solr transmis, aucun *local param* ni macro interprété, aucune notice privée atteinte, aucun 5xx, sur requêtes rejouées et sur les deux Solr réels (`debug=query`).

Défauts trouvés en route : Solr développait les macros `${…}` même dans une valeur `{!term}` (une notice répondait sous n'importe quel identifiant ; `expandMacros=false`, précision datée de D-7) ; ce réglage vidait ensuite en silence les facettes `json.facet` (envoyées par `json`).

Revue indépendante (Opus, plage `fe0cd9c..cab7ce1`) : aucune faille d'échappement ni de périmètre ; 1 constat important, 9 secondaires, tous corrigés (2de64da) :
- important : toutes les requêtes passaient en GET, et un périmètre large ou des valeurs longues dépassaient la ligne de requête de Jetty (414 sur chaque requête d'une publication pourtant validée) : `/select` en POST de formulaire (lecture, permission `read`), et la vérification de publication exécute une requête bornée au périmètre (`scope_too_large` bloquant, par exemple au-delà de `maxBooleanClauses`) ;
- secondaires : curseurs de plus de 1024 caractères (identifiants longs) qui cassaient l'OAI ; contrôle de niveau moins strict que la détection ; abandon du contrôle sans `config-read` ; libellés de facettes faux ; suggestion différente d'ES sur un champ chaîne ; facettes SolrCloud approchées (`refine`) ; ancres `$` acceptant un saut de ligne ; noms de collections d'alias non vérifiés.

Écarts assumés : pas de recherche par phrase sur Solr (guillemets échappés) ; Solr ne refuse pas un tri multivalué, Silene le bloque ; les `invariants` d'un gestionnaire `/select` qui forceraient `defType`, `qf` ou `expandMacros` l'emporteraient sur Silene (documenté dans INSTALL, non détecté) ; une erreur `maxClauseCount` est réessayée une fois par la couche HTTP avant d'être classée.

PR [#42](https://github.com/maribakulj/mini-GLAM-API/pull/42) vers `main` : CI GitHub verte sur ses 15 jobs (dont Solr 9.11 et 10.1 en conteneur et la qualification Omeka S) ; fusionnée le 2026-12-15 avec les PR #35 à #43, dans l'ordre.

## L5 — Profils restants

Koha (OAI-PMH, SRU), PMB (entrepôt OAI), AtoM (OAI DC, EAD en option), CollectiveAccess (API Providence), SRU générique. Chaque profil est qualifié au niveau A sur une instance réelle, visibilité comprise.

**Bloqué** sans instances ni versions (D-5).

D-5 a depuis fixé les versions et les harnais : Koha 25.11, AtoM 2.10.2 et CollectiveAccess 2.0.12 en CI, PMB 8.1 sans instance. Le blocage ne vaut donc plus que pour PMB, et pour AtoM ou CA si leur harnais échoue deux fois. Le découpage ci-dessous range les sous-lots du plus faisable au moins faisable.

État au départ (audit du code sur `50c4e6d` et recherche du 2026-12-15) :
- **Registre.** `koha`, `pmb`, `atom` et `collectiveaccess` sont `status: none`, `adapter: null`, sans signature. `sru` est `none` et n'a que le détecteur `sru_explain` (`protocol_recognized`). Le générique `oai-pmh` reste `experimental`, donc C : le repli « générique B » que promettent D-5 et le tableau « Ce qui reste bloqué » n'existe pas encore, faute de dépôt OAI réel en CI.
- **Code.**
  - Moissonneur OAI générique (L3-d) : `oai_dc`, MARCXML, LIDO, EAD, `deletedRecord`, sets.
  - Aucun client SRU, aucune source `sru`.
  - Le profil `oai-dc-v1` nommé par le registre n'est pas livré (écart L4-c).
  - Seul Omeka S a un connecteur de profil (`app/sync/omeka.py`), dont la redemande par identifiant des absents avant l'activation est le modèle à reprendre.
- **Qualification.**
  - `qualification.yml` ne lance qu'Omeka S.
  - `tests/qualification/conftest.py` (`_profile`) ne connaît qu'Omeka S.
  - `make_dataset.py` n'a que la projection Omeka S. Les projections Koha, AtoM et CA de D-5 restent à écrire, sans changer l'empreinte de `silene-synthetic-v1` sur laquelle Omeka S est qualifié.
- **Assistant simple (I-36) :** Omeka S, OAI-PMH générique, fichiers.
- **Bac à sable.**
  - `dockerd` 29.9.3 démarre (4 vCPU, 15 Gio). Les images officielles passent par `mirror.gcr.io`. Docker Hub hors bibliothèque officielle est limité en anonyme, et le miroir dépasse son quota sur `koha/koha-testing` : KTD ne tourne pas ici, la CI fait foi (D-5).
  - `idzebra-2.0` 2.2.7 et `yaz` 5.34 s'installent par apt. Zebra indexe 105 notices MARCXML d'exemple en 0,16 s. `zebrasrv` répond à `explain` et à `searchRetrieve` SRU 1.1 et 1.2 en moins d'une seconde, avec environ 12 Mio de mémoire.
  - Constaté sur Zebra : un `recordSchema=dc` non configuré rend du MARCXML sans diagnostic. Le client doit vérifier le schéma reçu.
- **Exécuteurs GitHub.** Le dépôt est public, donc les exécuteurs `ubuntu-latest` ont 4 vCPU, 16 Gio et 14 Gio de SSD garantis.

Faisabilité par profil (niveau A = version réelle en CI, détection confirmée avec version, preuve de visibilité ; I-2) :

| Profil | Version cible | Harnais reproductible | Coût CI estimé | Preuve de visibilité | Verdict |
|---|---|---|---|---|---|
| SRU générique | Zebra 2.2.7 et YAZ 5.34 (apt Ubuntu 24.04 ; GPL-2 et BSD-3) | apt, `zebraidx`, `zebrasrv` ; config DOM et `cql2pqf` dans le dépôt ; pas de Docker | moins de 2 min, moins de 100 Mio | Surface anonyme seulement : bases hors périmètre, champ non approuvé, retrait par différence | Faisable, **B** au plus (protocole) |
| Koha, OAI-PMH | 25.11.11 (tag `v25.11.11-1`) ; 25.11.05 au moins (ci-contre) | koha-testing-docker (D-5) : image `koha/koha-testing:25.11-bookworm` (1,78 Go compressés en amd64, étiquette reconstruite chaque mois, donc épinglée par digest), dépôts KTD et `koha-misc4dev` épinglés par commit, Koha au tag ; GPL-3 | 15 à 20 min (tirage, `do_all_you_can_do.pl`, construction yarn), 2,6 Gio de RAM au moins | OAI : 942$n sous `OpacSuppression` (bug 37713, depuis **25.11.05** et 26.05.00) ; `OpacHiddenItems` (bug 31161, depuis 24.11.00) ; notice lue en `interface => 'opac'` (sous-champs masqués à l'OPAC retirés) ; notice masquée rendue en en-tête `deleted` ; suppressions dans `deletedbiblio` | Faisable, **A** |
| Koha, SRU | idem | Zebra `publicserver` à décommenter dans `koha-conf.xml` | 2 min de plus | **Impossible** : Zebra et `z3950_responder` servent l'index sans logique OPAC (bug 42952, « In Discussion » au 2026-12-01) ; une notice supprimée et une note interne 952$x y sont lisibles | **D**, par preuve négative |
| AtoM, OAI DC | 2.10.2 (tag `v2.10.2`) ; AGPL-3 | Compose de développement du dépôt au tag : image construite (`php:8.3-fpm-alpine`), `percona/percona-server:8.4`, `elasticsearch-oss:7.10.2` (640 Mio de tas), memcached, `artefactual/gearmand`, nginx ; `tools:purge` ou `tools:install` non interactif ; `arOaiPlugin` activé en SQL ; import CSV | 20 à 30 min (image, composer, `npm run build`), environ 3 Gio de RAM, `vm.max_map_count` à relever | OAI : descriptions publiées seulement (`getUpdatedRecords`) ; `deletedRecord=no`, donc retrait par absence ; anonyme par défaut (`oai_authentication_enabled: 0`) ; version introuvable dans `Identify` | Faisable si le harnais aboutit (au plus deux sous-lots) ; **A conditionné à une preuve de version** |
| CollectiveAccess | Providence 2.0.12 (novembre 2026) ; GPL-3 | PHP 8.3 et service `mysql:8.0`, `caUtils install --profile-name --admin-email`, sans Docker ; pas de `composer.lock` au tag, donc un verrou généré et épinglé par le harnais | 10 à 15 min, moins de 1 Gio | GraphQL : jeton JWT d'un compte non public (`noPublicUsers`), filtre `checkAccess` **fourni par le client**, donc appliqué par Silene et non par le serveur ; fournisseur OAI : `public_access_settings`, mais `privileged_networks` ouvre les codes privés à un réseau | Faisable si le harnais aboutit ; A avec défense en profondeur sur `access` |
| PMB | 8.1 (8.1.1.8, archive de la forge de l'éditeur, SHA-256 épinglé ; CeCILL 2.1) | Aucune image maintenue (`quinot/pmb` et `ced42/pmb-docker`, plus de deux ans, versions antérieures) ; harnais sans conteneur (L5-j0) : PHP 8.3, `mariadb:11.4`, installation et entrepôt par formulaires scriptés | moins de 5 min (instance peuplée en 24 s) | OAI : set des notices publiques ; retrait rendu `deleted` au rafraîchissement du set par l'entrepôt | Faisable (L5-j0 a abouti) : générique **B** ; profil PMB propre (A possible, I-43) porté par aucun lot, en TODO |

Sous-lots (D-5, I-1 à I-8, I-40 à I-49 ; chacun avec sa preuve CI, aucun ne coche un niveau A sans le rapport JSON de `qualification.yml`) :
- [x] **L5-a** (d02b95c) Client SRU générique et harnais Zebra (niveau B). Décisions : I-40, I-49.
  - Contenu :
    - source `sru` en miroir seulement, une source par base, hors du parcours simple (I-40) ;
    - `explain` lu (version, bases, index, schémas, `maximumRecords`) ;
    - extraction exhaustive par `cql.allRecords=1` et `startRecord`, bornée (pages, durée, `Retry-After`) ; `cql.allRecords` refusé : D, sans autre requête inventée (I-40) ;
    - schéma et espace de noms de chaque notice vérifiés ;
    - diagnostics SRU classés dans la taxonomie `ConnectorError` ;
    - CQL toujours construit et échappé par Silene, jamais reçu d'un appelant ;
    - suppressions par différence en synchronisation complète seulement, avec redemande des absents par identifiant (CQL exact sur l'index d'identifiant annoncé et choisi) avant tout retrait, comme Omeka S (L4) ; sans cet index, la concordance des comptes suffit (I-40) ;
    - acquittement `verified_public_surface` (I-6), dont le texte nomme le Zebra de Koha (bug 42952) et renvoie à l'OAI-PMH (I-40) ;
    - aucune attribution de logiciel d'après l'`explain` (TST-03).
  - Harnais `scripts/qualification/sru_zebra/` : apt épinglé, deux bases, `public` et `autre`, indexées depuis la projection SRU du jeu (MARCXML et DC).
  - Spec : §2.3 (SRU 1.1/1.2 : Explain, searchRetrieve, scan si disponible ; CQL construit par Silene), §6.3, CON-04, CON-06, TST-03, TST-14, TST-16 ; I-5, I-6.
  - Acceptation :
    - détection `protocol_recognized` sur l'`explain` réel de Zebra (fixture enregistrée) ;
    - 0 faux positif : corpus enrichi de l'`explain` vide de Zebra et de la page 404 HTML de YAZ ;
    - compte extrait égal à `numberOfRecords` ;
    - rien de la base `autre` servi ;
    - le canari `internal_note` (non approuvé) n'est servi sur aucune surface ;
    - une notice retirée de l'index est supprimée, avec pierre tombale si elle avait été servie et sans trace sinon (I-7) ;
    - un schéma reçu autre que celui demandé fait échouer le job, sans rien retirer ;
    - le registre passe `sru` à `certified`, donc B : `modes: [mirror]`, plage 1.1 ≤ v < 1.3, lignes 1.1 et 1.2 (I-40) ;
    - une URL SRU dans l'assistant simple mène à l'explication et à la configuration experte (I-36, I-40).
  - Preuve CI : job `SRU (Zebra 2.2.7)` de `qualification.yml`, moins de 5 min.
- [x] **L5-b** (4be9e55) Harnais Koha 25.11 et projection Koha du jeu. Décisions : I-46, I-48, I-49.
  - Harnais `scripts/qualification/koha/` : KTD épinglé (digest de l'image, commits de KTD et de `koha-misc4dev`), Koha au tag `v25.11.11-1`.
  - Deux tentatives au plus (I-48) : KTD, puis KTD corrigé ou `koha-common=25.11.11-1` depuis le dépôt officiel (clé épinglée), sans binaire en cache ni republié. Une limite de tirage ou un digest purgé ne compte pas comme échec (I-48, I-49).
  - Images tierces par digest, trois tentatives de tirage, `docker login` seulement si `DOCKERHUB_TOKEN` existe (I-49).
  - Préférences posées en SQL : `OAI-PMH`, `OAI-PMH:DeletedRecord=persistent`, `OpacSuppression`, une règle `OpacHiddenItems`, `OAI-PMH:ConfFile` avec `include_items`.
  - Notices chargées par `bulkmarcimport.pl` depuis la projection Koha, en MARC21 et en UNIMARC, une instance par saveur (I-46) : 942$n, exemplaire masqué, note 952$x canari, sous-champ masqué à l'OPAC, note d'usager canari, sets OAI dont un ne contient que des notices supprimées.
  - Fixtures enregistrées filtrées par identifiant : les données d'exemple de KTD sont écartées.
  - Spec : §2.2 (Koha), §15.2 ; D-5.
  - Acceptation :
    - instance démarrée et peuplée en CI ;
    - contrôle préalable : chaque canari est bien dans la base de Koha ;
    - les fixtures ne contiennent que des notices du jeu.
  - Preuve CI : jobs `Koha 25.11.11 (marc21)` et `Koha 25.11.11 (unimarc)` de `qualification.yml`, en parallèle, rapport et journaux en artefacts, `timeout-minutes: 45`.
  - **BLOQUÉ (humain)** après deux échecs (I-48) : une instance Koha. Effet : profil Koha C ; OAI générique certifié par un autre dépôt de la CI, s'il en passe un.
- [x] **L5-c** (b59cfb3, bc53004, 0a93cde) OAI-PMH générique certifié (B) sur le dépôt réel de Koha. Décisions : I-48, I-42.
  - Contenu :
    - profil `oai-dc-v1` livré (reste de L4-c) ;
    - réponses validées par les XSD OAI (`tests/fixtures/xsd`) ;
    - jetons de reprise suivis jusqu'au bout ;
    - incrémental `from`/`until` ;
    - en-têtes `deleted` d'une notice jamais servie sans pierre tombale (I-7) ;
    - acquittement générique qui nomme les SIGB dont l'OAI sert les notices masquées à l'OPAC, par exemple Koha avant 25.11.05 (I-42).
  - Spec : §2.3 (OAI-PMH entrant), §15.1 (tests réels OAI, XSD et moissonneur indépendant), TST-14, TST-15, TST-16 ; I-6, I-7.
  - Acceptation :
    - moisson complète et incrémentale exactes sur Koha ;
    - 0 canari servi : les notices masquées arrivent en `deleted` ;
    - le registre passe `oai-pmh` à `certified`, donc B, avec la ligne « dépôt Koha 25.11.11 » ;
    - le repli « générique B » de D-5 devient réel.
  - La suite `oai_generic` tourne aussi dans les jobs AtoM et CA (fournisseur OAI) : le premier dépôt réel qui la passe certifie `oai-pmh`, chacun ajoute sa ligne (I-48). Si aucun ne passe, l'OAI générique reste C et l'écart est consigné.
  - Preuve CI : jobs Koha de L5-b (et AtoM, CA), suite `tests/qualification/oai_generic`.
- [x] **L5-d** (979574f, 88dd9f7, 9dce1b3, 9696c0c) Profil Koha au niveau A (OAI-PMH). Décisions : I-41, I-42, I-43, I-44, I-46.
  - Signature et version (I-43) :
    - `Identify` sur `/cgi-bin/koha/oai.pl` (interface connue du profil, CON-04) ;
    - version lue dans le suffixe des actifs de l'OPAC à la même origine (`_25.1111000`, `Koha::Template::Plugin::Asset`), sur au moins deux actifs de même valeur, décodée strictement ;
    - `<meta name="generator" content="Koha">` ne porte pas de version ;
    - `confirmé` exige les deux preuves ; sinon `probable`, version inconnue.
  - Interface OAI-PMH seule ; aucune sonde SRU (I-41).
  - Mapping `koha-marc21-v1` et `koha-unimarc-v1` sur MARCXML, préfixe choisi par l'espace de noms, saveur proposée d'après l'échantillon et confirmée, sans 952/995 ni 9XX par défaut ; `variant` dans `tested_versions` (I-46).
  - Registre : champ `unsafe_ranges` (I-42) ; Koha `0 ≤ v < 25.11.05` et `25.12 ≤ v < 26.05` → D, sans repli ni acquittement ; version inconnue → D ; règle appliquée au produit reconnu, quel que soit le connecteur choisi ; colonne « versions refusées » dans la matrice.
  - Visibilité `harvest_scope` ; publier les exemplaires est un élargissement qui nomme le délai de réconciliation (I-44).
  - Plage `25.11.05 ≤ v < 25.12`.
  - Parcours simple de l'assistant (détection → collections = sets → aperçu → publication).
  - Spec : §2.2 (notices publiques uniquement, politique d'exemplaires et masquage vérifiés, aucune donnée d'usager, mapping Dublin Core ou MARCXML minimal), §6.2, TST-02, TST-07, TST-08, TST-16 ; I-2, I-3, I-6.
  - Acceptation :
    - détection `confirmé` avec la version installée ;
    - 0 canari sur toutes les surfaces publiques (en-têtes compris) et dans le magasin ;
    - TST-08 : 942$n posé en cours de session, puis notice retirée à la synchronisation suivante ;
    - règle `OpacHiddenItems` changée sans toucher la notice : retrait au plus tard à la réconciliation complète (I-6, I-44), testé ;
    - TST-16 : suppression à la source ;
    - reprise au point de contrôle ;
    - Koha 25.11.04 et 25.05.x rendus par des fixtures : D, sans repli générique ; version illisible : D ; Koha 26.11 : C avec repli générique B ; OAI générique configuré sur une source détectée Koha 25.11.04 : D (I-42) ;
    - corpus négatif : faux suffixe sans `Identify`, `Identify` au chemin de Koha sans OPAC (→ `probable`), suffixes discordants (I-43) ;
    - parcours de l'assistant en navigateur, comme L6-f pour Omeka S.
  - Preuve CI : jobs `Koha 25.11.11 (marc21)` et `(unimarc)`, `pytest -m qualification tests/qualification/koha` ; `tested_versions` inscrit avec le lien du run.
- [x] **L5-e** (b59cfb3) Koha en SRU : preuve négative. Décisions : I-41, I-40.
  - Sur l'instance de L5-b, avec Zebra `publicserver` activé, un test montre que la notice supprimée et la note 952$x sont lisibles en SRU.
  - Le registre retire SRU de l'interface Koha et l'écrit dans `formats` et `source_configuration` (I-41). L'acquittement SRU générique nomme ce cas (I-40).
  - Le test reste une sentinelle : s'il échoue sur une ligne testée (bug 42952 corrigé), I-41 est à réviser.
  - Spec : §2.2 (« SRU si activé et approprié »), §2.1 (D : visibilité impossible à déterminer), TST-04.
  - Acceptation : le test négatif passe ; Silene ne reconnaissant pas Koha derrière une URL SRU (TST-03), c'est l'acquittement SRU générique qui nomme le cas et renvoie à l'OAI-PMH, et la fiche d'assistance Koha (INS-13) explique comment activer l'OAI-PMH (I-41).
  - Preuve CI : étape du job Koha.
- [x] **L5-f** (5a42091, e637ccf, 04949f0) Harnais AtoM 2.10.2, en deux tentatives au plus (D-5). Décisions : I-43, I-48, I-49.
  - Compose de développement au tag, images tierces épinglées par digest, `vm.max_map_count` relevé.
  - `arOaiPlugin` activé et OAI anonyme posés en SQL.
  - Projection AtoM du jeu importée par CSV : brouillons canaris, description non communicable, fonds privé, hiérarchie.
  - Fixtures enregistrées.
  - Recherche, sur l'instance, d'une preuve publique de version, seconde preuve à côté de `Identify` sur `/;oai` ; une chaîne HTML est admise comme seconde preuve, jamais seule ; conclusion écrite, livrable du harnais (I-43).
  - Images tierces par digest ; suite `oai_generic` lancée aussi (I-48, I-49).
  - Spec : §2.2 (AtoM), §15.2 ; D-5.
  - Acceptation : instance peuplée en CI, contrôle préalable des canaris dans AtoM.
  - Preuve CI : job `AtoM 2.10.2`, `timeout-minutes: 60`.
  - **BLOQUÉ (humain)** après deux échecs (limites de tirage exclues, I-48) : une instance AtoM. Effet : générique B (L5-c), profil C.
- [x] **L5-g** (5a42091, e637ccf, 04949f0) Profil AtoM (OAI-PMH Dublin Core ; EAD hors qualification V1, D-5). Décisions : I-43, I-44.
  - Signature `Identify` sur `/;oai` et preuve de version (I-43).
  - Sets choisis comme collections.
  - Retrait par absence (`deletedRecord=no`) avec redemande `GetRecord` des absents avant tout retrait.
  - Hiérarchie conservée seulement si l'OAI la fournit.
  - Spec : §2.2 (descriptions publiées et jeux sélectionnés, archives non communicables exclues, hiérarchie seulement si réellement fournie), TST-07, TST-08, TST-16.
  - Acceptation :
    - un brouillon n'est jamais servi, y compris par `GetRecord` direct ;
    - une description publiée puis repassée en brouillon est retirée à la synchronisation complète suivante, délai nommé au registre (I-44) ;
    - 0 canari ;
    - niveau A si la version est prouvée, sinon profil C et générique B, avec un écart consigné et soumis au mainteneur, **BLOQUÉ (humain)** (I-43).
  - Preuve CI : `pytest -m qualification tests/qualification/atom` dans le job AtoM.
- [x] **L5-h** (0b4dd25, 656641a, 0357a55, 24b4ae4) Harnais CollectiveAccess Providence 2.0.12, en deux tentatives au plus (D-5). Décisions : I-45, I-43, I-48, I-49.
  - Archive du tag (SHA-256) et verrou composer du harnais.
  - `caUtils install` sur `mysql:8.0` ; utilisateur dédié au rôle en lecture seule.
  - Projection CA du jeu : objet `access=0`, représentation restreinte, relation vers un objet privé, collection privée.
  - Fournisseur OAI configuré aussi, pour la suite `oai_generic` (I-48) et le repli générique, dont l'acquittement nomme `privileged_networks` (I-45).
  - Recherche d'une version lisible par le compte dédié (I-43).
  - Spec : §2.2 (CollectiveAccess), §15.2 ; D-5.
  - Acceptation : instance peuplée en CI ; le harnais (jamais Silene) vérifie que le compte dédié est refusé sur les points d'écriture (`Edit`, `MetadataImport`, `Config`) ; sans rôle en lecture seule, le profil reste C, sans bascule vers l'OAI de CA (I-45).
  - Preuve CI : job `CollectiveAccess 2.0.12`.
  - **BLOQUÉ (humain)** après deux échecs : une instance CA. Effet : générique B, profil C.
  - Résultat : job vert à la première tentative réelle (le job CollectiveAccess du run 49796496632, run en échec sur Omeka S 4.2.1 ; puis le run 49800893608, entièrement vert ; le run 49796145754 n'a fait qu'afficher le SHA-256 de l'archive, que le harnais ne pouvait lire hors de la CI). Instance peuplée, 88 canaris présents. Points d'écriture du compte dédié : `Edit` **accepte** ses écritures (le rôle n'est pas en lecture seule en 2.0.12), `MetadataImport` n'a pas de mutation, `Config` le refuse. Version (I-43) : aucune réponse lisible par le compte ne la nomme (`Status` donne l'API 1.0, `Identify` la boîte à outils 2.0, le contrôle de santé rien sans sa clé ; seul le `README.md` statique nomme 2.0.12, une chaîne de page). Effet prévu par I-45 : profil C, sans bascule vers l'OAI de CA ; le fournisseur OAI de CA passe la suite `oai_generic` (deux écarts au protocole déclarés et prouvés) et ajoute sa ligne au générique (run 49800893608).
- [ ] **L5-i** Profil CollectiveAccess au niveau A (GraphQL, D-5). Décisions : I-45, I-43. **BLOQUÉ (humain)** : révision d'I-45 (voir ci-dessous) ; livré au niveau C.
  - Identifiants du compte dédié en HTTPS ou en boucle locale (CON-05).
  - `checkAccess` toujours envoyé par Silene, puis `access` relu sur chaque objet, relation et représentation : une absence vaut privé (défense en profondeur, comme `o:is_public` pour Omeka S).
  - Codes publics : `access = 1` par défaut ; un autre code est un élargissement (I-32, I-45). Une relation vers un objet non public est retirée entière.
  - Documents GraphQL constants, aucun `mutation` (test) ; registre : protocole `graphql`, `credentials: basic_or_bearer` (I-45).
  - Énumération exhaustive vérifiée et redemande des absents.
  - Spec : §2.2 (politique de publication réelle, codes d'accès, relations et médias, aucun accès privé implicite), CON-05, TST-07, TST-08, TST-16.
  - Acceptation :
    - 0 canari, y compris par les relations ;
    - TST-08 par changement d'`access` ;
    - une réponse qui ignore `checkAccess` (simulée) fait échouer le job sans rien publier ;
    - niveau A si la version est prouvée.
  - Preuve CI : `pytest -m qualification tests/qualification/collectiveaccess`.
  - Livré au niveau C, expérimental (0b4dd25, 656641a, 0357a55, 24b4ae4 ; run 49800893608, entièrement vert). Prouvé en CI : 0 canari, y compris par les relations (3 relations, 8 représentations et 10 rattachements à la collection privée retirés par Silene) ; TST-08 par changement d'`access` et TST-16 ; une réponse qui ignore `checkAccess` (simulée) fait échouer le job (`source_access_breach`) sans rien publier, au premier run comme après une publication ; documents constants sans `mutation` (test) ; énumération vérifiée et redemande des absents ; identifiants en HTTPS ou en boucle locale ; élargissement acquitté. Chemin expert (page des imports, API) ; chemin de l'assistant différé (`app/TODO.md`).
  - **Non prouvé : niveau A.** Aucune version lisible par le compte dédié (I-43, L5-h) et rôle qui n'est pas en lecture seule. **BLOQUÉ (humain)** : révision de I-45 par le mainteneur, clause prévue quand la CI montre qu'un rôle en lecture seule est impossible. D'ici là, profil C et générique B sur le fournisseur OAI de CA.
- [x] **L5-j0** (eb6d04b, 4114354) PMB : une tentative scriptée, une seule (I-47).
  - Conditions vérifiées d'abord : archive officielle de PMB 8.1 à une adresse publique de l'éditeur, sans compte ; licence qui permet le téléchargement en CI ; SHA-256 épinglé par le harnais. Une condition manque : pas de tentative, L5-j directement.
  - Harnais `scripts/qualification/pmb/` : PHP 8.3, `mariadb:11.4`, installation et connecteur sortant OAI par formulaires scriptés, projection PMB du jeu en UNIMARC. Jamais d'image tierce.
  - Acceptation : instance peuplée en CI, entrepôt OAI qui répond ; PMB suit alors le chemin des autres profils (A possible, I-43).
  - Un échec : **BLOQUÉ (humain)**, sans second essai (les pannes d'infrastructure ne comptent pas, I-48).
  - Conditions vérifiées le 16 décembre 2026 : `pmb8.1.1.8.zip` publié par PMB Services sur sa forge avec son SHA-256 (https://forge.sigb.net/projects/pmb/files), téléchargeable sans compte (https://forge.sigb.net/attachments/download/5640/pmb8.1.1.8.zip) ; licence CeCILL 2.1, compatible GPL (fichiers de licence de l'archive) ; SHA-256 `1ac4ce35…` épinglé et vérifié par `scripts/qualification/pmb/pmb.sh`, avec la version déclarée par `includes/config.inc.php`.
  - Livré, tentative réussie : harnais sans conteneur ni image tierce (PHP 8.3, `mariadb:11.4`, installateur et administration de PMB par leurs formulaires, projection UNIMARC, set des notices publiques, connecteur sortant OAI) ; job `PMB 8.1`, suite `oai_generic` verte au run 49831788948 (7 sur 7, instance peuplée en 24 s) ; les runs 49824578313 et 49837594292 n'ont pas joint forge.sigb.net (délais de connexion en 443 et en 80, GitHub joignable), pannes d'infrastructure qui ne comptent pas (I-48). Ligne du dépôt PMB 8.1.1.8 ajoutée au générique OAI-PMH (I-48) ; écart `window_to_the_minute` (`from` et `until` lus à la minute) déclaré et prouvé, appris par la suite générique.
  - Forge pas toujours joignable depuis les runners de GitHub (deux runs sur quatre) : archive épinglée mise en cache, clé SHA-256, revérifiée par `pmb.sh` (I-50) ; un miroir seulement si deux runs de nuit consécutifs finissent « non exécuté » cache vide.
  - Reste au mainteneur : le profil PMB lui-même (signature, preuve de version, A possible, I-43), qu'aucun lot ne porte ; l'URL de base par défaut de PMB (`ws/connector_out.php?source_id=N`), avec requête, que Silene refuse (le harnais sert `ws/oai/N`, comme une règle de réécriture).
- [ ] **L5-j** PMB : profil C d'après la documentation (D-5, I-2), si L5-j0 n'aboutit pas. Décision : I-47. **Sans objet** : L5-j0 a abouti.
  - Signature de l'entrepôt OAI sortant, si la documentation en donne une, et repli générique B.
  - Fiche d'assistance pour activer le connecteur sortant OAI.
  - Spec : §2.2 (PMB).
  - Acceptation : PMB reconnu au plus en `probable` sans instance ; publication possible en générique B après acquittement.
  - Preuve CI : pytest.
  - **BLOQUÉ (humain)** : une instance PMB 8.1 de référence, ou l'export d'un entrepôt OAI produit par PMB sur le jeu synthétique. Effet : PMB en générique B, profil C.
  - Sans objet : L5-j0 a abouti (instance PMB 8.1.1.8 en CI, run 49831788948).
- [x] **L5-k** (a4a4627, acdacf4 ; revue : cb668b9, a03a4c1, 52cd770, 2d7fe15, 81a39d6, 7397d58, d2180e5, 37d2203, cb25e94, fc7878f) Clôture.
  - Matrice de compatibilité régénérée.
  - TST-02 : détection des applications réelles en CI, avec abstention justifiée pour PMB.
  - Corpus négatif enrichi des réponses Koha, AtoM, CA et Zebra.
  - Choix SRU consigné : I-5 renvoie à I-40 (miroir seulement).
  - Table « Ce qui reste bloqué » à jour (I-43, I-47, I-48, I-49).
  - README, INSTALL, CHANGELOG et SPECS à jour.
  - Revue indépendante, corrections, PR.
  - Acceptation : D-5, « Étiquetage honnête », est appliquée. Tant qu'un des cinq profils n'est pas en A, les livraisons restent des `1.0.0-rc.N`.
  - Fait : matrice régénérée (`--check`) ; TST-02 par la suite générique sur les dépôts réels (Koha et AtoM nommés à leur version, CA et PMB sans logiciel nommé) ; corpus négatif enrichi de toutes les réponses enregistrées de Koha, AtoM, CA et Zebra (`test_v1_l5k_detection_corpus.py`) ; I-5 renvoie déjà à I-40 ; table « Ce qui reste bloqué » à jour ; I-50 (cache de l'archive PMB) arbitrée et appliquée.
  - Écarts revue L5 (revue indépendante de 50c4e6d..a4a4627, 10 constats, tous traités, aucun bloquant) :
    - important : une source Koha ignorait son set OAI (moissonnage du catalogue entier) ; le set suit désormais le choix du format, la collecte, l'échantillon et les paramètres de synchronisation ;
    - important : la vérification d'absence d'AtoM n'avait ni plafond ni délai ; module commun `app/sync/recheck.py` (100 000 notices au plus, `409 source_changed` avant toute requête ; une heure au plus, `502 backend_unavailable`, Retry-After compris) ;
    - important : avec un set choisi, une description AtoM passée dans un autre set n'était jamais retirée ; `GetRecord` vérifie l'appartenance au set ;
    - important : un job de qualification pouvait être vert sans rien qualifier (modules sautés faute d'URL) ; `scripts/qualification/check_report.py` après chaque suite, 14 étapes, rapport vide ou incomplet rouge ;
    - mineurs : citations de runs corrigées et vérifiées (AtoM 49778413458, Koha 49842995597, SRU 49636705672 ; test qui exige un run) ; code d'accès 0 de CA refusé ; XML de la détection lu par defusedxml ; identifiant SRU non unique, `409 duplicate_identifier` ; un run complet Koha redemande chaque notice absente avant retrait (I-44) ; tests « n'écrit jamais » sur transport simulé, GET seul admis (AtoM, Koha).
- **Bilan L5.** Profils livrés : SRU générique (Zebra 2.2.7, B, miroir seulement), Koha 25.11 en MARC 21 et UNIMARC (A, de 25.11.05 à 25.11.x ; versions dangereuses ou inconnues D), AtoM 2.10.2 (A), CollectiveAccess 2.0.12 (C, BLOQUÉ humain : révision d'I-45), OAI-PMH générique certifié B par quatre dépôts réels (Koha, AtoM, CA, PMB 8.1.1.8) ; PMB qualifié en CI par la tentative unique (L5-j0), sans profil propre (TODO). Décisions I-40 à I-50. Vérifications sur fc7878f : `check.sh` sortie 0, pytest 3510 réussis et 180 sautés, couverture 90,39 % ; Qualification 49867947997 verte (8 jobs : Omeka S 4.1.1 et 4.2.1, Koha marc21 et unimarc, AtoM, CA, SRU, PMB), CI 49867948071 et archive serveur 49867947800 vertes. CA reste en C : selon l'acceptation de L5-k (D-5), les livraisons restent des `1.0.0-rc.N`.

Arbitrages pris le 15 décembre 2026 (agent d'analyse mandaté, [decisions-v1.md](./decisions-v1.md)) :
- **AO-1 et AO-2 — SRU générique → I-40.** Miroir seulement en V1, synchronisation complète, retrait par différence ; B avec `verified_public_surface`, l'acquittement nommant le Zebra de Koha ; aucune attribution de logiciel ; configuration experte seulement. Direct : TODO après V1.
- **AO-3 — SRU dans le profil Koha → I-41.** Non approprié en V1 : Koha en OAI-PMH seulement, preuve négative gardée en sentinelle (L5-e).
- **AO-4 — Versions de Koha qui fuient → I-42.** Champ `unsafe_ranges` ; une version dangereuse **ou inconnue** d'un produit qui en déclare donne D, sans repli ni acquittement (la recommandation donnait C pour l'inconnue : durcie, car l'acquittement de C ne couvre jamais la visibilité). I-2 précisé.
- **AO-5 et AO-10 — Preuve de version → I-43.** `confirmé` exige la structure sur l'interface du profil et une version lue dans une autre réponse de la même origine ; règle étendue à CollectiveAccess. Sans preuve de version, profil C, générique B, écart soumis au mainteneur.
- **AO-6 — Changements de visibilité sans datestamp → I-44.** I-6 inchangé (24 h au plus), testé et documenté par profil ; les exemplaires Koha ne sont publiés que par un élargissement qui nomme le délai.
- **AO-7 — Interface CollectiveAccess → I-45.** GraphQL et compte dédié, `access = 1` par défaut, aucune mutation ; sans rôle en lecture seule prouvé en CI, profil C, sans bascule vers l'OAI de CA.
- **AO-8 et AO-9 — Format et saveurs Koha → I-46.** MARCXML, préfixe choisi par l'espace de noms ; MARC21 et UNIMARC qualifiés sur 25.11 (deux jobs) ; `variant` dans `tested_versions`. D-5 amendée.
- **AO-11 — PMB scripté → I-47.** Une seule tentative (L5-j0), à conditions vérifiées d'abord ; sinon BLOQUÉ (humain).
- **AO-12 — Échec du harnais Koha → I-48.** Deux tentatives (KTD, puis KTD corrigé ou `koha-common` à la version exacte), sans binaire en cache ; l'OAI générique est certifié par tout dépôt OAI réel de la CI, plus seulement Koha.
- **AO-13 — Images Docker Hub → I-49.** Digest, trois tentatives, connexion seulement si un jeton existe ; une limite de tirage n'est pas un échec de harnais ; jeton demandé à un humain seulement si deux runs de nuit consécutifs butent sur la limite.

Risques :
- **Temps.** Koha prend environ 20 min par saveur MARC, AtoM 20 à 30 min, CA 10 à 15 min et Zebra moins de 2 min. La qualification de nuit, jobs en parallèle, passe d'environ 15 min à environ 45 min de temps mur. Sur une PR qui touche `app/connectors/**`, tous les jobs tournent : filtrer les chemins par profil, les chemins communs lançant tous les jobs (I-49).
- **Disque.** L'image KTD décompressée fait environ 5 à 6 Gio. L'image AtoM construite et Elasticsearch s'y ajoutent si les jobs partagent un exécuteur, ce qu'ils ne font pas. Prévoir une étape de nettoyage sur les 14 Gio garantis.
- **Mémoire.** Koha demande 2,6 Gio au moins ; AtoM environ 3 Gio, avec Elasticsearch et `vm.max_map_count`. Les deux tiennent dans 16 Gio.
- **Reproductibilité.**
  - L'étiquette `koha/koha-testing:25.11-bookworm` est reconstruite chaque mois : elle est épinglée par digest, au risque qu'un vieux digest soit purgé.
  - KTD clone `koha-misc4dev` depuis GitLab à chaque démarrage : épingler le commit.
  - La construction d'AtoM télécharge composer et npm : les verrous de son dépôt font foi.
  - CA n'a pas de `composer.lock` au tag : le harnais en garde un.
  - Le dépôt apt de Koha ne garde que la dernière 25.11.
- **Versions mouvantes.** Koha 25.11 en est à 25.11.11 (`oldoldstable` du dépôt apt). La ligne choisie par D-5 doit suivre ses correctifs mensuels, et la borne basse de 25.11.05 est une exigence de sécurité, pas de confort.
- **Bac à sable.** Ni KTD (quota Docker Hub) ni, sans doute, la construction d'AtoM n'y tournent : pour Koha, AtoM et CA, la boucle lit les résultats de la CI de la PR avant de cocher (D-5).

## L6 — Assistant et exploitation

Contenu :
- **Assistant** :
  - FR/EN complet, sans vocabulaire technique en mode simple (§5.1) ;
  - écrans 0 à 6 conformes à §5.2 ;
  - messages types de §5.3 ;
  - fiche d'assistance sans secret (INS-13).
- **Sauvegarde et restauration (OPS-04)** :
  - cohérentes (SQLite, configuration, secrets, magasin) ;
  - testées en CI, restauration comprise.
- **Tableau de bord §13.1** :
  - sept zones ;
  - aucun vert constant ;
  - inconnu affiché comme inconnu.
- **Configuration versionnée (OPS-01)** : révisions, pointeur atomique, rollback.
- **Instantané par requête (OPS-02, DP-12).**
- **Accessibilité :**
  - tests navigateur (Playwright) ;
  - vérifications automatiques WCAG 2.2 AA ;
  - tests clavier.

**Critères d'acceptation :** tests navigateur du parcours complet en FR et en EN ; sauvegarde suivie d'une restauration sur une installation vierge ; TST-22 (dépublication et désinstallation).

État au départ (audit du code sur `deefded`) :
- **OPS-02 / DP-12 : fait en L2-g** (contexte figé par requête, `publication_epoch`, `503 publication_changed`, adaptateur drainé) ; les jobs portent `policy_revision` et l'empreinte de projection (L3-e2). Reste à lier le contexte et les jobs à la révision de configuration d'OPS-01.
- **OPS-01 : absent.** Un seul `silene.yaml` réécrit par `FileTransaction` (tout ou rien, mais ni historique, ni pointeur, ni retour arrière) ; secrets annexes à nom fixe (`backend_password`, `backend_token`) écrasés à chaque changement ; seule `publication.revision` (L1) est versionnée.
- **OPS-04 : partiel.** `app/update/backup.py` (format I-10, sauvegarde à chaud, manifeste, sommes) ne sert qu'avant une migration (I-12) ; `silene update restore` restaure fichier par fichier, sans dossier de préparation ni bascule unique ; ni commande de sauvegarde manuelle, ni API, ni page, ni test sur installation vierge ; les révisions de configuration manquent à l'archive ; marqueur `restore_pending.json` d'I-19.
- **Tableau de bord : non conforme.** Une page en anglais, `service: "running"` constant, `backend` « ok » dès que `health()` répond, erreurs = tout statut ≥ 400 ; ni zones Collections, Synchronisation ni Sécurité complètes ; écran d'acquittement du niveau C reporté de L2.
- **Assistant : deux parcours.** L'assistant générique (8 étapes, ES/OS/Solr) est en anglais et en vocabulaire technique (`Index name`, `env var`) ; l'assistant Omeka S (L4-d, 4 étapes) est traduit. Pas d'écran 0 (langue, local ou service, contrôle système et place), pas d'écran Collections, pas de parcours simple OAI-PMH ni fichier, pas de fiche d'assistance (INS-13), pas de révision de brouillon (INS-11).
- **FR/EN : partiel.** 259 clés à parité ; traduits : accueil, navigation, Omeka S, réseau, en partie les imports ; en anglais : tableau de bord, configuration, clés, usage, connexion, erreurs, aide, mapping, assistant générique, et tous les messages `AppError`.
- **Accessibilité : rien.** Ni Playwright ni axe dans le dépôt ni en CI ; ni lien d'évitement ni style de focus ; navigateurs présents dans le bac à sable (`/opt/pw-browsers`, Chromium 1243, Playwright 1.63).
- **Retrait : partiel.** Suspension d'urgence (L1), annulation de job (L3-c), suppression d'une source et de sa génération (L3-e5), export expurgé, `uninstall.sh [--purge]` (L7-a, qui ne propose qu'une commande `tar`), désinstallation MSI et `.pkg` qui garde les données (L7-d) ; ni révocation de toutes les clés, ni arrêt global des jobs, ni dépublication définitive, ni TST-22.

Arbitrages A1 à A8, tranchés par l'agent d'analyse le 15 décembre 2026 ([decisions-v1.md](./decisions-v1.md), I-31 à I-38) :
- **A1 (L6-b)** autorité de la configuration face aux révisions → **I-31** : les révisions font foi ; `SILENE_CONFIG_PATH` devient `SILENE_CONFIG_SEED` (l'ancienne variable fait refuser le démarrage) ; la graine n'est importée qu'en révision 1, un changement ultérieur est signalé (`conseil`) et importé par une action explicite (`silene config import`, API, page « Historique »), sous les règles d'I-32 ; ConfigMap sous `/etc/silene/seed/`, volume persistant sur tout `SILENE_HOME`. La réimportation automatique au changement d'empreinte, recommandée ici, est écartée : elle annulerait au redémarrage une suspension ou une dépublication faite dans l'interface.
- **Précisions de L6-b** (retour arrière, élargissement) → **I-32** : confirmées ; en plus, l'état de service de l'active (dépubliée, suspendue, en service) est conservé, seul le mode d'accès de la cible s'applique ; « écart non classé = plus large » sur toute la configuration hors d'une liste explicite de champs neutres.
- **A2 et A3 (L6-c)** restauration depuis l'interface, révision d'I-19 → **I-33** : préparée en service, bascule journalisée au démarrage suivant avec une révision `suspended` dans la même bascule ; marqueur `restore_pending.json` supprimé ; redémarrage proposé seulement sous un superviseur connu (`SILENE_SUPERVISOR`, `RestartForceExitStatus=75`).
- **A5 (L6-c)** rétention des sauvegardes manuelles → **I-34** : jamais supprimées d'office ; conseil au-delà de 10 ou sous la taille de la plus grosse, incident quand la sauvegarde avant migration n'aurait plus la place.
- **A7 (L6-e)** langue des erreurs → **I-35** : API en anglais avec codes stables ; interface traduite par `errors.<code>`.
- **A4 (L6-f)** périmètre du parcours simple → **I-36** : Omeka S, OAI-PMH générique, fichiers ; ES, OS, Solr en configuration experte ; SPECS §26 **amendé, pas réécrit** (réécriture avec la validation de la spec V1).
- **A6 (L6-f)** sélection des collections → **I-37** : copie complète, sélection = périmètre de publication.
- **A8 (L6-g)** désinstallation du poste → **I-38** : le désinstalleur du système garde les données ; export et effacement depuis Silene, effacement réservé au lanceur de bureau.

Sous-lots (I-9, I-10, I-11, I-19, I-31 à I-38 ; ordre choisi pour que chaque sous-lot ait sa preuve CI) :
- [x] **L6-a** (e1716ef) Banc navigateur et accessibilité (I-9). `playwright` (Python) en dépendance de développement, épinglé sur la version des navigateurs du bac à sable, verrous régénérés ; `axe-core` vendu épinglé dans `tests/browser/vendor/` (MPL-2.0, empreinte vérifiée par un test, absent de la roue, de l'image et des archives) ; marqueur `browser` ; serveur `uvicorn` réel (`tests/_uvicorn.py`), jamais `TestClient`. Gabarit commun corrigé : lien d'évitement vers `<main>`, focus visible, `lang` juste, `<a><button>` imbriqués retirés, étiquettes de formulaire, `aria-current`.
  - Spec : §5.1 et §14 (accessibilité), §15.4.
  - Acceptation : axe (`wcag2a`, `wcag2aa`, `wcag21aa`, `wcag22aa`) sur chaque page d'administration existante, connecté ou non, en FR et en EN : 0 violation `serious` ou `critical`, les autres au rapport ; tests clavier : lien d'évitement au premier Tab, ordre de tabulation de la navigation, contour de focus non nul, aucun piège.
  - Preuve CI : nouveau job `browser` de `ci.yml` (`playwright install --with-deps chromium`, runner épinglé, rapport axe en artefact), donc porte de la release.
- [x] **L6-b** (cabdb69) Configuration versionnée (OPS-01, I-11, TST-17) et révision dans l'instantané (OPS-02), selon I-31 et I-32. Révisions immuables `SILENE_HOME/config/revisions/<n>/` (configuration et manifeste : date, `key_id`, motif, empreinte, `publication.revision`), préparées dans un dossier temporaire puis renommées, et pointeur `config/active.json` remplacé par `os.replace` ; secrets annexes écrits sous `<nom>.<n>`, jamais écrasés ; 20 révisions gardées, secrets d'une révision retirée supprimés sauf s'ils sont encore cités ; générations orphelines nettoyées au démarrage ; 0700/0600, liens symboliques refusés ; une configuration sans révisions devient la révision 1 au premier démarrage (sauvegarde I-12 avant ; `config/silene.yaml` antérieur, sinon la graine `SILENE_CONFIG_SEED`, I-31) ; graine modifiée ensuite : signalée, importée seulement par `silene config import` ou l'API (`409 import_widens` sans confirmation) ; manifeste k8s (volume sur `SILENE_HOME`, ConfigMap sous `/etc/silene/seed/`) et compose ajustés. Retour arrière = nouvelle révision au contenu de la révision k, appliquée par `publication.service.apply_config` (contrôles, compare-and-swap ; `publication.revision` avance, jamais ne recule) ; état de service de l'active conservé (I-32) ; plus large que l'active (mode d'accès, périmètre, matrice champ × usage, capacités anonymes, OAI ; un écart non classé hors des champs neutres compte comme plus large, I-32) → `409 rollback_widens` sans confirmation explicite de la paire (active, cible). Le contexte figé de DP-12 et chaque job portent le numéro de révision. Surfaces : `GET /admin/v1/config/revisions`, `GET …/{n}` (expurgée), `POST …/{n}/rollback`, `POST /admin/v1/config/import`, page « Historique » du mode expert, `silene config revisions|rollback|import|status`.
  - Spec : OPS-01, OPS-02, §12.2, TST-17 ; I-11, I-31, I-32, DP-12.
  - Acceptation : TST-17 par un processus réel tué (`SIGKILL`) à chaque étape de l'écriture : au redémarrage, l'ancienne ou la nouvelle révision complète, secrets assortis, jamais un mélange ; le retour arrière restaure configuration et secrets ensemble ; chaque axe d'élargissement refusé sans confirmation ; aucune requête en vol ne mêle deux révisions (tests L2-g rejoués) ; un job lancé sous la révision n et rattrapé par une révision incompatible est annulé ou suspendu, jamais poursuivi.
  - Preuve CI : pytest (jobs `test` 3.10 à 3.13, `tests/security/test_v1_l6b_revisions.py`) ; docker-e2e : révision active conservée au redémarrage, configuration de l'image précédente importée en révision 1.
- [x] **L6-c** (cd39856) Sauvegarde et restauration manuelles (OPS-04, I-10, TST-19), selon I-33 et I-34. Format 2 de `.silene-backup` : révisions de configuration à la place du seul `silene.yaml` expurgé, état, miroir inclus par défaut (`--without-mirror`), manifeste avec la révision active et l'identité du dépôt OAI ; le format 1 reste lisible. Restauration préparée dans un dossier temporaire de `SILENE_HOME`, puis une seule bascule (bases, révisions, pointeur) ; format plus récent refusé ; place vérifiée avant. Publication suspendue après une restauration manuelle (I-19) par une révision `suspended` écrite dans la bascule, marqueur supprimé (I-33) ; restauration depuis l'interface préparée en service et appliquée au démarrage suivant, redémarrage proposé sous un superviseur connu ; sauvegarde `auto-pre-restore-*` avant ; manuelles jamais supprimées d'office (I-34). Source dont le secret manque (installation vierge) : « identifiants à ressaisir » au statut admin, au tableau de bord et dans l'assistant, jamais un échec opaque ; rotation de la clé HMAC OAI documentée. `silene backup create|list|verify|restore|delete` (`update restore` et `mark-restored` délèguent au même code) ; API admin (création en job, liste, téléchargement, vérification, suppression) ; zone Maintenance : créer, télécharger, vérifier, supprimer, restaurer. Procédure d'effacement dans INSTALL ; option chiffrée reportée en TODO explicite (I-10).
  - Spec : OPS-04, §13.2, TST-19 ; I-10, I-19, I-33, I-34.
  - Acceptation : sauvegarde à chaud pendant une synchronisation et des requêtes, chaque base passant `PRAGMA integrity_check` avec sa génération active complète ; restauration sur une installation vierge (autre `SILENE_HOME`, vide) : clé admin et clés partenaires valides, identifiants publics et identité OAI identiques, publication suspendue (`restored_from_backup`), reprise acceptée sur miroir frais et `409 visibility_stale` sur miroir périmé, source sans identifiants signalée ; archive altérée d'un octet refusée sans rien changer ; panne injectée pendant la bascule : état antérieur intact ; aucune valeur canari de secret dans aucun membre de l'archive.
  - Preuve CI : pytest sur processus réels (`backup create` sur une installation A peuplée, `restore` sur une installation B vierge, `silene run` sur B, contrôles HTTP) ; étape de `docker-e2e.sh` : sauvegarde dans un conteneur, restauration dans le volume neuf d'un second conteneur.
- [x] **L6-d** (1984954) Tableau de bord §13.1. Service `app/dashboard/`, lu par la page et par `GET /admin/v1/dashboard`, en sept zones :
  - publication : non publiée, locale, externe vérifiée (état réseau de L7-b), suspendue, erreur ;
  - source : logiciel et version reconnus, interface, dernière connexion réussie, niveau A–D, alerte de schéma (MAP-05) ;
  - collections : publiées et estimées, exclusions mesurées par la synchronisation, révision ;
  - synchronisation : direct ou miroir, dernière réussite, retard sur `visibility_max_age_hours`, progression, erreurs, action ;
  - usage : requêtes par période, 429 et 5xx séparés, latence p50 et p95 tirées de `usage_events`, clés actives ;
  - sécurité : HTTPS déclaré et vérifié, mode d'accès, politique validée, fraîcheur de visibilité, expiration des secrets et certificats (inconnue tant que non mesurée) ;
  - maintenance : version, place libre, dernière sauvegarde et son âge, mise à jour (D-8), diagnostic (`selfcheck`).
  Chaque indicateur vaut `ok`, `conseil`, `incident` ou `inconnu`, avec la date de sa mesure et une action proposée ; `ok` exige un contrôle exécuté et daté ; plus de `service: "running"` constant. L'écran d'acquittement expert du niveau C (reporté de L2) rejoint la zone Sécurité.
  - Spec : §13.1, §12.1, INS-07, MAP-05, OPS-05 ; D-8, I-6.
  - Acceptation : chaque mesure absente ou en échec (moteur muet, vérification de version désactivée, aucune sauvegarde, aucune synchronisation) rend `inconnu` ou `incident`, jamais `ok` ; aucun nombre de notices privées déduit ; incident et conseil distingués ; page en FR et en EN.
  - Preuve CI : pytest (`test_v1_l6d_dashboard.py`, dont un rendu de la page pour chaque combinaison d'états, sans indicateur `ok` non daté) ; job `browser` : axe et clavier sur le tableau de bord dans chaque état.
- [x] **L6-e** (5654ebe) FR/EN sur toutes les surfaces et mode expert séparé (§5.1, §14), selon I-35. Toutes les pages d'administration passent par `t()` : configuration, clés, usage, imports, mapping, connexion, erreurs, aide et glossaire, assistant générique ; celui-ci devient la « configuration experte », seul lieu du vocabulaire technique ; textes obsolètes retirés ; erreurs affichées par code (catalogue `errors.<code>`) ; dates et nombres selon la langue ; choisir la langue dans l'assistant ne change plus la configuration active sans aperçu.
  - Spec : §5.1, §14 (localisation : erreurs machine stables) ; I-35.
  - Acceptation : test statique : aucun nœud de texte d'un gabarit hors `t()`, parité des clés FR/EN, aucune clé orpheline ; chaque code `AppError` qui peut atteindre l'interface (balayage AST de `app/`) a son entrée FR et EN ; `index`, `keyword`, `DSL`, `env var`, `JSON` et `YAML` absents des textes du mode simple.
  - Preuve CI : pytest (`test_v1_l6e_i18n.py`) ; job `browser` : chaque page en FR ne contient aucune valeur du catalogue EN, et inversement.
- [x] **L6-f** (6100017) Assistant simple, écrans 0 à 6 (§5.2), selon I-36 et I-37.
  - 0. Bienvenue : langue, essai local ou service, contrôle système et place (INS-07).
  - 1. Connexion : une adresse ou un fichier, détection du registre (§6.2) ; Omeka S → parcours L4 ; OAI-PMH sans logiciel reconnu → mode générique explicite avec acquittement `verified_public_surface` (I-6) ; fichier → source fichier (I-8) ; ES, OS, Solr → configuration experte, expliquée ; inconnu, fermé ou 401/403 → message §5.3 et fiche d'assistance.
  - 2. Collections : noms, volume estimé, exemples, état de visibilité, sélection (périmètre de publication sur la copie complète, rien de présélectionné, I-37).
  - 3. Notices : aperçu avant/après et ambiguïtés (L4-c), identifiant stable et type valides.
  - 4. Publication : privé, partenaires ou public ; champs et droits ; blocage si la visibilité est indéterminée.
  - 5. Vérification : rapport lisible, échantillon, test de recherche sur la configuration candidate complète (INS-12) ; avertissements acceptés à part.
  - 6. Mise en service : résumé, URL, documentation, clés partenaires, santé après activation, test externe en mode service (L7-b).
  Transversal : INS-11 (contrôles liés à l'empreinte du brouillon ; un changement de source, de mapping ou de politique invalide les validations qui en dépendent ; republier à l'identique est sans effet) ; reprise après fermeture, Retour, annulation non destructive ; messages de §5.3 ; fiche INS-13 (logiciel, version probable, interface à activer, privilèges minimaux tirés du registre, adresse à demander) en HTML imprimable et en texte, FR et EN.
  - Spec : §5.1 à §5.3, INS-07, INS-11 à INS-13, TST-03, TST-04 ; I-5, I-6, I-8, I-36, I-37.
  - Acceptation : chaque critère de passage de §5.2 testé, refus sinon ; chaque classe du corpus de détection mène au bon parcours ; fiche sans aucune valeur canari (identifiants, jetons, clés, requête de l'URL) ; « Publier » indisponible après un changement de mapping postérieur à la vérification ; parcours complets en FR et en EN jusqu'à un appel public réussi, sans commande ni YAML, pour un CSV, une source OAI-PMH générique (bouchon local rejouant des réponses enregistrées : deux sets, une notice `deleted`) et Omeka S (bouchon rejouant les fixtures 4.2.1 de L4-a).
  - Preuve CI : pytest (`test_v1_l6f_wizard.py`) ; job `browser` : trois parcours × FR/EN, axe et clavier à chaque écran ; `qualification.yml` : le parcours Omeka S en navigateur contre les instances réelles 4.2.1 et 4.1.1.
- [x] **L6-g** (d896bd8) Dépublication, retrait et désinstallation (§13.4, TST-22, INS-09), selon I-38. Page « Retirer Silene » du mode simple, chaque action par un service et l'API admin : dépublier (statut `unpublished` par `apply_config`, distinct de la suspension d'urgence) ; révoquer toutes les clés partenaires en une action (époque de publication incrémentée) ; arrêter les jobs (annulation, planificateur arrêté jusqu'à reprise explicite) ; supprimer le miroir (pierre tombale pour chaque identifiant déjà servi, et pour lui seul, I-7) ; exporter la configuration expurgée et une sauvegarde (L6-c) ; effacer les données du poste depuis le lanceur de bureau seulement (I-38) ; texte sur les copies déjà faites par des tiers. Serveur : `uninstall.sh` propose `silene backup create` avant `--purge`, à la place de la commande `tar`.
  - Spec : §13.4, TST-22, INS-09, OPS-04 (procédure d'effacement) ; I-7, I-38.
  - Acceptation : après dépublication, toutes les surfaces publiques (recherche, notice, facettes, suggestions, collections, schéma, CSV, JSON-LD, OAI, manifeste) répondent `503 unpublished` sans appel à la source ; clés révoquées refusées partout ; aucun job actif et planificateur inactif ; miroir supprimé : OAI `deleted` pour les seuls identifiants servis (canari jamais servi : aucune trace) ; désinstallation sans purge : données intactes et reprises à la réinstallation ; avec purge : plus rien (`SILENE_HOME`, unité, compte) ; export, purge, réinstallation puis restauration : publication rendue suspendue.
  - Preuve CI : pytest sur `uvicorn` réel (`test_v1_l6g_retrait.py`) ; `server-archive.yml` (conteneurs et systemd réel) : désinstallation avec export, avec et sans purge, puis restauration ; `desktop-package.yml` : désinstallation MSI et `.pkg` qui garde les données, effacement fait depuis Silene.
- **BLOQUÉ (humain)** : tests avec lecteur d'écran (NVDA, VoiceOver) sur le parcours critique (§14 ; I-9 les place en L8) ; observation d'utilisateurs et TST-06 (panel d'au moins dix personnes, L8).

- [x] **Revue indépendante L6 et correctifs** — 998a65e (9 constats, tous traités), décision I-39 (715e60e) ; correctifs relevés par la CI de la PR : 7cd7142 (Windows, `O_BINARY`), 83d0312 et 34050a5 (port du lanceur en TIME_WAIT).
- Écarts revue L6 (revue indépendante de 3b0d818..51124af, aucun bloquant) :
  - important : une restauration pouvait envoyer l'identifiant de cette installation au moteur d'une autre (référence `*_env` reprise telle quelle, `installation_id` d'une archive envoyée non authentifié) ; désormais les identifiants ne suivent que pour une archive de cette installation, non envoyée, au même moteur (schéma, hôte, port), sinon « à ressaisir » ; un retour arrière qui lirait une variable que la révision active n'utilise pas pour ce moteur est refusé (`409 credentials_not_carried`) ;
  - important : une collection décochée après un redémarrage, une suspension ou une dépublication ne recevait pas de suppression OAI ; `sync_serving` retire toujours les collections non publiées quand il sert ;
  - mineurs : verrou de service exigé au démarrage (10 s puis refus) et par `init --force` ; « arrêter les tâches » épargne les sauvegardes ; l'écran 3 de l'assistant refuse un changement pendant le service (`409 publication_in_service`) et la mise en service lit la configuration une fois ; clé et motif sur chaque révision ; chemins de fichiers en attente confinés à `SILENE_HOME/tmp` ; envoi lu en flux et jeton CSRF vérifié avant l'écriture ; SPECS complétée ;
  - arbitré : `storage.sqlite_path` n'est plus neutre ; un retour arrière ou un import garde la base d'état active (I-39) ;
  - relevés par la CI, invisibles sous Linux : sous Windows, `os.open` sans `O_BINARY` écrivait en mode texte (révision 1 refusée au démarrage, `config_store_invalid`) ; garde statique sur tout `os.open` de `app/` ; sous macOS, le lanceur refusait un port resté en TIME_WAIT (`SO_REUSEADDR` comme uvicorn).
- **Bilan L6.** Les sept sous-lots sont faits : banc navigateur et accessibilité (axe sans violation sérieuse ni critique, clavier, FR et EN, job `browser` porte de release), configuration versionnée et retour arrière borné, sauvegarde et restauration journalisées (testées par arrêt brutal à chaque étape et sur installation vierge), tableau de bord en sept zones sans vert constant, interface entièrement bilingue avec catalogue d'erreurs par code, assistant simple écrans 0 à 6 (Omeka S, OAI-PMH, fichiers ; moteurs en mode expert), page « Retirer Silene ». Décisions I-31 à I-39. Vérifications locales sur 998a65e : ruff, format, mypy, pytest 3093 réussis et 111 sautés, couverture 90,38 % ; suite navigateur 205 réussis, 2 sautés (qualification Omeka S réelle, CI seulement). Ne tournent qu'en CI : systemd réel, aarch64, installateurs Windows et macOS, Omeka S 4.2.1 et 4.1.1, moteurs réels (le filtre des collections publiées touche la portée compilée). Restent hors boucle : lecteurs d'écran, observation d'utilisateurs, panel TST-06 (BLOQUÉ, humain, L8) ; chiffrement des sauvegardes et moissonnage sélectif en TODO explicites.

## L7 — Distribution

Contenu :
- **Installateurs** :
  - signés et notarisés (D-6) ;
  - SBOM et provenance pour les installateurs ;
  - exécution réelle sur des postes vierges Windows, macOS et Linux en CI.
- **Mode serveur Linux** : service systemd et assistant réseau de §4.2 (FQDN, HTTPS, proxies, Host).
- **Mise à jour assistée** : sauvegarde avant migration, rollback.
- **Hors ligne** : installation testée (TST-23).
- **Release** : le job de release relance les suites réelles et docker-e2e.

**Bloqué en partie** tant que le budget de signature (D-6) n'est pas décidé ; la partie serveur et OCI peut avancer en parallèle dès L2.

Sous-lots (D-6 retenu (b), I-12) :
- [x] **L7-a** (6cc4683, 03f04a0) Archive serveur Linux autonome `silene-server-<v>-linux-<x86_64|aarch64>.tar.gz` (runtime `python-build-standalone`, environnement figé, unité systemd, `install.sh` qui crée l'utilisateur `silene`, `/opt/silene`, `/var/lib/silene` et ne change rien sans confirmation) ; installation hors ligne (TST-23) ; tests en CI en conteneur sur Ubuntu 22.04 et 24.04, Debian 12, Rocky 9, et systemd réel sur le runner Ubuntu.
- [x] **L7-b** (3314266, 03f04a0) Mode serveur : assistant réseau de §4.2 (FQDN, HTTPS, proxies, `Host`) ; mise à jour assistée (I-12) avec sauvegarde avant migration et retour arrière testé.
- [x] **L7-c** (673b1d1) Release : image OCI `linux/amd64` et `linux/arm64`, `SHA256SUMS`, SBOM CycloneDX, attestation de provenance, signature cosign sans clé de l'image et des archives ; le job de release relance les suites réelles et docker-e2e ; étapes de signature Windows et macOS présentes, actives seulement avec leurs secrets (`docs/signing.md`) ; rien n'est publié depuis la boucle.
- [x] **L7-d** (c0d86de, 12a7fc1, 9b41fff, 1ee4e75) Préversions non signées : MSI Windows x64 et `.pkg` macOS arm64 construits et testés en CI (installation sur runner vierge, lancement, `silene selfcheck` sans Python dans le `PATH`, assistant joignable), présentés comme préversions d'évaluation technique.
- [x] **L7-e** (ed2edab, 5aa9c71 ; revue : e563658, 08acc9e, 001bdd1) Application des décisions I-20 à I-29 (I-30) : publication par le seul tag avec relance idempotente (I-20), brouillon transitoire vérifié puis publié (I-21), environnement protégé `release` vérifié par `plan` et job `publish` unique (I-22), TST-19 strict sur le dépôt de référence (I-23), signature Windows SignPath et macOS dans des jobs `sign-*` après approbation, `desktop` sans secrets (I-25), poste Linux par l'archive serveur en mode utilisateur (I-26), licence Apache-2.0 partout (I-27), cookie sans `Secure` du seul lanceur de bureau en boucle locale avec aller-retour réel dans la vue web (I-28), lanceur fenêtré sans affichage qui s'arrête (I-29). L7 n'est coché qu'une fois L7-e vert.
- **BLOQUÉ (humain)** : certificats Windows (SignPath ou Trusted Signing) et macOS (Developer ID, notarisation) ; pousser les tags de release.
- Écarts L7-a :
  - runtime CPython 3.12.16 de python-build-standalone `20261211` (`install_only_stripped`, SHA-256 épinglé par architecture dans `scripts/server-archive/runtime.lock`), même version mineure que l'image Docker ; `requirements.txt`, compilé sous 3.11, s'installe en `--require-hashes` et roues binaires seulement (ses empreintes couvrent toutes les roues publiées, aarch64 compris) ; pip est retiré de l'archive ;
  - construction native seulement : l'archive aarch64 est construite et testée sur le runner `ubuntu-24.04-arm`, jamais en émulation ; localement, seule l'archive x86_64 a été construite et installée ;
  - systemd réel testé sur Ubuntu 24.04 (runners x86_64 et arm64) ; Ubuntu 22.04, Debian 12 et Rocky 9 sont testés en conteneur sans réseau et sans systemd (installation, `selfcheck` sans Python dans le `PATH`, `silene run` lancé directement, désinstallation) ; SELinux n'est testé nulle part (conteneurs sans SELinux) : `install.sh` ne fait que `restorecon`, aucun module de politique n'est livré ;
  - `install.sh` détecte seul la mise à jour ; `--upgrade` ne fait qu'échouer si rien n'est installé. Deux chemins : service actif et nouvelle version dotée de `silene update apply` (L7-b) → `update apply` en root, rapport gardé dans `backups/upgrade-*.json` ; sinon (service arrêté, pas de systemd, archive plus ancienne) → copie brute de `SILENE_HOME` dans `backups/pre-upgrade-*` (pas le format `.silene-backup` de I-10 ; place vérifiée, 7 gardées), bascule, `selfcheck` et `migrate`, retour complet en cas d'échec ;
  - `install.sh --rollback` remet `previous` en service et, selon la dernière mise à jour, restaure la sauvegarde d'`update apply` (les données écrites depuis sont perdues) ou la copie `pre-upgrade-*` (les données écrites depuis sont mises de côté dans `backups/rolled-back-*`) ; quand `update apply` n'a rien migré (pas de sauvegarde), les données restent telles quelles ;
  - la clé d'administration est générée par `install.sh` (secrets de Python embarqué, 0600, jamais affichée), car `SILENE_ENV=production` interdit la génération automatique ; l'adresse d'écoute vient de `SILENE_LISTEN_HOST` et `SILENE_LISTEN_PORT`, lues par l'unité seulement (pas par `app/env.py`) ; `bin/silene` refuse de tourner en root sur les données du service, sauf `update apply` ;
  - unité durcie sans `MemoryDenyWriteExecute` (risque sur ctypes et libffi), `PrivateUsers`, `IPAddressDeny` ni `ProcSubset=pid` (le collecteur de processus Prometheus lit `/proc/stat`) ; exposition `systemd-analyze security` 1.4 ;
  - reproductibilité sans garantie formelle : ordre, propriétaires et dates fixés, bytecode par empreinte, `PYTHONHASHSEED=0`, `gzip -n` ; deux constructions successives sur la même machine ont donné une archive identique à l'octet, ce que la CI ne vérifie pas (l'outil de construction setuptools n'est pas épinglé) ;
  - pas d'export à la désinstallation (INS-09) : `uninstall.sh` garde les données par défaut et rappelle la commande `tar` avant `--purge` ; signature, SBOM, provenance et publication restent à L7-c.
- Écarts L7-b :
  - TLS n'est jamais terminé par Silene (I-13) : une adresse publique `https` exige un proxy déclaré dans `network.trusted_proxies` et `auth.admin_cookie_secure: true` ; l'assistant produit des configurations Caddy (ACME), nginx et Apache pour le nom déclaré, sans rien installer ni lancer ; Traefik reste un exemple statique d'INSTALL.md ;
  - l'adresse publique est une origine (`scheme://hôte[:port]`) : un préfixe de chemin (`https://exemple.org/silene`) est refusé en V1 (il faudrait `root_path` et des liens relatifs partout) ;
  - le bloc de configuration devient `network` (I-16 : `public_base_url`, `trusted_proxies`, `allowed_hosts`) ; une clé `proxy:` est refusée au chargement par un message qui nomme `network`, et `oai.base_url` disparaît (refusé avec un renvoi à `network.public_base_url` : le `baseURL` OAI est l'adresse publique suivie de `/v1/oai`) ; `trusted_proxies` n'accepte plus que des adresses IP ou des réseaux (un nom, ou l'étiquette `testclient` des tests, est refusé au chargement) ; `Forwarded` (RFC 7239) et `X-Forwarded-Host` ne sont jamais lus, `X-Forwarded-For` se lit de droite à gauche ;
  - la boucle locale (`localhost`, `127.0.0.1`, `::1`) n'est plus admise d'office une fois l'adresse déclarée (I-17) : seulement si le pair TCP brut, lu avant la réécriture `X-Forwarded-For`, est de boucle locale (IPv4 projetée comprise) et que la requête ne porte aucun en-tête de relais (`Forwarded`, `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Real-IP`) ; cela garde le contrôle de santé de `update apply`, le `HEALTHCHECK` du conteneur et le tunnel SSH, et ferme le relais d'un `Host: localhost` par un proxy sur la même machine ; un nom listé dans `network.allowed_hosts` reste admis sans condition ; un port Docker publié (pair = passerelle du pont) passe par l'adresse publique ou par `localhost` listé ; les sondes du manifeste k8s portent `Host` en commentaire ; le garde anti-verrouillage de l'assistant applique le même prédicat ; les configurations générées tiennent `/admin` hors de l'adresse publique ;
  - HSTS (`max-age=31536000`, sans `includeSubDomains` ni `preload`, I-18) exige une adresse déclarée https et un schéma effectif https (après `X-Forwarded-Proto` d'un proxy de confiance) : jamais en HTTP simple, donc pas sur le contrôle de santé local ; la page réseau avertit en FR et EN qu'un retour à HTTP bloquerait un an les visiteurs déjà venus ; `includeSubDomains`/`preload` se posent au proxy, en remplaçant l'en-tête de Silene (INSTALL) ; HSTS ne dépend plus de `SILENE_ENV=production` ; sans adresse déclarée, un `Host` arbitraire reste accepté (poste local), mais n'entre plus dans aucun lien (socket d'écoute à la place) ;
  - l'état « prêt localement, publication externe non validée » / « vérifiée » vient du dernier rapport (`SILENE_HOME/data/network_check.json`), valable pour l'adresse déclarée seulement ; la vérification reconnaît ce Silene par un jeton signé (clé CSRF dérivée, 60 s) auquel seul il répond par ce qu'il a vu (schéma, pair de confiance) ;
  - la sauvegarde avant migration suit le format de I-10 (`.silene-backup`, manifeste, sommes SHA-256, `contains_secrets: false`, 7 automatiques gardées) sans attendre L6 : pas de commande de sauvegarde manuelle, pas d'export, pas de restauration sur une installation vierge ni de révisions de configuration (I-11) ; la configuration est sauvegardée expurgée et n'est réécrite à la restauration que si elle a changé depuis ; la règle de I-10 sur le miroir périmé est remplacée par I-19 : `silene update restore` (manuel) écrit `SILENE_HOME/data/restore_pending.json` (0600 : archive, dates de sauvegarde et de restauration) et annonce `"publication": "suspended_at_next_start"` ; au démarrage suivant, dans le lifespan, avant l'ordonnanceur et toute requête, une publication servante est suspendue (`restored_from_backup: <archive>`) puis le marqueur supprimé ; si la suspension échoue, Silene refuse de démarrer et garde le marqueur ; `--rollback`, que passe `update apply` pour sa propre sauvegarde, n'écrit rien (`"unchanged"`), pas plus que la restauration interne d'une migration échouée ; `install.sh --rollback` restaure sans `--rollback` (publication suspendue) ;
  - la place requise est estimée à deux fois les bases et la configuration, plus la plus grosse base, plus 16 Mio (`update_insufficient_space`, rien n'est écrit) ;
  - « au premier démarrage » (I-12) s'applique à `silene run` et `silene start` (unité systemd, image OCI dont la commande devient `silene run`, manifeste k8s) ; le lanceur de bureau (`app/desktop.py`) et `scripts/docker-e2e.sh` (qui lance uvicorn) migrent encore sans sauvegarde : à reprendre en L7-c/L7-d ; TST-19 depuis la release précédente reste à L7-c ;
  - contrat avec `install.sh --upgrade` (L7-a) : `silene update apply --install-root --new --home --service --user --group --health-url [--health-timeout]`, lancé en root, une ligne JSON, codes 0 (à jour), 1 (migration échouée, données restaurées, version précédente en service), 2 (nouvelle version muette, retour arrière fait), 3 (retour arrière échoué ou version précédente muette : intervention humaine), 4 (refus, rien n'a changé) ; les étapes sur les données tournent en `silene` par l'interpréteur de la nouvelle version (`python -I -B -m app.cli`) ; `install.sh` ne passe la main qu'à une version dont `silene update capabilities --json` (lancé en root, hors ligne, sans lire de données) annonce le contrat `silene-update` version 1 avec la commande `apply`, au lieu de chercher `def cmd_update_apply` dans `app/cli.py` ; toute autre réponse prend le chemin hors ligne ; ShellCheck est épinglé en CI (`shellcheck-py==0.11.0.1`), la version de la distribution signalant SC2015 que la version épinglée ne signale pas (la ligne en cause est réécrite en `if`).
- Écarts L7-c :
  - chaîne unique `release.yml` : tag `v*.*.*` poussé, `workflow_dispatch` (`dry_run` coché par défaut) et pull requests touchant la chaîne (essai à blanc) ; `publish` n'est vrai que pour un tag poussé, ou un lancement manuel sur ce tag avec `dry_run` décoché (relance d'une release échouée) ; seuls `publish-image` et `github-release` exigent `publish`, un tag `v` et le propriétaire `maribakulj`, et seuls ils ont des droits d'écriture ; pas d'environnement GitHub protégé (`environment: release` avec relecteurs) ni de release en brouillon : à arbitrer ;
  - portes : `ci.yml` entier, rendu appelable (`workflow_call`, entrée `skip-docker-e2e`), avec sa matrice de moteurs réels, et `server-archive.yml` entier, appelable aussi ; leurs groupes de concurrence nomment le workflow appelant (sinon l'appel annulait le CI de la même PR) ; coût : sur une PR de la chaîne, tests et suites réelles tournent deux fois ;
  - image : `linux/amd64` et `linux/arm64` construites nativement (`ubuntu-24.04-arm`, jamais QEMU : l'émulation est lente et n'exécuterait pas réellement le test de fumée) par un BuildKit épinglé par digest, en archives OCI sans attestations BuildKit ; fusion par digest en local (`oci_merge.py`, blobs copiés et vérifiés) puis `skopeo copy --all --preserve-digests` : rien n'est poussé avant les portes (pas de « push-by-digest » puis `imagetools`), l'index poussé sur ghcr.io est celui vérifié dans un registre jetable, refusé si son digest diffère ; étiquette sans `v` (`2.0.0`), `latest` pour une version finale seulement ; `python:3.12-slim` n'est pas épinglé par digest (reproductibilité partielle, horodatages bornés à `SOURCE_DATE_EPOCH`) ; skopeo est celui du runner (1.13.3 sur Ubuntu 24.04), non épinglé ;
  - SBOM CycloneDX par syft 1.57.2 (image par plateforme, archive dépaquetée) ; `SHA256SUMS` sur archives, SBOM, roue, sdist et installateurs, vérifié (`bundle.py`) ; signatures cosign 3.1.6 sans clé (image récursive, `SHA256SUMS` et chaque archive en bundles Sigstore `*.sigstore.json`, pas de `.sig`/`.pem` séparés), SBOM attachés à l'image par `cosign attest`, provenance par `actions/attest-build-provenance` v4.2.2 (image poussée au registre, chaque fichier de `SHA256SUMS`, sans enregistrement de stockage) ;
  - TST-19 : la release précédente est le plus récent tag final `vX.Y.Z` antérieur (le plus récent tout court hors tag) ; image précédente non téléchargeable → construite depuis son tag, avec avertissement ; archive serveur absente des assets → saut annoncé ; tag sans release GitHub → échec. Aucun tag n'existe : TST-19 est sauté avec un avertissement `TST-19 skipped` (plan, docker-e2e, archive-upgrade), jamais en silence ;
  - `docker-e2e.sh` lance l'image courante par `silene run` et vérifie la sauvegarde avant migration (une seule nouvelle `auto-*.silene-backup`, `verify()`, `reason: pre-update`, schéma précédent ; aucune sans changement de schéma) ; dans `ci.yml`, `PREVIOUS_REF=origin/main` précède encore le renommage : le chemin n'y sera exercé qu'une fois `main` à jour ; il l'a été localement depuis `a7ef33f` (schéma d'état 13 → 16), par `PREVIOUS_REF` et par `PREVIOUS_IMAGE` ;
  - correction : le manifeste de sauvegarde notait le schéma de la base d'état à `0` (`user_version`) ; il note désormais le maximum de `schema_version` ;
  - étapes de signature Windows (`signtool`, PFX) et macOS (trousseau temporaire, profil notarytool, `briefcase package --identity`) présentes, actives seulement sur un tag publiant dont les secrets existent, jamais exécutées ; une clé Windows en HSM (règle de 2023) demandera SignPath ou Trusted Signing à la place de `signtool` ; les installateurs de bureau sont des portes de la release (construits, pas encore testés : L7-d) ;
  - vérifié localement : actionlint, ShellCheck, `make release-dry-run --e2e` (amd64 : image, archive, SBOM, index poussé dans un registre jetable et relu, bundle vérifié, docker-e2e) ; seule la CI peut vérifier arm64, l'index multi-architecture réel, les jobs appelés, la mise à jour d'archive depuis une release, le bureau, et (sur tag) cosign, attestations et publication ;
  - **BLOQUÉ (humain)** : pousser le premier tag de release ; rendre public le paquet GHCR après la première publication si besoin ; certificats Windows et macOS (secrets de `docs/signing.md`) et choix du service de signature Windows ; arbitrages ci-dessus (environnement protégé, brouillon, relance manuelle publiante).
- Écarts L7-d :
  - causes des échecs CI de la PR #43 : avec Briefcase 0.4.8, le format de sortie est `app` (`windows MSI` est refusé : `Invalid format 'MSI'`) et le MSI ou le `.pkg` est un format d'empaquetage (`briefcase package windows app -p msi`, `briefcase package macOS app -p pkg` ; sans `-p pkg`, macOS produisait un `.dmg`, chemin signé compris) ; l'application `silene` exige un paquet source `silene` : un paquet mince `packaging/desktop/silene` (hors de la roue) passe la main à `app.desktop:main` ; `-p` n'appartient qu'à `package` (`create linux -p AppImage` était invalide) ; licence au format PEP 639 (`license = "Apache-2.0"`, `license-files = ["LICENSE"]`) et `authors` au lieu de `author` ;
  - pas de paquet de bureau Linux : Briefcase 0.4.8 déclare l'AppImage peu fiable, son modèle AppImage ne se génère pas ici (`host_arch` absent du contexte) et sa base manylinux (AlmaLinux) n'a ni les noms de paquets Debian ni WebKitGTK 4.1 que la configuration demandait ; la matrice, les sections `linux` de `[tool.briefcase]` et l'AppImage de l'ensemble de release sont retirées ; Linux reste servi par l'archive serveur et l'image OCI. D-6 et I-24 citent encore l'AppImage (« Linux poste », « existant ») : à arbitrer (amender D-6, ou un format Linux de bureau à décider) → tranché par I-26 : D-6 amendée, le poste Linux passe par l'archive serveur en mode utilisateur, documentée et testée (appliqué en L7-e, partie 2) ;
  - MSI par utilisateur (`system_installer = false`, `msiexec /i … /qn ALLUSERS=2 MSIINSTALLPERUSER=1`) : sans élévation, sous `%LOCALAPPDATA%\Programs\Silene Contributors\Silene`, comme les données (`%APPDATA%\Silene`) ; `.pkg` arm64 seulement (`universal_build = false`), installé dans `/Applications` (`sudo installer -target /`) ;
  - test d'installation sur le runner qui a construit, arbre de construction déplacé (`scripts/desktop/`) : installation, fichiers vérifiés, `--selfcheck` de l'application installée avec un `PATH` où ne se résout aucun `python`, `python3`, `py` ni `pip` et sans variable `PYTHON*` (exige `"fts5": true`), lancement `--headless` (ou `SILENE_DESKTOP_HEADLESS=1`, lu par `app/env.py` : ni fenêtre, ni dialogue, ni lien à usage unique) sur `127.0.0.1:8765`, sonde curl (page de connexion, connexion par la clé lue dans son fichier, formulaire de l'assistant, `/v1/livez`), arrêt, désinstallation (données de l'utilisateur gardées) ; « runner vierge » = même runner, après la construction, comme le demande le plan, pas un second runner ; l'arrêt est gracieux sous macOS (SIGTERM, code 143 car uvicorn relance le signal, « Application shutdown complete » vérifié) et forcé sous Windows (`Stop-Process`, pas de SIGTERM pour une application fenêtrée) ;
  - le lanceur de bureau sauvegarde avant de migrer au démarrage (I-12, comme `silene run`) : migration échouée → sauvegarde restaurée et démarrage refusé avec la raison (dialogue, ou stderr sans fenêtre) ; instance déjà lancée → refus ; le serveur reste `app.main:app` avec son lifespan, donc le marqueur de restauration (I-19) suspend la publication avant la première requête (testé en vrai par le module d'entrée du paquet) ; un lifespan refusé n'ouvre plus de fenêtre sur une adresse morte ; `proxy_headers=False` comme `silene run` ; `--port` explicite refusé s'il est occupé ;
  - runners épinglés (I-24) : `windows-2025`, `macos-15`, et `ubuntu-24.04` aussi dans `ci.yml`, porte appelée par `release.yml` ; un test interdit `*-latest` dans `release.yml`, `ci.yml`, `server-archive.yml` et `desktop-package.yml` ; `desktop-package.yml` tourne sur les PR qui touchent le bureau, et le filtre `paths` de `release.yml` couvre `app/desktop.py`, `packaging/desktop/`, `scripts/desktop/` et `desktop-package.yml` ; procédure d'essai à blanc avant le tag dans INSTALL ;
  - artefacts `silene-<v>-preview-windows-x64.msi` et `silene-<v>-preview-macos-arm64.pkg`, exigés par `bundle` ; journaux du test téléversés à part (`install-test-logs-<OS>`, hors du motif `desktop-*` de l'ensemble) ; les étapes de signature de L7-c restent dans `desktop`, inchangées hormis `-p pkg`, toujours conditionnées à leurs secrets : leur sortie vers `sign-windows`/`sign-macos` (I-25) est une étape ultérieure, et le test d'installation ne tourne pas encore sur un installateur signé ; le chemin signé macOS n'a jamais tourné (`--installer-identity` peut manquer) ;
  - vérifié localement : pytest (`test_v1_l7d_desktop.py`, dont un lancement réel `python -m silene --headless`), actionlint, ShellCheck, analyse syntaxique et PSScriptAnalyzer du script PowerShell, script macOS rejoué sous Linux avec des substituts (`installer`, `pkgutil`, `sudo`, chemin d'application) ; avec la même configuration, Briefcase 0.4.8 construit sous Linux un paquet `linux system` (non livré) dont l'exécutable compilé, lancé avec un `PATH` sans Python, réussit `--selfcheck` (FTS5), sert en `--headless`, passe `probe.sh` et s'arrête proprement ; seule la CI peut vérifier la construction Windows et macOS, `msiexec`, `installer`, le SQLite et FTS5 des interpréteurs embarqués, le lancement réel des exécutables Briefcase et la désinstallation. SmartScreen et Gatekeeper ne sont pas reproduits en CI (fichiers construits sur place, sans attribut de quarantaine) ;
  - à arbitrer : `[project].license` déclare MIT alors que `LICENSE` est Apache 2.0 ; les installateurs déclarent Apache-2.0 (le fichier qu'ils affichent), la roue reste inchangée → tranché par I-27 (`LICENSE` fait foi, tout s'aligne sur Apache-2.0 ; appliqué en L7-e, partie 2).
- Écarts L7-e (partie 1 : I-20 à I-23 et I-25, dans l'ordre de I-30 ; I-26 à I-29 restent à la partie 2) :
  - `desktop` ne lit plus aucun secret et ne signe rien, sur aucun run : il construit et teste toujours les installateurs non signés et expose l'`artifact-id` du MSI (sortie de matrice nommée par plateforme, la valeur vide de l'autre jambe n'écrase pas) ; plus de `SIGN_*`, de trousseau ni d'étape Authenticode à PFX ; un test interdit les mots de l'ancienne étape Windows dans les workflows, `scripts/release/`, docs/signing.md, INSTALL et README ;
  - `publish` remplace `publish-image` et `github-release` (union des permissions) ; `environment: release` est porté par `publish`, `sign-windows` et `sign-macos` seulement ; aucun autre job ne lit de secret, `publish` ne lit que `GITHUB_TOKEN` ; un job `gates` ne réussit que si toutes les portes ont réussi, et les jobs de signature et `publish` partent de lui (un échec de porte ne peut passer pour un saut) ; `publish` porte `!cancelled()` et exige le succès de `gates`, et celui des jobs de signature et de leurs tests d'installation quand `plan` a activé la plateforme ;
  - contrôle de l'environnement par `plan` (`scripts/release/check-environment.sh`, `GET /repos/…/environments/release` par `gh api`) sur un run publiant du propriétaire `maribakulj` seulement : échec si l'environnement manque (HTTP 404), sans règle `required_reviewers` avec au moins un relecteur, ou sans politique `custom_branch_policies` (« protected branches » est refusé) ; la liste des règles de tags (`v*` seulement) n'est pas lue (deuxième appel d'API) : GitHub l'applique de toute façon au moment du job. Testé sur des réponses JSON au format documenté par GitHub (`tests/fixtures/github/`), pas enregistrées sur le dépôt réel (l'environnement n'existe pas, et l'API n'est pas joignable depuis la boucle) ;
  - « à confirmer » tranchés pour la sûreté : `plan` reçoit `actions: read` (la documentation dit « read access » ; la permission ne coûte rien et évite un échec au premier tag) ; une erreur d'API autre que 404 fait échouer `plan` en nommant cette permission ;
  - brouillon transitoire (I-21) par `scripts/release/github-release.sh` (`gh api` seulement, plus de `softprops/action-gh-release`) : `preflight` (release publiée pour le tag → échec, avant tout push), `draft` (brouillons laissés supprimés, création `draft: true`, téléversement vers `uploads.github.com`), `verify` (fichiers téléchargés par l'identifiant de la release dans un répertoire vide, liste et octets identiques à `release/`, chaque bundle Sigstore vérifié avec l'identité épinglée sur le tag, `sha256sum --strict -c`), `publish` ; la publication passe par `PATCH /releases/<id>` (`draft=false`, `prerelease`, `make_latest` vrai pour une version finale seulement) plutôt que `gh release edit <tag>` : même effet, mais sur l'identifiant exact de la release vérifiée ;
  - relance (I-20) : plus d'entrée `dry_run`, `plan.sh` ne lit plus `DRY_RUN` ; `publish` et les jobs de signature exigent `github.event_name == 'push'` ; `scripts/release/registry-state.sh` lit le manifeste brut de `<image>:<v>` (`skopeo inspect --raw`, SHA-256) : absent → poussé, même digest → non repoussé, autre digest → échec ; « manifest unknown », « name unknown » et « not found » valent absence, toute autre erreur est une erreur ; `latest` est reposé sur le même contenu pour une version finale ; la signature cosign et les attestations sont refaites à la relance (entrées en double dans Rekor, sans effet sur le contenu) ;
  - TST-19 strict (I-23) : la release précédente est la plus récente release finale **publiée** du dépôt de référence (API des releases), plus un tag git : un tag abandonné (I-20) n'a pas de release et ne bloque pas la suivante ; saut seulement sans aucune release finale antérieure (« first release ») ; `docker-e2e.sh` tire l'image en trois tentatives (15 s puis 30 s d'attente) avant d'échouer en nommant les causes, et avec `PREVIOUS_IDENTITY` la vérifie par `cosign verify` sur son digest de registre avant de lancer ce digest ; `previous-archive.sh` vérifie `SHA256SUMS` par `cosign verify-blob` avant `sha256sum` ; `fetch-depth: 0` et `PREVIOUS_REF` disparaissent de `release.yml` ;
  - signature Windows (I-25) : `sign-windows` sur `ubuntu-24.04`, action SignPath v3.2 épinglée par SHA (`a2c5b60…`), entrées `api-token` (secret d'environnement), `organization-id`, `project-slug`, `signing-policy-slug` (variables), `github-artifact-id`, `wait-for-completion: true`, attente portée à 3600 s (une politique de release SignPath peut demander une approbation humaine), `output-artifact-directory` ; pas d'`artifact-configuration-slug` (configuration par défaut du projet) ; permissions `contents: read` et `actions: read` (exigées par SignPath pour lire le job et l'artefact) ; contrôle sur Ubuntu limité à la présence d'une signature Authenticode (`osslsigncode extract-signature`, certificats affichés), la validité étant vérifiée contre le magasin de Windows (`Get-AuthenticodeSignature` `Valid` et horodatée) dans `install-test-windows-signed`, avant le test d'installation ; la copie de référence de la configuration d'artefact (`scripts/release/signpath-artifact-configuration.xml` : ZIP de l'artefact, MSI, tous ses `.exe`, puis le MSI) suit la syntaxe documentée par SignPath mais les chemins internes du MSI restent à vérifier sur la première analyse de SignPath ;
  - signature macOS (I-25) : « Briefcase peut-il empaqueter une application déjà construite » n'est pas confirmé (l'arbre de construction transmis en artefact perdrait liens et droits, et la signature réécrit le paquet) : `sign-macos` reconstruit donc l'application depuis le même commit et les mêmes épinglages, avant de lire tout secret, puis empaquette avec `--identity` et `--installer-identity` (sans lui, Briefcase 0.4.8 demande l'identité d'installateur, impossible en `--no-input` : nouveau secret `APPLE_INSTALLER_IDENTITY`), notarise, et vérifie `pkgutil --check-signature`, `xcrun stapler validate`, `spctl --assess --type install` ; `install-test-macos-signed` refait ces contrôles et le test d'installation sur un runner vierge, sans secret ;
  - `plan` fige l'activation (`sign_windows`, `sign_macos`) pour tout le run, à partir des variables, et échoue si les trois variables SignPath ne sont pas posées ensemble ou si `MACOS_SIGNING` vaut autre chose que vide ou `developer-id` ; les `if:` des jobs de signature exigent à la fois cette sortie et leur variable ; les installateurs signés gardent leur nom `…-preview-…` (le changement de nom quand ils deviennent le parcours normal reste à décider, D-6) ; `publish` les remplace sous le même nom, recalcule puis vérifie `SHA256SUMS` avant attestations et signatures, et les notes de release disent pour chaque installateur s'il est signé ;
  - vérifié localement : pytest (dont les scripts contre des substituts de `gh`, `cosign`, `skopeo`, `docker` et `sleep`), actionlint 1.7.12 (avec ShellCheck 0.11.0 et 0.9.0), ShellCheck 0.11.0 et 0.9.0 sur tous les scripts, `make release-dry-run` avec `--e2e --no-registry` (image amd64, archive, SBOM, bundle vérifié, docker-e2e avec la nouvelle étape 0 sautée faute d'image précédente ; l'étape 5 avec registre jetable a échoué sur une limite de débit de Docker Hub (429), sans lien avec ce lot) ; vérifié seulement de façon statique : `sign-windows`, `sign-macos`, leurs tests d'installation signés, `publish`, le contrôle de l'environnement et la lecture des releases de référence (aucun compte, aucun environnement, aucun tag) ; seul un run CI peut vérifier la sortie de matrice `windows-artifact-id`, la lecture de l'environnement avec `actions: read`, `osslsigncode` sur un MSI, et seul un tag réel le brouillon, le téléversement par `gh api` vers `uploads.github.com`, la réponse de GHCR pour un paquet encore inexistant (`registry-state.sh` doit y lire une absence), les approbations et l'identité Fulcio inchangée par l'environnement ;
  - **BLOQUÉ (humain)** : créer l'environnement `release` (relecteur requis, tags `v*` seulement) ; activer les releases immuables ; candidature SignPath Foundation puis projet, `SIGNPATH_API_TOKEN` dans l'environnement et les trois variables ; compte Apple Developer, secrets `APPLE_*` (dont `APPLE_INSTALLER_IDENTITY`) dans l'environnement et `MACOS_SIGNING=developer-id` ; aucun secret de signature au niveau du dépôt ; aucun tag avant la fusion de L7-e ; rendre public le paquet GHCR après la première publication (condition de la deuxième, TST-19).
- Écarts L7-e (partie 2 : I-26 à I-29) :
  - poste Linux (I-26) : nouveau `scripts/server-archive/test-user-mode.sh`, une étape du job `containers` de `server-archive.yml` (porte de la release) sur les quatre conteneurs et les deux architectures déclarés : un compte ordinaire extrait l'archive dans son répertoire, `bin/silene selfcheck --json` avec un `PATH` sans Python (`"fts5": true`), `bin/silene start --no-browser --port 8765`, `probe.sh` avec la clé lue dans le fichier que nomme `start`, arrêt par Ctrl+C (SIGINT, « Application shutdown complete »), puis rien de changé sous `/etc`, `/opt` ni `/var/lib` (listes comparées avec `comm`, Rocky 9 n'a pas `diff`) ni dans l'archive extraite (`MANIFEST.sha256`, aucun fichier ajouté), suppression des deux répertoires ; le conteneur a le réseau, seulement pour que root installe curl (absent d'Ubuntu et de Debian) avant de créer le compte : Silene ne télécharge rien, l'installation hors ligne reste testée à l'étape précédente ;
  - écart trouvé par le test et corrigé : sans `/etc/silene/silene.env`, `SILENE_HOME` valait le répertoire courant (`.`) ; `selfcheck` posait `silene.lock` dans l'archive extraite et les données suivaient le répertoire d'où l'on lançait. `bin/silene` prend désormais `${XDG_DATA_HOME:-~/.local/share}/silene` (le répertoire de `silene-desktop` sous Linux) quand ni `SILENE_HOME` ni le fichier du service n'est là ; sans `HOME` (`env -i` d'`install.sh`), rien ne change. Rien dans `app/` ;
  - le serveur de `silene start` garde `Secure` (I-28 ne le concerne pas) : `probe.sh` exige donc `Secure` hors `--desktop`, et envoie le cookie de session par un fichier d'en-tête privé plutôt que par la jarre (curl 7.76 de Rocky 9 et les versions récentes diffèrent sur un cookie `Secure` en `http://127.0.0.1`) ;
  - licence (I-27) : `[project]` déclare `license = "Apache-2.0"` et `license-files = ["LICENSE"]`, `[build-system]` exige `setuptools>=77` ; `scripts/check-lockfiles.sh` (Python 3.11, pip-tools) passe sans changer les fichiers de verrouillage (setuptools n'y figure pas : il ne sert qu'à construire) ; label OCI `Apache-2.0` ; le `Dockerfile` copie `LICENSE` dans l'étape de construction (la roue le déclare) et dans l'image (`/usr/share/doc/silene/LICENSE`), vérifié par `docker-e2e.sh` avec le `License-Expression` du paquet installé ; l'archive serveur porte `LICENSE` à sa racine (dans `MANIFEST.sha256`) : « existant » ne valait que pour `dist-info/licenses/` ; le job `wheel` vérifie `License-Expression: Apache-2.0`, `License-File: LICENSE`, l'absence de champ `License:` et le fichier dans la roue ; CONTRIBUTING, le site (dont sa carte Linux qui promettait une AppImage), README ; l'audit daté n'est pas réécrit ; confirmation du mainteneur toujours attendue, non bloquante ;
  - cookie du bureau (I-28) : `session_cookie_secure(request, config)` dans `app/auth/session_cookie.py`, appelée partout où le cookie de session est posé ou effacé (`delete_cookie` reprend `HttpOnly`, `SameSite` et `Secure`) ; le drapeau est `Container._desktop_loopback_bind`, posé par `mark_desktop_launcher` (appelé par `app.desktop` seul, après la migration et avant uvicorn, en fenêtre comme en `--headless`), qui refuse lui aussi un hôte hors boucle locale ; la condition 2 est vérifiée deux fois : l'hôte d'écoute du drapeau, et l'adresse locale de la requête (`scope["server"]`) ; `admin_cookie_secure: false` garde son sens ; `launch` lève `ValueError` pour un hôte qui n'est pas un littéral de boucle locale (`localhost` compris) ; le journal note l'exception au démarrage ; `conftest.py` remet le drapeau à zéro entre les tests ;
  - `--webview-check` : `webview.start(func)` lit par `evaluate_js` le chemin de la page, `document.readyState` et la présence de `form[action="/admin/ui/setup/start"]`, au plus 120 s ; succès sur `/admin/ui/setup` avec le formulaire, échec immédiat sur `/admin/login` chargée (cookie refusé) ; la ligne JSON va sur `sys.__stdout__` et dans `launcher.log` (la version Windows fenêtrée n'a pas de console : le test PowerShell la lit dans le journal), le chemin `/admin/setup-otp/…` est masqué ; refusé avec `--headless` ou `SILENE_DESKTOP_HEADLESS=1` ; il tourne dans les tests d'installation (`install-test-macos.sh`, `install-test-windows.ps1`) après la sonde sans fenêtre et avant la désinstallation, donc aussi dans les tests d'installation signés de `sign-*` ; pas d'étape de workflow séparée : l'étape d'installation est la porte ;
  - sans affichage (I-29) : le serveur fenêtré est un `uvicorn.Server` dans un fil, arrêté par `should_exit` ; `Container.release_store()` ferme le miroir et libère le verrou d'instance (le processus le libérerait de toute façon en sortant) ; `osascript` passe par `Popen` : démarré vaut montré, un délai de 10 s dépassé laisse le dialogue à l'écran au lieu de le tuer ; un `osascript` qui sort en erreur comptait encore comme montré (« dès que le processus a démarré ») : révisé par la revue de L7, un `osascript` qui échoue dans les 3 s ne compte plus comme montré (voir *Écarts revue L7*) ; un `MessageBoxW` qui rend 0 est un échec ;
  - vérifié localement : pytest (dont un lancement réel `python -m silene` sans affichage qui rend 3, un `--webview-check` sur un vrai uvicorn avec une fausse fenêtre qui suit le lien par httpx, cookie `Secure` par défaut, et `probe.sh --desktop` contre le lanceur `--headless` réel), actionlint, ShellCheck 0.11.0 et 0.9.0 ; archive x86_64 construite (`build.sh`) et `test-user-mode.sh` réussi dans les quatre conteneurs (Ubuntu 22.04 et 24.04, Debian 12, Rocky 9), `test-install.sh` toujours vert sur Debian 12 ; roue et sdist construites (`python -m build`) et passées au contrôle du job `wheel` ; seule la CI peut vérifier aarch64, la vraie fenêtre (WKWebView sur `macos-15`, WebView2 sur `windows-2025`, dont l'ouverture d'une fenêtre depuis l'étape du runner), le script PowerShell (pas de `pwsh` ici) et `docker-e2e.sh` sur l'image construite.
- Écarts revue L7 (revue indépendante du lot, 17 points, plus l'échec du `--webview-check` macOS de la PR #43) :
  - mise à jour assistée : `update apply` lit le résultat de `update migrate` strictement ; seuls les codes qui garantissent des données inchangées (`update_migration_failed`, qui a restauré sa sauvegarde, et les refus d'avant toute écriture : `update_schema_newer`, `update_insufficient_space`, `update_service_running`, `update_config_unreadable`, `configuration_error`) relancent la version précédente ; `migrate --json` annonce sa sauvegarde (`backup_taken`) avant la première étape, et un `migrate` tué, ou au résultat inconnu, après cette annonce est restauré par `apply` (`--rollback`, exemption I-19) ; sans annonce, le service reste arrêté (code 3). Le scénario du relecteur (`repro_apply.py`, `migrate` tué sans sortie) donne maintenant `rollback_failed`, code 3, sans redémarrage ;
  - unité systemd : `install.sh` ne pose plus l'unité de la nouvelle version avant `apply` ; `apply` la pose (`--unit-file`, `--unit-path`, renommage atomique, `daemon-reload`) une fois la migration réussie, et remet l'ancienne avant de relancer la version précédente. Trouvé en faisant tourner le test systemd : un démarrage refusé par systemd (`Type=exec`) faisait lever `systemctl` et sortir en « inattendu » (code 3) sans retour arrière ; il est désormais traité comme une version qui ne répond pas (`start_failed`, code 2). Contrat `silene-update` version 2 (CLI et `install.sh`) ;
  - contrôle de santé : littéraux IPv6 entre crochets, écoute joker sondée par la boucle locale, `Host` = l'hôte public déclaré (lu dans le YAML brut : `public_base_url`, sinon le premier nom de `allowed_hosts`) hors boucle locale, toute exception vaut « pas encore sain » ;
  - `update migrate` et `update restore` ne valident plus toute la configuration (`Layout.current()` lit `storage.sqlite_path` dans le YAML brut, défaut sinon) : un bloc `proxy:` resté ne les fait plus échouer ; YAML illisible ou non mapping → `update_config_unreadable` en JSON, code 4 ;
  - restauration manuelle : le marqueur `restore_pending.json` est écrit avant tout fichier ; s'il ne peut l'être, rien n'est restauré (code 4, au lieu de 3 : rien n'a changé) ; une erreur de placement (`OSError`) est rapportée comme `update_restore_failed` (code 3), plus de trace d'appel ;
  - `install.sh --rollback` : la mise à jour la plus récente entre les deux versions décide seule (rapport ou copie, le plus récent) ; un rapport plus récent sans sauvegarde ne remet rien, jamais une copie plus ancienne (le cas de `rb/sim.sh` du relecteur, rejoué sur la nouvelle fonction : `none`) ; une copie brute remise est marquée par `silene update mark-restored` de la version précédente, en `silene`, après `restore_data` (qui déplace le répertoire de données, marqueur compris) ; échec du marquage → arrêt avant la bascule, service arrêté ; une version précédente sans la commande est nommée dans le plan (« NOT suspended ») ; l'exemption reste pour la restauration automatique du chemin hors ligne ;
  - `install.sh` lit le code de sortie d'`apply` avec le `status` du rapport : toute autre paire (Python mort en 1 sans rapport, 137, le 2 d'argparse) est un état inconnu, jamais « données restaurées » ; `verify_payload` avant la sonde de contrat (qui exécute le `silene` de l'archive en root) ; `prune_backups` supprime en `silene` ; `main` n'est appelé que si le script est exécuté (les tests le sourcent) ;
  - réseau : `Via` est un en-tête de relais (Apache `mod_proxy`, Varnish) ; toutes les lignes `X-Forwarded-For` sont lues, dans l'ordre, de droite à gauche ;
  - lanceur sans fenêtre : `uvicorn.Server(config).run()`, `not server.started` → code 1 (le 3 d'uvicorn entrait en collision avec `EXIT_NO_DISPLAY`) ;
  - dialogue macOS : script AppleScript sur l'entrée standard (`osascript -`, le lien n'est plus dans `ps`), chaînes AppleScript entre guillemets doubles (l'ancien `shlex.quote` produisait des guillemets simples, une erreur de syntaxe AppleScript) ; toujours en cours après 3 s, ou sorti en 0 → montré ; sorti en erreur avant → **non montré**, donc arrêt I-29. C'est une lecture étroite de « dès que le processus a démarré » (I-29) : un `osascript` qui échoue aussitôt n'a rien montré ; à confirmer par le mainteneur ;
  - `--webview-check` macOS (PR #43, tête 5aa9c71 : `no setup wizard within 120 s` ; `launcher.log` montre l'OTP 303, l'assistant 200 et sa feuille de style, puis rien) : d'après le source de pywebview 6.2.1, `Window.evaluate_js` attend l'événement `_pywebviewready` 20 s puis lève `WebViewException`, et cet événement n'est posé qu'une fois revenue l'injection de l'API JS (`run_js` par `AppHelper.callAfter` sur Cocoa, depuis `webView_didFinishNavigation_`) ; une boucle qui finit à 120 s sans verdict veut dire que chaque appel a levé ou rendu `None`, très probablement faute de `_pywebviewready`. Sans runner macOS ici, la cause n'est pas prouvée et rien dans notre code n'est en cause de façon démontrée. Fait : chaque appel est borné (15 s, dans un fil), la ligne JSON porte la dernière erreur de chaque méthode (type et message courts, lien masqué) et l'état des événements de la fenêtre ; repli sur `run_js` (même lecture du DOM, sans le pont pywebview) ; preuve côté serveur ajoutée (`RequestTrail` : OTP 303, `/admin/ui/setup` 200 avec le cookie de session, puis la feuille de style, depuis la boucle locale ; `server_round_trip`), rapportée mais **qui ne décide pas** : le formulaire vu dans la fenêtre reste la seule condition de succès (I-28). Rendre la vérification du DOM facultative serait un écart à I-28 : non fait, à arbitrer si la CI macOS échoue encore avec ces diagnostics ;
  - chaîne de publication : `latest` (image et release GitHub) suit la plus haute version finale publiée (`github-release.sh latest`, même règle pour les deux), plus la dernière publiée ; toutes les vérifications Sigstore (workflow, `github-release.sh verify`, `previous-archive.sh`, `docker-e2e.sh`, INSTALL) épinglent `--certificate-github-workflow-trigger push` ; toutes les actions de `release.yml` épinglées par commit (version en commentaire), premières parties comprises ; Briefcase et ses dépendances installés par empreinte (`scripts/desktop/briefcase-requirements.txt`, généré par `uv pip compile --universal --generate-hashes` ; `--only-binary=:all:`, roues vérifiées pour macOS arm64 et Windows x64), sdist proxy-tools par empreinte sans isolation de construction (setuptools épinglé), dans `desktop`, `sign-macos` et `desktop-package.yml`. Restent sans empreinte, hors du périmètre de la revue : `pip install --upgrade pip` et `build==1.6.1` du job `wheel` (dont la construction isolée tire son backend), et les dépendances que Briefcase installe dans l'application ;
  - exemple Kubernetes : `ghcr.io/maribakulj/silene:2.0.0` (la version de ce dépôt, testée contre `pyproject.toml`), plus `mini-GLAM-API:latest` ;
  - point 1 (la porte de publication dépend de qui peut créer un tag `v*`) : rien à corriger dans le code (la règle de l'environnement admet tout tag `v*`, l'approbation porte sur le run) ; documenté dans docs/signing.md ;
  - tests : `tests/security/test_v1_l7_review_update.py`, `test_v1_l7_review_install_sh.py` (`install.sh` sourcé, étapes privilégiées remplacées : choix du retour arrière, marqueur réel écrit par la CLI, lecture code/statut, URL de santé, ordre de l'unité, vérification avant sonde, élagage en `silene`), `test_v1_l7_review_release.py`, ajouts aux tests L7-b (réseau, mise à jour) et L7-d/L7-e (bureau) ; les nouveaux tests échouent (ou restent bloqués) sur 5aa9c71, fichiers de test copiés sur l'arbre de HEAD. `test-systemd.sh` oublie la dernière migration d'état avant chaque mise à jour assistée (la migration 16, idempotente, est rejouée) et, par un drop-in `ExecStartPre` qui refuse B, fait tourner pour de vrai la sauvegarde `.silene-backup`, l'échec de démarrage, la restauration et le retour de l'unité de A ; puis la mise à jour réussie avec sauvegarde, le retour arrière par `update restore` (marqueur consommé au démarrage de A), et le retour arrière depuis une copie marquée par `mark-restored` ;
  - vérifié localement : ruff, ruff format, mypy, pytest (2332 réussis), actionlint, ShellCheck 0.11.0 et 0.9.0 ; deux archives x86_64 construites (`build.sh`, `2.0.0` et `2.0.0+ci2`), `test-install.sh` vert sur Ubuntu 24.04 et Rocky 9 sans réseau, et `test-systemd.sh` vert sous un systemd 255 réel (conteneur Ubuntu 24.04 privilégié, systemd en PID 1) ; seule la CI peut vérifier aarch64, le runner GitHub, les installations par empreinte sur macOS et Windows, la vraie fenêtre macOS et Windows ; seul un tag réel, le déclencheur `push` porté par les certificats Fulcio et `latest` ;
  - **BLOQUÉ (humain)** : un ruleset de tags sur `refs/tags/v*` (création, mise à jour et suppression réservées au mainteneur, liste de contournement réduite à lui) ; la protection de `main` (pull request, vérifications CI requises, ni force push ni suppression).

**Bilan L7.** Suite complète verte (ruff, format, mypy, pytest : 2333 réussis, 109 sautés, couverture 91,93 %) ; actionlint ; ShellCheck 0.11.0 et 0.9.0 (celui des runners) sur tous les scripts du lot. Aucun adaptateur ni requête touché : pas de suite réelle locale, mais la chaîne de publication rejoue `ci.yml` entier (Elasticsearch 7.17 et 8.15, OpenSearch 1.3 et 2.19, Solr 9.11 et 10.1, Omeka S 4.1.1 et 4.2.1). Décisions I-16 à I-30 arbitrées par des agents d'analyse distincts et appliquées ; D-6 amendée par I-26. Critères d'acceptation :
- archive serveur x86_64 et aarch64 (construction native) installée hors ligne sur Ubuntu 22.04 et 24.04, Debian 12 et Rocky 9, et en mode utilisateur sans root ni Python (I-26) ; installation, mise à jour assistée avec migration réelle, démarrage raté, restauration et retours arrière sous systemd réel sur les deux architectures ;
- mode serveur : assistant réseau (§4.2), contrôle `Host` sans contournement par la boucle locale (I-17), en-têtes relayés lus seulement depuis un proxy de confiance, HSTS seulement en https effectif (I-18) ; mise à jour assistée avec sauvegarde avant migration et retour arrière testé ; restauration qui suspend la publication au démarrage suivant (I-19) ;
- chaîne de publication : image OCI `linux/amd64` et `linux/arm64` (natives, assemblées par empreinte), SBOM CycloneDX, `SHA256SUMS`, provenance, cosign sans clé, brouillon vérifié fichier par fichier avant publication ; seul un tag poussé publie, après approbation de l'environnement `release` (I-20 à I-22) ; TST-19 strict (I-23) ; essai à blanc complet sur chaque PR qui touche la chaîne ;
- préversions de bureau MSI Windows x64 et `.pkg` macOS arm64 construites, installées sur runner vierge sans Python, `--selfcheck`, lancement, aller-retour de connexion réel dans WebView2 et WKWebView (I-28), désinstallation qui garde les données.

Défauts trouvés en route : les cibles Briefcase n'avaient jamais été valides (`windows MSI`, `linux -p AppImage`, pas de paquet `silene`) tant que le workflow ne tournait que sur tag ; `proxy-tools` (dépendance de pywebview) n'existe qu'en sdist, refusé par Briefcase (roue construite à part) ; ShellCheck 0.9.0 des runners signale SC2015 là où 0.11.0 se tait ; les manifestes de sauvegarde notaient le schéma 0 ; hors installation système, `bin/silene` écrivait ses données dans le dossier courant ; sur macOS, `evaluate_js` de pywebview passe par `eval`, que la CSP de Silene interdit (`unsafe-eval` refusé) : la vérification passe par `run_js`, et la CSP reste stricte.

Revue indépendante (Opus, plage `687c376..5aa9c71`) : 6 constats importants, 11 secondaires, tous traités (e563658, 08acc9e, 001bdd1) :
- importants : retour arrière d'`install.sh` qui restaurait une copie périmée et contournait I-19 ; `update apply` qui annonçait « données restaurées » après une migration tuée ; sonde de santé fausse pour une écoute non locale ou `::1` ; `update restore` et `update migrate` inutilisables avec une configuration invalide ; porte de publication dépendante de qui peut créer un tag `v*` (BLOQUÉ (humain), ci-dessous) ;
- secondaires : marqueur de restauration écrit après les fichiers ; code 3 d'uvicorn confondu avec `EXIT_NO_DISPLAY` ; `Via` et lignes `X-Forwarded-For` multiples ; unité systemd posée avant la migration ; code de l'archive exécuté en root avant vérification ; purge des sauvegardes en root ; lien à usage unique visible dans `ps` sur macOS ; installations non épinglées par empreinte à côté des secrets de signature (Briefcase, puis `build` du job `wheel`) ; image Kubernetes invalide ; `latest` qui suivait la dernière publication ; tests qui ne lisaient que des chaînes.

Écarts assumés : pas de paquet Linux de bureau en V1 (I-26 ; pas de démarrage en un clic sous Linux, à accepter avec la spec V1) ; dialogue macOS compté comme non affiché s'il échoue dans les 3 s (lecture de I-29 par son but, à confirmer) ; marqueur impossible à écrire : code 4 (rien n'est restauré) ; chemins signés (SignPath, Developer ID, notarisation), publication GHCR et brouillon de release vérifiés seulement de façon statique et par faux jusqu'au premier tag ; `cosign` réémis à chaque relance (entrées Rekor en double).

**BLOQUÉ (humain)** avant le premier tag : environnement `release` (relecteur obligatoire, tags `v*` seulement) et ses secrets ; ruleset de tags `refs/tags/v*` réservé au mainteneur et protection de `main` ; organisation, projet et politique SignPath ; certificats Apple (dont `APPLE_INSTALLER_IDENTITY`) ; releases immuables ; paquet GHCR public après la première publication (condition de TST-19 à la deuxième) ; confirmation de la licence Apache-2.0 (I-27).

PR [#43](https://github.com/maribakulj/mini-GLAM-API/pull/43) vers `main` : CI GitHub verte sur 001bdd1 (64 jobs réussis ; 6 sautés par construction : signature, publication et tests des installateurs signés, qui n'existent que sur tag approuvé, et le Docker de `ci.yml`, remplacé par celui de la chaîne sur l'image candidate) ; fusionnée le 2026-12-15 avec les PR #35 à #43, dans l'ordre.

## L8 — Recette

Contenu :
- panel de 10 utilisateurs ou plus ;
- corpus réel par profil, avec canaris et scénarios négatifs ;
- performance et charge (§15.1) ;
- audit de sécurité indépendant ;
- documentation FR/EN ;
- dossier de livraison du §18.

**Bloqué** sans ressources externes (panel, instances, auditeur).

État au départ (audit du code sur `dbb64b7`, L0-bis à L7 fusionnés) :
- **Performance (§15.1).** Le banc `python -m app.perf` (L3-f, I-14) charge 250 000 notices synthétiques dans le magasin, sert par `uvicorn` et mesure à froid et à chaud, mémoire comprise. Le job de nuit `perf-nightly.yml` ne l'appelle pas avec `--enforce` : un objectif manqué reste vert. Ses actions ne sont pas épinglées par empreinte. Le rapport enregistré vient d'un conteneur, 2 min de charge au lieu de 10.
- **Charge (§15.1 « Charge source », TST-18, SPECS §36.4).** Les quotas sont testés par `TestClient`, une requête à la fois. Aucun test de clients concurrents sur un vrai serveur, aucune source lente sous charge, aucun surcoût de Silene mesuré à part de la source en mode direct.
- **Documentation (§14, §18).** README, INSTALL, SECURITY, `docs/first-launch.md` et `docs/compatibility.md` sont en anglais seulement. Le catalogue d'erreurs FR/EN existe dans la console (L6-e), pas dans la documentation. Il manque un guide en dix minutes, un guide de l'API, un dépannage, un glossaire et une politique de confidentialité dans chaque langue.
- **Dossier de livraison (§18).** Aucun : les preuves sont dispersées dans le plan, les décisions et les runs CI.

Sous-lots (I-9, I-14 ; chacun avec sa preuve CI, les parties humaines à part) :
- [x] **L8-a** (3e25634) Performance du magasin, objectifs appliqués (§15.1, I-14).
  - Contenu :
    - verdict étendu : p95 simple et à facettes, erreurs, plus mémoire de pointe du serveur et taille du magasin rapportées au poste de référence ;
    - `--enforce` dans la CI : un objectif manqué rend le job rouge ;
    - rapport JSON et Markdown en artefact, étiqueté « runner GitHub » ;
    - workflow `perf.yml` (remplace `perf-nightly.yml`) : nuit à 250 000 notices, 10 min à 5 req/s, cache système vidé ; porte de PR limitée aux chemins de lecture du magasin, à échelle réduite ; actions épinglées par empreinte.
  - Acceptation : seuils de la spec sans relâchement (p95 ≤ 500 ms simple, ≤ 1 s avec facettes, erreurs < 1 %) ; un rapport qui manque un objectif, une mémoire ou un magasin hors budget, ou une phase sans requête, fait sortir le banc en 1.
  - Preuve CI : pytest (`tests/security/test_v1_l8a_perf.py` ; `tests/unit/test_perf.py` garde les tests du banc de L3-f) ; job `gate` de `perf.yml` sur la PR, job `nightly` après fusion.
- [x] **L8-b** (7addf20) Charge et dégradation contrôlée (§15.1 « Charge source », TST-18, SPECS §36.4).
  - Contenu :
    - phase de surcharge du banc : clients concurrents en boucle fermée sur le vrai serveur, au-delà du quota public ;
    - mode direct contre un moteur de substitution sur socket réel, lent à volonté : ce que la source reçoit, comparé aux plafonds configurés ; surcoût de Silene mesuré à part du temps de la source.
  - Acceptation :
    - sous surcharge, seulement 200, 429 ou 503, chaque refus avec `Retry-After` ; jamais plus de réponses servies que le quota sur la fenêtre ; serveur vivant après ;
    - la source ne reçoit aucune requête pour un appel refusé (quota, profondeur), jamais `from + size` au-delà de `max_depth`, jamais plus de `max_retries + 1` tentatives ;
    - source plus lente que `timeout_seconds` : 503 avec `Retry-After`, dans le délai borné ;
    - surcoût p95 de Silene sous le budget de la recherche simple.
  - Preuve CI : pytest (`tests/security/test_v1_l8b_load.py`, jobs `test` 3.10 à 3.13) ; phase de surcharge dans les deux jobs de `perf.yml`.
- [x] **L8-c** (a329674) Documentation FR/EN (§14 « Documentation », §18 « guides FR/EN »).
  - Contenu : `docs/guide/en/` et `docs/guide/fr/`, mêmes fichiers : guide en dix minutes, guide d'exploitation, guide de l'API publique, dépannage, glossaire, confidentialité, catalogue d'erreurs généré depuis le catalogue de la console (`python -m app.admin_ui.messages.catalogue_doc`) ; index bilingue ; liens depuis README et INSTALL.
  - Acceptation : chaque page existe dans les deux langues avec la même structure de titres ; chaque lien relatif se résout ; chaque code d'erreur de `app/` figure dans les deux catalogues, identiques au catalogue de la console.
  - Preuve CI : pytest (`tests/security/test_v1_l8c_docs.py`).
- [x] **L8-d** (d871944) Dossier de livraison (§18).
  - Contenu : `docs/livraison-v1.md` : chaque condition de terminé et chaque livrable de §18 avec sa preuve (fichiers, tests, runs CI vérifiés, décisions) ou son blocage, dit tel quel.
  - Acceptation : chaque condition et chaque livrable de §18 a sa ligne ; chaque fichier cité existe ; chaque run cité a un identifiant numérique.
  - Preuve CI : pytest (`tests/security/test_v1_l8d_livraison.py`).
- [ ] **L8-e** Panel d'utilisateurs (§15.1 « UX », TST-06). **BLOQUÉ (humain)** : un panel d'au moins dix personnes non développeuses, diverses en métiers, langues et systèmes, observées sur les parcours FR et EN ; chronométrage de l'installation (≤ 5 min) et de la première API (≤ 15 min) ; « 0 commande ni YAML » observé. Effet : critère UX et TST-06 non prouvés ; l'assistant n'est vérifié que par les tests navigateur (L6-f).
- [ ] **L8-f** Corpus réel par profil (§15.2). **BLOQUÉ (humain)** : des jeux d'institutions réelles, légalement réutilisables, par profil. Effet : la qualification repose sur le jeu synthétique `silene-synthetic-v1` (D-5) ; détection et mapping ne sont mesurés que sur lui.
- [ ] **L8-g** Audit de sécurité indépendant (§18). **BLOQUÉ (humain)** : un auditeur externe. Effet : seules des revues internes par agent existent ; la condition « audités indépendamment » de §18 n'est pas remplie.
- [ ] **L8-h** Lecteurs d'écran (§14, I-9). **BLOQUÉ (humain)** : NVDA et VoiceOver sur le parcours critique, par une personne. Effet : accessibilité prouvée par axe et par les tests clavier seulement (L6-a).
- [ ] **L8-i** Poste de référence (§15.1, I-14). **BLOQUÉ (humain)** : le poste de référence (4 cœurs, 8 Gio, SSD) sous Windows, macOS et Linux, et la validation des cibles par le mainteneur (« proposition à confirmer avant campagne »). Effet : performance prouvée sur runner GitHub seulement (L8-a).
- [x] **L8-j** (8c64b2c) Clôture : README, INSTALL, CHANGELOG, SPECS à jour ; bilan.
- [x] **L8-k** (2d09a95) Dépendances sans avis publié (décisions I-54, I-55 ; §18, C7 ; SEC-19).
  - Contenu :
    - starlette 1.3.1, anyio 4.14.2, idna 3.15, certifi 2026.10.18 dans les deux verrous, régénérés par les commandes d'I-54 (Python 3.11, `filelock==4.3.0` dans le verrou de développement) ;
    - `pre-commit` quitte `dev` pour un extra `hooks` non verrouillé (`scripts/setup.sh` installe `.[dev,hooks]`, `CONTRIBUTING.md`) ;
    - `pip-audit` et `openapi-spec-validator` (I-57) dans `dev`, derrière `python_version >= '3.11'` : le `filelock` corrigé exige 3.11 et la matrice de tests commence à 3.10 ;
    - `.github/workflows/audit.yml` : `pip-audit --strict` sur les deux verrous, bloquant, sans filtre de gravité ; appelé par `ci.yml` (PR, `main`, release) et chaque nuit.
  - Acceptation : aucun avis sur `requirements.txt` ni `requirements-dev.txt` ; job « Lockfiles in sync » vert ; installation 3.10 par les contraintes du verrou ; une exception seulement par `--ignore-vuln` cité par une décision.
  - Preuve CI : pytest (`tests/security/test_v1_l8k_audit.py`) ; jobs `audit` et `lockfile` de `ci.yml`, tests 3.10 à 3.13, suite navigateur et moteurs réels.
- [x] **L8-l** (9c3ddb1) Charge vers la source (décision I-53 ; SEC-13, §15.1 « Charge source », P-3 tranchée).
  - Contenu :
    - `backend.max_concurrent_requests` (5) : sémaphore par adaptateur dans `HttpEngineAdapter._request`, tenu tout l'appel ; place attendue 1 s au plus, puis `503 backend_saturated` (genre `saturated`), `Retry-After: 1`, sans toucher la source ;
    - disjoncteur `backend.circuit_breaker` (`app/adapters/circuit.py`) : seuil d'échecs `unavailable` consécutifs (5), ouvert `open_seconds` (30 s) avec `503 backend_unavailable` et `Retry-After`, `/v1/readyz` non prêt sans appel, puis un seul essai ;
    - plus de nouvelle tentative après un délai de lecture ou d'écriture dépassé ; chaque tentative reçoit le reste du budget global ;
    - plafond effectif (workers × réglage) au journal de démarrage et dans `/admin/v1/status` ; métriques `silene_backend_inflight`, `silene_backend_circuit_open`, `silene_backend_refusals_total` ; code dans les deux catalogues.
  - Acceptation : jamais plus de recherches ouvertes à la source que le plafond (source qui abandonne) ni que plafond + seuil (source qui n'abandonne pas) ; aucune requête pendant l'ouverture ; un seul essai ; une 4xx ne compte pas ; un appel dure au plus `retry_deadline_seconds` + 1 s (revu par F11 de la seconde revue : la borne vaut pour chaque attente d'une tentative, voir le bilan).
  - Preuve CI : pytest (`tests/security/test_v1_l8l_source_load.py`, test de L8-b à une tentative) ; suite sur moteurs réels (ES, OS, Solr).
- [x] **L8-m** (a43bfee) Sortie réseau vers les sources (décision I-58 ; SEC-11, TST-10).
  - Contenu :
    - `app/network/egress.py` : fabrique `source_client()`, transport dont le « network backend » résout le nom à chaque connexion neuve, vérifie chaque adresse et se connecte à une adresse vérifiée ; TLS garde le nom ;
    - toujours refusées : non spécifiées, lien local (métadonnées de nuage), multidiffusion, diffusion, réservées, `fd00:ec2::254`, formes IPv4 dans IPv6 ; classe interne ou publique fixée à la première résolution, public puis interne refusé ;
    - les huit clients de source passent par la fabrique ; test statique (AST) sur `httpx.Client(` dans `app/` ; refus `503 backend_unavailable`, raison `destination_refused` côté administration, texte au catalogue ; « source sur le réseau local » dans l'assistant ;
    - choix nouveau : les clients de source n'utilisent plus `HTTP(S)_PROXY` (un proxy cacherait la destination).
  - Acceptation : public puis `127.0.0.1` refusé sans connexion ; `169.254.169.254` et `[fe80::1]` refusés dès la première résolution ; `localhost` et un nom en `10.0.0.5` admis ; certificat auto-signé : refus, aucun en-tête `Authorization` reçu, diagnostic sans secret ni URL.
  - Preuve CI : pytest (`tests/security/test_v1_l8m_egress.py`) ; suites sur moteurs réels, navigateur et qualification.
- [x] **L8-n** (909388f) TLS réel derrière un proxy inverse (décision I-59 ; TST-20).
  - Contenu :
    - `tests/integration/test_tls_reverse_proxy.py` : CA jetable et certificat `silene.test` par `openssl`, gabarit `snippets.nginx` servi par un nginx sans privilège devant un uvicorn publié (miroir), client vers 127.0.0.1 avec SNI `silene.test` ;
    - job `tls-proxy` de `ci.yml` (`SILENE_TEST_TLS_PROXY=required`) ; sauté en local sans nginx ou openssl ;
    - choix nouveau : outre les deux chemins `ssl_certificate*`, les ports 443 et 80 du gabarit sont remplacés (un test sans privilège ne peut pas les ouvrir), chaque remplacement vérifié présent ; le cookie de session est vérifié sur la boucle locale (tunnel SSH), puisque le gabarit ferme `/admin` (404 vérifié) ;
    - deux défauts trouvés et corrigés : redirection bâtie sur `Host` sans le port déclaré (déplacée sur `network.public_base_url`) ; `/v1/readyz` prêt pendant une suspension (désormais 503).
  - Acceptation : `baseURL` OAI et `Location` en `https://silene.test:<port>` ; HSTS seulement en HTTPS ; console 404 par le proxy, cookie `Secure`, `HttpOnly`, `SameSite` ; `Host` inconnu refusé ; `X-Forwarded-*` du client ignorés (sujet enregistré : 127.0.0.1) ; `readyz` 200 publié, 503 suspendu ; client sans la CA, ou autre nom, refusé.
  - Preuve CI : job `tls-proxy` ; pytest (`tests/security/test_v1_l7b_network.py`, `tests/security/test_v1_l0bis.py`).
- [x] **L8-o** (afb922b) OpenAPI validé, porte de performance, budgets et limites (décisions I-51, I-52, I-56, I-57 ; TST-24).
  - Contenu :
    - `tests/contract/test_openapi_validator.py` : document validé en mode direct et miroir, réponses réelles validées (recherche 200 et 400, notice 200 et 404, facettes, 503) ;
    - changement de contrat : erreurs `4XX` et `5XX` déclarées avec l'enveloppe `ErrorResponse` sur chaque opération publique (le `422` déclaré était `HTTPValidationError`, forme jamais envoyée) ;
    - `perf.yml` : porte des PR en `paths-ignore` (`docs/**`, `**/*.md`, `LICENSE`) ;
    - budgets mémoire et magasin libellés « dérivés du poste de référence, à valider avec les cibles (L8-i) » ; guides : trois fois la taille du magasin, premières recherches lentes après redémarrage.
  - Acceptation : un écart entre réponse et schéma fait échouer le test ; le déclencheur `pull_request` n'a plus de `paths`.
  - Preuve CI : pytest (Python 3.11 à 3.13 pour le validateur) ; `tests/security/test_v1_l8a_perf.py`.
- [x] **L8-p** (51b5d2f) Périmètre de sortie déclaré, plus appris (décision I-60 ; SEC-11, TST-10 ; précise I-58).
  - Contenu :
    - `app/network/egress.py` : `expected_class()` pure, sans DNS (nom sans point, `localhost`, `.local`, `.internal`, `.home.arpa` et adresses internes : internes ; tout autre nom : public sauf `address_scope: internal`) ; garde sans état ; `source_client(perimeter=...)` obligatoire dans les huit appelants ; `preflight()` qui résout sans rien envoyer ;
    - `backend.address_scope` (`auto`, `internal` ; refusé en miroir, neutre pour l'élargissement) et `import_sources.address_scope` (migration 20) ;
    - question posée une fois, avant tout envoi, par l'assistant technique et l'assistant ; case « Serveur du réseau interne (intranet) » dans la console (configuration, imports) ; incident et action de confirmation au tableau de bord ; journal `source_internal_not_confirmed` au démarrage ;
    - choix nouveaux : refus à l'enregistrement en `400 invalid_parameter` avec `why` ; un échec DNS du contrôle préalable laisse la connexion décider ; un nom absolu (point final) n'est pas un nom sans point.
  - Acceptation : un nom qualifié résolu interne est refusé dans chaque client neuf, avant tout en-tête, jusqu'à confirmation ; confirmé, seules ses adresses internes sont essayées, une réponse publique est refusée ; la question précède tout envoi ; un appel sans `perimeter` ne passe pas mypy.
  - Preuve CI : pytest (`tests/security/test_v1_l8p_perimeter.py`, tests d'I-58 adaptés) ; suite navigateur (`tests/browser/test_l8p_perimeter.py`) ; suites sur moteurs réels.
- [x] **L8-q** (96ff497) Part de chaque appelant public vers la source (décision I-61 ; SEC-13, §9.2 ; précise I-53).
  - Contenu :
    - sujet unique du quota et de la part (`public_subject` : clé, sinon adresse avec IPv6 par /64, sinon `anonymous`), posé dans une `ContextVar` (`app/auth/subject.py`), `system` hors appel public ;
    - `rate_limit.public_max_inflight` (2, 1 à 20 ; en direct au plus `max(1, max_concurrent_requests - 1)`) : `app/rate_limit/inflight.py`, place prise après le quota, rendue par un middleware ASGI une fois la réponse envoyée ; refus 429 `concurrency_exceeded`, `Retry-After: 1`, compteur `silene_public_concurrency_refusals_total` ;
    - disjoncteur : issues `success`, `neutral`, `failure`, `timeout` ; une série n'ouvre qu'avec un échec franc ou des délais dépassés de deux sujets ;
    - Elasticsearch et OpenSearch : `simple_query_string` sans `PREFIX`, `FUZZY`, `NEAR`, `SLOP` ;
    - choix nouveaux : une adresse IPv4 vue en IPv6 (`::ffff:a.b.c.d`) est son IPv4 ; le serveur de test tourne en `--no-proxy-headers` comme `silene run` ; le banc fixe `public_max_inflight: 20` ; la part est revue comme les autres limites publiques (élargissement par défaut).
  - Acceptation : un sujet, six recherches lentes : deux à la source, quatre 429, un autre sujet servi ; délais dépassés d'un seul sujet : disjoncteur fermé ; de deux sujets, ou connexions refusées d'un seul : ouvert ; un /64 et une clé sont un sujet ; place rendue après une réponse OAI et une erreur ; `atl*` et `atlsa~` ne trouvent rien sur ES et OS.
  - Preuve CI : pytest (`tests/security/test_v1_l8q_fair_share.py`, tests de L8-l à sujets distincts) ; suite sur moteurs réels (`tests/real_backend/test_real_backend.py`).
- **Bilan L8.** Sous-lots automatisables faits : découpage (495dbdb), L8-a performance appliquée (3e25634), L8-b charge par le vrai serveur (7addf20), L8-c guides FR/EN (a329674), L8-d dossier de livraison (d871944), L8-j clôture (8c64b2c), puis, sur les décisions I-51 à I-59 : L8-k dépendances sans avis et analyse en CI (2d09a95), L8-l plafond de concurrence et disjoncteur vers la source (9c3ddb1), L8-m garde de destination des clients de source (a43bfee), L8-n TLS réel derrière nginx (909388f), L8-o OpenAPI validé, porte de performance, budgets et limites (afb922b), puis, sur les décisions I-60 et I-61 : L8-p périmètre de sortie déclaré (51b5d2f), L8-q part de chaque appelant public vers la source (96ff497). Revue de L8, chaque constat corrigé avec un test qui échouait avant : F1 et F3 par I-51 et I-52 (L8-o) ; F2 omission coordonnée du banc (dce04f0) ; F4 et F5 dossier (ccd8080) ; F6 échantillon minimal et cache vidé exigés par `--enforce` (d43bd82) ; F7 contrôle de surcharge (e51811a) ; F8 pages des guides (32cdd24) ; F9 surcoût par requête (0768dc3) ; F10 preuves du plan et indicateurs (199ce73). Seconde revue de L8 (621cef4..400b614), même règle (`tests/security/test_v1_l8_second_review.py`) : F1 et F2 par I-60 et I-61 (L8-p, L8-q) ; F3 seul l'adaptateur en service publie les jauges, les aperçus de la source en service partagent son plafond (3a5e307) ; F4 un délai épuisé avant une tentative est `unavailable`, réglages de temps bornés (f8d7035) ; F5 `--enforce` juge 300 requêtes à chaud par type au moins et refuse moins de 5 req/s (68849bd) ; F6 OpenAPI de `/v1/oai` (XML, 503 en texte avec `Retry-After`) et type de média de chaque réponse vérifié (76cb925) ; F7 seule la redirection de barre oblique est déplacée sur l'adresse déclarée, nginx en `Host $http_host` et redirection HTTP vers l'origine déclarée (bfbb755) ; F8 IPv4 portée par NAT64, 6to4 et Teredo classée, `100.100.100.200` et `192.0.0.0/24` refusées, `198.18.0.0/15` interne (919dfe1) ; F9 analyse statique des sorties resserrée à neuf fonctions, `SourceClient` typé, garde prouvée installée (d8f0a2d) ; F10 `/v1/readyz` 503 hors publication servie (b879f13) ; F11 résolution et adresses d'un nom partagent le délai de connexion, borne du budget reformulée (58880fd). Restent **BLOQUÉ (humain)** : L8-e panel, L8-f corpus réels, L8-g audit indépendant, L8-h lecteurs d'écran, L8-i poste de référence. Verdict du [dossier](./livraison-v1.md) : la V1 n'est pas terminée au sens du §18 (C6 remplie, quatre conditions partielles, C7 non prouvée, C3 et C8 humaines) ; les livraisons restent des `1.0.0-rc.N`. Vérifications locales sur la tête de la branche : `check.sh` (ruff, format, mypy sans erreur ; pytest 3861 réussis et 184 sautés, couverture 90,57 %) ; suite navigateur 209 réussis, 4 sautés ; moteurs réels Elasticsearch 8.15 et OpenSearch 2.19 87 réussis, 20 sautés chacun (après F11), Solr 9.11 93 réussis, 10 sautés (L8-l, L8-m ; non rejoué depuis, son adaptateur n'a changé que d'annotation de type) ; TLS réel derrière nginx 10 réussis (après F7) ; actionlint sur `ci.yml`, `release.yml`, `perf.yml`, `audit.yml`. Banc de la porte de PR en local (50 000 notices, 120 s, `--enforce`) : verdict rempli, surcharge 950 servies = 1 200 − 250 encore dans la fenêtre, p95 des refus 43,8 ms et des servies 81,9 ms. CI sur la branche : run 49945442181 (16 jobs réussis, dont `tls-proxy` et `audit`) et porte de performance 49945442042 ; après la seconde revue, sur `b27b6c2` : CI 49975058546 (16 réussis), porte de performance 49975058548 (verdict rempli), qualification 49975058521 (8 réussis, après l'ajout d'`address_scope` aux paramètres attendus par ses fixtures, b27b6c2, oubli de L8-p), archive serveur 49975058524, paquets de bureau 49975058523 et release à blanc 49975058627 réussis. Décisions P-1 à P-3 tranchées : I-51 (porte sur toute PR sauf documentation), I-52 (budgets confirmés, dits dérivés), I-53 (plafond et disjoncteur). Écarts assumés :
  - à froid, cache système vidé, le p95 à 250 000 notices est de 10 à 20 s, chiffre sous-estimé (mesuré avant la correction de l'omission coordonnée, revue F2 : l'attente d'un client libre n'était pas comptée), à remesurer par le job de nuit : les cibles du §15.1 sont lues en régime établi, sans cible à froid (I-56) ;
  - le job de nuit n'a pas tourné sur `main` depuis `--enforce` : ses chiffres (run 49810860971) sont une mesure, pas un verdict ;
  - TST-18 partiel : redémarrage sous charge non couvert ; TST-12 partiel : pas de banc de gros volumes adversariaux ; gabarits Caddy et Apache générés mais non exécutés ; CA privée à côté du magasin système non configurable (SEC-10) ;
  - choix nouveaux, faute de décision et dans le sens le plus sûr : `WriteError` n'est pas rejoué (I-53 ne le cite pas) ; un 4xx de la source compte comme succès du disjoncteur ; les clients de source ignorent `HTTP(S)_PROXY` ; la classe d'un nom est fixée par client et une réponse mixte compte comme interne ; le plafond effectif est affiché dans `/admin/v1/status` ; L8-n remplace aussi les ports 443 et 80 du gabarit et vérifie le cookie de session sur la boucle locale ; la redirection bâtie sur `Host` est déplacée sur `network.public_base_url` ; `/v1/readyz` est 503 pendant une suspension ; erreurs `4XX` et `5XX` déclarées dans l'OpenAPI public ; le test du déclencheur d'I-51 est dans `tests/security/test_v1_l8a_perf.py` (la décision cite `tests/unit/test_perf.py`) ; bornes de surcharge : p95 des refus ≤ 500 ms, des servies ≤ 1 s ; seconde revue : le partage de plafond se reconnaît à la même `base_url`, les refus des sondes restent comptés ; bornes `timeout_seconds` et `retry_deadline_seconds` dans ]0, 600], `max_retries` 0 à 10, attentes entre essais 0 à 60 ; CSV, JSON-LD et la 302 du manifeste déclarés dans l'OpenAPI ; NAT64 `64:ff9b:1::/48` lu dans sa disposition /96 seulement ; l'analyse statique refuse aussi `requests`, `urllib3`, `aiohttp` et le module httpx passé comme valeur ; la résolution tourne sur 16 fils au plus ; la console atteint un pod non prêt par `kubectl port-forward pod/...` ;
  - `ci.yml` ne tourne que sur `main` et les PR : la CI de ce lot se vérifie sur la PR.

## Ordre proposé

1. **L0-bis** : immédiat.
2. **L1** : sans attendre, avec les recommandations D-3 et D-4 sauf avis contraire.
3. Décisions **D-1, D-2, D-5, D-6, D-7** pendant L1.
4. **L2**, puis **L3** et **L4** en tranche verticale.
5. **L7** (serveur et OCI) en parallèle dès L2.
6. **L5** et **L6**.
7. **L8**.

## Protocole de la boucle autonome (lots L2 et suivants)

Mandat du mainteneur : avancer jusqu'à la réalisation complète du plan, hors ce qui exige des humains ; les arbitrages sont tranchés par un agent d'analyse distinct et consignés dans [decisions-v1.md](./decisions-v1.md).

À chaque itération :
1. Lire ce plan et `decisions-v1.md` ; prendre le premier lot ou sous-lot non coché et non bloqué, dans l'ordre (D-7) : L2, L3, L4, L2-S (Solr), L7 (serveur, OCI, mise à jour), L6, L5 (ce qui ne demande pas d'instance réelle), L8 (ce qui ne demande pas de ressource externe).
2. Une branche `claude/v1-lN` par lot, partant du lot précédent ; une PR vers `main` par lot, fusionnée (commit de fusion) dès que sa CI est verte, sur consigne du mainteneur du 2026-12-15 (avant cette date : jamais fusionnée).
3. Pour chaque case : test de non-régression d'abord, puis le code ; ruff, format, mypy, pytest ; suite sur moteurs réels (ES 8.15 et OS 2.19) quand le lot touche un adaptateur ou une requête ; cocher la case avec le hash.
4. Fin de lot : bilan et écarts dans ce plan, README / INSTALL / CHANGELOG / SPECS à jour, revue indépendante par un agent sans accès aux conclusions, corrections avec test, PR, CI GitHub vérifiée.
5. Un arbitrage nouveau : un agent d'analyse (modèle Opus) tranche et l'ajoute à `decisions-v1.md`.
6. Ce qui exige un humain (instances réelles fournies par des tiers, budget de signature, panel d'utilisateurs, audit externe) est marqué **BLOQUÉ (humain)** avec la raison, et la boucle passe au suivant.
7. La boucle s'arrête quand toutes les cases sont cochées ou BLOQUÉ ; le bilan final est écrit ici.

### Bilan final de la boucle (17 décembre 2026)

Toutes les cases sont cochées, BLOQUÉ (humain) ou sans objet ; la boucle s'arrête.

- **Lots fusionnés dans `main`** (commit de fusion, CI verte) : L0-bis (#37), L1 (#38), L2 (#39), L3 (#40), L4 (#41), L2-S (#42), L7 (#43), L6 (#44), L5 (#45), L8 (#46).
- **Décisions** : D-1 à D-9 et I-1 à I-61 dans [decisions-v1.md](./decisions-v1.md), chacune tranchée par un agent d'analyse distinct ; chaque lot a eu sa revue indépendante, L8 deux, et chaque constat a été corrigé avec un test.
- **Produit** : API publique normalisée et en lecture seule devant Elasticsearch, OpenSearch et Solr (direct) et devant le miroir SQLite FTS5 que Silene possède (Omeka S, OAI-PMH, Koha, AtoM, CollectiveAccess, SRU, fichiers) ; politique de publication et de requêtes ; assistant FR/EN ; exploitation (sauvegarde, retour arrière, tableau de bord) ; distribution serveur, OCI et bureau ; recette automatisée (performance, charge, TLS derrière nginx, OpenAPI, sorties réseau, audit des dépendances).
- **Vérifications sur f17c671** (tête de L8) : `check.sh` sortie 0, pytest 3861 réussis et 184 sautés, couverture 90,57 % ; suite navigateur 209 réussis ; ES 8.15 et OS 2.19 réels 87 réussis chacun ; CI 49979483265, Qualification 49979483129 (8 jobs), Performance 49979483105, archive serveur, release et paquets de bureau verts.
- **Verdict honnête** ([livraison-v1.md](./livraison-v1.md)) : la V1 n'est pas « terminée » au sens du §18 ; les livraisons restent des `1.0.0-rc.N` (D-5).
- **Ce qui attend le mainteneur** (table « Ce qui reste bloqué sur un humain » de decisions-v1.md) :
  - valider la spec V1 (`docs/specs/silene-v1.md`) et ses écarts consignés ;
  - réviser I-45 (rôle en lecture seule de CollectiveAccess), sans quoi CA reste en C ;
  - environnement `release`, règles de tags, protection de `main`, releases immuables, paquet GHCR public ; certificats SignPath et Apple ; confirmer Apache-2.0 ;
  - L8-e à L8-i : panel d'utilisateurs, corpus réels, audit de sécurité externe, lecteurs d'écran, poste de référence ;
  - profil PMB propre (TODO) ; un miroir de l'archive PMB seulement si le cache ne suffit pas (I-50).
