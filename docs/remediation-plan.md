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
- D3 — Pagination par curseur : **en attente** (voir P2.9).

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
  `EGG_SCHEDULER != off`. AGENTS.md et README précisés.
  *Accepté si* : config par défaut → aucun `bulk_index` possible.
- [ ] **P2.9 Pagination par curseur — BLOQUÉ (décision D3).** Options :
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
- [x] **P3.12 Fichiers d'état.** ✅ `fac8380` Base SQLite résolue sous `EGG_HOME`,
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
- [x] **D-3 `*_env` arbitraires.** ✅ `2fe84ba` (préfixe `EGG_BACKEND_` ou
  `EGG_SECRET_ENV_ALLOWLIST`). Un admin peut nommer n'importe quelle
  variable d'environnement du processus dans `password_env`/`token_env`.
  Restreindre aux noms préfixés (`EGG_` ou liste configurable au
  démarrage) ou documenter explicitement le modèle de confiance admin.
- [x] **D-4 Lockfile périmé.** ✅ `14331bb` (`scripts/check-lockfiles.sh`, job CI). `requirements*.txt` ne contenait pas
  `defusedxml` (corrigé dans P0.1). Ajouter un contrôle CI
  `pip-compile --dry-run` / diff pour qu'il ne dérive plus.

- [x] **D-5 Secrets inline non redémarrables.** ✅ `7e54c8d` (`password_file`/
  `token_file` 0600 sous `EGG_HOME/secrets`, écrits à la sauvegarde). `ConfigManager.save`
  retire `password`/`token` inline du YAML : après redémarrage, une
  config `basic`/`bearer` saisie dans l'assistant ne se charge plus
  (le service ne démarre pas). Choisir : fichier de secret 0600 référencé
  (`password_file`) écrit par l'assistant, ou refus explicite des secrets
  inline persistés avec message vers `*_env`.
- [x] **D-6 Base d'état dans le répertoire courant.** ✅ `fac8380` (P3.12) Les tests et le
  CLI créent `./data/egg_state.sqlite3` dans le dépôt ; sous xdist les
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
    persistés ; D-6 : base d'état sous `EGG_HOME`.
- **Validation (P4.1)** : une suite contre un vrai Elasticsearch 8.15
  (`tests/es8`, job CI `integration`) a révélé deux défauts que les mocks
  masquaient :
  - toute recherche répondait 502 (tri `_id` refusé par ES 8) ;
  - les ids contenant `/` n'étaient pas routés.
- **Documentation (P4.2)** : le CHANGELOG liste les ruptures de contrat :
  - écritures et OAI désactivés par défaut ;
  - rôles de clé ;
  - préfixe `EGG_BACKEND_` ;
  - tie-breaker ;
  - `query_fields` ;
  - ETags ;
  - `/v1/suggest` ;
  - `/v1/collections`.
- **État final** :
  - ruff, ruff format et mypy (69 fichiers) verts ;
  - 826 tests passés, 13 ignorés (ES réel, hors `EGG_IT_ES_URL`) ;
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
