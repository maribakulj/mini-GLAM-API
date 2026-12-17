# Utiliser l'API publique

Ce guide s'adresse à qui appelle Silene : un portail, un partenaire, un
agrégateur. Chaque instance se décrit en OpenAPI à `/v1/openapi.json`,
avec les paramètres que sa publication autorise.

## Adresse et versions

Toutes les routes publiques commencent par `/v1`. Un changement qui
casserait un client donne une nouvelle version ; les codes d'erreur ne
changent jamais de sens. Les réponses sont en JSON, sauf format demandé.

## Accès et clés

L'institution choisit l'accès :

- **public :** chacun peut chercher, sans clé ;
- **partenaires :** chaque appel exige une clé partenaire ;
- **privé :** seules les clés autorisées à prévisualiser.

Une clé passe dans l'en-tête `x-api-key`. Chaque clé a ses capacités
(`search`, `csv`, `oai`, `preview`) et peut avoir son propre quota. Une
clé n'est montrée qu'une fois, à sa création ; Silene n'en garde que
l'empreinte.

## Recherche

`GET /v1/search` accepte :

- `q` : les mots cherchés ; `"…"` cherche une expression, `-` exclut un mot, `|` veut dire ou ; `*` et `~` sont des caractères ordinaires ;
- `page` et `page_size` : la page ; `page × page_size` reste dans la
  profondeur du profil de sécurité (2 000 par défaut), au-delà de
  laquelle la réponse est `400` ;
- `sort`, `facet` (répétable), `include_fields` ;
- des filtres : `type`, `collection`, `language`, `institution`,
  `subject`, `date_from`, `date_to`, `has_digital`, `has_iiif`.

Tout autre paramètre est refusé par `400 invalid_parameter` : il n'existe
aucun moyen d'envoyer le langage de requête propre à la source.

```bash
curl 'https://api.example.org/v1/search?q=henri+matisse&facet=type&page=1&page_size=20'
```

## Notices et formats

- `GET /v1/records/{id}` : une notice ; les identifiants avec `/`, `%`
  ou de l'Unicode (ARK, Handle) sont encodés dans le chemin.
- `format=csv` (avec la capacité `csv`) ou `format=jsonld` sur une
  recherche ; `Accept: application/ld+json` sur une notice.
- `GET /v1/manifest/{id}` : une redirection vers le manifeste IIIF de la
  notice, quand l'institution en publie un.

## Autres routes

- `GET /v1/facets` : les décomptes seuls.
- `GET /v1/collections` : les collections publiées.
- `GET /v1/schema` : les champs publics et l'usage permis pour chacun.
- `GET /v1/suggest` : la complétion sur un champ de titre.
- `GET /v1/livez` et `GET /v1/readyz` : la santé.

## OAI-PMH

Quand l'institution l'active, `GET /v1/oai` est un entrepôt OAI-PMH 2.0 :
Dublin Core (`oai_dc`), les six verbes, `from` et `until`, des jetons de
reprise signés valables 24 heures. Sur la copie propre à Silene, les
sets sont les collections publiées et les notices supprimées restent
listées comme supprimées. Il exige la capacité `oai`.

## Erreurs, quotas et cache

Chaque erreur a la même forme et un code stable, listé dans le
[catalogue des erreurs](errors.md) :

```json
{"error": {"code": "not_found", "message": "…", "details": {}, "request_id": "…"}}
```

- `429` : trop de requêtes ; `Retry-After` dit quand revenir.
  `quota_exceeded` : le quota de la période est épuisé ;
  `concurrency_exceeded` : deux requêtes du même appelant (clé ou
  adresse) sont déjà en cours : attendez qu'elles finissent.
- `503` : indisponible pour l'instant (source injoignable, publication
  suspendue ou en reconstruction) ; il porte toujours `Retry-After`.
- Les réponses portent un `ETag` : renvoyez-le dans `If-None-Match` et
  recevez un `304` si rien n'a changé. Les réponses publiques peuvent
  être gardées par des caches partagés ; les réponses à une clé sont
  `private`.

## Stabilité

Silene n'expose jamais le langage de requête de la source, ne rend
jamais un champ que l'institution n'a pas approuvé pour cet usage et ne
répond jamais hors du périmètre publié. Une notice devenue privée
disparaît de toutes les surfaces, OAI-PMH compris.
