# Audit de conformité à la spécification V1

**Objet :** état du dépôt face à [docs/specs/silene-v1.md](../specs/silene-v1.md), exigence par exigence, comme le demande son annexe A. Cet audit ne modifie pas le code ; le plan qui en découle est dans [docs/plan-v1.md](../plan-v1.md).

**État audité :** branche `claude/silene-rename`, commit `5aac359` (renommage Silene, au-dessus de la remédiation de phase 2). Date : 14 décembre 2026.

## Méthode

- Cinq audits indépendants en lecture seule, un par domaine : §1–2 et §6–7 (produit, compatibilité, connecteurs, mapping) ; §3–5 (architecture, installation, assistant) ; §8–9 (sécurité) ; §10–12 (miroir, API, administration) ; §13–15 et §18 (exploitation, contraintes, recette, livraison).
- Statuts de l'annexe A : `satisfait`, `partiel`, `absent`, `non vérifié`, `bloqué`. La mention « contredit » signale un code qui va à l'encontre de la spec et devra changer.
- **Règle de preuve :** jamais `satisfait` sur la seule foi d'un README ou d'un test simulé quand le comportement dépend du backend. Comptent comme preuves réelles :
  - `tests/real_backend` (44 tests) exécuté en CI contre Elasticsearch 7.17 et 8.15, OpenSearch 1.3 et 2.19 ;
  - `scripts/docker-e2e.sh` (image construite, démarrée, configurée, interrogée, redémarrée) ;
  - les tests en processus pour les comportements purement locaux (authentification, en-têtes, validation).
- **Vérification croisée :** les constats les plus graves ont été revérifiés directement dans le code avant d'être retenus ; ils sont marqués *(vérifié)*.

## Synthèse

| Domaine | Points audités | satisfait | partiel | absent | non vérifié | bloqué |
|---|---|---|---|---|---|---|
| §1–2, §6–7 Produit, compatibilité, connecteurs, mapping | 60 | 4 | 37 | 19 | 0 | 0 |
| §3–5 Architecture, installation, assistant | 53 | 6 | 29 | 16 | 2 | 0 |
| §8–9 Sécurité | 25 | 1 | 21 | 3 | 0 | 0 |
| §10–12 Miroir, API, administration | 55 | 12 | 34 | 9 | 0 | 0 |
| §13–15 Exploitation, contraintes, recette | 81 | 9 | 44 | 23 | 1 | 4 |
| **Total** | **274** | **32** | **165** | **70** | **3** | **4** |

**Lecture.** Le dépôt est une façade directe Elasticsearch/OpenSearch solide sur son périmètre : contrat REST borné, OAI-PMH sortant validé par les XSD, secrets et sessions durcis, tout cela prouvé sur moteurs réels. Ce périmètre correspond au lot L0 de la spec. Le produit V1, lui, est très largement à construire :
- aucune politique de publication (L1) ;
- aucun registre ni connecteur applicatif (L2) ;
- aucun miroir FTS5 (L3) ;
- aucun des cinq profils (L4–L5) ;
- ni sauvegarde, ni dépublication, ni assistant traduit (L6) ;
- ni installateur signé ni mode serveur (L7).

Les `satisfait` se concentrent sur le contrat REST et l'OAI sortant ; les `absent` sur ce que la V1 ajoute.

## Constats bloquants

1. **Aucune frontière de publication (SEC-01 à SEC-04, TST-07).** Il n'existe ni périmètre documentaire, ni statut « non publié », ni preuve de visibilité, ni test canari. Tout `backend.index` est publié, **en anonyme par défaut** : `public_mode: anonymous_allowed` dans le modèle, l'assistant et les exemples *(vérifié)*.
2. **Fuite par champ non publié avec la configuration par défaut (SEC-03).** `allowed_facets` contient `institution`, `collection`, `language`, `subject`, mais le mapping publié ne contient que `id`, `title`, `type`, `description`, `creators`. Une facette ou un filtre agrège donc des valeurs backend jamais publiées, et le tri `date_*` porte sur `date.start`, non publié *(vérifié)*. `/v1/suggest` lit `_source` sans passer par le mapper, et `allow_raw_fields` publie tout le document.
3. **Les importeurs écrivent dans l'index publié (PRD-04, SEC-18, SYN-01).** `container.ingest` envoie un `_bulk` dans le `backend.index` même que l'API lit, sans génération, sans clé `(source, id)` et sans visibilité. Un import en échec laisse des lots partiels publiés.
4. **Les suppressions ne se propagent jamais (SYN-05, SEC-05).** L'importeur OAI ignore `status="deleted"`, le fournisseur OAI annonce `deletedRecord=no`, et il n'y a pas de bouton « dépublier ». Une notice retirée à la source reste publiée indéfiniment.
5. **Reconnaissance fausse (PRD-02, CON-01).** `detect()` renvoie `detected: True` pour n'importe quelle réponse JSON 200, et l'assistant affiche « Connection successful » *(vérifié)*. L'adaptateur OpenSearch accepte un Elasticsearch, et aucune version n'a de borne haute.
6. **Secrets exposés dans plusieurs canaux :**
   - le mot de passe ou jeton backend saisi dans l'assistant reste en clair 24 h dans la table SQLite `setup_drafts` *(vérifié ; le README affirme le contraire)* ;
   - l'URL d'ouverture à usage unique est écrite dans `launcher.log` ;
   - `silene start` affiche la clé admin.
7. **La clé admin vaut clé partenaire (SEC-07)** : `enforce_public_auth` ignore le rôle *(vérifié)*. En outre, `/metrics`, `/docs` et `/openapi.json` (avec les routes admin) sont publics hors production, alors que le compose livré est en `development`.
8. **Aucune sauvegarde ni restauration (OPS-04)**, aucune readiness réelle : `readyz` est réservée à l'admin et répond « ok » même si le cluster est rouge. Le tableau de bord affiche des « verts » constants.
9. **Le mode poste local n'est pas autonome (INS-01) :** il exige un Elasticsearch externe, ses installateurs ne sont pas signés, et `defusedxml` manque des `requires` Briefcase alors que l'application l'importe au démarrage *(vérifié)*.
10. **L'assistant n'est pas celui de la spec (§5) :** il est en anglais et en vocabulaire technique (index, env var, modes de mapping). Son test live est une recherche brute hors politique et hors mapper (INS-12), et il crée une clé active avant la publication.

## Code qui contredit la spécification

| Élément | Où | Ce que dit la spec |
|---|---|---|
| `public_mode: anonymous_allowed` par défaut | `app/config/models.py:251`, assistant, exemples | Privé par défaut (SEC-01, §9.2, INS-05) |
| `allow_raw_fields` | `config/models.py:57`, `schema_mapper.py:219` | Aucun champ brut (§11.4, SEC-02, §9.2) |
| `bulk_index` dans le protocole de lecture | `adapters/base.py:124-139` | ReadAdapter et OwnedIndexWriter séparés (§3.2) |
| Importeurs vers l'index publié | `dependencies.py:148-170` | Index détenu par Silene (PRD-04, SEC-18) |
| Filtre ou suggestion sur champ absent → 200 vide | `capability_check.py:18-23`, `adapters/base.py:121-128` | Masquer ou erreur explicite, jamais vide simulé (CON-06) |
| Routes, OAI et assistant lisent `hits.hits` | `public_api/routes.py:158,171`, `oai_provider.py:519-527` | Réponses normalisées hors adaptateurs (§3.2) |
| Test live de l'assistant hors politique | `setup_service.py:415-448` | Configuration candidate complète (INS-12) |
| `PUT /admin/v1/config` sans contrôle de capacités | `admin_api/routes.py:30-65` | Mêmes validations UI et API (§12.1) |
| Contournement SmartScreen/Gatekeeper présenté comme normal | `docs/first-launch.md` | Installateurs signés (INS-02) |
| `date_parser` perd `1850`, `ca. 1700` | `schema_mapper.py:252-261` | Préserver le texte source (§7.2) |

## Corrections non ambiguës

Ces écarts relèvent de la sécurité ou de la correction et n'appellent aucun arbitrage ; ils sont regroupés dans le lot L0-bis du plan.
- Neutraliser les formules CSV (SEC-16).
- `Cache-Control: no-store` sur l'admin (API-01).
- La clé admin n'est plus une clé partenaire (SEC-07).
- Ne plus conserver les secrets dans les brouillons de l'assistant (SEC-09).
- Ne plus journaliser l'URL à usage unique (INS-04).
- `compare_digest` pour le jeton `/metrics` (SEC-08).
- `detect()` exige une signature Elasticsearch ou OpenSearch, et l'adaptateur OpenSearch vérifie `distribution` (PRD-02).
- Retry-After sur les 503 (§11.5).
- Rejeter les liens avec identifiants ou de schéma non http(s), en mode `direct` comme en `url_passthrough` (§7.2).
- Conserver le texte des dates non ISO (§7.2).
- Ajouter `defusedxml` aux `requires` Briefcase (INS-01).
- Supprimer l'alerte `vector(0)` qui ne peut jamais se déclencher.
- Faire porter la readiness sur l'état réel du cluster (OPS-05).
- Réaligner README, SECURITY.md, k8s et CHANGELOG sur le code.

## Décisions pour le mainteneur

Le projet n'ayant jamais été déployé, les ruptures de contrat ne coûtent rien. Les décisions ci-dessous sont celles qui orientent l'architecture, engagent des coûts ou dépendent de ressources externes ; chacune est reprise avec une recommandation dans le plan.

| # | Question | Pourquoi elle bloque |
|---|---|---|
| D-1 (ADR-P02) | Le poste local embarque-t-il FTS5 comme moteur par défaut, Elasticsearch et OpenSearch devenant des options ? | INS-01, TST-01, tout L3 |
| D-2 | Devenir des importeurs actuels : recibler vers le futur magasin détenu par Silene (recommandé) ou les geler jusqu'à L3 ? | PRD-04, SEC-18, SYN-01 |
| D-3 | Qu'est-ce qu'une « collection » pour Elasticsearch/OpenSearch : index, alias, ou valeur de champ filtrée ? | PRD-06, écran 2, périmètre L1 |
| D-4 (ADR-P03) | Quelle preuve de visibilité accepter en mode direct : alias filtré, prédicat configuré, compte backend restreint vérifié ? | SEC-01, SEC-04 |
| D-5 (ADR-P01) | Versions exactes des cinq profils, et accès à de vraies instances Koha, PMB, Omeka S, AtoM, CollectiveAccess | L4, L5, L8 |
| D-6 (ADR-P06) | Budget et cibles de signature et notarisation (Windows, macOS), formats Linux | INS-02, TST-01, L7 |
| D-7 | Ordre de L2 et L4 : tranche verticale Omeka S avant Solr (recommandé par l'annexe A) ? | Planification |
| D-8 | La vérification de version GitHub doit-elle devenir opt-in ? | PRD-07, §9.3 |
| D-9 | Décisions ouvertes DP-9 à DP-12 (`docs/decisions-phase2.md`) | API-03, OPS-02, OPS-05 |

---

# Détail par exigence

Colonnes : identifiant, exigence résumée, statut, preuves (fichier:ligne, tests), écart ou dette, lots de dépendance (§16), risque.


## §1 Vision et contrat produit

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| PRD-01 | Parcours standard sans terminal, YAML, connaissance du moteur ni dépendance manuelle | partiel | Assistant 8 étapes `app/admin_ui/setup_service.py:41-50`, routes `app/admin_ui/routes.py:841-1735`, lanceur desktop `app/desktop.py` (Briefcase non signé). Tests TestClient seulement (`test_sprint14_wizard.py`, `test_sprint15_wizard_publish.py`, `test_sprint29_user_journey.py`) | L'assistant demande URL ES/OS et nom d'index (`routes.py:1059-1243`) ; activer les imports exige d'éditer le YAML (`routes.py:734-738`, `dependencies.py:162-170`) ; imports de fichiers par chemin serveur, sans téléversement ; Docker exige un terminal ; aucun test navigateur ni panel ; docker-e2e configure par l'API admin, pas par l'assistant | L4, L6, L7 | élevé |
| PRD-02 | Reconnaissance automatique non ambiguë ; reconnaissance ≠ compatibilité ≠ auth ≠ autorisation ≠ publication | partiel | `_interpret_probe` `setup_service.py:575-650` ; `detect()` ES `adapters/elasticsearch/adapter.py:392-408`, OS `adapters/opensearch/adapter.py:32-54` ; test réel `test_real_backend.py:157-164` | Seuls ES/OS reconnus. **Faux positif vérifié** : `detect()` renvoie `detected: True` pour tout JSON 200 (`{}`) et l'assistant affiche « Connection successful » (`routes.py:1116-1125`) ; l'adaptateur OS accepte un ES 8 ; aucune borne haute de version | L2 | élevé |
| PRD-03 | Logiciel inconnu connectable par protocole générique, sans prétention universelle | partiel | Importeurs OAI-PMH (DC, LIDO, MARCXML, EAD), CSV, MARC, EAD, LIDO (`app/importers/__init__.py:66-250`) ; tests mockés `test_sprint22_oaipmh.py`, `test_sprint25_marc_csv.py` | Les imports écrivent dans ES/OS (moteur externe obligatoire) ; ni SRU, ni REST déclaratif, ni FTS5 ; activation en YAML ; aucun test réel d'import | L2, L3, L5 | élevé |
| PRD-04 | Aucune modification des sources ; écritures limitées à l'index détenu par Silene | partiel | Écriture unique gardée `dependencies.py:148-170` ; `imports.enabled=False` `config/models.py:522-534` ; test mocké `test_audit_2026_12.py:818-823` | Imports activés : `_bulk` écrit dans `backend.index` (`adapter.py:828`), l'index même lu en mode direct, et écrase par `_id` ; pas de magasin propre à Silene | L1, L3 | élevé |
| PRD-05 | Configuration publique seulement après validation explicite visibilité, champs, droits | partiel | Publication explicite `routes.py:1660-1735` avec contrôle de capacités bloquant `capability_check.py:123-170` ; exposition `setup_service.py:79-91` | Aucune politique de visibilité documentaire (L1 absent) ; aucune validation des droits de diffusion ; `PUT /admin/v1/config` publie sans l'assistant | L1, L4 | élevé |
| PRD-06 | Une institution, une config, une API ; collections logiques d'une même source | partiel | Config unique, pas de multi-tenant ; index en liste/motif `models.py:171-181` ; `/v1/collections` (`public_api/routes.py:313-321`) | Pas de sélection de collections logiques (sets OAI, item sets) ; `list_sources` ne renvoie que l'index configuré (`adapter.py:417-418`) | L2, L4 | moyen |
| PRD-07 | Fonctionne sans LLM, cloud, abonnement, télémétrie obligatoire, compilateur externe | partiel | Aucune dépendance LLM/cloud (`requirements.txt`) ; OTel opt-in `app/tracing.py` | Appel sortant vers `api.github.com` actif par défaut (`admin_api/releases.py:16-18,62`) ; moteur ES/OS externe requis tant que FTS5 manque ; aucun test hors ligne | L3, L7 | moyen |
| §1.3 rôles | Rôles minimaux admin / public | satisfait | `auth/dependencies.py:9-16`, `auth/api_keys.py:13` ; tests `test_audit_2026_12.py:62-94` ; preuve réelle `scripts/docker-e2e.sh` (clé partenaire refusée sur l'admin) | — | L1 | faible |
| §1.3 quotas par clé | Clé partenaire avec quotas et capacités (recherche, moissonnage) | absent | — | Quota global identique (`models.py:239-245`) ; pas de capacité « moissonnage » par clé | L1, L6 | moyen |
| §1.3 anonyme | Accès anonyme seulement si activé | partiel | Modes `models.py:18,251` | **Contradiction** : défaut `anonymous_allowed` dans le modèle, l'assistant (`setup_service.py:185`) et `examples/config.yaml:55` | L1 | moyen |
| §1.4 | Ni SIGB, ETL, MCP, SQL direct, scraping, IIIF généré, multi-tenant | satisfait | Inspection négative ; `/v1/manifest` = redirection 302 (`public_api/routes.py:324-335`) ; importeurs gelés (`importers/__init__.py:22-34`) | Vérification négative sans test ; voir PRD-04 pour l'aspect ETL des imports | — | faible |

## §2 Compatibilité et niveaux de support

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| §2.1 niveaux A–D | Classer chaque connexion A/B/C/D ; C et D bloqués | absent | — | Aucune notion de niveau | L2, L6 | élevé |
| CON-01 | Registre public (versions, interface, mode, auth, formats, visibilité, date), sans borne ouverte | partiel | README (versions testées en CI) ; matrice `.github/workflows/ci.yml:107-124` | Pas de registre structuré ; **bornes ouvertes dans le code** : ES ≥ 7 (`adapter.py:353,399`), OS ≥ 1 (`opensearch/adapter.py:33`), découverte idem | L2 | moyen |
| §2.2 Koha | OAI-PMH (+SRU), miroir, notices publiques, exemplaires et masquage vérifiés | absent | — | Ni profil, ni détection, ni visibilité, ni instance réelle ; l'importeur OAI générique peut servir de base | L3, L5 | élevé |
| §2.2 PMB | Entrepôt OAI, miroir, portée et liens OPAC validés | absent | — | Base OAI générique seulement | L3, L5 | élevé |
| §2.2 Omeka S | API REST publique, miroir par défaut, tests ressources privées | absent | — | Pas de connecteur REST ; c'est pourtant la tranche verticale L4 | L4 | élevé |
| §2.2 AtoM | OAI DC (EAD option), miroir, archives non communicables exclues | absent | Importeurs EAD / OAI-EAD génériques (`importers/ead.py`), tests mockés | Ni profil ni qualification | L5 | élevé |
| §2.2 CollectiveAccess | API Providence ou export, codes d'accès, aucun accès privé implicite | absent | — | — | L5 | élevé |
| §2.2 qualification | Une version installable et un parcours réel par profil | absent | — | Aucune instance GLAM réelle en CI | L5, L8 | élevé |
| §2.3 Elasticsearch | Direct ; versions réelles, champs et politiques vérifiés | partiel | `adapters/elasticsearch/adapter.py`, `adapters/factory.py:28-44` ; 44 tests réels ES 7.17/8.15 ; `_field_caps` en réel (`test_real_backend.py:395-427`) | Politiques invérifiables sans L1 ; borne de version ouverte ; faux positif de `detect()` | L1, L2 | moyen |
| §2.3 OpenSearch | Direct ; tests distincts d'Elasticsearch | partiel | `adapters/opensearch/adapter.py` (sous-classe ES) ; CI OS 1.3/2.19 | Même suite paramétrée, rien de propre à OS ; `detect()` OS ne vérifie pas `distribution` | L2 | moyen |
| §2.3 Solr | Direct, traduction contrôlée | absent | `BackendType` `models.py:31` ; `app/TODO.md` | — | L2 | élevé |
| §2.3 OAI-PMH entrant | Identify, ListMetadataFormats, ListSets, ListRecords, reprise ; miroir ; DC | partiel | `importers/oaipmh.py:254` (Identify), `:302-414` (ListRecords, token) ; tests mockés | Ni ListMetadataFormats ni ListSets ; pas d'incrémental `from` ; suppressions ignorées (`:155`) ; cible ES et non un miroir ; aucun test réel | L3 | élevé |
| §2.3 SRU 1.1/1.2 | Explain, searchRetrieve, scan ; CQL construit par Silene | absent | — | — | L5 | élevé |
| §2.3 REST JSON | Profils et contrat déclaratif borné | absent | — | — | L4, L5 | élevé |
| §2.3 CSV / XML | Import et réimport ; CSV et DC XML obligatoires ; MARCXML minimal | partiel | `importers/csv_importer.py` ; MARCXML fichier `importers/__init__.py:216-224` ; tests mockés | Pas de DC XML en fichier ; chemin serveur, sans téléversement ; réimport sans suppressions ; cible ES | L3 | moyen |
| §2.3 SQLite FTS5 | Index local embarqué, filtres, facettes, pagination bornée | absent | Aucune occurrence de `fts5` ; SQLite ne sert qu'à l'état | — | L3 | élevé |
| §2.3 importeurs existants | MARC, LIDO, EAD conservés et qualifiés séparément | partiel | `importers/marc.py`, `lido.py`, `ead.py` ; gel ADR-002 | Conservés, non qualifiés (tests mockés) | L5 | faible |

## §6 Découverte et connecteurs

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| CON-02 | Profils déclaratifs à schéma versionné, extensions auditées, mises à jour signées | absent | Pas de code téléchargé ; seuls des dictionnaires d'indices en dur (`setup_service.py:104-150`) | Pas de registre, de schéma ni de gouvernance (ADR-P08) | L2 | élevé |
| §6.1 registre | Métadonnées publiques seulement, sans secret ni adresse interne | absent | — | Registre inexistant | L2 | moyen |
| §6.2 étape 1 | Normaliser l'adresse (HTTPS par défaut), garder le chemin, pas de secret dans l'URL | partiel | `check_backend_url` `models.py:184-205` ; préfixe conservé (test `test_audit_2026_12_phase2.py:1477`) | La découverte construit des URL `http://` (`setup_service.py:568`) | L2 | moyen |
| §6.2 étapes 2-3 | Sondes bornées sur signatures ; classes confirmé / probable ; preuves conservées | partiel | `_interpret_probe` (distribution ou tagline) ; tests mockés `test_sprint20_discovery.py` | Signature = une chaîne JSON ; `detect()` sans signature ; classes non conformes ; aucune preuve conservée | L2 | élevé |
| §6.2 étape 4 | Confirmation si ambiguïté ; 401/403 n'est pas une preuve ; identifiants après consentement | partiel | 401/403 → `needs_auth` sans type (`setup_service.py:578-588`) ; liaison des identifiants à l'origine `config/credential_binding.py` | Le type ES/OS est choisi par l'utilisateur et non vérifié | L2 | moyen |
| §6.2 étapes 5-6 | Capacités réelles, collections, limites de pagination ; choix du mode ou blocage | partiel | `check_capabilities` testé en réel | Ni limites de pagination, ni collections, ni choix de mode | L2, L3 | élevé |
| CON-03 | URL fournie, loopback, liste autorisée ; pas de scan ; budget 16 req / 4 conc. / 2 s / 10 s | partiel | Liste fixe et `SILENE_DISCOVERY_HOSTS` (`setup_service.py:522-572`) ; `follow_redirects=False` | Hôtes Docker non loopback sondés par défaut ; l'URL saisie n'est pas sondée ; 6 workers, 1,5 s par phase, aucune échéance globale ; budget non testé | L2 | moyen |
| CON-04 | Signatures par version, sous-chemins et proxys ; ne pas inventer d'URL | partiel | Sous-chemin conservé ; l'OAI utilise l'URL saisie | Pas de signatures par version (plancher majeur seulement) | L2 | moyen |
| CON-05 | Anonyme préféré ; Basic/Bearer/clé selon HTTPS ; jamais le mot de passe admin source | partiel | Modes none/basic/bearer/api_key (`models.py:99-160`) ; secrets hors YAML ; liaison à l'origine | **Identifiants acceptés en HTTP clair** ; connecteurs OAI sans authentification | L2 | élevé |
| CON-06 | Capacités vérifiées réellement ; capacité absente → masquer ou erreur, jamais vide simulé | partiel | `_field_caps` sur moteurs réels ; blocage à la publication `routes.py:1686-1712` | **Contradiction** : filtre ou suggestion sur champ absent = simple avertissement puis 200 vide (`capability_check.py:18-23,142-149`) ; le Protocol demande `suggest → []` (`adapters/base.py:121-128`) | L1, L2 | élevé |
| §6.3 direct / miroir | Matrice de décision ; OAI et fichiers en miroir obligatoire | absent | — | Pas de notion de mode ; les imports alimentent l'index direct | L3 | élevé |
| §6.3 transition | Aperçu, estimation stockage, consentement, migration transactionnelle | absent | — | — | L3, L6 | moyen |

## §7 Reconnaissance documentaire et mapping

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| MAP-01 | Proposition par profils, vocabulaires, structure, valeurs observées | partiel | `propose_mapping` `setup_service.py:451-490` (indices par profil library/museum/archive) | **Noms de champs seulement**, d'après le `_mapping` ; aucun échantillon de valeurs | L4 | élevé |
| §7.1 étapes 1-4 | Détection du format ; échantillon 100–500 ; profilage ; alternatives classées | absent | `extract_index_choices` aplatit le mapping ES | Ni échantillonnage ni statistiques | L4 | élevé |
| §7.1 étape 5 | Plan de requêtes distinct (affichage, recherche, filtre, facette, tri, id, date) | partiel | `query_fields`, `effective_search_fields` (`factory.py:39-43`) | Pas de plan généré ; champs non rattachés à une politique de publication | L1, L4 | moyen |
| §7.1 étape 6 | Validation sur échantillons ; collisions, types mixtes ; tests backend | partiel | `check_capabilities` en réel | Ni validation par échantillon ni détection de collisions | L4 | moyen |
| §7.1 étape 7 | Ambiguïtés présentées ; validation humaine des correspondances critiques | partiel | Écran mapping, `id`/`type` obligatoires (`routes.py:1324-1385`) | Ni ambiguïtés ni exemples métier affichés | L4, L6 | moyen |
| §7.2 contrat | Source, cardinalité, transformation, précondition, absence, provenance, méthode, confiance, version | partiel | `FieldMapping` `models.py:310-325` ; 9 modes (`schema_mapper.py:153-163`) | Manquent cardinalité, précondition, politique d'absence, provenance, méthode, confiance, version | L4 | moyen |
| §7.2 transformations | Pas de code arbitraire, réseau ni secret ; templates bornés | satisfait | `string.Template` + allowlist `schema_mapper.py:102-133` ; tests `test_sprint18_hardening.py:132-154` (comportement purement local) | — | — | faible |
| §7.2 identifiant | Stable, non vide, unique ; technique ≠ patrimonial | partiel | Repli `_id`, 502 si vide (`schema_mapper.py:205-217`) ; ids complexes testés en réel | Pas de contrôle d'unicité | L4 | moyen |
| §7.2 type | Profil, valeur source ou constante validée | partiel | Mode `constant` ; `type` obligatoire dans l'assistant | **Repli silencieux `type="record"`** (`schema_mapper.py:209-211`) | L4 | faible |
| §7.2 titre, créateurs, sujets | Valeurs fidèles, multiplicité conservée | partiel | `split_list` ; multivalué testé en réel (`test_heritage_corpus.py`) | Pas de multilingue ; valeurs non convertibles supprimées avec un simple log | L4 | faible |
| §7.2 dates | Préserver le texte source ; bornes seulement si interprétation sûre | partiel | `DateInfo.display` | **`date_parser` rend `None` pour `1850`, `1850?`, `ca. 1700`** (vérifié) et tronque à AAAA-MM-JJ (`schema_mapper.py:252-261`) | L4 | moyen |
| §7.2 droits | Mention source conservée ; absence ≠ domaine public | partiel | `RightsInfo`, `Availability.public=False` par défaut | Aucune règle de diffusion fondée sur les droits | L1 | moyen |
| §7.2 liens | URI validées, sans secret ni identifiant interne | partiel | `_safe_public_url` `schema_mapper.py:264-277` | **Accepte `https://user:secret@host/x?token=…`** (vérifié) ; `links.*` en mode `direct` non validés | L1, L4 | moyen |
| §7.2 hiérarchie | Relations réellement fournies, pas de reconstruction | partiel | `archive.parent_id` issu de l'EAD | Non qualifié sur AtoM | L5 | faible |
| §7.2 champs inconnus | Non publiés tant que non approuvés | partiel | `allow_raw_fields=False` par défaut (`models.py:57`) | **Contradiction latente** : activé, tout le document source (hors clés `_*`) est publié (`schema_mapper.py:218-219`) | L1 | élevé |
| MAP-02 | Préremplissage sans auto-approbation des champs sensibles ; catégories explicables | partiel | La proposition reste un brouillon soumis par l'utilisateur | Ni catégories ni notion de champ sensible | L1, L4 | moyen |
| MAP-03 | Exactitude, couverture, abstention mesurées ; ≥ 95 % sur champs essentiels | absent | Le corpus `tests/fixtures/corpus/heritage.json` teste le runtime, pas la proposition | — | L4, L5, L8 | élevé |
| MAP-04 | Échec de conversion : ni 500 ni corruption ; quarantaine en miroir ; aperçu réel | partiel | 502 explicite (`schema_mapper.py:212-240`) ; aperçu `run_probe_search` | **Une notice invalide fait échouer toute la page de recherche en 502** (`public_api/routes.py:159`) ; pas de quarantaine ; l'aperçu montre des valeurs brutes | L3, L4 | élevé |
| MAP-05 | Détecter les changements de schéma, profil, capacité ; suspendre | absent | `/admin/v1/status` évalue le mapping sur un document fictif (`admin_api/routes.py:115-127`) | Ni surveillance ni suspension | L1, L6 | élevé |
| §7.3 IA | Désactivée par défaut, jamais une autorité | satisfait | Aucun module IA dans `app/` ni dans les dépendances | Satisfait par absence | — | faible |

### Constats du domaine
- Le périmètre V1 (registre, niveaux A–D, cinq profils, Solr, SRU, REST, FTS5, modes direct/miroir) est essentiellement absent : le code est une façade directe ES/OS.
- `detect()` donne des faux positifs, l'adaptateur OpenSearch accepte un Elasticsearch, aucune borne haute de version.
- Avec `imports.enabled`, les importeurs écrivent dans l'index lu en mode direct.
- CON-06 est contredit : un filtre ou une suggestion sur un champ absent renvoie 200 vide.
- `allow_raw_fields` publie des champs non approuvés ; mode public par défaut `anonymous_allowed`.
- Mapping fragile : heuristique par noms, dates patrimoniales perdues, liens avec identifiants acceptés, repli `type="record"`, une notice invalide fait échouer la page.
- Identifiants backend acceptés en HTTP clair ; vérification de version GitHub active par défaut.

## §3 Architecture cible

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| §3.1 couches | Découverte, connecteurs, collecte, normalisation/visibilité, miroir, politique, QueryPolicyEngine, API | partiel | `adapters/base.py:44-149`, `query_policy/engine.py`, `mappers/schema_mapper.py`, `importers/` | Ni registre, ni découverte applicative, ni couche publication/visibilité, ni miroir local | L1, L2, L3 | élevé |
| §3.1 politique avant exécution | Filtre documentaire compilé avec la requête en mode direct | partiel | `policy.parse` avant `adapter.search` (`public_api/routes.py:153-157`) ; preuve réelle `test_real_backend.py:167-199` | La politique borne les paramètres mais aucun périmètre documentaire n'est compilé ; `get_record` ne valide que l'identifiant | L1 | élevé |
| §3.2 socle | Conserver FastAPI, Pydantic, SQLite d'état, Jinja, CLI | satisfait | `pyproject.toml`, `storage/sqlite_store.py`, `cli.py`, `admin_ui/templates/` ; CI et docker-e2e réels | — | — | faible |
| §3.2 modules | `connectors/`, `discovery/`, `publication/`, `sync/`, `qualification/` séparés | absent | — | La découverte est noyée dans `admin_ui/setup_service.py:493-714` | L2, L3 | moyen |
| §3.2 découvertes | Séparer découverte produit, protocole et moteur d'index | absent | Sonde ES/OS seulement (`setup_service.py:522-650`) | Aucune identification de produit (Koha…) ni de protocole (OAI/SRU) | L2 | élevé |
| §3.2 interfaces | ReadAdapter / HarvestAdapter / OwnedIndexWriter ; connecteur direct sans écriture | absent (contredit) | `bulk_index` dans le même Protocol que la lecture (`adapters/base.py:124-139`) ; `container.ingest` écrit dans l'index publié (`dependencies.py:148-157`) | Le seul garde-fou est un réglage (`imports.enabled`), pas un type | L2, L3 | élevé |
| §3.2 réponses normalisées | Pas de `hits.hits`, `_source`, `aggregations` hors adaptateurs | partiel (contredit) | Lectures de la forme ES dans `public_api/routes.py:158,171`, `oai_provider.py:519-527`, `setup_service.py:436-447` | `search()` renvoie le dict brut du moteur ; pas de `SearchPage` : Solr ou FTS5 casseraient ces appels | L2 | moyen |
| §3.2 frontière de politique | QueryPolicyEngine commune ; routes sans DSL | partiel | Routes sans DSL ; recherche, facettes, suggestion par `policy.parse*` | **Le test live de l'assistant construit `NormalizedQuery` à la main** (`setup_service.py:422-435`) ; aucun type « requête autorisée » | L1, L2 | moyen |
| §3.2 capacités | Capacités effectives annoncées par collection | partiel | `_field_caps` (`adapter.py:614-630`), `capability_check.py:123-167` ; preuve réelle `test_real_backend.py:395-428` | Vérifiées seulement à la publication ; pas d'objet `Capabilities` typé | L2 | moyen |
| §3.2 stockage | État séparé du miroir ; migrations verrouillées ; mono-instance | partiel | `sqlite_store.py:161-164`, `migrations.py:414-429` ; garde-fou workers `runtime_paths.py` ; `replicas: 1` | Pas de miroir ; migration idempotente mais sans verrou | L3 | moyen |
| §3.2 ADR-002 | Compilateur externe facultatif, aucune JVM | satisfait | `docs/adr-002-compiler-separation.md` ; aucune dépendance JVM | Exigence négative | — | faible |
| §3.3 Connector | `detect`, `connect`, `capabilities`, `collections`, `schema`, `sample`, `visibility` | absent | Analogues partiels `base.py:48-69` | Ni `Target`, ni `ProbeBudget`, ni `SecretRef`, ni `VisibilityEvidence` | L2 | élevé |
| §3.3 ReadAdapter | `search`, `get` avec portée, `facets`, `suggest` typés | partiel | `base.py:82-121` | Retours en dict brut ; `get_record` sans `PublicationScope` | L1, L2 | élevé |
| §3.3 HarvestAdapter | `begin` / `next` avec checkpoint | absent | `importers/oaipmh.py` moissonne hors contrat | Ni session, ni fenêtre, ni checkpoint | L3 | moyen |
| §3.3 OwnedIndexWriter | `apply` / `activate` par génération atomique | absent | `_bulk` direct dans l'index servi (`adapter.py:806-836`) | — | L3 | élevé |
| §3.3 types | `AuthorizedQuery` / `PublicationScope` issus du seul moteur de politique | absent | `schemas/query.py:6` construit librement | — | L1 | élevé |
| §3.3 SearchPage | Total exact ou minorant signalé | partiel | `track_total_hits: True` | Aucun type ni canal de diagnostic | L2 | faible |
| §3.3 erreurs | Taxonomie typée (refusé, non supporté, indisponible, config, données, quota, sécurité indéterminée) | partiel | Codes en chaînes (`errors.py:21-37`) | Pas de taxonomie fermée | L2 | moyen |

## §4 Installation et distribution

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| Mode poste local | Installateurs signés, démarrage en un clic | partiel | Briefcase (`pyproject.toml:188-253`), `desktop.py`, `release.yml:117-163` ; tests unitaires | Non signés (`--adhoc-sign`) ; jamais exécutés dans cette campagne ; un ES/OS externe reste obligatoire | L7, L3 | élevé |
| Mode serveur | Distribution Linux : runtime, moteur, service, assistant, TLS | absent | Documentation seulement (`INSTALL.md`, exemples nginx/Traefik) | Ni paquet, ni unité systemd, ni assistant TLS | L7 | élevé |
| Mode container | Image OCI reproductible | satisfait | `Dockerfile` (dépendances hachées, non root, healthcheck) ; multi-arch, SBOM, provenance (`release.yml:108-110`) ; preuve réelle `scripts/docker-e2e.sh` en CI | Image de base non épinglée par digest | L7 | faible |
| Mode hébergé | Aucun SaaS requis | satisfait | Aucune dépendance cloud | — | — | faible |
| INS-01 | Runtime, dépendances, SQLite/FTS5 et ressources inclus ; moteur externe optionnel | partiel | Briefcase embarque Python et les dépendances listées | FTS5 absent ; moteur externe obligatoire ; WebKitGTK via `sudo apt` ; **`defusedxml` absent des `requires` Briefcase alors que `app.main` l'importe** (vérifié) : risque de plantage du bundle | L3, L7 | élevé |
| INS-02 | Installateurs issus de la CI, signés, notarisés, avec sommes, SBOM, provenance | partiel | `SHA256SUMS` ; SBOM et provenance pour l'image seulement | Ni signature ni notarisation ; **`docs/first-launch.md` présente le contournement SmartScreen/Gatekeeper comme parcours normal** ; dépend d'ADR-P06 | L7 | élevé |
| INS-03 | Installation sans droits admin ; privilèges expliqués | non vérifié | Réglages Briefcase par défaut | `sudo` requis pour WebKitGTK ; rien d'expliqué dans l'application | L7 | moyen |
| INS-04 | Loopback, port libre, navigateur ouvert, jeton court à usage unique, aucun secret journalisé | partiel | Loopback et plage de ports (`desktop.py:110-133,230`) ; OTP haché, 300 s, consommation atomique (`sqlite_store.py:492-542`) ; `Referrer-Policy: no-referrer` | **L'URL magique est écrite dans stdout et dans `launcher.log` persistant** (`desktop.py:67-107,241-246`) ; `silene start` affiche la clé admin bootstrap (`cli.py:176-180`) sur le port fixe 8000 | L7, L6 | élevé |
| INS-05 | API fermée ou « non publiée » avant publication ; accès privé par défaut | absent (contredit) | Brouillon séparé dans l'assistant (`setup_service.py:240-261`) | **Une installation vierge sert l'API en anonyme** contre `http://localhost:9200/records` (`config/models.py:212-213,251`) ; aucun état « non publié » ; `/admin/ui/config` et l'API admin éditent l'actif directement | L1 | élevé |
| INS-06 | Démarrage/arrêt depuis l'interface, reprise après crash, service OS | partiel | Healthcheck Docker, Deployment k8s | Ni contrôle start/stop, ni service OS ; fermer la fenêtre arrête tout | L7, L6 | moyen |
| INS-07 | Emplacements, espace, droits, port, version, statut ; stockage vérifié avant sync | partiel | Chemins dans le tableau de bord ; `silene print-paths` | Ni espace disque, ni droits, ni port ; aucune vérification avant import | L6 | moyen |
| INS-08 | Mise à jour assistée, téléchargement vérifié, sauvegarde pré-migration, rollback | partiel | Vérification de version (`releases.py`) ; pas d'auto-update ; migration en place (docker-e2e) | Pas de sauvegarde avant `migrate()` ; pas de rollback | L7 | moyen |
| INS-09 | Désinstallation : conserver, exporter ou supprimer | absent | Seul l'export de configuration existe | — | L7 | moyen |
| INS-10 | Installation hors ligne | partiel | Image et wheel autonomes ; vérification de version tolérante hors ligne | WebKitGTK/WebView2 à part ; jamais exécuté hors ligne | L7 | moyen |
| §4.2 assistant serveur | FQDN, URL externe, DNS, HTTPS, trusted proxies, Host, test réseau | absent | Réglages manuels (`models.py:266-280`, `main.py:386-409`) | Pas d'état « prêt localement, publication externe non validée » | L7, L6 | élevé |
| §4.2 pas d'ouverture non autorisée | Ni port, ni tunnel, ni pare-feu, ni certificat sans autorisation | satisfait | Aucun code de ce type ; bureau en loopback | Exigence négative | — | faible |
| §4.2 admin séparée | Admin séparée logiquement, accès local/VPN | partiel | Préfixe `/admin` authentifié | Même processus et même port ; ni liste IP ni écoute séparée | L7 | moyen |
| §4.2 confirmation | Publication publique confirmée séparément de l'installation | absent | — | Lié à INS-05 | L1, L6 | élevé |

## §5 Assistant d'installation

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| §5.1 FR/EN | Tous les écrans, erreurs, infobulles, diagnostics | partiel | Catalogues `i18n.py` ; landing et navigation traduites | Les 11 gabarits `setup/*.html` sont en anglais en dur ; messages des routes en anglais | L6 | moyen |
| §5.1 langage métier | Ni `index`, `keyword`, `DSL`, `env var` en mode simple | absent (contredit) | `setup/source.html` (« Index name »), `setup/backend.html` (« env var »), `setup/mapping.html` (modes `split_list`…) | Texte obsolète « Coming next (Sprint 15) » | L6 | moyen |
| §5.1 accessibilité | WCAG 2.2 AA, clavier, lecteurs d'écran | non vérifié | — | Aucun test ; `<a><button>` imbriqués (`source.html:33`) | L6 | moyen |
| §5.1 mode expert | Mode expert séparé | partiel | `/admin/ui/config`, API admin | Pas de mode simple distinct : l'assistant est déjà expert | L6 | faible |
| §5.1 reprise | Reprenable, retour, annulation non destructive, aperçu avant changement | partiel | Brouillon persistant, boutons Retour, résumé final | La langue s'applique à l'actif sans aperçu (`routes.py:875-921`) ; **l'étape clés crée une clé active avant publication** | L6 | moyen |
| §5.1 sans LLM | Pas de LLM obligatoire | satisfait | Aucune dépendance IA | — | — | faible |
| Écran 0 | Langue ; essai local ou service ; vérification système et espace | partiel | `setup/landing.html` | Ni choix local/service ni vérification système | L6 | faible |
| Écran 1 | Adresse ou fichier, détection, identifiants ; TLS, identification, capacités | partiel | `setup/backend.html` ; découverte ES/OS ; réel `test_real_backend.py:157` | Ni fichier, ni produit, ni protocole, ni diagnostic TLS | L2, L4 | élevé |
| Écran 2 | Collections : noms métier, volume, exemples, visibilité | partiel | `setup/source.html` | Un seul index saisi à la main | L1, L2, L4 | élevé |
| Écran 3 | Aperçu réel avant/après, ambiguïtés, identifiant stable | partiel | `propose_mapping` ; `id` et `type` obligatoires | Pas d'aperçu sur de vraies notices | L4, L6 | élevé |
| Écran 4 | Accès privé / partenaires / public, champs et droits ; blocage si visibilité indéterminée | partiel | `setup/security.html`, `setup/exposure.html` | Pas d'option « privé » ; ni droits ni politique de visibilité | L1, L6 | élevé |
| Écran 5 | Tests réels ; avertissements acceptés à part | partiel | Contrôle de capacités à la publication ; preuve réelle `test_real_backend.py:395-428` | Test live facultatif et brut ; avertissements affichés seulement après publication | L1, L6 | élevé |
| Écran 6 | Résumé, URL, clés ; activation atomique, santé, test externe | partiel | `done.html`, bascule atomique (`dependencies.py:337-361`) | Ni contrôle de santé après activation ni test externe ; aucun parcours réel de l'assistant | L6, L7 | moyen |
| INS-11 | « Publier » bloqué sans contrôles sur la révision courante ; republication idempotente | partiel | Contrôle bloquant rejoué au clic (`routes.py:1683-1715`) | Pas d'identifiant de révision ; `test_result` non invalidé ; brouillon supprimé après publication | L6 | moyen |
| INS-12 | Test live sur la configuration candidate complète | absent (contredit) | `setup_service.py:415-448` | Recherche brute du backend, hors politique et hors mapper : exactement ce que la spec interdit | L1, L6 | élevé |
| INS-13 | Fiche d'assistance sans secret pour l'administrateur du logiciel source | absent | — | — | L5, L6 | moyen |
| §5.3 messages | Produit reconnu, mode générique, blocage, choix de champs, local ≠ Internet | absent | `published.html` : « Your API is now live » | Trompeur sur un poste local | L2, L6 | moyen |

## §8 Frontière de publication

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| SEC-01 | Refus par défaut ; publication seulement sur preuve du périmètre public | absent | Défauts `public_mode: anonymous_allowed`, `index: records` (`config/models.py:213,251`), repris par l'assistant (`setup_service.py:185`) ; index `*` accepté | Ni preuve (`evidence_id`), ni stratégie de visibilité, ni `unknown: deny` ; le contrôle de capacités vérifie la technique, pas la publiabilité | L1 | élevé |
| SEC-02 | Politique versionnée distincte du mapping ; usages par champ ; aucun champ brut | partiel | Listes blanches dispersées (`mapping`, `allowed_facets`, `allowed_sorts`, `allowed_include_fields`, `query_fields`) appliquées par `engine.py:133-163` | Ni version ni brouillon. **Trois chemins de brut** : `allow_raw_fields` publie tout le `_source` (`schema_mapper.py:219-220`) ; `/v1/suggest` renvoie la valeur brute d'un champ backend (`adapter.py:771-791`) ; facettes et filtres sur champs non publiés | L1 | élevé |
| SEC-03 | Même périmètre partout ; un champ privé n'influence rien ; privé = 404 | absent | Aucun périmètre dans `translate_query`, `get_record`, `suggest`, `get_facets`, `harvest_page`, `datestamp_stats` | **Vérifié** : par défaut `allowed_facets` contient `institution`, `collection`, `language`, `subject` alors que le mapping publié ne contient que `id`, `title`, `type`, `description`, `creators` ; une facette ou un filtre sur ces champs agrège les valeurs backend non publiées ; le tri `date_*` porte sur `date.start`, non publié ; aucun test canari | L1, L8 | élevé |
| SEC-04 | En direct, restriction par la source ou dans chaque requête ; sinon désactiver | absent | Aucun prédicat ajouté ; pas de post-filtrage | Rien ne vérifie que le compte backend est restreint | L1, L3 | élevé |
| SEC-05 | Révocation rapide, purge des caches, fraîcheur, bouton « dépublier » | partiel | Pas de cache serveur ; ETag du corps rendu, backend interrogé à chaque requête (réel `test_real_backend.py:310`) | Pas de bouton « dépublier » ; l'OAI annonce `deletedRecord=no`, aucun retrait n'atteint les moissonneurs ; `public, max-age=60` dans les caches partagés | L1, L3, L6 | élevé |
| SEC-06 | Étiquetage des droits ; liens sans proxy ; rien d'interne ni de réserve | partiel | `rights`/`availability` ; `/v1/manifest` en 302 sans récupération | Le profil musée pré-mappe `museum.current_location` (`setup_service.py:122`) ; l'import EAD ignore `@audience="internal"` | L1, L4, L5 | élevé |
| §8.2 politique | Bloc `publication` : statut, révision, scope, visibilité, champs × usages, accès, fraîcheur | partiel | Seuls `auth.public_mode`, `oai.enabled`, `imports.enabled` | Tout le reste est absent | L1 | élevé |

## §9 Sécurité applicative et infrastructure

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| §9.1 modèle de menace | Acteurs, actifs, hors garantie documentés | partiel | `SECURITY.md`, README « Security model » | Pas de modèle structuré | L8 | faible |
| SEC-07 | Clés admin et publiques distinctes ; la clé admin n'est pas une clé partenaire | partiel | Clé publique → 403 sur l'admin (`auth/dependencies.py:9-16`) ; tests C1 | **Vérifié : la clé admin est acceptée comme clé partenaire** (`enforce_public_auth` ignore le rôle, `auth/dependencies.py:19-26`) ; `/metrics` anonyme hors production alors que le défaut est `development` (contredit `SECURITY.md`) | L1, L6 | moyen |
| SEC-08 | Secrets hachés, aléa fort, comparaison constante, rotation, affichage unique | partiel | HMAC-SHA256 poivré, rotation/révocation invalidant les sessions, affichage unique | Jeton `/metrics` comparé par `!=` (`main.py:433-436`) | L0, L7 | faible |
| SEC-09 | Secrets backend jamais en YAML, logs, brouillons, export | partiel | Fichiers 0600, YAML expurgé, noms `*_env` restreints, export expurgé | **Vérifié : le mot de passe ou jeton backend saisi dans l'assistant est conservé en clair dans `setup_drafts`** (`admin_ui/routes.py:950-959` → SQLite, 24 h) ; le README affirme le contraire | L0, L6 | moyen |
| SEC-10 | Identifiants liés à l'origine, TLS vérifié, CA privée | partiel | `credential_binding.py`, redirections refusées, vérification TLS httpx | Pas d'option de CA privée ; pas de test de certificat | L2, L7 | moyen |
| SEC-11 | Sortie réseau contrôlée : SSRF, DNS, adresses internes | partiel | `follow_redirects=False` partout ; aucune URL arbitraire côté public | Aucune validation d'IP ni de DNS ; URL backend et OAI libres côté admin ; importeurs fichier sur tout chemin serveur | L2 | moyen |
| SEC-12 | Pas de DSL client ; grammaire bornée ; fuzzing | partiel | Paramètres en liste fermée, répétitions refusées ; identifiants piégés testés en réel | `q` passe dans `simple_query_string` (syntaxe `* ~ \|` non bornée) ; aucun fuzzing | L2, L8 | moyen |
| SEC-13 | Limites, timeout, concurrence, budget, circuit breaker | partiel | Plafonds de requête, retries bornés avec échéance, limiteur de débit | Ni concurrence vers la source, ni budget global, ni circuit breaker ; corps d'`import-config` non borné | L2, L8 | moyen |
| SEC-14 | Sessions admin HttpOnly/SameSite/Secure, CSRF, expiration, lockout derrière proxy | satisfait (en processus) | `models.py:253-259`, CSRF HMAC, TTL et inactivité, lockout par IP transmise ; tests `test_sprint2_hardening.py`, `test_sprint18_hardening.py`, `test_audit_2026_12.py` | Pas de preuve derrière un vrai reverse proxy (TST-20) | L6, L7 | faible |
| SEC-15 | CORS fermé, en-têtes, validation Host, pas de docs admin publiques | partiel | CORS off ; en-têtes de sécurité ; `/v1/openapi.json` sans l'admin | Validation Host désactivée par défaut ; hors production, `/docs` et `/openapi.json` exposent l'admin, et `docker-compose.yml` fixe `SILENE_ENV=development` | L7 | moyen |
| SEC-16 | XML sans DTD, limites ; CSV/JSON bornés ; formules CSV neutralisées | partiel | defusedxml ; réponse OAI bornée à 32 Mio | **Vérifié : aucune neutralisation des formules dans `/v1/search?format=csv`** (`public_api/routes.py:65-84`) ; fichiers importés non bornés | L3, L6 | moyen |
| SEC-17 | Logs bornés, secrets expurgés ; test avec secrets canaris | partiel | structlog JSON ; userinfo d'URL expurgé ; `q` absent du log | Seul l'userinfo est expurgé (le README dit davantage) ; URL d'import OAI loguée avec sa query ; corps d'erreur backend logué (500 caractères) | L6, L8 | moyen |
| SEC-18 | Aucune écriture sur la source ; import vers un index détenu par Silene | partiel | `imports.enabled=false` ; point unique `container.ingest` ; test `test_p28_*` | Activé, l'import écrit dans le `backend.index` publié ; pas de contrat de transport en lecture seule ; pas de test réel d'absence de mutation | L2, L3 | moyen |
| SEC-19 | Dépendances verrouillées, scan, SBOM, divulgation | partiel | `requirements.txt` haché, `--require-hashes`, dependabot, SBOM de l'image, `SECURITY.md` | Pas de scan de vulnérabilités (pip-audit, trivy) | L7 | moyen |
| SEC-20 | Caches et jetons suivent la politique | partiel | ETag sur le corps ; clés relues à chaque requête ; jetons OAI signés et liés au contexte | Passer en accès par clé laisse `public, max-age` dans les caches ; jetons non liés au mode d'accès ni au mapping | L1 | faible |
| Proxy IIIF | Pas de proxy générique ; destinations approuvées | partiel | Simple 302 | Aucune liste de destinations ; `links.iiif_manifest` en mode `direct` non validé : **redirection ouverte** via `/v1/manifest` | L1, L4 | moyen |
| §9.2 profils | Trois profils, défaut privé/test ; le profil ne change ni visibilité ni champs | partiel | Trois modes d'accès ; profils de limites `prudent`/`standard` | Défaut `anonymous_allowed` ; un profil modifie l'exposition via `allow_raw_fields` ; limites plus lâches que l'exemple (profondeur 2000, timeout 15 s) ; 503 sans Retry-After hors OAI | L6, L1 | moyen |
| §9.3 confidentialité | Diagnostic local, export de support expurgé, pas de télémétrie opt-out | partiel | OTel opt-in ; rétentions ; export expurgé | Vérification de version GitHub active par défaut ; `usage_events` stocke l'IP 30 jours ; pas d'export de support | L6 | moyen |

## §10 Mode miroir et synchronisation

Les importeurs et le planificateur ne sont testés qu'avec des adaptateurs factices : aucune preuve réelle dans ce chapitre.

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| SYN-01 | Magasin local SQLite FTS5 avec générations, migrations, verrou d'instance | absent (contredit) | Aucune occurrence de FTS5 ; le SQLite d'état ne contient que clés, sessions, imports | Les importeurs écrivent par `_bulk` dans l'index ES/OS publié (`adapter.py:806-850`) via le protocole de lecture | L3 | élevé |
| SYN-02 | Estimer taille et disque avant import ; plafond | absent | — | — | L3 | moyen |
| §10.2 machine d'états | queued → running → validating → ready → activated, pause, annulation | partiel | `import_runs.status` : `running`, `succeeded`, `partial`, `failed` | Ni checkpoint, ni génération, ni révision de mapping ou de politique | L3 | élevé |
| §10.2 échec partiel | Distinct du succès | partiel | Statut `partial` ; test `test_sprint22_oaipmh.py:387` | Une erreur en cours de moisson donne `failed` alors que les lots écrits restent publiés | L3 | élevé |
| §10.2 reprise | Job interrompu détecté au redémarrage ; reprise | absent | — | Un job tué reste `running` indéfiniment | L3 | moyen |
| §10.2 exclusivité | Un seul job d'écriture par source | absent | Aucun verrou (`admin_api/imports.py:187-249`, `scheduler.py:148-185`) | Manuel et planifié peuvent tourner ensemble | L3 | moyen |
| §10.3 préalables | Périmètre, droits, formats, estimation ; consentement au stockage | partiel | `identify` ; garde `imports.enabled` | — | L1, L3 | moyen |
| §10.3 collecte | Paginée, visibilité avant persistance, validation, isolement des invalides | partiel | Lots de 500 | Aucune visibilité avant écriture ; invalides ignorés sans être comptés | L1, L3 | élevé |
| §10.3 compteurs | Checkpoints durables ; lus / acceptés / exclus / invalides / supprimés | absent | Seuls `records_ingested` et `records_failed` | — | L3 | moyen |
| §10.3 activation | Génération candidate isolée, validation, activation atomique, caches invalidés | absent (contredit) | Écriture directe dans l'index en ligne | Une génération à moitié écrite est publiée | L3 | élevé |
| SYN-03 | Idempotence sur (source, identifiant) ; pas d'écrasement par plus ancien | partiel | `_id = doc["id"]` : réessais idempotents | Clé = `id` seul : deux sources ou un indexeur externe s'écrasent ; aucune comparaison de version | L3 | élevé |
| SYN-04 | Incrémental borné, recouvrement, checkpoint, Retry-After | absent | `ListRecords` sans `from`/`until` (`oaipmh.py:340-342`) | Moisson complète à chaque exécution ; Retry-After ignoré | L3 | élevé |
| SYN-05 | Suppressions et retraits prioritaires ; tombstones ou réconciliation | absent (contredit) | `status="deleted"` ignoré (`oaipmh.py:154-156`) | **Une notice supprimée ou rendue privée à la source reste publiée indéfiniment** (viole aussi SEC-05) ; le README annonce pourtant « keeps the catalogue fresh » | L1, L3 | élevé |
| SYN-06 | Respecter `deletedRecord` ; mode fichier explicite | partiel | Pas de suppression implicite | `deletedRecord` ignoré ; aucun mode déclaré | L3 | moyen |
| SYN-07 | Planificateur avec pause, annulation, jitter ; import désactivé par défaut | partiel | Cadences hourly/6h/daily/weekly ; désactivé par défaut ; tests `test_sprint27_scheduler_oai.py` | Ni jitter, ni pause, ni annulation ; `last_run_at` mis à jour même en échec | L3, L6 | élevé |
| §10.5 robustesse | Pages, octets, délai, réessais avec jitter, cycles, XML strict | partiel | 32 Mio, 10 000 pages, 6 h ; jeton répété détecté ; defusedxml ; pas de redirection | Pas de réessai exponentiel ; une troncature laisse des lots publiés | L3 | moyen |

## §11 Contrat API publique

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| §11.1 | Préserver `/v1`, diff OpenAPI, même contrôle partout | partiel | Instantané des chemins (`test_sprint5_contract.py:263`) ; `enforce_public_auth` partout | Aucune politique de visibilité ; pas de diff OpenAPI généré | L0, L1 | élevé |
| `GET /` | Accueil sans détail backend | partiel | `landing/routes.py:116-123` | Affiche la marque et non l'institution, la version, et une sonde d'accessibilité du backend | L6 | faible |
| `GET /v1/search` | Pagination bornée, total qualifié | partiel | `public_api/routes.py:118-207` ; réel `test_volume.py:93` (total exact au-delà de 10 000) | Pas de `total_relation` ; repli `total = len(results)` ; la route lit `hits.hits` | L0, L2 | moyen |
| `GET /v1/records/{id}` | Identifiant opaque, 404 si absent ou non visible | partiel | Convertisseur `recordid`, `validate_record_id` ; réel : identifiants piégés, 404, uvicorn | « Non visible » n'existe pas | L1 | élevé |
| `GET /v1/facets` | Facettes autorisées sur le périmètre ; approximation signalée | partiel | Liste d'autorisation, `max_facets` | Approximation des agrégations `terms` non signalée | L1, L2 | moyen |
| `GET /v1/suggest` | Champs publics autorisés ; capacité explicite | partiel | `parse_suggest` | `suggest_field` non vérifié contre le mapping, lecture en `_source` brut | L1, L2 | moyen |
| `GET /v1/collections` | Collections publiées, sans nom d'index | satisfait | `routes.py:313-321` ; test `test_p34_*` | Une seule collection | — | faible |
| `GET /v1/schema` | Champs et capacités autorisés ; version du contrat | partiel | `routes.py:357-380` | Ni version ni capacités ; expose `mode` et `criticality` du mapping | L1, L2 | faible |
| `GET /v1/openapi.json` | Conforme aux capacités | partiel | `main.py:498-520` | Liste `/metrics`, `/v1/readyz`, `/v1/oai` même désactivé | L0 | faible |
| `GET /v1/auth/whoami` | Métadonnées minimales | satisfait | `routes.py:275-302` | — | — | faible |
| `GET /v1/livez` | Liveness minimale ; readiness admin | satisfait | `routes.py:87-105` | `readyz` sous `/v1` et dans l'OpenAPI public | — | faible |
| `GET /v1/oai` | OAI optionnel, accès et quotas | partiel | `routes.py:388-429` | Quota partagé avec le REST | L0 | moyen |
| §11.2 pas de mutation | Aucune mutation publique ; manifest soumis à SEC-03 | partiel | Tout en GET ; `/v1/manifest` en 302 | Manifest hors périmètre | L1 | moyen |
| §11.3 requête | `q` borné sans DSL ; OR intra-champ, AND inter-champs ; dates invalides → 400 | satisfait | `engine.py`, `adapter.py:471-503` ; réel : filtres, tri, chevauchement de dates partielles | Mini-syntaxe de `simple_query_string` à documenter | — | faible |
| §11.3 pagination | `page`/`page_size` bornés ; pas de curseur public | satisfait | `engine.py:105-131` ; réel `test_depth_limit_is_enforced_at_the_exact_boundary` ; `cursor` → 400 | Conforme à ADR-P04 | — | faible |
| §11.3 tri | Tri symbolique stable avec départage ; index avec `_id` seul | satisfait | `adapter.py:434-456` ; réel `test_id_only_index_search_sort_and_lookup` | — | — | faible |
| §11.3 paramètres | Inconnus, répétés ou surdimensionnés rejetés | satisfait | `engine.py:74-190` ; `tests/unit/test_query_policy.py` | — | L1 | faible |
| §11.3 totaux | Exact ou approximatif distingués ; facettes avant pagination | partiel | `track_total_hits: True` | Pas de champ de relation | L0 | moyen |
| §11.4 Record | `id` et `type` obligatoires ; date du document ≠ date de modification | satisfait | `schemas/record.py` | — | — | faible |
| §11.4 champ brut | Aucun champ brut de repli | partiel (contredit) | `raw_fields` rempli si `allow_raw_fields` | L'option contredit la spec | L1 | moyen |
| §11.4 `include_fields` | Liste d'autorisation, conserve `id` et `type` | satisfait | `engine.py:148-163` | — | — | faible |
| §11.4 CSV | Mêmes filtres et limites, cellules sécurisées | partiel | `routes.py:48-84` ; tests `test_sprint5_contract.py:210-217` | Formules non neutralisées (voir SEC-16) | L1 | moyen |
| §11.4 JSON-LD | schema.org minimal | satisfait | `public_api/jsonld.py` | — | — | faible |
| §11.4 IIIF | Liens issus de la source, validés | partiel | `url_passthrough` exige http(s) | Le mode `template` peut fabriquer une URL ; l'importeur devine `iiif_manifest` | L1 | moyen |
| §11.5 codes | 400, 401, 403, 404, 429, 502, 503 avec Retry-After | partiel | 429 avec Retry-After ; 503 OAI avec Retry-After | 503 de `/v1/search` sans Retry-After ; 422 hors table ; tri ou facette interdits → 403 au lieu de 400 | L0 | faible |
| §11.5 format | `code`, `message`, `request_id` ; aucun détail interne | satisfait | `errors.py:40-74` | — | — | faible |
| API-01 | ETag fiable ; no-store sur l'admin ; `Vary: Accept` | partiel | ETag = empreinte du corps ; `Vary: Accept` ; réel `test_external_write_is_visible_to_a_revalidating_client` | **Aucun `Cache-Control: no-store` sur `/admin/*` ni sur l'UI admin** | L0, L6 | moyen |
| API-02 | OAI désactivé par défaut, six verbes, XSD, GET et POST, identité réelle | partiel | Désactivé par défaut ; identité obligatoire ; XSD officiels (`test_oai_xsd.py`) ; réel `test_oai_identify_*` | **POST absent** (405) | L0 | moyen |
| API-03 | Jetons opaques, HMAC, expirables, liés au contexte | partiel | Format v1 signé, 24 h, `compare_digest`, borne figée ; réel `test_volume.py:129-140` | Non liés à la révision de publication ni à l'autorisation ; DP-9 ouvert ; pas de moissonneur indépendant | L0, L1 | moyen |
| API-04 | Pas de promesse d'export complet en direct ; l'assistant explique | partiel | Refus explicite sans datestamp ou départage ; réel `test_id_only_index_refuses_oai_explicitly` | Suppressions non signalées alors que l'énumération est présentée comme complète | L4, L6 | moyen |

## §12 Administration et persistance

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| §12.1 mode simple | Tableau de bord, connexion, clés, sync, journaux, diagnostic, sauvegarde, restauration, dépublication | partiel | Tableau de bord, clés, imports, usage, statut, assistant, versions | **Absents** : sauvegarde, restauration, dépublication d'urgence, mise à jour | L6, L7 | élevé |
| §12.1 mode expert | Export expurgé, validation, débogage de traduction, CORS, proxies, métriques | satisfait | `admin_api/routes.py:68-190`, `config/models.py:268-300` | `/metrics` ouvert hors production (DP-11) | — | faible |
| §12.1 sans fichier | Actions essentielles sans éditer de fichier | partiel | — | `imports.enabled` et `oai.enabled` absents de l'UI : YAML ou `PUT /admin/v1/config` | L6 | moyen |
| §12.1 mêmes validations | UI et API partagent services et validations | partiel (contredit) | La publication UI exécute `check_before_publish` | `PUT /config`, `create-config`, `import-config` **sautent la vérification de capacités** | L6 | moyen |
| §12.1 jobs | Opérations longues → job consultable | absent | `POST …/run` synchrone | Requête HTTP bloquée jusqu'à 6 h | L3, L6 | moyen |
| §12.1 audit | Toute action mutante authentifiée et auditée | partiel | `require_admin_key` ; `usage_events` | Pas de journal d'audit dédié ; sessions UI sans `key_id` | L6 | moyen |
| OPS-01 | Config versionnée, brouillon/actif, révisions, pointeur atomique, rollback | partiel | `FileTransaction`, nettoyage des orphelins ; tests `test_r2_12_*`, `test_r2_13_*` | Ni version de schéma de config, ni historique, ni pointeur atomique ; secrets à nom fixe (`backend_password`) | L0, L6 | élevé |
| OPS-02 | Instantané cohérent par requête ; jobs liés à une révision | partiel | Échange atomique de `ContainerState` ; retrait de l'adaptateur avec délai de grâce ; test `test_r2_14_*` | Routes relisent `container.policy`/`adapter`/`mapper` séparément (DP-12) ; le planificateur garde le `store` du démarrage | L0, L3 | moyen |
| OPS-03 | Migration : sauvegarde, rapport, rollback testé | partiel | Migrations SQLite versionnées ; étape de migration de `docker-e2e.sh` | Ni rapport ni rollback ; **l'étape de migration de docker-e2e est sautée tant que `main` précède le renommage** | L7 | moyen |

## §13 Exploitation

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| §13.1 publication | État non publiée / locale / externe / suspendue / erreur | absent | — | — | L1, L6 | élevé |
| §13.1 source | Logiciel, interface, dernière connexion, capacité, alerte de schéma | partiel | `admin_ui/routes.py:302-316` | Nom d'index et ok/unavailable seulement | L2, L6 | moyen |
| §13.1 collections | Nombre publié/estimé, exclusions, révision | absent | — | — | L1, L6 | moyen |
| §13.1 synchronisation | Mode, dernière réussite, retard, erreurs | partiel | Historique des imports (hors tableau de bord) | — | L3, L6 | moyen |
| §13.1 usage | Requêtes, 429/5xx, latence, clés actives | partiel | `dashboard.html`, `/admin/ui/usage` | Les « erreurs » additionnent tous les ≥ 400 ; IP clients conservées 30 jours | L6 | moyen |
| §13.1 sécurité | HTTPS, mode d'accès, politique, expiration des secrets | absent | — | — | L1, L6, L7 | moyen |
| §13.1 maintenance | Version, stockage, sauvegarde, mise à jour | partiel | API seulement (`/admin/v1/releases`, `/admin/v1/storage/stats`) | Rien au tableau de bord | L6 | moyen |
| §13.1 honnêteté | Inconnu affiché comme inconnu ; pas de vert trompeur | partiel (non conforme) | `routes.py:302-312` | `service: "running"` est une constante ; `backend: "ok"` même pour un cluster red ; l'alerte `SileneRetentionStalled` vaut `vector(0)` et ne peut jamais se déclencher (`ops/prometheus/alerts.yml`) | L6 | moyen |
| OPS-04 | Sauvegarde/restauration cohérente, chiffrée, testée, rétention, intégrité | absent | Seul l'export de configuration expurgée existe | Aucune commande, API ou procédure ; bloque TST-19 | L6, L7 | élevé |
| OPS-05 logs | Logs structurés JSON | satisfait | `app/logging/__init__.py:69-103` ; tests `test_vague4_observability.py` | Le README liste 4 métriques, le code en expose 6 | L0 | faible |
| OPS-05 request_id | Unique, propagé, sans secret | partiel | `request_context.py` ; `X-Opaque-Id` vers ES | `X-Request-ID` client adopté tel quel : unicité non garantie | L0 | faible |
| OPS-05 cardinalité | Métriques bornées, sans noms internes | satisfait | `main.py:240-258` ; tests `test_audit_2026_12.py:193,1060` | — | L0 | faible |
| OPS-05 métriques | Latence source, retries, quotas, cache, fraîcheur, échecs de mapping | partiel | Requêtes, latence globale, erreurs backend, 429 | Ni latence source séparée, ni retries, ni cache, ni mapping | L3, L6 | moyen |
| OPS-05 protection | Endpoint de métriques protégé | partiel | `main.py:415-452` | Ouvert hors production ; compose en `development` ; DP-11 non appliqué | L0 | moyen |
| OPS-05 optionnel | Prometheus/OTel optionnels | satisfait | OTel et Redis opt-in | — | L0 | faible |
| OPS-05 readiness | Liveness ≠ readiness ; readiness reflète la publication | partiel (non conforme) | `public_api/routes.py:87-105` | `readyz` réservée à l'admin et `ok` même si le cluster est red ; sondes k8s et Docker sur la liveness / `/v1/health` déprécié | L6, L7 | moyen |
| §13.4 source intacte | Silene n'altère pas la source | partiel | Lecture seule par défaut | Imports activés : écriture dans l'index lu | L1, L3 | moyen |
| §13.4 dépublier | — | absent | — | — | L1, L6 | élevé |
| §13.4 révoquer tout | — | partiel | Révocation clé par clé ; déconnexion de toutes les sessions UI | Pas de révocation en masse | L6 | moyen |
| §13.4 arrêter les jobs | — | partiel | `SILENE_SCHEDULER=off`, `imports.enabled` | Exige config et redémarrage | L3, L6 | faible |
| §13.4 suspendre | — | partiel | Arrêt du processus | Pas de mode suspendu | L6 | moyen |
| §13.4 export expurgé | — | satisfait | `admin_api/routes.py:174-189` ; test `test_sprint18_hardening.py:216` | — | L6 | faible |
| §13.4 supprimer le miroir | — | absent | Supprimer une source d'import n'efface pas ses documents | — | L3 | moyen |
| §13.4 copies par des tiers | Expliquer que des tiers ont pu copier | absent | — | — | L6 | faible |

## §14 Contraintes non fonctionnelles

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| Compatibilité | Liste OS / architecture / versions testée avant release | partiel | Versions backend et Python en CI ; image amd64/arm64 | CI Ubuntu seulement ; le job `verify` de release ne relance ni backends réels ni docker-e2e ; aucune release jamais exécutée | L7 | moyen |
| Exploitation | Mono-serveur sans k8s ni Redis ; limites mesurées | partiel | Redis optionnel, garde-fou workers, `replicas: 1` | Aucune limite mesurée | L3, L8 | moyen |
| Réseau | Connexions sortantes bornées, pas de confiance implicite dans le proxy | partiel | Timeouts, retries, échéance ; aucune redirection ; `trusted_proxies` vide par défaut | Pas de plafond de concurrence vers la source ; `trusted_proxies: ["*"]` accepté | L2 | moyen |
| Accessibilité | Clavier, lecteur d'écran, contraste | absent | — | Aucun test | L6, L8 | élevé |
| Langues | FR/EN complets, dates et nombres localisés | partiel | Landing et navigation traduites ; codes d'erreur stables | Tableau de bord, assistant, clés, config, connexion en anglais | L6 | élevé |
| Documentation | Guide 10 min, fiches logiciel, dépannage, glossaire, confidentialité, migration | partiel | README, INSTALL, RUNBOOK, SECURITY, glossaire `/admin/ui/help` | Ni fiches par logiciel, ni confidentialité, ni sauvegarde, ni doc FR ; `SECURITY.md` cite 1.0.x | L6, L8 | moyen |
| Maintenabilité | Typage, tests, ADR, config validée, semver, licence | partiel | `extra=forbid`, ADR, semver, MIT | **mypy non strict** (`disallow_untyped_defs=false`) alors qu'AGENTS.md demande un typage strict | L0, L7 | faible |

## §15 Qualification et recette

| ID | Exigence | Statut | Preuves | Écart / dette | Lots | Risque |
|---|---|---|---|---|---|---|
| Environnements | Environnements de référence déclarés | absent | — | — | L8 | élevé |
| Installation ≤ 5 min | Chronométrée | absent | — | — | L7, L8 | moyen |
| Première API ≤ 15 min | — | absent | — | — | L4, L8 | moyen |
| 0 commande / YAML | Parcours standard | partiel | Assistant | Démarrage par `./scripts/setup.sh && silene start` | L4, L6, L7 | élevé |
| 5 profils niveau A | — | bloqué | — | Instances réelles nécessaires | L5 | élevé |
| Adaptateurs réels | ES, OS, Solr, FTS5, OAI, SRU, REST | partiel | ES 7.17/8.15, OS 1.3/2.19 réels | Le reste n'existe pas | L2, L3 | élevé |
| Détection ≥ 95 %, 0 faux positif | — | absent | — | `detect()` donne des faux positifs | L2 | élevé |
| Mapping ≥ 95 % | — | absent | — | — | L4, L5 | moyen |
| 0 fuite (matrice adversariale) | — | absent | — | Ni matrice ni canaris | L1 | élevé |
| Panel ≥ 10 utilisateurs | — | bloqué | — | Panel nécessaire | L8 | élevé |
| Performance p95 | ≤ 500 ms / ≤ 1 s à 5 req/s | absent | `scripts/locustfile.py` jamais exécuté | — | L3, L8 | élevé |
| Charge | Plafonds de source, dégradation 429/503 | absent | — | — | L2, L8 | élevé |
| Reprise | Redémarrage, sync, panne, mise à jour, restauration | partiel | Redémarrage réel (docker-e2e) | Ni restauration ni migration exercée sur cette branche | L6, L7 | élevé |
| Conformité | OpenAPI validé, XSD OAI, moissonneur indépendant | partiel | XSD officiels, y compris sur backend réel ; instantané OpenAPI | Ni validateur OpenAPI ni moissonneur indépendant | L2, L8 | moyen |
| Corpus §15.2 | Corpus réel par profil, canaris, négatifs | partiel | Corpus synthétique de 36 notices ; volume de 20 000 documents | Ni instance réelle, ni canari, ni scénario négatif | L5, L8 | élevé |
| TST-01 | Poste vierge, installateur signé, FTS5 | absent (signature : bloqué) | Briefcase non signé | Jamais exécuté sur un poste vierge | L3, L7 | élevé |
| TST-02 | Détection de cinq applications réelles | bloqué | — | Instances nécessaires | L5, L8 | élevé |
| TST-03 | Source OAI/SRU/REST inconnue en mode générique | absent | — | — | L2 | élevé |
| TST-04 | Source fermée → publication bloquée, fiche d'assistance | partiel | Publication bloquée si backend injoignable (mock) | Ni fiche ni cas 401/403 réel | L1, L4 | moyen |
| TST-05 | Mapping hétérogène, id seulement dans `_id`, text non triable | partiel | Réel `test_real_backend.py:378-427` | ES/OS seulement | L2, L3 | moyen |
| TST-06 | Parcours FR/EN par utilisateurs naïfs | bloqué | — | Panel nécessaire ; assistant non traduit | L6, L8 | élevé |
| TST-07 | Notice privée + champ canari, aucune fuite | absent | — | Aucune visibilité par notice | L1 | élevé |
| TST-08 | Retrait de visibilité pendant session et sync | absent | — | — | L1, L3 | élevé |
| TST-09 | Clé partenaire ou révoquée refusée sur l'admin | partiel | TestClient ; réel sur un endpoint (docker-e2e) | — | L0, L6 | moyen |
| TST-10 | SSRF, redirections, DNS, certificat invalide, secrets | partiel | Redirections refusées ; secrets liés à l'origine | Ni filtrage IP privée ni test de certificat | L2, L7 | élevé |
| TST-11 | Fuzzing requêtes et identifiants, uvicorn réel + reverse proxy | partiel | Uvicorn réel (faux ES et ES réel) | Ni fuzzing ni reverse proxy | L0, L7 | moyen |
| TST-12 | XML, CSV, JSON adversariaux | partiel | defusedxml ; XML et CSV malformés | Ni XXE, ni billion laughs, ni gros volume testés | L3 | moyen |
| TST-13 | Index modifié entre GET et revalidation | satisfait (direct) | Réel `test_real_backend.py:310-333` en CI | Mode miroir inexistant | L0 | faible |
| TST-14 | OAI incrémental, jetons falsifiés ou expirés | partiel | Réel avec XSD ; jetons sur faux adaptateur | Pas de moissonneur indépendant | L0, L3 | moyen |
| TST-15 | Pages OAI exactes, filtre vide, panne | partiel | Réel `test_volume.py:129-140` ; panne en mock | — | L0 | moyen |
| TST-16 | Sync interrompue, reprise, doublons, tombstones | absent | — | — | L3 | élevé |
| TST-17 | Panne pendant l'écriture de config ou de secrets | partiel | Injection de pannes (`test_audit_2026_12_phase2.py:577,611`) | Pas de processus tué ; DP-12 ouvert | L0, L6 | moyen |
| TST-18 | Quota, source lente, redémarrage | partiel | Retries bornés ; redémarrage réel | Ni source lente ni charge | L2, L8 | élevé |
| TST-19 | Migration config et clés, mise à jour, sauvegarde/restauration | partiel | Migrations unitaires ; version de schéma vérifiée en docker-e2e | Étape de migration sautée tant que `main` précède le renommage ; sauvegarde absente | L6, L7 | élevé |
| TST-20 | TLS derrière reverse proxy, readiness réelle | partiel | En-têtes forwarded via TestClient ; exemples nginx/Traefik | Aucun TLS réel ; readiness non conforme | L7 | élevé |
| TST-21 | Changement de schéma : pas de publication automatique | partiel | Mapping explicite, raw fields interdits par défaut | `allow_raw_fields=True` publierait les nouveaux champs | L1, L4, L5 | moyen |
| TST-22 | Dépublication et désinstallation | absent | — | — | L6, L7 | élevé |
| TST-23 | Installation hors ligne | non vérifié | Documentée seulement | Jamais exécutée | L7 | moyen |
| TST-24 | Contrat OpenAPI / JSON-LD / CSV et capacités | partiel | Instantané ; toutes représentations sur backend réel (`test_heritage_corpus.py:182-195`) | Pas de matrice de capacités | L2, L8 | moyen |
| CI lint/types/tests | Python 3.10–3.13 | satisfait | `ci.yml` | mypy non strict | L0 | faible |
| CI couverture | Couverture de branches avec seuil | satisfait | `--cov-fail-under=78`, `branch = true` | — | L0 | faible |
| CI réelle | Intégration en conteneurs | satisfait (ES/OS) | `ci.yml` | — | L2 | moyen |
| CI réseau | Tests HTTP réels, pas seulement TestClient | partiel | `tests/_uvicorn.py`, docker-e2e | La majorité passe par TestClient | L0 | moyen |
| CI sécurité | Adversariale | partiel | `tests/security/*` | Ni fuzzing ni matrice canari | L1 | élevé |
| CI packaging | Packaging natif | partiel | Build seulement | Jamais installé | L7 | élevé |
| CI navigateur / a11y / manuel | — | absent | — | — | L6, L8 | élevé |
| CI indépendante | Suite de référence indépendante | partiel | XSD officiels | — | L8 | moyen |
| CI avant release | Compatibilité exécutée avant release | partiel | `verify` = pytest seulement | — | L7 | moyen |
| CI preuves | Logs, versions, perf, artefacts signés, empreintes | partiel | SHA256SUMS, SBOM, coverage | Ni signature ni perf | L7, L8 | moyen |
| CI rouges documentés | — | satisfait | Aucun `xfail` ; `skipif` justifiés | — | L0 | faible |

## §18 Dossier de livraison

| Livrable | État | Chemin |
|---|---|---|
| Code source | existe | `app/` |
| Installateurs | partiel (non signés, jamais exécutés) | `.github/workflows/release.yml`, `desktop-package.yml` |
| Image OCI | partiel (construite en CI, publication jamais exécutée) | `Dockerfile` |
| Sommes de contrôle / SBOM | partiel | `release.yml` |
| Registre et fiches de compatibilité | absent | — |
| OpenAPI | existe (générée) | `app/main.py`, `tests/snapshots/openapi_paths.json` |
| Guides FR/EN | partiel (anglais) | `README.md`, `INSTALL.md`, `docs/first-launch.md` |
| Données de qualification et scripts | partiel | `tests/fixtures/corpus/`, `tests/real_backend/`, `scripts/docker-e2e.sh` |
| Rapports tests / UX / perf / sécurité | partiel (audit interne) | `docs/remediation-plan.md`, `docs/post-audit.md` |
| ADR | partiel (ADR-P01..P08 non consignés) | `docs/adr-*.md`, `docs/decisions-phase2.md` |
| CHANGELOG | existe | `CHANGELOG.md` |
| Guide de migration | partiel | `CHANGELOG.md` |
| Procédure sauvegarde / restauration | absent | — |
| SECURITY.md | existe (versions périmées) | `SECURITY.md` |
| Limitations et feuille de route | partiel | `README.md`, `app/TODO.md` |
