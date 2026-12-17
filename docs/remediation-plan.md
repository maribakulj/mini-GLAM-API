# Plan de remédiation — audit du 2026-12-14

Ce fichier est l'état durable de la boucle de correction. Chaque tâche a un
identifiant, un critère d'acceptation et une case. La boucle prend la
première case non cochée (`- [ ]`) dont les dépendances sont faites, la
réalise, puis coche la case et ajoute le hash du commit.

## Protocole de la boucle

1. Lire ce fichier ; choisir la première tâche `- [ ]` non marquée `BLOQUÉ`.
2. Lire le code concerné avant de le modifier.
3. Écrire d'abord le test de non-régression qui échoue
   (`tests/security/test_audit_2026_12.py`, une section par ID), puis corriger.
4. Vérifier, depuis la racine du dépôt :
   `pytest -q -n 4 -p no:cacheprovider` (couverture ≥ 78 %),
   `ruff check .`, `ruff format --check .`, `mypy`.
   Tout doit être vert avant de cocher.
5. Un commit par tâche, message `fix(<ID>): …` ; pousser sur
   `claude/wonderful-newton-6o7759`.
6. Si une tâche révèle un problème hors plan, l'ajouter en bas
   (section « Découvertes ») au lieu de l'élargir.
7. Si une tâche exige une décision produit non tranchée, la marquer
   `BLOQUÉ (décision : …)` et passer à la suivante.
8. Quand toutes les cases sont cochées ou bloquées : arrêter la boucle et
   écrire le bilan en bas de ce fichier.

Règles transverses (AGENTS.md) : erreurs explicites plutôt que repli
silencieux ; backend en lecture seule par défaut ; toute requête publique
passe par `QueryPolicyEngine` ; aucun détail backend dans les réponses
publiques ; routes fines, logique dans des services.

## Décisions produit

- D1 — Écritures backend (imports, planificateur) : **désactivées par
  défaut**, activables par config explicite. AGENTS.md précisé.
- D2 — OAI-PMH : **opt-in** (`oai.enabled: false` par défaut) ; une fois
  activé, soumis au mode d'auth public et à la limite de débit.
- D3 — Pagination par curseur : **option (c)** validée le 2026-12-14 —
  retirée de l'API REST, reprise réservée à OAI-PMH (voir R2.1–R2.6).

---

## Phase 0 — Socle

- [x] **P0.1 Outillage reproductible.** ✅ `9f7a0b0` CI (lint + tests) installe depuis
  `requirements-dev.txt` puis `pip install --no-deps -e .` ; le Dockerfile
  installe `requirements.txt` (hashes) avant la wheel. Corriger les 2
  erreurs ruff (SIM102) et le formatage signalés par la version courante.
  Ajouter 3.13 à la matrice de tests.
  *Accepté si* : `ruff check`, `ruff format --check`, `mypy`, `pytest`
  verts localement ; workflows modifiés cohérents.
- [x] **P0.2 Fichier de tests d'audit.** ✅ `4796211` Créer
  `tests/security/test_audit_2026_12.py` avec des helpers communs
  (création de clé partenaire, adaptateur ES sur `httpx.MockTransport`).

## Phase 1 — Critiques

- [x] **C1 Rôles sur les clés API.** ✅ `4796211` Migration : colonne `role`
  (`admin` | `public`, défaut `public`) ; la clé bootstrap `admin` reçoit
  `admin`. `require_admin_key`, la connexion à l'UI admin, `/metrics` et
  `/v1/readyz` exigent `role == admin`. `POST /admin/v1/keys` accepte
  `role` (défaut `public`) ; l'UI et l'assistant créent des clés `public`.
  Une clé publique ne peut ni lire la config, ni gérer les clés, ni se
  connecter à l'UI.
  *Accepté si* : tests reproduisant l'audit (GET config, POST keys,
  PATCH admin rotate, login UI, /metrics) renvoient 401/403 avec une clé
  publique et 2xx avec la clé admin.
- [x] **C2 Encodage des identifiants vers ES/OpenSearch.** ✅ `eeda801` Tout segment
  de chemin construit à partir d'une donnée externe passe par
  `urllib.parse.quote(value, safe="")`. Validation en amont de
  `record_id` (longueur ≤ 512, pas de caractères de contrôle) avec erreur
  explicite 400.
  *Accepté si* : `../../autre_index/_doc/1`, `abc?x=1`, `..` et `a/b`
  produisent un chemin ES confiné à `/{index}/_doc/<id encodé>` (via
  `/v1/records`, `/v1/manifest` et OAI GetRecord).
- [x] **C3 OAI-PMH opt-in et authentifié (D2).** ✅ `8c3f097` Config `oai.enabled`
  (défaut `false`) ; désactivé → 404. Activé → `enforce_public_auth`
  (auth + limite de débit) ; la taille de page respecte
  `page_size_max` du profil.
  *Accepté si* : désactivé par défaut ; activé + `api_key_required` sans
  clé → 401 ; limite de débit appliquée.
- [x] **C4 Identifiants backend liés à l'hôte.** ✅ `8b2f8ad` Changer l'origine
  (schéma, hôte, port) de `backend.url` sans ressaisir les identifiants
  dans la même requête → erreur de validation explicite (API admin, UI,
  assistant). Aucun envoi des anciens identifiants vers la nouvelle
  origine.
  *Accepté si* : test avec un listener local : aucune requête portant
  `Authorization` vers la nouvelle origine ; message d'erreur clair.

## Phase 2 — Élevés

- [x] **P2.1 Verrouillage derrière proxy.** ✅ `a5884bd` `ProxyHeadersMiddleware`
  devient le middleware le plus externe (ajouté après les
  `@app.middleware`), ou la logique de verrouillage est déplacée dans une
  dépendance. *Accepté si* : 3 échecs d'un client X-Forwarded-For A ne
  bloquent pas un client B.
- [x] **P2.2 Erreurs publiques sans détail backend.** ✅ `1cd6144` Les `AppError`
  5xx publiques n'exposent jamais `reason` / URL / index (gardés dans les
  logs). Un 400 ES n'est plus déguisé en 503. `date_from` / `date_to`
  validés dans `QueryPolicyEngine` (année ou date ISO) → 400 explicite.
  *Accepté si* : test de l'audit (`date_from=pas-une-date`) → 400 sans
  hôte ni index dans le corps ; un 5xx ES → 503 sans URL.
- [x] **P2.3 Mapper robuste.** ✅ `5a6bfa8` Coercitions explicites : entier → chaîne
  pour les champs texte, liste → premier élément (ou jointure configurée)
  pour un champ scalaire, scalaire → liste pour un champ liste. Un
  document encore invalide → 502 `bad_gateway` explicite (jamais 500),
  avec l'identifiant en log.
  *Accepté si* : titre multivalué et `id` entier → 200 ; document
  irrécupérable → 502 JSON.
- [x] **P2.4 Jetons à usage unique atomiques.** ✅ `973dd8b` `consume_setup_otp` :
  `UPDATE … WHERE token=? AND consumed_at IS NULL` + contrôle du
  `rowcount`. Même correction pour les sessions UI si nécessaire.
  *Accepté si* : test concurrent (16 threads) → exactement 1 succès.
- [x] **P2.5 Reload transactionnel.** ✅ `5adc2e5` `Container.reload` construit le
  nouvel état, puis persiste, puis bascule ; en cas d'échec rien n'est
  écrit ni basculé. `ConfigManager` ne mute plus la config partagée avant
  succès. La publication de l'assistant fusionne avec la config existante
  (`model_copy(update=…)`) au lieu de reconstruire une liste blanche.
  *Accepté si* : reload invalide → YAML et état inchangés ; publication
  de l'assistant conserve `default_language`, seuils de verrouillage,
  timeouts, rétention.
- [x] **P2.6 Secrets de l'assistant.** ✅ `9bb8d1c` Le secret de la première clé
  n'est jamais stocké dans `setup_drafts` (affichage unique via la
  réponse de création) ; le mot de passe backend n'est pas stocké en
  clair dans le brouillon, ou le brouillon expire et est purgé.
  *Accepté si* : aucune valeur secrète dans la table après chaque étape ;
  le secret n'est plus réaffiché.
- [x] **P2.7 « Run now » hors boucle d'événements.** ✅ `b193f7f` L'import manuel de
  l'UI s'exécute dans le threadpool et passe par `container.ingest`.
  *Accepté si* : test qui vérifie l'appel via threadpool et le bump de
  l'epoch ETag.
- [x] **P2.8 Écritures désactivées par défaut (D1).** ✅ `6e061a6` Config
  `imports.enabled` (défaut `false`) ; désactivé → routes d'import admin
  et UI renvoient une erreur explicite, planificateur non démarré. Le
  planificateur ne démarre que si `imports.enabled` et
  `SILENE_SCHEDULER != off`. AGENTS.md et README précisés.
  *Accepté si* : config par défaut → aucun `bulk_index` possible.
- [x] **P2.9 Pagination par curseur.** Décision D3 = (c), réalisée par
  R2.1 (phase 2). Options :
  (a) supprimer `cursor`/`next_cursor` de l'API publique ; (b) curseur
  signé HMAC, lié à la requête et au tri, tie-breaker configurable
  compatible ES 8 ; (c) hybride : retiré de `/v1/search`, gardé signé
  pour OAI uniquement. Dans tous les cas, retirer le tri `_id`
  systématique (refusé par ES 8 par défaut). *Partiellement traité par
  P4.1 : le tri `_id` est remplacé par un tie-breaker keyword configurable ;
  reste la décision sur le curseur lui-même.*

## Phase 3 — Moyens

- [x] **P3.1 Traduction des requêtes par la config.** ✅ `ad9e380` Config
  `query_fields` : nom public → champ backend pour filtres, facettes,
  tris et dates (défaut identité, validé au chargement). Champs de date
  cohérents entre tri et filtre. `simple_query_string` reçoit une liste
  `search_fields` explicite (par défaut : sources du mapping), jamais
  `*`.
- [x] **P3.2 `/v1/suggest` via `QueryPolicyEngine`.** ✅ `75ecefc` Longueur de `q`
  plafonnée, paramètres inconnus refusés, auth + limite de débit
  inchangées.
- [x] **P3.3 Cache HTTP correct.** ✅ `92ff108` ETag incluant le format négocié et
  une version de config ; `Vary: Accept` ; pas de 304 sur `*` sans
  ressource ; id haché dans l'ETag (plus de 500 Unicode) ; reload →
  bump d'epoch. Documenter la limite (écritures externes à ES).
- [x] **P3.4 Fuites d'information.** ✅ `765d5bb` Page d'accueil : pas de version ni
  build ES, pas d'appel backend non mis en cache ; `/v1/collections` :
  libellé configurable, pas le nom d'index brut.
- [x] **P3.5 Métriques et limiteurs.** ✅ `9fa65ae` Label `endpoint="unmatched"` pour
  les routes inconnues ; éviction des buckets vides du limiteur et du
  verrouillage ; compteurs conservés lors d'un reload.
- [x] **P3.6 Logs sans secrets.** ✅ `0d19813` Masquer l'userinfo des URL (backend,
  Redis) dans tous les logs ; logger httpx au niveau WARNING.
- [x] **P3.7 request_id unique par requête.** ✅ `9dab38a` Calculé une fois
  (`request.state`), renvoyé en en-tête `X-Request-ID`, identique dans
  le corps d'erreur, les logs et `usage_events` ; plus d'écho brut de
  l'en-tête.
- [x] **P3.8 XML OAI conforme.** ✅ `ea76cb5` Échappement d'attributs (`quoteattr`),
  suppression des caractères illégaux XML 1.0, validation
  `from`/`until`/`set` (`badArgument`), arguments inconnus/répétés
  refusés, jeton final vide correct, `badResumptionToken` pour un jeton
  forgé, datestamps convertis en UTC.
- [x] **P3.9 Robustesse du moissonneur OAI.** ✅ `508f9f3` Détection de jeton
  répété, plafond de pages, taille de réponse maximale, délai global.
- [x] **P3.10 Importeur CSV.** ✅ `deba905` Parsing via `csv.reader(io.StringIO(…))`
  (cellules multilignes) ; encodage explicite configurable, erreur claire
  si décodage UTF-8 impossible.
- [x] **P3.11 Contrats d'import.** ✅ `1724513` Préfixe par défaut correct pour
  LIDO/EAD via l'API REST ; statut `failed`/`partial` si des documents
  échouent ; pas de retry de `_bulk` pour des documents sans id.
- [x] **P3.12 Fichiers d'état.** ✅ `fac8380` Base SQLite résolue sous `SILENE_HOME`,
  créée en 0600 (avec `-wal`/`-shm`) ; fichiers de clé créés directement
  en 0600.
- [x] **P3.13 Assistant.** ✅ `89fbe78` Décocher toutes les facettes/tris est
  respecté (liste vide) ; gardes d'étape réelles (étape franchie, pas
  valeur par défaut).

## Phase 4 — Validation et documentation

- [x] **P4.1 Test d'intégration contre un vrai Elasticsearch 8** ✅ `bf872ca` (service
  container en CI, marqueur pytest `integration` ignoré par défaut) :
  recherche, facettes, tris, filtres de date, record, OAI.
  A révélé deux défauts invisibles aux mocks : 502 sur toute recherche
  (tri `_id` refusé par ES 8 → `query_fields.tiebreaker`) et ids
  contenant `/` non routés (convertisseur `recordid`).
- [x] **P4.2 Documentation alignée.** ✅ `d7e759b` README, SECURITY.md, CHANGELOG,
  `docs/post-audit.md` et AGENTS.md reflètent le comportement réel ;
  retirer les promesses non tenues.

## Découvertes

- [x] **D-1 Configs d'exemple invalides.** `mode: off` non quoté est lu
  comme booléen par PyYAML : `examples/config*.yaml` et la ConfigMap k8s
  étaient refusés au chargement. ✅ `fe53254`
- [x] **D-2 Aller-retour du masque `***`.** Un PUT de la config lue via
  `GET /admin/v1/config` enregistrait `***` comme mot de passe. Corrigé
  dans C4 (restauration à origine identique). ✅ `8b2f8ad`
- [x] **D-3 `*_env` arbitraires.** ✅ `2fe84ba` (préfixe `SILENE_BACKEND_` ou
  `SILENE_SECRET_ENV_ALLOWLIST`). Un admin peut nommer n'importe quelle
  variable d'environnement du processus dans `password_env`/`token_env`.
  Restreindre aux noms préfixés (`SILENE_` ou liste configurable au
  démarrage) ou documenter explicitement le modèle de confiance admin.
- [x] **D-4 Lockfile périmé.** ✅ `14331bb` (`scripts/check-lockfiles.sh`, job CI). `requirements*.txt` ne contenait pas
  `defusedxml` (corrigé dans P0.1). Ajouter un contrôle CI
  `pip-compile --dry-run` / diff pour qu'il ne dérive plus.

- [x] **D-5 Secrets inline non redémarrables.** ✅ `7e54c8d` (`password_file`/
  `token_file` 0600 sous `SILENE_HOME/secrets`, écrits à la sauvegarde). `ConfigManager.save`
  retire `password`/`token` inline du YAML : après redémarrage, une
  config `basic`/`bearer` saisie dans l'assistant ne se charge plus
  (le service ne démarre pas). Choisir : fichier de secret 0600 référencé
  (`password_file`) écrit par l'assistant, ou refus explicite des secrets
  inline persistés avec message vers `*_env`.
- [x] **D-6 Base d'état dans le répertoire courant.** ✅ `fac8380` (P3.12) Les tests et le
  CLI créent `./data/silene_state.sqlite3` dans le dépôt ; sous xdist les
  workers partagent ce fichier (instabilité). Traité par P3.12.

## Bilan

Boucle terminée le 2026-12-14 : **34 tâches cochées, 1 bloquée** (P2.9).

- **Critiques (C1–C4)** : toutes corrigées. Une clé partenaire ne peut
  plus administrer. Un id ne peut plus sortir de l'index. OAI est opt-in
  et authentifié. Les identifiants backend ne partent plus vers une
  nouvelle origine.
- **Élevés (P2.1–P2.8) et moyens (P3.1–P3.13)** : tous corrigés,
  chacun avec un test dans `tests/security/test_audit_2026_12.py`.
- **Découvertes (D-1–D-6)** : toutes traitées.
  - D-1 : les configs d'exemple ne se chargeaient pas.
  - D-2 : masque `***` ; D-3 : `*_env` ; D-4 : lockfile ; D-5 : secrets
    persistés ; D-6 : base d'état sous `SILENE_HOME`.
- **Validation (P4.1)** : une suite contre un vrai Elasticsearch 8.15
  (`tests/es8`, job CI `integration`) a révélé deux défauts que les mocks
  masquaient :
  - toute recherche répondait 502 (tri `_id` refusé par ES 8) ;
  - les ids contenant `/` n'étaient pas routés.
- **Documentation (P4.2)** : le CHANGELOG liste les ruptures de contrat :
  - écritures et OAI désactivés par défaut ;
  - rôles de clé ;
  - préfixe `SILENE_BACKEND_` ;
  - tie-breaker ;
  - `query_fields` ;
  - ETags ;
  - `/v1/suggest` ;
  - `/v1/collections`.
- **État final** :
  - ruff, ruff format et mypy (69 fichiers) verts ;
  - 826 tests passés, 13 ignorés (ES réel, hors `SILENE_IT_ES_URL`) ;
  - couverture 87,2 % ;
  - 13/13 tests d'intégration verts contre ES 8.15.3.

**Reste ouvert — P2.9 (décision D3)**, à trancher par le mainteneur.
Le curseur public fonctionne et ne trie plus sur `_id`. Il contredit
pourtant AGENTS.md (« no deep pagination workaround in v1 »). Options :

- (a) le retirer ;
- (b) le garder, signé HMAC et lié à la requête ;
- (c) le retirer de `/v1/search` et le garder signé pour OAI seulement
  (recommandé).

**Limite connue** : le `TestClient` de Starlette décode deux fois le
chemin. Les ids contenant un `%` littéral ne sont donc testés qu'au
niveau de l'adaptateur. uvicorn ne décode qu'une fois.


---

# Phase 2 — Consolidation (revue indépendante du 2026-12-14)

Périmètre : corriger et prouver, **aucune fonctionnalité nouvelle**. Même
protocole que la phase 1 : test de non-régression d'abord
(`tests/security/test_audit_2026_12_phase2.py`, une section par ID),
puis un commit `fix(R2.x): …` par tâche. Les arbitrages sont rassemblés
dans [`decisions-phase2.md`](./decisions-phase2.md) ; la boucle applique
l'option recommandée et le note, l'utilisateur peut la renverser.

## A — Pagination et OAI-PMH

- [x] **R2.1 Curseur public supprimé.** ✅ `a1dabea` `cursor` retiré de
  `NormalizedQuery`, de `QueryPolicyEngine`, de `SearchResponse`, du
  JSON-LD, de la réponse « sparse », d'OpenAPI, de la doc et des tests.
  La pagination profonde interne passe par une méthode d'adaptateur
  dédiée (`search_after` explicite), appelée uniquement par OAI.
  *Accepté si* : `?cursor=…` → 400 `invalid_parameter` ; aucune réponse
  publique ni `/v1/openapi.json` ne contient `cursor` ; `max_depth`
  s'applique sans exception.
- [x] **R2.2 resumptionToken signé.** ✅ `a39ce79` Jeton versionné (`v1`), signé
  HMAC-SHA256 avec une clé persistée 0600 sous `SILENE_HOME`, avec date
  d'expiration (`expirationDate` publié), lié au dépôt (`repositoryIdentifier`),
  au verbe, à `metadataPrefix`, à `from`/`until`, au tri (champ de
  datestamp + tie-breaker) et à l'empreinte de config.
  *Accepté si* : jeton altéré, expiré, d'un autre verbe, d'un autre
  dépôt ou d'un autre tri → `badResumptionToken` ; un jeton valide
  continue la liste.
- [x] **R2.3 Cohérence du moissonnage.** ✅ `35d6389` Comparaison PIT / stateless
  dans `decisions-phase2.md` (DP-1). Option retenue : stateless, tri
  `(datestamp asc, tie-breaker asc)`, borne haute `until` gelée au
  premier appel. *Accepté si* : une notice modifiée pendant un
  moissonnage n'est ni dupliquée dans ce moissonnage, ni perdue pour le
  moissonnage incrémental suivant (`from` = début du précédent).
- [x] **R2.4 from/until côté backend.** ✅ `35d6389` Filtre `range` sur le champ de
  datestamp (dérivé de `mapping.timestamps.updated_at` ou
  `oai.datestamp_field`), plus aucun filtrage de pages en Python ;
  `completeListSize` exact, y compris avec `from`/`until`.
  *Accepté si* : chaque page non finale est pleine ; la requête backend
  porte le `range` ; config OAI activée sans champ de datestamp
  utilisable → erreur de configuration explicite.
- [x] **R2.5 Fins de liste exactes.** ✅ `35d6389` Détection « page suivante » sans
  page vide (taille + 1) ; jamais de `ListRecords`/`ListIdentifiers`
  vide ; `noRecordsMatch` seulement si la liste entière est vide.
  *Accepté si* : total multiple de la taille de page → dernière page
  avec jeton vide, aucune requête supplémentaire vide.
- [x] **R2.6 Indisponibilité ≠ jeton invalide.** ✅ `f100178` Erreur backend
  transitoire (timeout, 5xx) pendant une reprise → HTTP 503 +
  `Retry-After`, le jeton reste utilisable ; seul un jeton
  structurellement invalide donne `badResumptionToken`.

## B — Datestamps et conformité OAI

- [x] **R2.7 Pas de datestamp inventé.** ✅ `279f1cf` Plus de repli sur l'heure
  courante. Politique (DP-2) : une notice sans datestamp exploitable est
  exclue d'OAI (filtre `exists`), `GetRecord` répond `idDoesNotExist`,
  et le nombre de notices exclues est journalisé.
  `earliestDatestamp` = minimum réel de l'index.
- [x] **R2.8 Identify configurable.** ✅ `cdafae9` `oai.repository_name`,
  `oai.admin_email` (obligatoire si `oai.enabled`),
  `oai.repository_identifier` ; plus de `admin@localhost`.
- [x] **R2.9 Validation XSD.** ✅ `644c5fd` Les réponses des six verbes (succès et
  erreurs) sont validées contre les XSD officiels OAI-PMH 2.0, oai_dc
  et oai-identifier, copiés dans `tests/fixtures/xsd/`.
- [x] **R2.10 Moissonnage incrémental réel.** ✅ `cb1c19f` Sur un vrai
  Elasticsearch : moissonnage complet, modification d'une notice,
  moissonnage `from=` → exactement la notice modifiée.

## C — Cache HTTP

- [x] **R2.11 ETag sûr pour les index externes.** ✅ `73451b8` ETag calculé sur la
  représentation réellement renvoyée (DP-3) : une revalidation
  interroge toujours le backend, le 304 ne fait qu'économiser la bande
  passante. *Accepté si* : un test modifie l'index hors d'Silene et un
  client utilisant `If-None-Match` reçoit 200 avec la nouvelle donnée
  (test unitaire + test sur vrai ES).

## D — Configuration et secrets

- [x] **R2.12 Sauvegarde transactionnelle config + secrets.** ✅ `0456944` Secrets
  et YAML préparés en fichiers temporaires, puis validés ensemble ; en
  cas d'échec, les anciens secrets sont restaurés.
  *Accepté si* : un échec d'écriture du YAML après préparation des
  secrets laisse YAML **et** secrets dans leur état antérieur.
- [x] **R2.13 Purge des secrets et brouillons obsolètes.** ✅ `ced267a` Un fichier
  secret qui n'est plus référencé est supprimé après une sauvegarde
  réussie ; la migration de schéma efface `first_key.key` des
  brouillons d'assistant créés avant P2.6 et purge les brouillons
  expirés.
- [x] **R2.14 Requêtes concurrentes au reload.** ✅ `531c9cf` + `40e2c22` L'ancien adaptateur
  n'est fermé qu'après la fin des requêtes qui l'utilisent.
  *Accepté si* : une requête en vol pendant un reload aboutit ; le
  client est fermé ensuite.

## E — Capacités du backend

- [x] **R2.15 Identifiant dans `_id` seulement.** ✅ `fafa9db` Les hits et
  `get_record` transmettent `_id` au mapper ; le tri public ne casse pas
  si le tie-breaker est absent de l'index ; OAI refuse explicitement un
  index sans tie-breaker triable (DP-4).
- [x] **R2.16 Vérification avant publication.** ✅ `dc00ccf` L'assistant interroge
  `_field_caps` et bloque la publication, avec un message par champ, si
  un tri, une facette ou le tie-breaker n'est pas agrégeable, si un
  champ de recherche n'existe pas, ou si le datestamp OAI n'est pas une
  date. Cas testés : id seulement dans `_id`, champ `text` sans
  sous-champ `keyword`, champ absent.

## F — Intégration et déploiement

- [x] **R2.17 Matrice de backends réels.** ✅ `eee3c17` Suite d'intégration
  paramétrée par backend : Elasticsearch 7.17 et 8.x, OpenSearch 1.3 et
  2.x en CI ; la README n'annonce que les versions testées (DP-5).
- [x] **R2.18 Vrai processus Uvicorn.** ✅ `e6ef420` Identifiants patrimoniaux
  (ARK avec `/`, `%`, espaces, Unicode, `..`) testés par HTTP brut
  contre `uvicorn` lancé en sous-processus.
- [x] **R2.19 Parcours Docker complet.** ✅ `86d0916` Script CI : build, démarrage,
  configuration, publication, recherche, redémarrage, migration d'une
  base d'état de la version précédente.
- [x] **R2.20 Corpus réaliste et volume.** ✅ `233dc42` + `459f35f` Corpus patrimonial fixe
  (bibliothèque, musée, archives ; diacritiques, multivalués, dates
  partielles, champs manquants) et scénario volumineux (≥ 20 000
  notices : moissonnage OAI complet exact, limites de profondeur).

## G — Revue indépendante et livraison

- [x] **R2.21 Revue des invariants** par un agent indépendant de
  l'implémentation (sécurité, cohérence, conformité), sans s'appuyer
  sur le nombre de tests ni la couverture. Chaque constat est corrigé
  ou consigné. ✅ 17 constats, dont 6 graves, tous reproduits. Corrigés,
  un commit et un test de non-régression chacun :
  1 `412bc6e`, 2 `b4ee2ad`, 3 `2d08cac`, 4 `6a2a9dc` (couvre aussi 9),
  5 `5d9a290`, 6 `9db77d6`, 8 `f807a7f`, 10 `c3ad435`, 11 `a4ce3b6`,
  12 `091b12e`, 13 `44f3b3b`, 14 `e92c9f0`, 16 `1be1013` + `8f3d77b`,
  et `Retry-After` sur tous les 429 `64f4bd1`. Consignés : 7 → DP-9,
  9 (résiduel) → DP-10, 15 → DP-11, 17 → DP-12 (`f7ec5ee`).
- [x] **R2.22 PR vers `main`**, résultats réels de GitHub Actions
  vérifiés et corrigés ; pas de fusion automatique. ✅ PR #35, 11/11
  jobs verts sur `feaa56d` (lint et types, Python 3.10 à 3.13,
  lockfiles, 44 tests réels sur chacun des quatre backends, Docker de
  bout en bout migrant `main` jusqu'au schéma 13). Mergeable, non
  fusionnée.

## Bilan phase 2

**Livré** : R2.1 à R2.21 sont cochées avec leur commit ; R2.22 est la PR
[#35](https://github.com/maribakulj/mini-GLAM-API/pull/35), non fusionnée.

- **Contrat public** : plus de curseur. La pagination profonde n'existe
  que dans OAI, par `search_after` stateless : jetons HMAC `v1` liés au
  verbe, à la liste, au tri et à la configuration, valables 24 h.
  `from`/`until` sont des filtres backend, la borne haute est gelée, une
  panne donne 503 + `Retry-After`, jamais `badResumptionToken`.
- **Conformité OAI** : les six verbes et chaque code d'erreur sont validés
  contre les XSD officiels, hors ligne. Aucun datestamp n'est inventé.
  Identify est configurable, `baseURL` compris. GetRecord et les listes
  annoncent le même datestamp.
- **Cache** : l'ETag est l'empreinte de la représentation et le backend
  est toujours interrogé. Une écriture externe devient visible pour un
  client `If-None-Match` (testé sur un vrai backend).
- **Configuration et secrets** : écriture transactionnelle de la
  configuration et des secrets, retrait des adaptateurs sans couper les
  requêtes en vol, purge des brouillons et secrets obsolètes (migration
  12). Rotation réelle de la clé d'amorçage (migration 13). Aucune
  valeur saisie n'apparaît dans les journaux ou les erreurs.
- **Capacités backend** : `_field_caps` est vérifié avant publication.
  Identifiant seulement dans `_id`, champ `text` sans `keyword`, champs
  absents, `date_nanos`, paramètres facultatifs : chacun donne un
  blocage ou un avertissement explicite. La notice est retrouvée sous
  l'identifiant que la recherche publie.
- **Intégration** : la même suite de 44 tests passe sur Elasticsearch
  7.17 et 8.15 et sur OpenSearch 1.3 et 2.19 (matrice CI). Elle couvre
  un corpus patrimonial, 20 000 notices, les identifiants patrimoniaux à
  travers un vrai processus uvicorn, et un parcours Docker complet avec
  migration depuis `main`.

**Ouvert, à arbitrer** (`decisions-phase2.md`) :

- DP-9 : marge de visibilité NRT pour le moissonnage incrémental ;
- DP-10 : alias multi-index sans champ identifiant ;
- DP-11 : `/metrics` hors production ;
- DP-12 : instantané d'état par requête.

DP-6 (suppressions non signalées) reste une limite documentée.

**Vérification** : la suite unitaire passe avec ruff et mypy stricts
(986 tests, 44 sautés faute de backend). La suite réelle passe sur les
quatre backends en local et dans la CI. Une seule fois, en local, un
test (`test_publish_swaps_container_and_clears_draft`) a échoué sans
pouvoir être reproduit : 7 exécutions suivantes vertes. Il est à
surveiller.
