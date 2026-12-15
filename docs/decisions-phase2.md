# Arbitrages — phase 2 de remédiation

Chaque arbitrage expose les options et leurs conséquences concrètes.
L'option **retenue** est celle que la boucle a implémentée : elle est
réversible, et la tâche du plan qui l'applique est indiquée.

---

## DP-1 — Cohérence du moissonnage OAI : PIT ou pagination stateless ?

Un moissonneur pagine pendant des minutes, voire des heures, pendant que
l'index peut changer (imports Silene, indexeur externe, réindexation).

| | **Point-in-time (PIT)** | **Stateless `search_after`** |
|---|---|---|
| Vue de l'index | Instantané figé : aucune notice ne bouge pendant le moissonnage | Index vivant : chaque page voit l'état courant |
| Ressources backend | Un contexte de recherche ouvert par moissonneur, gardé `keep_alive` à chaque page ; N moissonneurs lents = N contextes, segments non fusionnés | Aucune |
| Expiration | Le jeton meurt avec le PIT (minutes) : un moissonneur lent ou interrompu recommence de zéro | Le jeton vit jusqu'à son `expirationDate` (24 h) |
| Compatibilité | API différente selon ES 7.10+ (`_pit`), OpenSearch 2.4+ (`_search/point_in_time`), absente d'OpenSearch 1.x | Identique sur toutes les versions |
| Exposition publique | Un client anonyme peut ouvrir des contextes coûteux (DoS) | Rien à épuiser |
| Garantie obtenue | Exacte pour ce moissonnage | Exacte **sur la suite des moissonnages** (voir ci-dessous) |

**Garantie stateless** : le tri est `(datestamp asc, tie-breaker asc)` et
la borne haute est gelée au premier appel (`until` explicite ou « maintenant »).
- Une notice modifiée **pendant** le moissonnage reçoit un datestamp postérieur
  à la borne. Elle n'apparaît donc pas en double dans ce moissonnage.
- Elle est reprise par le moissonnage incrémental suivant (`from` = début du
  précédent). C'est la garantie du protocole OAI-PMH (§2.7.1), et elle tient
  même pour une notice pas encore parcourue.
- Une notice **supprimée** n'est jamais signalée (`deletedRecord=no`, voir DP-6).

**Retenu : stateless** (R2.3). Le PIT impose un état serveur par client
anonyme et casse les moissonneurs lents, pour une garantie dont OAI-PMH n'a pas besoin.

**Conséquence si on renverse** : ajout d'un cycle de vie PIT (ouverture,
renouvellement, fermeture, plafond de contextes par client), incompatible
avec OpenSearch 1.x.

---

## DP-2 — Notices sans datestamp exploitable

Jusqu'ici, une notice sans `updated_at` recevait l'heure courante. Son
datestamp changeait à chaque requête, si bien qu'elle réapparaissait dans
tous les moissonnages incrémentaux et que `from`/`until` était faux.

| Option | Conséquence |
|---|---|
| **(a) Exclure d'OAI** | Stable et honnête. Ces notices restent dans `/v1/search` mais pas dans OAI ; l'opérateur doit renseigner le champ pour les publier. |
| (b) Datestamp fixe (ex. `earliestDatestamp`) | Notices moissonnées une fois, puis plus jamais mises à jour : une correction ultérieure n'est jamais propagée. |
| (c) Refuser d'activer OAI tant qu'une notice n'a pas de datestamp | Bloquant sur des corpus réels hétérogènes. |

**Retenu : (a)** (R2.7). Le nombre de notices exclues est journalisé et
affiché par la vérification de l'assistant.

---

## DP-3 — Contrat des ETags

L'`index_epoch` ne voit pas les écritures faites hors de Silene. Une
revalidation (`If-None-Match`) pouvait renvoyer `304` indéfiniment sans
consulter le backend, quel que soit `max-age`.

| Option | Conséquence |
|---|---|
| **(a) ETag = empreinte de la représentation renvoyée** | Toujours exact. Chaque revalidation interroge le backend : le 304 économise la bande passante, pas la charge backend. |
| (b) Epoch interne, option « index géré exclusivement par Silene » | 304 sans backend, mais faux dès qu'un autre processus écrit. C'est une promesse que l'opérateur doit tenir. |
| (c) Pas d'ETag | Simple, mais perd aussi l'économie de bande passante. |

**Retenu : (a) par défaut** (R2.11). L'option (b) n'est **pas**
implémentée, car ce serait une fonctionnalité nouvelle. Elle pourra être
ajoutée plus tard si la charge l'exige. La fraîcheur reste bornée par
`max-age` côté client.

---

## DP-4 — Index dont l'identifiant n'existe que dans `_id`

Elasticsearch 8 refuse de trier sur `_id`. Sans champ `keyword` unique, il
n'existe aucun tie-breaker stable.

| Usage | Comportement retenu (R2.15) |
|---|---|
| `/v1/records/{id}`, `/v1/search` | Fonctionnent : `_id` est transmis au mapper. Le tri public n'ajoute le tie-breaker que s'il existe dans l'index. Pagination `page`/`page_size` limitée par `max_depth`, ordre des ex-aequo non garanti d'une page à l'autre. |
| OAI-PMH | **Refusé explicitement** : la vérification de l'assistant bloque l'activation d'OAI (R2.16) et, si la configuration est forcée, chaque verbe de liste répond `invalid_configuration` (500) avant toute requête de moissonnage, le détail par champ allant au journal de l'opérateur. Un moissonnage exhaustif exige un ordre total. Dans un index mixte, les notices **sans valeur** de tie-breaker sont exclues d'OAI comme celles sans datestamp (DP-2) : sinon `search_after` ne peut pas dépasser leur clé nulle et les notices suivantes étaient perdues (revue, constat 2). Le datestamp doit être de type `date` : `date_nanos` est refusé, ses valeurs de tri en nanosecondes ne survivant pas aux jetons et filtres en millisecondes (constat 3). |

**Alternative** : un PIT avec `_shard_doc` (voir DP-1), ou demander à
l'opérateur d'indexer une copie `keyword` de l'identifiant. C'est la
recommandation affichée par l'assistant.

---

## DP-5 — Versions de backend annoncées

La README annonçait « Elasticsearch 7+ » et « OpenSearch 1+ » sans test réel.
**Retenu** (R2.17) : n'annoncer que les versions passées en CI, soit
Elasticsearch 7.17 (7.17.29) et 8.15 (8.15.3), OpenSearch 1.3 (1.3.20) et
2.19 (2.19.8). Chaque job vérifie la distribution et la version du
conteneur (`SILENE_IT_EXPECT_VERSION`) avant de lancer la suite. Les autres
versions (Elasticsearch 8.16+ et 9, OpenSearch 3) ne sont pas annoncées
tant qu'elles ne sont pas dans la matrice ; `detect()` ne les refuse pas
pour autant.

---

## DP-6 — Suppressions non signalées

`deletedRecord=no` : Silene ne conserve pas d'historique, donc une notice
supprimée de l'index disparaît sans que le moissonneur le sache. Signaler
les suppressions exigerait une table de tombstones, donc une
fonctionnalité nouvelle. **Retenu : documenter la limite**, sans rien
changer. Les agrégateurs doivent refaire un moissonnage complet
périodiquement.

---

## DP-7 — Durée de vie et clé des resumptionTokens

- **Retenu** : durée de vie de 24 h, publiée dans `expirationDate`.
- La clé HMAC est persistée en 0600 sous `SILENE_HOME`, si bien qu'un
  redémarrage n'invalide pas les jetons. Supprimer le fichier fait tourner
  la clé et invalide tous les jetons en cours.
- Le jeton embarque une empreinte du tri et de la config OAI : un
  changement de mapping invalide les jetons en cours (`badResumptionToken`)
  au lieu de produire une liste incohérente.

---

## DP-8 — `adminEmail` obligatoire

OAI-PMH impose au moins un `adminEmail`. **Retenu** : `oai.admin_email`
est obligatoire quand `oai.enabled: true`, sinon la config est refusée au
chargement. OAI est désactivé par défaut depuis la phase 1, donc aucune
installation par défaut n'est cassée.

---

## Constats de la revue indépendante (R2.21) relevant d'un arbitrage

La revue indépendante a relevé 17 constats. Les corrections non ambiguës
sont commitées (`fix(review-N)`, voir le plan). Les quatre points
ci-dessous dépendent d'un choix d'architecture ou d'exploitation : ils
sont documentés et non tranchés.

## DP-9 — Moissonnage incrémental et recherche quasi temps réel (constat 7)

Elasticsearch ne rend une écriture visible qu'au *refresh* suivant
(1 s par défaut, jamais si `refresh_interval: -1`). Prenons une notice
datée T−ε mais pas encore rafraîchie quand un moissonnage démarre à T :
la borne haute gelée (DP-1) l'exclut. Le moissonnage incrémental suivant
(`from=T`) l'exclut aussi, puisque son datestamp est antérieur à T. Elle
n'est donc jamais moissonnée. Reproduit sur ES 8.15 avec
`refresh_interval: -1`. Avec le refresh par défaut, c'est une course
d'une seconde.

| Option | Conséquence |
|---|---|
| **(a) Documenter** : l'indexeur horodate au moment où la notice devient visible (ou rafraîchit avant de dater), et les moissonneurs chevauchent leurs `from` (pratique OAI courante) | Rien à changer dans Silene ; la garantie dépend de l'indexeur, qui est hors de Silene. |
| (b) Geler la borne haute à « maintenant − marge » (ex. 30 s) | Course fermée pour un refresh ≤ marge ; les notices les plus récentes n'apparaissent qu'au moissonnage suivant. Aucun effet si `refresh_interval: -1`. |
| (c) Appeler `_refresh` avant chaque premier appel de liste | Écriture d'administration sur le backend depuis une requête publique anonyme : contraire à la règle lecture seule et ouvre un vecteur de charge. |

**Recommandé : (a) + (b)**, avec une marge configurable et 30 s par défaut :
une ligne de code et un test. Non appliqué : cela modifie la garantie
publiée par DP-1 et le délai de visibilité OAI, ce qui demande
l'accord du responsable.

## DP-10 — Alias multi-index (constat 9, résiduel)

Depuis `fix(review-4)`, une notice est cherchée par une requête `term`
sur son champ identifiant. Cette requête fonctionne sur un alias qui
couvre plusieurs index : recherche, `/v1/records`, IIIF et `GetRecord`
ont été vérifiés sur ES 8.15. Deux cas restent :

- **Une notice sans valeur d'identifiant** (identifiant seulement dans
  `_id`) est lue par `GET _doc`, que l'alias multi-index refuse. Résultat :
  502 explicite. Le `_id` seul n'identifie pas une notice entre index.
- **Un même identifiant dans deux index** : 502 explicite (« several
  backend documents share this record id »). Avant, une des deux notices
  était renvoyée au hasard.

Options : refuser les alias multi-index dans l'assistant (bloquant pour
des installations légitimes), ou exiger un champ identifiant dans ce cas
(avertissement de l'assistant). **Recommandé** : avertir, sans bloquer,
quand l'index est un alias à plusieurs index et que l'identifiant est
absent du mapping. Non appliqué : la détection d'alias ajoute un appel
`_alias` à la vérification de publication.

## DP-11 — `/metrics` hors production (constat 15)

Sans `SILENE_METRICS_TOKEN` et hors `SILENE_ENV=production`, `/metrics` est
ouvert à tous, pour le confort de développement. Or le
`docker-compose.yml` livré fixe `SILENE_ENV=development`. Une installation
lancée telle quelle expose donc ses métriques : volumes par route et par
statut, erreurs backend, aucun secret.

| Option | Conséquence |
|---|---|
| (a) Garder | Pratique en local ; exposition faible mais réelle des installations compose. |
| **(b) Toujours exiger le jeton ou une clé admin** | Sûr par défaut ; un Prometheus local doit recevoir le jeton. |
| (c) Passer le compose en `production` | Active aussi les autres refus de production (clé d'amorçage obligatoire, cookies `Secure`), ce qui casse le démarrage HTTP local. |

**Recommandé : (b).** Non appliqué : cela change le contrat
d'observabilité des déploiements existants.

## DP-12 — Instantané de l'état par requête (constat 17, plausible)

Les routes lisent `container.policy`, `container.adapter` et
`container.mapper` séparément. Une requête en cours pendant un
rechargement peut donc valider avec l'ancienne politique et interroger le
nouvel adaptateur. Il en résulte au pire une erreur (tri autorisé par
l'ancienne politique mais inconnu de la nouvelle configuration), pour les
seules requêtes en vol au moment du rechargement. Non reproduit.

Le correctif complet consiste à lire `container.state` une seule fois par
requête et à le passer partout, y compris au fournisseur OAI. Il faut
aussi que `ContainerState` porte sa propre copie de la configuration au
lieu du `ConfigManager` partagé. C'est un refactor transversal de toutes
les routes publiques et du module OAI, hors du périmètre de
consolidation. **Recommandé** : le faire dans le lot qui touchera ces
routes (renommage Silene ou lot L1).
