# Spécification technique complète — Silene

## 1. Objet du document

Ce document définit la spécification précise d’un logiciel nommé **Silene** (anciennement EGG API), dont le but est de publier rapidement une **API patrimoniale standardisée** au-dessus d’un backend documentaire ou de recherche existant, sans réécriture du système source.

Le document est écrit pour pouvoir servir directement de base de génération de code par un LLM ou de travail pour une équipe de développement.

Il décrit :

- le périmètre du produit ;
- les comportements attendus ;
- les modules à développer ;
- les endpoints publics et d’administration ;
- les schémas de données ;
- les règles métier ;
- les contraintes de sécurité ;
- les adaptateurs backend ;
- les critères d’acceptation.

---

## 2. But du produit

Le produit doit permettre à une institution GLAM (bibliothèque, musée, archives, médiathèque, portail patrimonial, réseau documentaire) de :

1. détecter un backend existant ;
2. configurer simplement quels contenus rendre publics ;
3. exposer une API REST JSON stable et documentée ;
4. appliquer des politiques de sécurité et de débit ;
5. gérer des clés d’API ;
6. observer l’usage de l’API ;
7. éventuellement exposer des liens IIIF ;
8. pouvoir ensuite servir de base à un connecteur MCP.

Le produit **ne remplace pas** le moteur source, le SIGB, le DAMS ou le portail documentaire. Il agit comme une **façade normalisatrice et protectrice**.

---

## 3. Terminologie

### 3.1 Record

Un **record** est l’unité publique exposée par l’API. Il peut correspondre à une notice bibliographique, une notice d’objet de musée, une notice d’archive, une image, un dossier, un périodique, une œuvre, un manuscrit, etc.

### 3.2 Backend

Le **backend** est le système réellement interrogé : Elasticsearch, OpenSearch, Solr dans la V1.

### 3.3 Adapter

Un **adapter** est un module logiciel qui traduit les requêtes de Silene en requêtes natives du backend.

### 3.4 Public API

La **Public API** est l’interface de consultation exposée aux clients.

### 3.5 Admin API

L’**Admin API** est l’interface d’administration du logiciel.

### 3.6 Security profile

Un **security profile** est un profil prédéfini qui configure le niveau d’ouverture, les limites, l’authentification et la surface d’exposition.

---

## 4. Objectifs fonctionnels

Le système doit impérativement permettre :

1. la recherche plein texte simple ;
2. la recherche filtrée ;
3. la pagination ;
4. le tri borné ;
5. la récupération d’une notice par identifiant ;
6. la récupération de facettes sur champs autorisés ;
7. l’exposition de métadonnées normalisées ;
8. l’exposition de liens externes ou IIIF si présents ;
9. la documentation automatique de l’API ;
10. la création et la gestion de clés d’API ;
11. la limitation de débit ;
12. l’observabilité minimale ;
13. une installation simple par assistant.

---

## 5. Objectifs non fonctionnels

Le système doit :

1. être déployable en lecture seule ;
2. ne jamais exécuter de requête libre transmise telle quelle au backend ;
3. protéger le backend des usages intensifs non contrôlés ;
4. produire une réponse JSON stable quel que soit le backend ;
5. être exploitable sans compétence avancée en Elastic, Solr ou OpenSearch ;
6. conserver un temps de réponse acceptable sur usages ordinaires ;
7. être extensible par adaptateurs.

---

## 6. Périmètre V1

> **Note sur la v1.0.0 livrée** — la V1 décrite ici a été livrée à
> l'exception de l'adapter **Solr** et de l'**installateur graphique
> séquentiel** (§26), tous deux reportés. L'état courant est consigné
> dans `CHANGELOG.md` et `app/TODO.md`. Solr reste au périmètre cible,
> les endpoints ES/OpenSearch sont déjà en production.

### 6.1 Inclus

- Support Elasticsearch
- Support OpenSearch
- Support Solr *(reporté post-v1.0.0 ; tracké dans `app/TODO.md`)*
- API publique REST JSON
- Documentation OpenAPI auto-générée
- Console d’administration simplifiée
- Clés d’API
- Quotas simples
- Profils de sécurité
- Cache HTTP pour GET
- Journaux de requêtes
- Détection du backend
- Mapping champ interne → champ public
- Liens IIIF si déjà présents dans les données

### 6.2 Exclus V1

- Indexation native de nouvelles données
- Édition des données source
- Réécriture du schéma documentaire interne
- Exposition directe d’un DSL backend
- Requêtes analytiques libres
- Exports bulk illimités
- Authentification fédérée complexe
- Interface de transformation avancée des métadonnées
- Serveur MCP natif

---

## 7. Architecture logique

Le système comporte les modules suivants :

### 7.1 Installer

Assistant d’installation et de configuration initiale.

### 7.2 Detection Engine

Moteur qui teste des signatures de backend et valide la connectivité.

### 7.3 Adapter Layer

Couche de traduction entre Silene et les backends.

### 7.4 Schema Mapper

Composant qui convertit les champs backend vers le schéma public `record`.

### 7.5 Query Policy Engine

Composant qui valide les paramètres, applique les profils de sécurité et normalise les requêtes.

### 7.6 Public API Service

Service HTTP public exposant les endpoints de consultation.

### 7.7 Admin API Service

Service HTTP réservé à l’administration.

### 7.8 API Gateway Integration

Couche de gestion des clés, quotas, trafic, journalisation et cache.

### 7.9 Metrics & Logs

Composant qui collecte métriques, erreurs, usages et journaux.

---

## 8. Contrat général de l’API publique

### 8.1 Style général

- API REST
- JSON UTF-8
- horodatages en ISO 8601
- pagination par `page` et `page_size` dans la V1
- réponses enveloppées de manière stable

### 8.2 Versionnement

L’API doit être versionnée par chemin :

- `/v1/...`

### 8.3 En-têtes obligatoires de réponse

- `Content-Type: application/json; charset=utf-8`
- `X-Request-Id`
- `X-RateLimit-Limit` si auth ou quotas actifs
- `X-RateLimit-Remaining` si quotas actifs
- `X-RateLimit-Reset` si quotas actifs

### 8.4 En-têtes optionnels

- `ETag`
- `Cache-Control`
- `Last-Modified`

### 8.5 Authentification publique

Trois modes possibles :

- public anonyme ;
- clé d’API optionnelle ;
- clé d’API obligatoire.

Clé transmise par défaut dans :

- `X-API-Key`

---

## 9. Schéma public minimal

### 9.1 Schéma `Record`

```json
{
  "id": "string",
  "type": "string",
  "title": "string|null",
  "subtitle": "string|null",
  "description": "string|null",
  "creators": [
    {
      "name": "string",
      "role": "string|null",
      "identifier": "string|null"
    }
  ],
  "contributors": [
    {
      "name": "string",
      "role": "string|null",
      "identifier": "string|null"
    }
  ],
  "date": {
    "display": "string|null",
    "sort": "string|null",
    "start": "string|null",
    "end": "string|null"
  },
  "languages": ["string"],
  "subjects": ["string"],
  "keywords": ["string"],
  "collection": {
    "id": "string|null",
    "label": "string|null"
  },
  "holding_institution": {
    "id": "string|null",
    "label": "string|null"
  },
  "identifiers": {
    "source_id": "string|null",
    "ark": "string|null",
    "doi": "string|null",
    "isbn": "string|null",
    "issn": "string|null",
    "call_number": "string|null"
  },
  "links": {
    "source": "string|null",
    "thumbnail": "string|null",
    "preview": "string|null",
    "iiif_manifest": "string|null",
    "iiif_image": "string|null",
    "rights": "string|null"
  },
  "media": [
    {
      "type": "image|audio|video|text|pdf|other",
      "url": "string",
      "label": "string|null"
    }
  ],
  "rights": {
    "label": "string|null",
    "uri": "string|null",
    "license": "string|null"
  },
  "availability": {
    "public": true,
    "digital": true,
    "iiif": false
  },
  "raw_identifiers": ["string"],
  "raw_fields": {},
  "backend": {
    "engine": "elasticsearch|opensearch|solr|other",
    "index_or_collection": "string|null"
  },
  "timestamps": {
    "indexed_at": "string|null",
    "updated_at": "string|null"
  }
}
```

### 9.2 Règles de schéma

- `id` est obligatoire.
- `type` est obligatoire.
- `title` peut être `null` si la donnée source ne l’a pas.
- `raw_fields` n’est exposé que si le profil de sécurité l’autorise.
- `backend` n’est pas exposé aux clients publics par défaut ; il peut être activé en mode expert.

---

## 10. Schémas de réponse API publique

### 10.1 `SearchResponse`

```json
{
  "meta": {
    "request_id": "string",
    "page": 1,
    "page_size": 20,
    "returned": 20,
    "total": 1234,
    "has_next": true,
    "sort": "relevance",
    "query_time_ms": 32
  },
  "query": {
    "q": "manuscrit enluminé",
    "filters": {
      "type": ["manuscript"],
      "language": ["fre"]
    }
  },
  "facets": [
    {
      "name": "type",
      "label": "Type",
      "buckets": [
        { "value": "manuscript", "count": 87 },
        { "value": "book", "count": 30 }
      ]
    }
  ],
  "items": [
    {
      "id": "rec_001",
      "type": "manuscript",
      "title": "Heures à l’usage de Paris",
      "description": "string",
      "date": {
        "display": "XVe siècle",
        "sort": "1450"
      },
      "links": {
        "thumbnail": "https://...",
        "source": "https://...",
        "iiif_manifest": "https://..."
      }
    }
  ],
  "links": {
    "self": "/v1/search?q=manuscrit&page=1&page_size=20",
    "next": "/v1/search?q=manuscrit&page=2&page_size=20",
    "prev": null
  }
}
```

### 10.2 `RecordResponse`

```json
{
  "meta": {
    "request_id": "string"
  },
  "item": {}
}
```

### 10.3 `FacetResponse`

```json
{
  "meta": {
    "request_id": "string",
    "query_time_ms": 12
  },
  "facets": [
    {
      "name": "language",
      "label": "Langue",
      "buckets": [
        { "value": "fre", "count": 200 },
        { "value": "lat", "count": 54 }
      ]
    }
  ]
}
```

### 10.4 `ErrorResponse`

```json
{
  "error": {
    "code": "invalid_parameter",
    "message": "Parameter page_size exceeds allowed maximum",
    "details": {
      "parameter": "page_size",
      "max_allowed": 100
    },
    "request_id": "string"
  }
}
```

Le document OpenAPI public déclare cette enveloppe (`ErrorResponse`) pour les réponses `4XX` et `5XX` de chaque opération publique, y compris le `422` d'un paramètre invalide ; un validateur indépendant (`openapi-spec-validator`) vérifie en CI le document et des réponses réelles (décision I-57).

---

## 11. Endpoints publics obligatoires

### 11.1 `GET /v1/search`

#### But

Recherche dans les records publics exposés.

#### Paramètres autorisés

- `q`: string, optionnel, recherche plein texte simple
- `page`: integer >= 1, défaut 1
- `page_size`: integer >= 1, borné par profil
- `sort`: string, valeurs autorisées par configuration
- `facet`: string répétable, demande explicite de facettes
- `include_fields`: string CSV optionnel, liste blanche uniquement
- `type`: string répétable
- `collection`: string répétable
- `language`: string répétable
- `institution`: string répétable
- `date_from`: string ou integer selon mapping
- `date_to`: string ou integer selon mapping
- `subject`: string répétable
- `has_digital`: boolean
- `has_iiif`: boolean
- `cursor`: non supporté en V1, réservé futur

#### Règles métier

- Si `q` est absent, l’endpoint peut soit retourner tous les résultats paginés, soit refuser selon configuration.
- `page_size` doit être borné par profil.
- Les filtres doivent être appliqués uniquement sur les champs whitelistés.
- `include_fields` ne peut pas demander un champ non exposé.
- `sort` ne peut prendre que des valeurs autorisées.
- `facet` ne peut porter que sur des facettes autorisées.
- Aucun paramètre ne doit être injecté tel quel dans le backend.
- Toute requête doit passer par le Query Policy Engine.

#### Valeurs de tri recommandées

- `relevance`
- `date_asc`
- `date_desc`
- `title_asc`
- `title_desc`
- `updated_desc`

#### Comportement backend

- Le service construit une représentation intermédiaire `NormalizedQuery`.
- L’adapter traduit `NormalizedQuery` vers la syntaxe backend.
- Le résultat brut backend est mappé vers `SearchResponse`.

#### Cas de refus

- `page_size` trop grand → `400`
- tri non autorisé → `400`
- facette interdite → `400`
- clé invalide → `401`
- quota dépassé → `429`

### 11.2 `GET /v1/records/{id}`

#### But

Retourner une notice publique complète par identifiant.

#### Paramètres

- `id` dans le chemin, obligatoire
- `include_raw`: boolean, autorisé seulement en mode expert/admin

#### Règles métier

- L’identifiant doit être résolu vers la source réelle.
- Si l’objet n’existe pas → `404`.
- Si l’objet existe mais n’est pas public → `404` par défaut, ou `403` si profil expert.
- La réponse doit contenir le `Record` normalisé.
- Les liens IIIF doivent être inclus s’ils existent et sont autorisés.

### 11.3 `GET /v1/facets`

#### But

Retourner des distributions de facettes sur un périmètre de recherche.

#### Paramètres

Même base que `/v1/search` avec :

- `facet`: obligatoire, répétable
- `page`: non autorisé
- `page_size`: non autorisé

#### Règles métier

- Si aucun `facet` n’est fourni → `400`.
- Seules les facettes whitelistées sont autorisées.
- Le nombre de buckets par facette est borné par profil et configuration.
- Les facettes doivent être calculées sur le jeu filtré.

### 11.4 `GET /v1/livez` et `GET /v1/readyz`

#### But

Sondes d'exploitation, anonymes et minimales.

#### Réponses

- `GET /v1/livez` : `{"status": "ok"}` tant que le processus répond ; aucun appel au backend.
- `GET /v1/readyz` : `{"status": "ready"}` quand l'index configuré répond à une recherche ; sinon `503` (`not_ready`) avec `Retry-After`. Une publication qui ne sert pas (pas encore publiée, ou suspendue) n'est pas prête non plus : `503` (`not_ready`), sans dire pourquoi ni interroger la source (décision I-59, spec V1 OPS-05). La santé du reste du cluster n'entre pas en compte ; la réponse est mise en cache quelques secondes, si bien qu'un afflux de sondes coûte au plus une recherche par période.

#### Règles métier

- Ces endpoints n'exposent ni secret, ni nom de cluster, ni version, ni index : le détail (santé du cluster, état de l'index) est sur `GET /admin/v1/status`, derrière la clé admin.
- Les sondes Kubernetes utilisent `livez` (liveness) et `readyz` (readiness) ; le healthcheck Docker utilise `livez` pour qu'une panne du backend ne fasse pas redémarrer le conteneur.

### 11.5 `GET /v1/openapi.json`

#### But

Retourner la spécification OpenAPI générée dynamiquement ou statiquement.

#### Règles métier

- La spec doit refléter les champs, filtres et facettes activés.
- Les endpoints non activés ne doivent pas y figurer.
- Les exemples doivent correspondre à la configuration réelle.
- Seul un appelant qui passe la porte de publication (statut, clé,
  capacité `search`, comme `/v1/schema`) reçoit le contrat de l'instance ;
  tout autre reçoit le document générique, construit sans appeler le
  backend.

---

## 12. Endpoints publics optionnels V1

### 12.1 `GET /v1/collections`

Retourne les collections publiques exposées.

### 12.2 `GET /v1/suggest`

Retourne des suggestions simples d’autocomplétion.

#### Paramètres

- `q`: obligatoire
- `field`: optionnel, liste blanche
- `size`: borné

### 12.3 `GET /v1/manifest/{id}`

Retourne ou redirige vers un manifest IIIF si configuré.

#### Modes possibles

- `proxy` : l’API renvoie le manifest récupéré en amont
- `redirect` : l’API redirige vers l’URL manifest source
- `link-only` : l’API renvoie un JSON avec le lien

### 12.4 `GET /v1/schema`

Expose le schéma public actif de la ressource `Record`.

Le schéma et l'OpenAPI de l'instance (`/v1/openapi.json`) décrivent les
paramètres que la publication approuve **et** que la source sait servir
(spec V1, CON-06). Une capacité absente de la source (recherche plein
texte, lecture d'une notice, filtres, facettes, tris, suggestions, bornes
de dates, énumération pour OAI-PMH) retire le paramètre ou la route, que
`unavailable` nomme ; l'appeler quand même renvoie `400
unsupported_operation` avec la capacité en détail, jamais un `200` vide.
Une profondeur au-delà de la fenêtre mesurée de la source
(`max_result_window`) est refusée de même. Les capacités ne sont
demandées à la source qu'une fois l'appelant autorisé et la requête
valide, et jamais tant que rien n'est publié.

---

## 13. Admin API

Tous les endpoints d’administration doivent être sous `/admin/v1/...`.

Authentification obligatoire.

### 13.1 `POST /admin/v1/setup/detect`

#### But

Détecter le backend.

#### Entrée

```json
{
  "url": "https://backend.example.org",
  "auth": {
    "type": "none|basic|api_key|bearer",
    "username": "string|null",
    "password": "string|null",
    "api_key": "string|null",
    "token": "string|null"
  }
}
```

#### Sortie

```json
{
  "detected": true,
  "engine": "elasticsearch",
  "version": "8.x",
  "collections": ["catalogue_public"],
  "capabilities": {
    "search": true,
    "facets": true,
    "highlight": false,
    "suggest": true
  }
}
```

### 13.2 `POST /admin/v1/setup/scan-fields`

#### But

Scanner un index ou une collection pour proposer un mapping.

#### Entrée

```json
{
  "source": "catalogue_public",
  "sample_size": 100
}
```

#### Sortie

Liste des champs observés, types estimés, taux de remplissage.

### 13.3 `POST /admin/v1/setup/create-config`

#### But

Créer une configuration de projet.

#### Entrée

Doit inclure :

- backend choisi
- source choisie
- security profile
- mapping des champs
- facettes autorisées
- tris autorisés
- auth publique

#### Sortie

Configuration persistée + validation.

### 13.4 `GET /admin/v1/config`

Retourne la configuration active.

### 13.5 `PUT /admin/v1/config`

Met à jour la configuration active.

### 13.6 `POST /admin/v1/config/validate`

Valide la configuration sans l’appliquer.

### 13.7 `POST /admin/v1/keys`

Crée une clé d’API.

### 13.8 `GET /admin/v1/keys`

Liste les clés existantes.

### 13.9 `DELETE /admin/v1/keys/{key_id}`

Révoque une clé.

### 13.10 `PATCH /admin/v1/keys/{key_id}`

Met à jour quotas, label, statut.

### 13.11 `GET /admin/v1/usage`

Retourne statistiques d’usage.

### 13.12 `GET /admin/v1/logs`

Retourne un échantillon de logs filtrables.

### 13.13 `POST /admin/v1/test-query`

Exécute une requête test via le Query Policy Engine et renvoie la traduction backend ainsi que le résultat normalisé.

### 13.14 `GET /admin/v1/status`

Retourne statut complet du service.

### 13.15 `POST /admin/v1/export-config`

Exporte la config en YAML ou JSON.

### 13.16 `POST /admin/v1/import-config`

Importe une config existante.

### 13.17 `GET /admin/v1/dashboard`

Rend le tableau de bord (spec V1 §13.1, lot L6-d), la même donnée que la
page `/admin/ui` : `generated_at` et `zones`, sept zones dans cet ordre
(`publication`, `source`, `collections`, `sync`, `usage`, `security`,
`maintenance`). Chaque zone porte `id`, `level` (le plus grave de ses
indicateurs, `inconnu` si elle n'en a aucun) et `indicators`. Chaque
indicateur porte `id`, `level` (`ok`, `conseil`, `incident`, `inconnu`),
`message` (`<id>.<état>`, clé stable traduite par l'interface),
`measured_at` (date ISO 8601 de la mesure, `null` seulement pour
`inconnu`), `value` (les grandeurs mesurées), `action` et `href` (l'action
proposée, ou `null`). Un indicateur `ok` exige une mesure exécutée et
datée ; ce qui n'est pas mesuré vaut `inconnu`. Aucun nombre de notices
privées n'est déduit.

### 13.18 `POST` et `DELETE /admin/v1/support-level/acknowledgement`

`POST` acquitte un niveau C mesuré (décision I-2), corps
`{"reason": "<10 à 1000 caractères>"}` : nouvelle révision portant
`publication.level_override` (`reason`, `acknowledged_at`, `source`
apposée par le serveur), par le seul chemin d'application ; `409
level_c_not_measured` si la dernière vérification de la source n'a pas
mesuré le niveau C. `DELETE` retire l'acquittement (nouvelle révision) ;
`409 conflict` s'il n'y en a pas, `400 support_level_refused` tant qu'une
source de niveau C est servie.

### 13.19 `/admin/v1/retirement` (retirer Silene)

La page « Retirer Silene » (`/admin/ui/retire`, spec V1 §13.4, lot L6-g)
et ces routes, clé d'administration requise. Aucune n'écrit dans la
source.

- `GET /admin/v1/retirement` : où en est chaque action (`publication`,
  `keys` comptées par état, `jobs` avec `halted`, `mirror`), le type
  d'installation (`desktop`, `server`, `other`), le dossier de données et
  `erase` (`available`, `reason`).
- `POST /admin/v1/retirement/unpublish` : statut `unpublished` par une
  nouvelle révision de configuration (motif `unpublish`). Ce n'est pas la
  suspension d'urgence : aucun statut n'est gardé pour reprendre
  (`resume_status` nul) ; republier repasse par l'assistant. Idempotent.
- `POST /admin/v1/retirement/revoke-keys` : toutes les clés partenaires
  révoquées d'un coup, leurs sessions supprimées, l'époque de publication
  avancée ; les clés d'administration restent.
- `POST /admin/v1/retirement/stop-jobs` : toutes les synchronisations non
  terminées annulées, et plus aucune lancée (planificateur, maintenance,
  opérateur : `409 jobs_halted`) jusqu'à
  `POST /admin/v1/retirement/resume-jobs`, y compris après un
  redémarrage. Une sauvegarde en attente ou en cours continue, et de
  nouvelles restent possibles : c'est l'export de l'exploitant.
- `POST /admin/v1/retirement/delete-mirror` : arrête d'abord les
  synchronisations, puis supprime toute la copie en une transaction ;
  chaque identifiant déjà servi, et lui seul, reçoit une notice de
  suppression OAI-PMH (décision I-7). `409 no_mirror` hors mode miroir,
  `409 jobs_running` si une synchronisation ne s'est pas arrêtée.
- `GET /admin/v1/retirement/export-config` : la configuration active en
  YAML, sans secret. La sauvegarde complète est `POST /admin/v1/backups`.
- `POST /admin/v1/retirement/erase`, corps `{"confirm": "ERASE"}` (ou
  `EFFACER`) : l'application de bureau seulement (décision I-38). `202`,
  puis le lanceur arrête son serveur, efface son dossier de données et se
  ferme. Refus sans rien effacer : `409 erase_unavailable` (pas le
  lanceur de bureau), `400 erase_not_confirmed` (mot absent ou faux),
  `409 erase_refused` avec `details.reason` (`not_desktop_home`,
  `missing`, `symlink`, `not_a_directory`, `foreign_layout`,
  `mount_point`, `special_file`) : le dossier n'est pas celui du bureau,
  contient un lien ou autre chose que ce que Silene écrit.

Sur un serveur, la page donne les commandes : `silene backup create`,
puis `uninstall.sh --purge --backup-to DIR` (archive Linux).

### 13.20 `/admin/v1/config/revisions` et `/admin/v1/config/import` (historique)

L'historique des révisions de configuration (OPS-01, décisions I-31,
I-32, I-39, lot L6-b), clé d'administration requise ; la page
`/admin/ui/config/history` et `silene config` font de même.

- `GET /admin/v1/config/revisions` : les révisions gardées (numéro, date,
  `origin`, `reason`, `key_id`, statut et révision de publication),
  l'active, et l'état de la graine (`SILENE_CONFIG_SEED` : déclarée,
  changée depuis son dernier import).
- `GET /admin/v1/config/revisions/{n}` : une révision, secrets masqués ;
  `404 not_found` sinon.
- `POST /admin/v1/config/revisions/{n}/rollback`, corps facultatif
  `{"reason": "...", "confirm": {"active": a, "target": "n"}}` : une
  révision n+1 au contenu de n, jamais un numéro réutilisé.
- `POST /admin/v1/config/import`, même corps : une révision n+1 au
  contenu de la graine déclarée (jamais d'un chemin reçu par l'API ;
  `409 seed_not_declared` sans graine).

Règles communes : l'état de service de l'active est gardé (publié,
suspendu avec sa raison, dépublié) ; la base d'état
(`storage.sqlite_path`) aussi (I-39) : quand la cible en nommait une
autre, la réponse le dit dans `warnings` et `installation_kept`
(`path`, `kept`, `named`), rien n'est refusé. Une cible plus large que
l'active sur un axe (accès, périmètre, champs, capacités anonymes,
OAI-PMH, source, autre) est refusée sans la confirmation de la paire
exacte (`409 rollback_widens`, `409 import_widens`, avec `details.confirm`
et `details.axes`). Une cible qui lit le secret de la source dans une
variable d'environnement que l'active n'utilise pas pour la même origine
est refusée (`409 credentials_not_carried`). Une révision écrite depuis
par un autre processus est `409 conflict`. Chaque révision porte le
`key_id` et le motif de qui l'a écrite.

---

## 14. Politique de dérive de schéma et erreurs de mapping

Le système doit traiter explicitement la disparition, le renommage ou l’incompatibilité de champs backend après une évolution d’index, de collection ou de schéma.

### 14.1 États possibles d’un champ mappé

Chaque champ configuré doit être classé à l’exécution dans l’un des états suivants :

- `ok` : le champ existe et son type est compatible ;
- `missing` : le champ n’existe plus dans la source ;
- `incompatible_type` : le champ existe mais son type n’est plus compatible avec le mapping ;
- `empty_source` : le champ existe mais ne contient plus de valeur exploitable dans l’échantillon courant ;
- `degraded` : le champ peut être partiellement interprété mais avec perte d’information.

### 14.2 Politique obligatoire par niveau de criticité

Chaque entrée de mapping doit pouvoir déclarer une criticité :

- `required` : si le champ est `missing` ou `incompatible_type`, la configuration est considérée invalide pour les endpoints qui en dépendent ;
- `recommended` : le champ peut être omis de la réponse, mais un avertissement doit être produit ;
- `optional` : le champ peut disparaître silencieusement de la charge utile, mais un événement doit être journalisé.

### 14.3 Comportement d’exécution

- Le système ne doit jamais inventer une valeur de remplacement non documentée.
- Si un champ `required` servant à `id` ou `type` devient indisponible, le service doit passer en état `degraded` ou `error` selon le nombre d’endpoints affectés.
- Si un champ `required` non structurel disparaît, les endpoints dépendants doivent renvoyer une erreur de type `configuration_error` jusqu’à correction ou remapping.
- Si un champ `recommended` disparaît, le record reste servi sans ce champ, avec émission d’un avertissement admin visible dans `/admin/v1/status` et `/admin/v1/logs`.
- Si un champ `optional` disparaît, le record reste servi sans ce champ et un log de niveau `warning` doit être produit au plus une fois par fenêtre de temps configurable pour éviter le bruit.
- Les fallbacks silencieux ne sont autorisés que pour les champs explicitement marqués `optional`.

### 14.4 Endpoints d’observabilité associés

L’Admin API doit exposer :

- un résumé des mappings dégradés dans `/admin/v1/status` ;
- la liste détaillée des champs affectés dans un sous-objet `mapping_health` ;
- un endpoint optionnel `/admin/v1/mapping/health` pour inspection fine.

### 14.5 Validation préventive

Le système doit exécuter périodiquement ou au démarrage un contrôle de compatibilité du mapping avec la source.

Une modification détectée doit produire :

- un statut `ok`, `warning` ou `error` ;
- une liste des champs impactés ;
- une recommandation d’action.

---

## 15. Modèle de configuration

Le produit doit persister une configuration déclarative.

### 15.1 Exemple YAML

Exemple d'intention, antérieur à la mise en œuvre. Le format effectif est
celui de `examples/config.yaml` ; en particulier, l'accès public et
l'exposition des champs relèvent du bloc `publication` (§19.3).

```yaml
project:
  name: silene-public-api
  api_version: v1

backend:
  engine: elasticsearch
  url: https://search.example.org
  auth:
    type: api_key
    api_key_env: BACKEND_API_KEY
  source: catalogue_public

security:
  profile: prudent
  public_access: true
  require_api_key: false
  rate_limit_per_minute: 60
  page_size_default: 20
  page_size_max: 50

exposure:
  allow_empty_query: false
  allow_raw_fields: false
  include_backend_metadata: false

mapping:
  id:
    path: id
    criticality: required
  type:
    path: doc_type
    criticality: required
  title:
    path: title
    criticality: recommended
  description:
    path: abstract
    criticality: optional
  creators:
    - path: creator
      mode: split_list
      criticality: optional
  date_display:
    path: date_display
    criticality: recommended
  date_sort:
    path: date_sort
    criticality: recommended
  subjects:
    path: subjects
    criticality: optional
  language:
    path: lang
    criticality: optional
  collection_id:
    path: collection_id
    criticality: optional
  collection_label:
    path: collection_label
    criticality: optional
  source_url:
    path: permalink
    criticality: recommended
  thumbnail_url:
    path: thumbnail
    criticality: optional
  iiif_manifest_url:
    path: manifest_url
    criticality: optional

filters:
  allowed:
    - type
    - collection
    - language
    - date_from
    - date_to
    - subject

facets:
  allowed:
    - type
    - collection
    - language

sorts:
  allowed:
    - relevance
    - date_desc
    - title_asc
```

---

## 16. Représentation intermédiaire obligatoire

Le système doit créer une structure intermédiaire indépendante du backend.

### 16.1 `NormalizedQuery`

```json
{
  "text": "manuscrit enluminé",
  "page": 1,
  "page_size": 20,
  "sort": "relevance",
  "filters": {
    "type": ["manuscript"],
    "language": ["fre"],
    "date_from": "1400",
    "date_to": "1500"
  },
  "facets": ["type", "language"],
  "include_fields": ["id", "title", "date", "links.thumbnail"]
}
```

Aucun adapter n’a le droit de recevoir directement les paramètres HTTP bruts.

---

## 17. Interface des adaptateurs backend

Chaque adapter doit implémenter l’interface suivante.

### 17.1 Méthodes obligatoires

- `detect(connection_config) -> DetectionResult`  
  Détecte si le backend correspond à l’adapter.

- `health(connection_config) -> BackendHealth`  
  Retourne l’état synthétique du backend.

- `list_sources(connection_config) -> list[SourceInfo]`  
  Retourne les index/collections sélectionnables.

- `scan_fields(connection_config, source, sample_size) -> list[FieldProfile]`  
  Retourne les champs détectés et leurs types probables.

- `validate_mapping(connection_config, source, mapping_config) -> MappingValidationResult`  
  Valide que les champs configurés existent et sont exploitables.

- `search(connection_config, source, normalized_query, runtime_config) -> RawSearchResult`  
  Exécute la recherche.

- `get_record(connection_config, source, id, runtime_config) -> RawRecordResult`  
  Retourne un enregistrement brut.

- `get_facets(connection_config, source, normalized_query, runtime_config) -> RawFacetResult`  
  Retourne les facettes.

- `suggest(connection_config, source, q, field, size, runtime_config) -> RawSuggestResult`  
  Optionnel, sinon `NotImplemented`.

- `translate_query(normalized_query, runtime_config) -> dict`  
  Retourne la forme native de la requête pour debug/admin.

### 17.2 Contraintes

- Un adapter ne doit jamais désactiver les bornes de sécurité du Query Policy Engine.
- Un adapter doit fonctionner uniquement en lecture.
- Un adapter doit renvoyer des erreurs typées et normalisées.

---

## 18. Règles de mapping de champs

### 18.1 Modes de mapping supportés

- `direct`
- `constant`
- `split_list`
- `join_list`
- `first_non_empty`
- `template`
- `nested_object`
- `date_parser`
- `boolean_cast`
- `url_passthrough`

### 18.2 Exemple

Si le backend a :

- `creator_name`
- `creator_role`

Le mapper doit pouvoir produire :

```json
{
  "creators": [
    {
      "name": "Jean Dupont",
      "role": "author"
    }
  ]
}
```

### 18.3 Dates

Le mapper doit pouvoir gérer :

- chaîne d’affichage ;
- valeur de tri ;
- bornes `start` / `end`.

---

## 19. Query Policy Engine

Le Query Policy Engine est obligatoire. Il constitue le cœur de sécurité fonctionnelle.

### 19.1 Fonctions obligatoires

- `parse_http_request(request) -> RawClientQuery`  
  Lit les paramètres HTTP.

- `normalize(raw_query, runtime_config) -> NormalizedQuery`  
  Transforme les paramètres vers la forme intermédiaire.

- `validate(normalized_query, runtime_config) -> ValidationResult`  
  Vérifie la conformité.

- `apply_profile_limits(normalized_query, runtime_config) -> NormalizedQuery`  
  Applique limites de taille, facettes, tris, etc.

- `compute_cache_key(normalized_query, runtime_config) -> string`  
  Calcule une clé de cache stable.

- `redact_for_logs(normalized_query) -> dict`  
  Produit une représentation journalisable sans secret.

### 19.2 Règles obligatoires

- limiter `page_size`
- limiter le nombre de filtres
- limiter le nombre de facettes
- interdire les champs inconnus
- interdire les opérateurs non supportés
- interdire les requêtes backend natives
- normaliser booléens et dates
- produire des messages d’erreur explicites

### 19.3 Politique de publication (lot V1 L1)

La politique de publication (bloc `publication`) s'applique avant le
moteur de politique de requête, sur toutes les surfaces publiques.

- **Statut** : `unpublished` (défaut d'une installation neuve : toute
  route publique hors sondes répond `503 unpublished` sans appeler le
  backend), `private` (clés portant `preview`), `partners` (toute clé
  partenaire), `public` (les anonymes reçoivent
  `anonymous_capabilities`, `search` par défaut), `suspended`
  (`503 publication_suspended` partout ; la reprise restaure le statut
  antérieur, `409 conflict` si rien n'est suspendu).
- **Périmètre** : une visibilité déclarée est exigée pour tout statut
  qui sert des notices (`field_predicate`, ou `verified_public_surface`
  avec sa justification). Une collection est un alias/index ou un
  prédicat sur un champ (D-3). Le prédicat de visibilité, et celui des
  collections demandées par `?collection=`, est compilé dans chaque
  requête backend : recherche, facettes, suggestions, lecture de notice,
  listes et `GetRecord`/`Identify` OAI-PMH (D-4). Seule la politique
  émet les objets de périmètre que les adaptateurs acceptent. Une notice
  hors périmètre reçoit un `404` identique à celui d'une notice absente.
- **Collections publiées** (I-37) : chaque entrée de
  `publication.scope.collections` porte `id`, `label`, `predicate`
  facultatif et `published` (vrai par défaut). En mode miroir le magasin
  garde toutes les collections de la source ; seules les publiées sont
  servies. Une notice servie qui ne figure plus dans aucune collection
  publiée devient une suppression OAI-PMH (I-7) à l'ouverture suivante de
  la publication, quoi qui l'ait fermée entre-temps (redémarrage,
  suspension, dépublication) ; recochée, elle n'est plus supprimée.
- **Champs** : chaque champ public porte ses usages approuvés
  (`display`, `search`, `filter`, `facet`, `sort`, `suggest`). Les listes
  de tris, facettes, filtres, `include_fields`, les champs de recherche
  et le champ de suggestion en dérivent. Tout usage autre que l'affichage
  exige l'affichage. Un champ découvert dans l'index
  ne reçoit aucun usage. Un usage non approuvé est refusé et n'atteint
  jamais le backend.
- **Révision** : `publication.revision` est gérée par le serveur et
  augmente à chaque changement du bloc ; ETags et jetons de reprise
  OAI-PMH la portent.
- **Application unique** : API d'administration, import, formulaire et
  assistant passent par le même service ; une configuration qui sert des
  notices est vérifiée contre l'index (`_field_caps`) et refusée en cas
  de problème bloquant (`400 capability_check_failed`). La bascule est
  un compare-and-swap : une modification préparée pendant qu'une autre
  s'appliquait (une suspension d'urgence) est refusée (`409 conflict`).

---

## 20. Profils de sécurité

### 20.1 Profil prudent

- `allow_empty_query = false`
- `public_access = true`
- `require_api_key = false` configurable
- `page_size_default = 20`
- `page_size_max = 50`
- `max_facets = 3`
- `max_buckets_per_facet = 20`
- `cache_enabled = true`
- `rate_limit_per_minute = 60`
- tris très limités

### 20.2 Profil standard

- `allow_empty_query = true` configurable
- `page_size_max = 100`
- `max_facets = 5`
- `max_buckets_per_facet = 50`
- quotas plus ouverts

### 20.3 Profil diffusion

- conçu pour partenaires ou gros usages
- nécessite clé d’API
- quotas plus élevés
- cache renforcé
- observabilité plus détaillée

### 20.4 Profil expert

- debug avancé
- plus de personnalisation
- jamais de requête libre native

---

## 21. Gestion des clés d’API

### 21.1 Modèle `ApiKey`

```json
{
  "id": "key_001",
  "label": "Portail de recherche universitaire",
  "status": "active|revoked|suspended",
  "created_at": "string",
  "expires_at": "string|null",
  "quota": {
    "requests_per_minute": 120,
    "requests_per_day": 20000
  },
  "permissions": {
    "public_search": true,
    "record_read": true,
    "facets": true,
    "suggest": false,
    "admin": false
  }
}
```

### 21.2 Règles

- la valeur secrète de la clé ne doit être affichée qu’une seule fois à la création ;
- seule l’empreinte doit être stockée ;
- les clés doivent pouvoir être révoquées immédiatement ;
- le système doit associer l’usage à une clé quand elle existe.

### 21.3 Capacités et quota (lot V1 L1)

Le modèle ci-dessus est l'intention d'origine ; la mise en œuvre retient :

- un rôle `public` ou `admin` ; une clé d'administration est refusée
  (`403`) sur l'API publique ;
- des capacités : `search` (recherche, notices, facettes, suggestions,
  collections, schéma), `csv` (export CSV), `oai` (OAI-PMH), `preview`
  (accès quand la publication est `private`) ;
- un `quota` optionnel : nombre de requêtes par fenêtre de limitation,
  propre à la clé ;
- une clé invalide reçoit toujours un `401`, jamais l'accès anonyme ;
- `POST /admin/v1/keys` et `PUT /admin/v1/keys/{key_id}/access` règlent
  capacités et quota.

---

## 22. Gestion du cache

### 22.1 Cache HTTP

- GET uniquement
- basé sur la requête normalisée
- invalide si la config change

### 22.2 Cache applicatif

Optionnel, mais recommandé pour :

- `/search`
- `/facets`
- `/collections`
- `/openapi.json`

### 22.3 Paramètres recommandés

- TTL court pour `/search`
- TTL moyen pour `/facets`
- TTL long pour `/openapi.json`

---

## 23. Journalisation et observabilité

### 23.1 À journaliser

- `request_id`
- `endpoint`
- temps de réponse
- code HTTP
- clé d’API ou anonymisé
- backend ciblé
- taille de réponse
- erreur éventuelle

### 23.2 À ne jamais journaliser

- valeur secrète des clés
- credentials backend
- payloads sensibles non nécessaires

### 23.3 Métriques minimales

- nombre de requêtes par endpoint
- taux d’erreur
- p50 / p95 de latence
- top filtres utilisés
- top facettes utilisées
- top clés par volume

---

## 24. Codes d’erreur normalisés

Le système doit toujours répondre avec un code métier stable.

### 24.1 Liste minimale

- `invalid_parameter`
- `missing_parameter`
- `invalid_api_key`
- `quota_exceeded`
- `concurrency_exceeded` (trop de requêtes à la fois d'un même sujet, I-61)
- `forbidden`
- `not_found`
- `backend_unavailable`
- `not_ready` (sonde `/v1/readyz`)
- `unsupported_backend` (l'URL ne répond pas comme le moteur configuré)
- `unsupported_backend_version`
- `configuration_error`
- `unsupported_operation`
- `unpublished` (rien n'est publié)
- `publication_suspended` (suspension d'urgence)
- `capability_check_failed` (l'index ne peut pas servir la configuration)
- `support_level_refused` (niveau D, ou niveau C sans acquittement expert, décision I-2)
- `level_c_not_measured` (acquittement demandé sans niveau C mesuré par la dernière vérification, lot L6-d)
- `publication_changed` (la publication a été restreinte pendant la requête : réessayer, décision DP-12)
- `conflict` (reprise sans suspension)
- `imports_unavailable` (Silene lit un moteur : les imports exigent `backend.type: mirror`, décisions D-2 et I-15)
- `mirror_empty` (publier le magasin exige une génération active, décision I-15)
- `publication_rebuilding` (503 : une source a été construite avec une autre projection, reconstruction en cours, décision I-15)
- `resync_required` (une synchronisation incrémentale ou par ajout refuse une génération d'une autre projection, décision I-15)
- `projection_changed` (la publication a changé pendant la synchronisation, décision I-15)
- `visibility_stale` (la visibilité d'une source n'a pas été revérifiée à temps : reprise et publication refusées, décision I-15)
- `store_busy` (503 + `Retry-After` : une liste OAI-PMH attend plus de 5 s une synchronisation en cours de validation, décision I-15)
- `store_corrupt` (500 : plusieurs enregistrements publiés du magasin partagent un identifiant ; l'invariant d'un enregistrement par identifiant est rompu et aucun n'est choisi en silence, décision I-15)
- `upload_required` (une source fichier se synchronise par téléversement)
- `run_required` (une source OAI-PMH se synchronise en la lançant, pas par téléversement)
- `sample_unavailable` (une source fichier ne s'échantillonne pas : Silene ne garde aucun fichier téléversé, lot L4-c)
- `mapping_invalid` (mapping proposé refusé : champ public inconnu, règle invalide, champ obligatoire sans valeur dans l'échantillon ou configuration invalide, lot L4-c)
- `source_busy` (suppression d'une source dont un job n'est pas terminé, décision I-15)
- `visibility_undeclared` (synchronisation refusée tant que la visibilité n'est pas déclarée)
- `no_active_generation` (synchronisation incrémentale sans rien de publié pour la source)
- `full_only` (une source Omeka S se synchronise en complet ou en reconstruction seulement : son API ne date pas les suppressions, lot L4-b ; de même une source SRU, qui ne liste ni changements ni suppressions, lot L5-a, et une source CollectiveAccess, dont la recherche GraphQL ne liste pas les suppressions, lot L5-i)
- `acknowledgement_required` (400 : une source `sru` n'est créée qu'avec `acknowledge: true`. SRU ne connaît ni public ni privé et Silene publie tout ce que la base répond anonymement ; le texte nomme le Zebra de Koha, bogue 42952, et renvoie à l'OAI-PMH, décision I-40, lot L5-a)
- `acknowledgement_required` (400, de même : des codes d'accès CollectiveAccess autres que `1` sont un élargissement, refusé sans `acknowledge: true`, décisions I-32, I-45, lot L5-i)
- `source_access_breach` (502 : CollectiveAccess a répondu un objet hors des codes d'accès publics alors que Silene demandait `checkAccess` ; son filtre n'est pas appliqué, le job échoue et rien de ce qu'il a lu n'est publié, décision I-45, lot L5-i)
- `source_credentials_missing` (409 : aucun compte gardé pour cette source à son adresse, ou un fichier d'une autre source ou d'une autre origine ; rien n'est lu, lot L5-i)
- `support_level_refused` (409 à la synchronisation et à l'échantillon : la source est de niveau D, par exemple un Koha d'une version refusée ou de version illisible ; rien n'est lu, décision I-42, lot L5-d)
- `marc_flavour_mismatch` (409 : les notices Koha lues ne sont pas dans la variante MARC confirmée, ou l'assistant reprend une source Koha dans l'autre variante ; rien n'est écrit, décision I-46, lot L5-d)
- `koha_format_unavailable` (409 : l'OAI-PMH de Koha n'annonce aucun format dans l'espace de noms MARCXML, lot L5-d)
- `koha_items_unavailable` (409 : aucun format MARCXML de Koha ne porte les exemplaires demandés ; réservé à l'élargissement aux exemplaires, reporté, lot L5-d)
- `enumeration_refused` (409 : le serveur SRU refuse `cql.allRecords`, niveau D ; aucune autre requête n'est inventée et rien n'est retiré, décision I-40, lot L5-a)
- `record_schema_mismatch` (502 : une notice SRU arrive dans un autre schéma ou un autre espace de noms que celui demandé ; le job échoue et rien n'est retiré, lot L5-a)
- `id_index_unusable` (409 : l'index d'identifiant exact choisi pour une source SRU ne retrouve pas une notice que la lecture vient de lister, ou en rend d'autres ; rien n'est retiré, lot L5-a)
- `duplicate_identifier` (409 : deux notices différentes d'une base SRU partagent l'identifiant sur lequel Silene les repère, premier `dc:identifier` en Dublin Core, 001 en MARCXML, ou une même réponse le liste deux fois ; il n'est pas unique et relancer n'y change rien ; rien n'est retiré. La même notice, inchangée, revenue sur une page suivante reste `source_changed`, revue du lot L5)
- `source_changed` (la lecture d'une source Omeka S n'est pas cohérente : les pages lues ne totalisent pas le nombre annoncé par la dernière, ou les collections ou les classes ont changé pendant leur lecture ; ou plus de 100 000 notices publiées manquent à une lecture complète, au-delà de ce que Silene revérifie une à une. Rien n'est retiré ; l'opérateur relance la synchronisation, lot L4-b. Un item supprimé pendant la lecture décale les pages suivantes : avant tout retrait, chaque notice publiée que la lecture n'a pas vue est redemandée par identifiant, et seule celle que l'API ne montre plus anonymement est retirée)
- `mirror_full` (le magasin atteint `mirror.max_records`)
- `not_omeka_s` (l'adresse donnée à l'assistant Omeka S ne répond pas comme un site Omeka S d'une version prise en charge, détection confirmée ou probable exigée ; rien n'est créé, lot L4-d)
- `publication_in_service` (l'assistant Omeka S ne remplace pas une publication en service ou suspendue, lot L4-d)
- `other_sources_declared` (l'assistant Omeka S ne reprend pas une configuration qui déclare d'autres sources, lot L4-d)
- `sync_pending` (publier depuis l'assistant Omeka S attend une copie conforme à la configuration en vigueur, lot L4-d)
- `empty_generation` (un résultat vide ne dépublie jamais une source)
- `bad_resumption_token` (le dépôt OAI-PMH refuse le jeton de reprise)
- `invalid_file` (fichier vide, illisible ou mal formé)
- `payload_too_large` (fichier au-delà de 200 Mio)
- `store_unavailable` (SQLite 3.37+ avec FTS5 absent, `SILENE_HOME` sur un partage réseau, ou instance déjà verrouillée)
- `backend_access_denied` (la source refuse nos identifiants)
- `backend_rejected_request` (la source refuse la requête construite)
- `backend_quota_exceeded` (la source demande de ralentir)
- `bad_gateway` (réponse de la source inexploitable)
- `security_undetermined` (visibilité impossible à établir : publication bloquée)
- `invalid_host` (en-tête `Host` hors de l'adresse publique déclarée et de `network.allowed_hosts` ; un nom de boucle locale n'est admis en plus que depuis un pair TCP de boucle locale, sans en-tête de relais, décision I-17 ; la valeur n'est ni renvoyée ni journalisée, lot L7-b)
- `internal_error`

La commande `silene update` (décision I-12, lot L7-b) rend ses refus
sous des codes stables, en JSON avec `--json` : `update_insufficient_space`,
`update_schema_newer`, `update_service_running`, `update_refused`,
`backup_invalid` (rien n'a changé), `update_migration_failed` (données
restaurées), `update_restore_failed` (intervention humaine).

Les sauvegardes et restaurations (`silene backup`, `/admin/v1/backups`,
`/admin/v1/restore`, décisions I-10, I-33, I-34, lot L6-c) ajoutent :
`backup_not_found`, `backup_insufficient_space` et
`restore_insufficient_space` (507, rien n'est écrit), `backup_schema_newer`,
`backup_config_invalid`, `backup_without_configuration`, `backup_in_use`,
`restore_pending` (une restauration est déjà préparée),
`restore_cross_device`, `restore_staging_failed` (rien de ce que Silene sert
n'a changé), `restore_failed` (bascule abandonnée, état précédent gardé),
`restore_not_applied` (démarrage refusé hors `silene run`/`start`/lanceur
tant qu'une restauration préparée attend), `restart_unavailable` (aucun
superviseur ne relancerait Silene) et `credentials_missing` (409 : les
identifiants de la source manquent, comme après une restauration sur une
autre installation, d'une archive téléversée ou d'une archive qui nomme
une autre origine de source : aucune référence `*_env` ni fichier de
secret de cette installation n'y est gardée, OPS-01). Une archive reçue
par `POST /admin/v1/backups/upload` est marquée `uploaded` et n'est
jamais tenue pour une archive de cette installation, quel que soit
l'identifiant que porte son manifeste. L'historique de configuration
(§13.20) ajoute `credentials_not_carried` (409), `seed_not_declared`
(409), `rollback_widens` et `import_widens` (409) ;
`config_service_running` (409) refuse `silene config rollback|import` et
`silene init --force` tant qu'un serveur sert le même dossier de données,
et un serveur qui ne peut prendre son verrou de service refuse de
démarrer (`serving_lock_unavailable`).

Retirer Silene (`/admin/v1/retirement`, §13.19, lot L6-g) ajoute :
`jobs_halted` (409 : synchronisations arrêtées, à reprendre d'abord),
`jobs_running` (409), `no_mirror` (409 : pas de copie hors mode miroir),
`erase_unavailable` (409), `erase_not_confirmed` (400) et `erase_refused`
(409, avec `details.reason`) ; un refus d'effacement n'efface rien.

Les erreurs des connecteurs suivent une taxonomie fermée de sept sortes
(`app/connectors/errors.py`, spec V1 §3.3) : accès refusé, non supporté,
indisponible, configuration invalide, donnée invalide, quota, sécurité
indéterminée. Une sorte fixe ses codes publics et son statut par défaut.

### 24.2 Correspondance HTTP

- `400` → `invalid_parameter`, `missing_parameter`, `invalid_host`, `unsupported_operation`, `capability_check_failed`, `support_level_refused`, `full_only`, `acknowledgement_required`
- `401` → `invalid_api_key`
- `403` → `forbidden`
- `404` → `not_found`
- `409` → `configuration_error`, `conflict`, `imports_unavailable`, `upload_required`, `visibility_undeclared`, `no_active_generation`, `mirror_full`, `sample_unavailable`, `source_changed`, `duplicate_identifier`, `publication_in_service`, `other_sources_declared`, `sync_pending`, `level_c_not_measured`, `enumeration_refused`, `id_index_unusable`, `source_credentials_missing`
- `413` → `payload_too_large`
- `422` → `empty_generation`, `mapping_invalid`, `not_omeka_s`
- `429` → `quota_exceeded`, `concurrency_exceeded`
- `502` → `backend_access_denied`, `backend_rejected_request`, `bad_gateway`, `bad_resumption_token`, `record_schema_mismatch`, `source_access_breach`, et `backend_unavailable` quand une source lue par un import ou un échantillon (OAI-PMH, Omeka S, SRU, CollectiveAccess) ne répond pas ou répond de façon inexploitable : l'erreur est inscrite sur le job, ou rendue par l'API d'administration ; elle vaut `503` quand la source demande d'attendre au-delà de ce que Silene accepte (`Retry-After` répété ou dépassant le délai)
- `503` → `publication_changed` (`Retry-After: 1`), `backend_unavailable`, `backend_quota_exceeded`, `security_undetermined`, `not_ready`, `unpublished`, `publication_suspended`, `unsupported_backend`, `unsupported_backend_version` ; tout `503` porte `Retry-After`
- `500` → `internal_error`, `store_corrupt`

---

## 25. Détection automatique des backends

### 25.1 Elasticsearch

Détection par :

- endpoint racine : `version.number` lisible, sans `version.distribution`
- un OpenSearch derrière `type: elasticsearch` est refusé (`unsupported_backend`)

### 25.2 OpenSearch

Détection par :

- endpoint racine : `version.distribution == "opensearch"`
- un Elasticsearch derrière `type: opensearch` est refusé (`unsupported_backend`)

### 25.3 Solr *(reporté post-v1.0.0)*

Détection par :

- endpoint système Solr
- API collections
- API v2

> Statut v1.0.0 : aucun adapter Solr n'est livré. Les règles de détection
> ci-dessus sont conservées comme cahier des charges pour l'ajout futur.

### 25.4 SRU 1.1 / 1.2 *(miroir seulement, lot L5-a)*

Détection par :

- `?operation=explain&version=1.2` sous l'adresse de la base : une
  réponse `explainResponse` SRU 1.x (ou 2.0) dont la notice est un
  `explain` ZeeRex avec `serverInfo` ; un `explain` vide ou une page HTML
  ne prouvent rien ;
- classe `protocol_recognized`, version celle de la réponse ; le logiciel
  derrière le protocole n'est jamais nommé (TST-03).

Une source `sru` se crée dans la configuration experte avec un
acquittement (décision I-40) ; l'assistant simple l'explique et renvoie
à la page des imports. Plage prise en charge : 1.1 ≤ v < 1.3, lignes 1.1
et 1.2 qualifiées sur Zebra 2.2.7 ; niveau B au plus (protocole). Le mode
direct est reporté après la V1.

Koha ne se lit jamais en SRU (décision I-41, lot L5-e) : son serveur
Zebra sert les notices supprimées de l'OPAC et les notes internes
d'exemplaire (bogue 42952). Le profil Koha n'a que l'interface OAI-PMH ;
Silene ne reconnaissant pas Koha derrière une URL SRU, c'est
l'acquittement SRU générique qui nomme ce cas et renvoie à l'OAI-PMH de
Koha (25.11.05 ou plus), et la fiche d'assistance d'une source Koha
explique comment l'activer. Une sentinelle de la CI
(`tests/qualification/koha/test_sru_sentinel_koha.py`) montre la fuite
sur Koha 25.11.11 ; si elle échoue sur une ligne testée, I-41 est à
réviser.

### 25.4 bis OAI-PMH 2.0 générique *(miroir, lot L5-c)*

- Détection par `?verb=Identify` : classe `protocol_recognized`, version
  `protocolVersion` ; le logiciel n'est pas nommé.
- Visibilité `verified_public_surface` (décision I-6) : ce que le dépôt
  sert anonymement, restreint aux sets choisis, sur acquittement de
  l'opérateur. L'acquittement nomme le cas des SIGB qui servent en OAI
  les notices masquées à l'OPAC, par exemple Koha avant 25.11.05
  (décision I-42).
- Profil de correspondance `oai-dc-v1` (Dublin Core simple).
- La suite `tests/qualification/oai_generic` qualifie le connecteur sur
  tout dépôt réel décrit par son harnais (décision I-48) : réponses
  validées par les XSD OAI-PMH et Dublin Core, jetons de reprise suivis
  jusqu'au bout, fenêtres `from`/`until` et moisson incrémentale sur des
  changements réels faits par le harnais à la source (jamais par
  Silene), notices masquées reçues en `deleted`, aucune pierre tombale
  pour une notice jamais servie (I-7), aucun canari sur une surface
  publique ni dans le magasin.
- Statut : certifié, donc niveau B avec l'acquittement, pour OAI-PMH
  2.0 (2.0 ≤ v < 2.1) en Dublin Core avec `oai-dc-v1`, sur le dépôt de
  Koha 25.11.11 en MARC 21 et en UNIMARC, sur celui d'AtoM 2.10.2
  (`deletedRecord=no`, run 49778413458) et sur celui de CollectiveAccess
  2.0.12 (`deletedRecord=transient`, deux écarts au protocole déclarés et
  prouvés, run 49800893608) et sur le connecteur sortant OAI de PMB
  8.1.1.8 (`deletedRecord=persistent`, un écart au protocole déclaré et
  prouvé, run 49831788948). Chaque autre dépôt réel de
  la CI ajoute sa ligne (I-48). MARCXML, LIDO et EAD en OAI-PMH ne
  sont pas qualifiés par cette ligne.

### 25.4 ter Koha *(miroir, OAI-PMH, lot L5-d)*

- Détection (décision I-43) : `Identify` valide sur `/cgi-bin/koha/oai.pl`
  (preuve de structure) et version lue dans le suffixe des actifs de
  l'OPAC à la même origine (`_25.1111000` = 25.11.11), sur au moins deux
  actifs de même valeur, décodée strictement. `confirmé` exige les deux
  preuves ; sinon `probable`, version inconnue. Les sondes de Koha vont à
  l'installation, quelle que soit l'adresse donnée ; aucune sonde SRU.
- Versions refusées (champ de registre `unsafe_ranges`, décision I-42) :
  `0 ≤ v < 25.11.05` et `25.12 ≤ v < 26.05` (bogue 37713, l'OAI-PMH sert
  les notices masquées à l'OPAC) et version illisible : niveau D, sans
  repli ni acquittement, quel que soit le connecteur choisi (une source
  `oaipmh` sur le chemin de Koha est vérifiée aussi). Une plage refusée
  ne chevauche aucune plage prise en charge. Plage prise en charge :
  `25.11.05 ≤ v < 25.12` ; au-delà des plages refusées, C avec repli
  générique B.
- Lecture : MARCXML, format choisi par l'espace de noms (premier jeton
  de `metadataNamespace`), sans exemplaires ; variante MARC (MARC 21 ou
  UNIMARC) proposée d'après l'échantillon et confirmée par l'opérateur,
  vérifiée sur chaque page (décision I-46). Exemplaires (952, 995),
  champs locaux (9XX) et sous-champs `$9` écartés avant toute lecture ;
  identifiant : le biblionumber. Profils `koha-marc21-v1` et
  `koha-unimarc-v1`. Tous les ensembles OAI-PMH, ou celui que l'opérateur
  choisit (`set_spec`), envoyé à chaque liste qui commence : échantillons
  de format, moisson et échantillon de mapping. La version est reprouvée
  avant chaque synchronisation.
- Visibilité `harvest_scope` (décision I-44) : 942$n et suppressions
  vus à la synchronisation suivante ; une règle `OpacHiddenItems`
  changée sans toucher la notice, à la réconciliation complète, au plus
  `visibility_max_age_hours` plus tard. La réconciliation complète ne
  retire jamais sur la seule absence : chaque notice non lue est
  redemandée par `GetRecord` dans le format du run ; servie vivante et
  dans l'ensemble choisi, elle est gardée ; `idDoesNotExist` ou en-tête
  supprimé confirment le retrait ; toute autre réponse arrête le run
  sans rien retirer (100 000 notices au plus, en une heure au plus). La
  publication des exemplaires n'est pas offerte en V1.
- Assistant : détection → variante confirmée → collections = sets →
  aperçu → publication ; version refusée ou illisible : fiche
  d'assistance.
- Qualification : `tests/qualification/koha` dans les jobs Koha 25.11.11
  (MARC 21, UNIMARC) ; `variant` dans `tested_versions`. Statut : certifié,
  donc niveau A pour 25.11.05 ≤ v < 25.12, en MARC 21 et en UNIMARC
  (run 49842995597, tous ses jobs verts : dans chaque saveur, les 8 tests
  du profil Koha, avec les 9 contrôles préalables et les 3 de la
  sentinelle SRU, qui ne qualifient rien seuls).

### 25.4 quater AtoM *(miroir, OAI-PMH Dublin Core, lots L5-f et L5-g)*

- Détection (décision I-43) : `Identify` valide sur `/;oai` (preuve de
  structure) et version nommée par l'export EAD 2002 d'une description
  publique à la même origine (`<profiledesc><creation>` : « Access to
  Memory (AtoM) 2.10.2 »), lue strictement. AtoM n'écrit sa version dans
  aucune réponse OAI-PMH ni aucune page publique : l'export est une
  *sonde située* (`locate`), dont le chemin est lu dans la première page
  de `ListRecords` (la dernière description qui n'est pas une racine de
  collection, son slug seul), demandée à l'installation sondée, dans le
  budget de sondes ; cette page n'est demandée qu'une fois `Identify`
  reconnu sur `/;oai` (trois vagues : un serveur qui n'est pas AtoM ne
  reçoit qu'une requête sur `/;oai`). `confirmé` exige les deux
  preuves ; sinon `probable`, version inconnue : profil C, repli
  générique B.
- Lecture : `oai_dc` seulement (EAD hors qualification V1, D-5), tous
  les sets ou un seul ; les sets d'AtoM (ses racines de collection) sont
  les collections ; son Dublin Core ne porte pas la hiérarchie, qui
  n'est pas gardée. Profil `oai-dc-v1`. Le niveau est évalué avant
  chaque synchronisation.
- Visibilité `harvest_scope` (décision I-44) : AtoM sert les
  descriptions publiées que le groupe anonyme peut lire ; brouillons et
  descriptions dont la lecture est refusée à ce groupe ne sont pas
  servis, par `GetRecord` direct non plus. `deletedRecord=no` : retrait
  par absence, à la synchronisation complète seulement, après redemande
  `GetRecord` de chaque absent (`idDoesNotExist` confirme le retrait,
  comme, pour une source qui lit un seul ensemble, un en-tête qui place
  la description sous une autre racine ; toute autre réponse arrête le
  run sans rien retirer). Redemande bornée : 100 000 descriptions au
  plus (`409 source_changed` au-delà) en une heure au plus
  (`502 backend_unavailable`), rien n'est retiré au-delà. Une description
  repassée en brouillon est retirée au plus `visibility_max_age_hours`
  (24 h) plus tard ; une synchronisation incrémentale ne retire rien.
- Assistant : une adresse AtoM suit le chemin OAI-PMH générique à
  `…/;oai` ; le profil AtoM se déclare sur la page des imports (genre
  `atom`) ou par l'API.
- Qualification : `tests/qualification/atom` dans le job AtoM 2.10.2,
  avec la suite `oai_generic` sur son dépôt. Statut : certifié, donc
  niveau A pour AtoM 2.10.2 seulement (2.10.2 ≤ v < 2.10.3 ; run
  49778413458, tous ses jobs verts : les 7 tests du profil et les 5
  contrôles préalables, 12 sur 12) ; une autre
  version est C, avec le générique B. Le dépôt OAI-PMH d'AtoM 2.10.2
  ajoute sa ligne au générique (I-48).

### 25.4 quinquies CollectiveAccess *(miroir, GraphQL, lots L5-h et L5-i, expérimental)*

- Lecture (décision I-45) : services GraphQL de Providence (`Auth`,
  `Status`, `Search`) avec un compte dédié (identifiant et mot de passe,
  ou jeton), envoyé en HTTPS ou à cette machine seulement (CON-05), gardé
  dans `secrets/sources/source-<id>.json` (0600), lié à la source, à sa
  date de création et à son origine, supprimé avec elle, jamais dans les
  paramètres d'un job. Documents GraphQL constants, aucun `mutation`
  (test) : Silene n'écrit jamais dans CollectiveAccess et n'essaie jamais
  d'écrire pour vérifier un rôle.
- Visibilité `field_predicate` : `checkAccess` toujours envoyé avec les
  codes publics (`1` par défaut ; un autre code est un élargissement
  acquitté, I-32 ; entiers positifs seulement : `0`, « non accessible au
  public » chez CollectiveAccess, est toujours refusé), puis `access` relu sur chaque objet, objet lié,
  collection et représentation ; un code absent ou illisible vaut
  privé. Une ligne liée hors des codes publics est retirée entière ; un
  objet hors de ces codes fait échouer le job sans rien activer
  (`source_access_breach`).
- Synchronisation complète seulement (`full_only`) : pages comptées
  contre le total annoncé (`source_changed` sinon), puis redemande par
  identifiant (`find`, avec `checkAccess`) de chaque objet publié non
  lu, avant tout retrait. Profil `collectiveaccess-v1`.
- Niveau : C. Le harnais (jamais Silene) montre qu'en 2.0.12 le rôle
  dédié n'est pas en lecture seule (le service `Edit` accepte ses
  écritures ; `MetadataImport` n'a pas de mutation ; `Config` le
  refuse) et qu'aucune réponse lisible par le compte ne nomme la version
  (`Status` donne l'API 1.0, `Identify` la boîte à outils 2.0 ; seul le
  `README.md` statique nomme 2.0.12, une chaîne de page, I-43). Le repli
  est le générique OAI-PMH sur le fournisseur de CollectiveAccess (B),
  dont l'acquittement dit que l'adresse de Silene n'est pas dans ses
  `privileged_networks`. Réviser I-45 revient au mainteneur.
- Assistant : pas de chemin CollectiveAccess (différé) ; le profil se
  déclare sur la page des imports (genre `collectiveaccess`) ou par
  l'API.
- Qualification : `tests/qualification/collectiveaccess` dans le job
  CollectiveAccess 2.0.12, avec la suite `oai_generic` sur son
  fournisseur. Celui-ci ignore un `until` seul et sélectionne une fenêtre
  sur n'importe quel changement d'une notice, en datant son en-tête d'un
  de ses changements : écarts déclarés par le descripteur et prouvés par
  la suite avant qu'elle prenne une autre voie ; la moisson de Silene
  n'envoie que `from` et ne lit pas ces dates. Vert au run 49800893608 :
  profil C, ligne du fournisseur ajoutée au générique (I-48).

### 25.4 sexies PMB *(OAI-PMH générique, lot L5-j0)*

- Pas de profil PMB : PMB se lit par son connecteur sortant OAI, comme
  un dépôt OAI-PMH générique (§25.4 bis, niveau B avec l'acquittement).
- Harnais (décision I-47, une tentative scriptée) : PMB 8.1.1.8 tiré de
  la forge de l'éditeur (forge.sigb.net, sans compte, licence CeCILL 2.1,
  SHA-256 épinglé), PHP 8.3 et `mariadb:11.4`, installé et configuré par
  ses propres formulaires, sans image tierce ; projection UNIMARC du jeu
  synthétique, statut réservé caché à l'OPAC pour les notices privées,
  set multicritère des notices publiques, suppressions persistantes. Job
  `PMB 8.1` de `qualification.yml`, suite `oai_generic` : vert au run
  49831788948 (le run 49824578313 n'a pas joint la forge, panne
  d'infrastructure, I-48), ligne du dépôt de PMB ajoutée au générique.
- Écarts du dépôt, déclarés par le descripteur et prouvés par la suite :
  `from` et `until` lus à la minute (`window_to_the_minute` : la suite
  pose ses fenêtres sur des frontières de minute ; la moisson de Silene,
  `from` seul, relit au plus quelques notices) ; quatre écarts aux XSD
  (`dcterms:created` dans `oai_dc:dc`, `<notice>` de `pmb_xml_unimarc`
  sans espace de noms, `setSpec` avant `datestamp` et `<record>` dans
  ListIdentifiers pour une notice supprimée).
- Adresse : PMB propose `ws/connector_out.php?source_id=N`, une URL de
  base avec requête que Silene refuse (OAI-PMH 2.0 §3.1.1) ; le harnais
  sert le dépôt à `ws/oai/N`, comme une règle de réécriture. Accepter
  l'adresse par défaut de PMB revient au mainteneur.

### 25.5 Règles

- si plusieurs détections réussissent, proposer un classement de confiance ;
- si aucune détection ne réussit, permettre un mode manuel ;
- ne jamais persister les secrets backend en clair dans les journaux ;
- lire le XML des réponses sondées avec `defusedxml`, page coupée
  comprise : aucune entité de DTD développée, aucune entité ni DTD
  externe chargée ; une réponse qui en déclare n'est reconnue comme rien.

---

## 26. Interface utilisateur minimale de l’installateur

> **Note (décision I-36, lot L6-f).** Les sept écrans ci-dessous sont
> tenus par la *configuration experte* (`/admin/ui/setup/backend`), qui
> reste le chemin des moteurs de recherche (Elasticsearch, OpenSearch,
> Solr). Pour les sources reconnues par le mode simple (Omeka S,
> OAI-PMH en mode générique, fichiers CSV et Dublin Core XML), l’assistant
> simple (`/admin/ui/setup`) couvre les mêmes besoins en langage métier,
> en sept écrans (0 à 6) décrits par `docs/specs/silene-v1.md` §5.2 :
> accueil et vérification du système, connexion, collections, notices et
> copie, publication, vérification, mise en service. La réécriture de
> cette section attend la validation de la spécification V1.

Le logiciel doit avoir au minimum les écrans suivants :

### 26.1 Écran 1 — Connexion au backend

Champs :

- URL
- type d’auth
- identifiants
- bouton Détecter

### 26.2 Écran 2 — Choix de la source

- liste index/collections
- test rapide de volume

### 26.3 Écran 3 — Mapping

- proposition automatique des champs
- validation manuelle

### 26.4 Écran 4 — Profil de sécurité

- prudent / standard / diffusion / expert
- texte explicatif non technique

### 26.5 Écran 5 — Exposition

- champs publics
- filtres autorisés
- facettes autorisées
- tris autorisés
- activer IIIF si détecté

### 26.6 Écran 6 — Clés et accès

- public anonyme / clé recommandée / clé obligatoire

### 26.7 Écran 7 — Validation et test

- exemple de requête
- exemple de réponse
- erreurs éventuelles

---

## 27. Pagination et stratégie de profondeur

### 27.1 Pagination V1

La V1 utilise une pagination par `page` et `page_size` pour simplicité d’usage côté institutions et intégrateurs.

### 27.2 Limites obligatoires

- Le système doit convertir `page` / `page_size` en stratégie backend sûre.
- Le système ne doit pas autoriser une profondeur de pagination non bornée.
- Une limite de profondeur configurable doit être définie, par exemple `max_result_window` ou équivalent logique.
- Si la requête dépasse la profondeur autorisée, l’API doit renvoyer une erreur `invalid_parameter` ou `unsupported_operation` avec message explicite indiquant que la pagination profonde n’est pas supportée en V1.
- L’API ne doit pas tenter de contourner silencieusement les limites backend au prix d’une dégradation sévère de performance.

### 27.3 Stratégie backend recommandée

- Pour les premières pages, l’adapter peut utiliser l’équivalent de `from/size` ou du mécanisme natif approprié.
- Au-delà d’un seuil configurable, le service doit refuser la requête en V1 plutôt que simuler une pagination profonde coûteuse.
- La documentation OpenAPI et la documentation utilisateur doivent indiquer clairement que la pagination profonde n’est pas garantie.

### 27.4 Évolution future

Une V2 pourra introduire une pagination par curseur ou jeton opaque pour les usages intensifs. Cette capacité est explicitement hors périmètre V1.

---

## 28. Spécification détaillée du comportement de recherche

### 28.1 Recherche texte

- si `q` est fourni, la recherche doit l’utiliser selon le champ ou groupe de champs configuré ;
- les champs de recherche par défaut doivent être configurables ;
- la pondération peut être simple mais configurable.

### 28.2 Filtres

- les filtres répétés se combinent par OR sur un même champ ;
- des champs différents se combinent par AND ;

Exemple : `type=book&type=manuscript&language=fre` = `(type=book OR type=manuscript) AND language=fre`

### 28.3 Dates

- `date_from` et `date_to` filtrent sur le champ de tri ou la borne normalisée ;
- si le backend ne peut pas filtrer exactement, une approximation documentée peut être utilisée.

### 28.4 Tri

- `relevance` n’est autorisé que si `q` est présent ou si le backend a une stratégie cohérente ;
- `date_desc`, `date_asc`, `title_asc`, `title_desc` doivent être configurables.

### 28.5 Facettes

- calculées sur le jeu filtré courant ;
- jamais plus de `max_buckets_per_facet` ;
- ordre par count décroissant sauf config contraire.

### 28.6 Include fields

- si `include_fields` est fourni, le service doit réduire le payload mais conserver `id` et `type` ;
- les champs internes non publics restent inaccessibles.

---

## 29. Règles sur les liens IIIF

Le système ne génère pas du IIIF à partir de rien en V1.

Il doit seulement :

- détecter des champs IIIF existants ;
- exposer `iiif_manifest` ;
- exposer `iiif_image` si disponible ;
- éventuellement proxifier ou rediriger les manifests.

Si aucune donnée IIIF n’existe, le système ne doit pas fabriquer une URL supposée.

---

## 30. Sécurité opérationnelle

### 30.1 Obligatoire

- lecture seule côté backend ;
- séparation secrets backend / secrets publics ;
- stockage sécurisé des secrets ;
- désactivation des debug sensibles en production ;
- CORS configurable ;
- timeouts backend ;
- retry limité ;
- circuit breaker simple recommandé.

En V1 (décision I-53), le mode direct borne aussi la concurrence vers la
source (`backend.max_concurrent_requests`, 5 par processus), ne retente
pas un délai de lecture dépassé, coupe chaque tentative au budget global
restant (`retry_deadline_seconds`) et a un disjoncteur simple
(`backend.circuit_breaker`) ; refus explicites `503 backend_saturated`
et `503 backend_unavailable`, avec `Retry-After`.

### 30.2 Interdit

- stocker la clé backend en clair dans les logs ;
- exposer la requête backend complète au public ;
- exposer des endpoints de configuration sans auth ;
- autoriser une recherche native transmise telle quelle.

---

## 31. CORS

Le système doit offrir :

- `off`
- `same-origin`
- `allowlist`
- `wide-open` uniquement après confirmation explicite admin

Configuration recommandée : `allowlist`.

---

## 32. Multi-tenant / multi-collection

V1 doit supporter uniquement :

- un projet = une source principale ;
- une configuration active = une instance API publique.

Le multi-tenant est explicitement hors périmètre V1.  
Le multi-projet dans une seule instance de service est également hors périmètre V1.

Une source unique peut contenir plusieurs collections logiques exposées comme filtres ou facettes, mais cela ne constitue pas un support multi-tenant. Aucune promesse de mutualisation de plusieurs institutions autonomes dans une même instance ne doit être faite en V1.

---

## 33. Interface d’administration

### 33.1 Nature de l’interface

La V1 doit fournir :

- une interface web d’administration comme mode principal ;
- une Admin API complète utilisable par intégrateurs et automatisation.

La V1 n’a pas l’obligation de fournir un CLI complet.  
Un CLI minimal peut exister pour le bootstrap, l’import/export de configuration ou les environnements sans interface graphique, mais il est optionnel.

### 33.2 Principe de conception

Comme la cible primaire comprend des professionnels GLAM peu techniques, toute opération essentielle doit être réalisable depuis l’interface web d’administration sans édition manuelle de fichier.

### 33.3 Fonctions minimales de l’interface web

- connexion au backend ;
- détection ;
- scan des champs ;
- mapping ;
- choix du profil de sécurité ;
- activation des champs, filtres, facettes, tris ;
- test de requêtes ;
- création/révocation de clés ;
- consultation de l’état du service et des avertissements de mapping.

---

## 34. OpenAPI à générer

La spécification OpenAPI doit inclure :

- infos service
- serveurs
- schémas `Record`, `SearchResponse`, `ErrorResponse`
- paramètres communs réutilisables
- exemples réalistes
- sécurité si clé d’API active
- description des limites par endpoint

---

## 35. Critères d’acceptation fonctionnels

### 35.1 Installation

- un administrateur peut connecter un backend supporté ;
- le système détecte correctement Elastic / OpenSearch (et, une fois livré, Solr) dans un cas standard ;
- une configuration valide peut être créée sans édition manuelle de fichier.

### 35.2 Recherche

- `/v1/search` retourne des résultats normalisés ;
- pagination fonctionnelle ;
- filtres appliqués correctement ;
- tri borné respecté.

### 35.3 Notice

- `/v1/records/{id}` retourne un record normalisé complet.

### 35.4 Sécurité

- un paramètre interdit renvoie `400` ;
- une clé invalide renvoie `401` ;
- un dépassement de quota renvoie `429` ;
- aucune requête native libre n’est possible.

### 35.5 Administration

- création et révocation de clé possibles ;
- export config possible ;
- statistiques minimales disponibles.

---

## 36. Tests à écrire obligatoirement

### 36.1 Tests unitaires

- parsing des paramètres
- validation des filtres
- limitation de `page_size`
- mapping des champs
- adaptation backend
- codes d’erreur

### 36.2 Tests d’intégration

- backend Elastic simulé
- backend OpenSearch simulé
- backend Solr simulé *(à livrer avec l'adapter Solr)*
- recherche réelle sur petit dataset
- facettes réelles
- lecture record

### 36.3 Tests de sécurité

- injection de paramètres non autorisés
- dépassement de quotas
- accès admin sans auth
- debug interdit en mode prudent

### 36.4 Tests de charge minimaux

- charge ordinaire sur `/search`
- facettes sur gros index
- résilience backend lent

Couverts par le banc `python -m app.perf` (objectifs appliqués par `--enforce`, surcharge par `--overload-seconds`), par `tests/security/test_v1_l8b_load.py` (source lente sous charge, refus 429 et 503 avec `Retry-After`) et par le workflow `.github/workflows/perf.yml` (nuit à 250 000 notices, porte de PR filtrée par chemins), lots L8-a et L8-b.

---

## 37. Arborescence logicielle recommandée

```text
/app
  /public_api
  /admin_api
  /adapters
    /elasticsearch
    /opensearch
    /solr
  /query_policy
  /mappers
  /schemas
  /config
  /auth
  /rate_limit
  /cache
  /metrics
  /logging
  /installer
  /tests
```

---

## 38. Technologies recommandées pour l’implémentation

Ce document n’impose pas un langage, mais pour une génération LLM efficace :

- backend API : Python + FastAPI ou TypeScript + NestJS/Express ;
- validation : Pydantic ou Zod ;
- config : YAML + variables d’environnement ;
- cache : Redis optionnel ;
- gateway : intégration simple ou middleware natif ;
- tests : pytest ou vitest/jest.

---

## 39. Contraintes LLM pour génération de code

Si le code est généré par un LLM, le LLM doit impérativement respecter :

- séparation claire des modules ;
- typage strict ;
- aucune logique backend dans les routes ;
- toute validation dans le Query Policy Engine ;
- adaptateurs backend interchangeables ;
- tests générés avec fixtures ;
- erreurs normalisées ;
- documentation inline minimale ;
- pas d’exposition de secret dans les logs ;
- lecture seule strictement garantie.

---

## 40. MVP de développement

Pour produire un premier logiciel utilisable, l’ordre d’implémentation doit être :

### Phase 1

- schémas publics
- Query Policy Engine
- adapter Elasticsearch
- `/v1/search`
- `/v1/records/{id}`
- `/v1/livez`, `/v1/readyz`
- `/v1/openapi.json`

### Phase 2

- facettes
- clés d’API
- quotas
- admin setup minimal
- scan de champs

### Phase 3

- adapter OpenSearch
- adapter Solr
- export/import config
- suggest
- IIIF link resolver

---

## 41. Ce que l’API doit faire, résumé impératif

L’API doit :

- rendre interrogeables des données patrimoniales déjà indexées ;
- normaliser les réponses ;
- protéger le backend ;
- permettre une installation simple ;
- exposer un contrat public stable ;
- rester indépendante du moteur sous-jacent ;
- être exploitable par des humains, des scripts et plus tard des agents.

L’API ne doit pas :

- exposer le moteur source brut ;
- exécuter des requêtes libres ;
- promettre une compatibilité automatique absolue ;
- masquer les limites de sécurité ;
- fabriquer de faux liens IIIF ;
- se substituer au système documentaire source.

---

## 42. Suite recommandée

Après implémentation du cœur V1, les évolutions les plus logiques sont :

- module OAI-PMH optionnel ;
- module SRU optionnel ;
- génération automatique d’un connecteur MCP ;
- multi-projets ;
- analytics plus avancées ;
- tableau d’administration plus complet.

---

## 43. Fin de spécification

Ce document constitue la base de référence pour le développement. Toute ambiguïté doit être résolue en faveur de :

- la sécurité du backend ;
- la stabilité du contrat public ;
- la simplicité d’installation ;
- l’indépendance vis-à-vis du moteur sous-jacent.
