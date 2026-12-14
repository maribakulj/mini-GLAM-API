# Silene — Spécifications fonctionnelles et techniques V1

Cahier des charges produit, architecture et recette  
**Nom :** rédigé sous le nom EGG-API (Easy GLAM Gateway API), renommé Silene le 14 décembre 2026 ; seul le nom a changé dans ce texte.  
**Statut :** proposition normative à valider par le mainteneur  
**Date :** 14 décembre 2026  
**Référence :** `maribakulj/mini-GLAM-API` ; nouvelle V1 produit, distincte de la version logicielle déjà publiée.  
**Destinataires :** mainteneur, agents de développement, intégrateurs, testeurs et institutions pilotes.

## 0. Mode d'emploi du document

Ce document remplace, après validation explicite, le périmètre produit de `SPECS.md` et les passages incompatibles d'`AGENTS.md`. Il ne présume pas que les fonctionnalités décrites sont déjà implémentées. Le code existant doit être conservé lorsqu'il satisfait les exigences. La branche de remédiation `claude/wonderful-newton-6o7759` constitue une référence de départ, pas une preuve de conformité.

**DOIT** : exigence obligatoire pour la V1 produit. **DEVRAIT** : recommandation forte, dérogation motivée dans un ADR. **PEUT** : option non bloquante. Les identifiants `PRD`, `INS`, `CON`, `MAP`, `SEC`, `API`, `SYN`, `OPS`, `TST` permettent la traçabilité. Les valeurs chiffrées ci-dessous sont des cibles de recette proposées, non des mesures acquises. Les profils logiciels sont des objectifs de qualification, conditionnés aux interfaces effectivement activées et autorisées. Le mainteneur fixe les versions exactes de chaque logiciel à tester avant publication.

## 1. Vision et contrat produit

### 1.1 Problème

Les petites institutions GLAM possèdent des notices, des collections numériques et des portails, mais n'ont pas toujours les moyens de développer une API, d'en sécuriser l'accès ni de maintenir une chaîne de publication. Les interfaces natives sont hétérogènes, parfois absentes, souvent difficiles à configurer. Silene constitue une façade de publication normalisée, installable et administrable sans développement.

### 1.2 Promesse

> Téléchargez Silene, indiquez où se trouve votre catalogue, choisissez les collections et les informations que vous souhaitez partager, vérifiez un aperçu et publiez une API sécurisée et documentée.

- **PRD-01** — Un utilisateur non technique DOIT réaliser le parcours standard sans terminal, édition YAML/JSON, connaissance d'un moteur de recherche, programmation ni installation manuelle de dépendances.
- **PRD-02** — Silene DOIT reconnaître automatiquement les systèmes qualifiés lorsque leurs interfaces sont accessibles et que leurs signatures sont non ambiguës. Il DOIT distinguer reconnaissance, compatibilité, authentification, autorisation et capacité de publication.
- **PRD-03** — Un logiciel inconnu DOIT pouvoir être connecté par un protocole générique supporté ; Silene ne doit pas revendiquer une compatibilité universelle avec des systèmes fermés, inaccessibles ou sans interface exploitable.
- **PRD-04** — Les données sources restent sous l'autorité du logiciel d'origine. Silene ne modifie aucune donnée source ; les écritures nécessaires au mode miroir sont limitées à l'index détenu par Silene.
- **PRD-05** — La configuration proposée automatiquement ne devient publique qu'après validation explicite de la visibilité, des champs et des droits de diffusion.
- **PRD-06** — Une installation correspond à une institution, une configuration active et une API. Plusieurs collections logiques issues de la même source peuvent être sélectionnées. Plusieurs institutions indépendantes nécessitent des instances isolées.
- **PRD-07** — Silene DOIT fonctionner sans LLM, service cloud, abonnement, télémétrie externe obligatoire ni compilateur documentaire externe.

### 1.3 Publics et rôles

| Rôle | Objectif | Permissions |
|---|---|---|
| Responsable de collection / bibliothécaire | Publier et contrôler les collections | Assistant, prévisualisation, administration selon autorisation locale |
| Administrateur Silene | Configurer source, sécurité et exploitation | Administration complète, rotation des secrets et restauration |
| Référent informatique | Fournir accès source et infrastructure | Installation serveur, réseau, TLS, sauvegarde ; pas d'accès automatique aux clés Silene |
| Partenaire | Interroger ou moissonner les notices autorisées | Clé publique à quotas et capacités explicitement attribués |
| Public | Consulter les données publiées | Accès anonyme uniquement si activé |

Le modèle de rôles applicatifs minimal V1 reste `admin` / `public`, avec permissions de clé publique (recherche, moissonnage si configuré). Pas de RBAC multi-organisation. Les rôles métier ci-dessus ne supposent pas un IAM complexe.

### 1.4 Ce que V1 n'est pas

Pas un SIGB, DAMS, CMS, système de gestion d'archives, entrepôt de conservation, moteur ETL généraliste, moteur de recherche web, plateforme d'IA, serveur MCP natif, portail muséal, service SaaS multi-tenant, ni générateur de manifests IIIF. Pas de scraping de portails comme stratégie standard ; pas d'accès SQL direct aux bases métier ; pas de contournement des droits ni des limitations des éditeurs ; pas de transformation sémantique riche CIDOC CRM/Linked Art dans le runtime. Les systèmes propriétaires non qualifiés sont des extensions conditionnelles, pas des promesses V1.

## 2. Périmètre de compatibilité et niveaux de support

### 2.1 Niveaux

| Niveau | Définition | Affichage utilisateur |
|---|---|---|
| A — certifié par le projet | Version réelle testée, profil applicatif, parcours complet, sécurité documentaire prouvée, matrice de capacités publiée | Compatible et testé |
| B — protocole générique | Protocole reconnu et testé, logiciel précis non qualifié, validation du mapping et de la visibilité obligatoire | Compatible sous conditions |
| C — expérimental | Connecteur incomplet ou version non vérifiée | Expérimental, publication bloquée par défaut |
| D — indisponible | Pas d'interface utilisable, accès refusé ou visibilité impossible à déterminer | Non publiable ; expliquer les actions possibles |

**CON-01** — Le registre public des compatibilités DOIT préciser version(s) testée(s), interface, mode direct/miroir, configuration source requise, authentification, formats, limites, mécanisme de visibilité, synchronisation/suppressions et date de qualification. Aucune borne ouverte du type « toutes versions 7+ » sans politique de support justifiée.

### 2.2 Profils applicatifs obligatoires

| Profil | Interface V1 de référence | Mode initial | Conditions de qualification |
|---|---|---|---|
| Koha | OAI-PMH ; SRU si activé et approprié | Miroir ; direct SRU si les capacités sont suffisantes | Notices publiques uniquement, politique d'exemplaires et masquage vérifiés, aucune donnée d'usager ; mapping Dublin Core ou MARCXML minimal |
| PMB | Entrepôt OAI exporté | Miroir | Entrepôt configuré par l'établissement ; portée de publication vérifiée ; interprétation des notices et liens OPAC validée |
| Omeka S | API REST des ressources publiques | Miroir par défaut ; direct si capacités démontrées | Ressources, jeux de ressources et médias publics ; tests de ressources privées et liens associés ; mapping Dublin Core/JSON-LD |
| AtoM | OAI-PMH Dublin Core ; EAD 2002 en option si qualifié | Miroir | Descriptions publiées et jeux sélectionnés ; archives non communicables exclues ; hiérarchie conservée uniquement si réellement fournie |
| CollectiveAccess | API Providence documentée pour une version retenue, ou export autorisé | Miroir ; direct si qualifié | Politique de publication réelle du profil local, codes d'accès et relations/médias ; aucun accès privé implicite ; un export seul ne suffit pas pour revendiquer la reconnaissance automatique de l'application |

Les cinq profils sont des exigences de livraison V1. Pour chacun, au moins une version installable et un parcours réel doivent être qualifiés. Si une interface est absente dans un déploiement, expliquer comment l'activer avec son administrateur ; ne pas proposer un contournement. Si un profil ne peut être rendu sûr dans les délais, la V1 complète est bloquée ou le mainteneur décide explicitement d'une réduction de périmètre et renomme la livraison.

**Extensions post-V1 :** Omeka Classic, ArchivesSpace, DSpace, EPrints, VuFind, InvenioRDM, Fedora, systèmes commerciaux français et internationaux (selon autorisations et documentation). Un protocole générique pourra fonctionner avec certains avant leur qualification nominative.

### 2.3 Adaptateurs génériques obligatoires

| Adaptateur / protocole | Fonction | Exigence |
|---|---|---|
| Elasticsearch | Recherche, notices, facettes, filtres, tris | Direct ; compatibilité par versions réelles, champs et politiques vérifiés |
| OpenSearch | Idem | Direct ; tests distincts de ceux d'Elasticsearch |
| Solr | Idem selon capacités du core/collection | Direct ; traduction de requêtes contrôlée, pas de paramètres Solr arbitraires |
| OAI-PMH 2.0 entrant | Identify, ListMetadataFormats, ListSets, ListRecords, resumptionToken | Miroir ; Dublin Core obligatoire |
| SRU 1.1/1.2 | Explain, searchRetrieve, scan si disponible | Direct ou miroir seulement si extraction exhaustive fiable ; CQL construit par Silene |
| REST JSON | Profils applicatifs et contrat déclaratif borné | Direct ou miroir ; pas de support magique d'une API REST inconnue |
| CSV UTF-8 / XML | Import manuel et réimport | Miroir ; CSV et Dublin Core XML obligatoires ; MARCXML minimal si nécessaire pour les profils certifiés |
| SQLite FTS5 | Index local embarqué | Recherche locale avec filtres, facettes et pagination bornées ; aucune installation de moteur supplémentaire |

MARC binaire, LIDO, EAD riche et autres importateurs existants sont conservés sans extension sémantique non nécessaire, qualifiés séparément. Z39.50 natif hors V1. Une URL IIIF seule n'est pas un catalogue interrogeable.

## 3. Architecture cible

### 3.1 Couches

```mermaid
flowchart TD
  U[Assistant métier / administration] --> D[Discovery & connector registry]
  D --> C[Connecteurs applicatifs et protocoles]
  C --> A[Adaptateurs de recherche directe]
  C --> H[Collecte autorisée et synchronisation]
  H --> M[Normalisation / visibilité / diagnostics]
  M --> I[Index miroir local]
  A --> P[Politique de publication]
  I --> P
  P --> Q[QueryPolicyEngine]
  Q --> API[REST / OpenAPI / JSON-LD / OAI optionnel]
  S[Secrets, configuration, état, audit] --> D
  S --> H
  S --> P
  O[Diagnostics et exploitation] --> U
```

La flèche logique de lecture ne dispense jamais du contrôle de politique **avant** exécution des requêtes. En mode direct, le filtre documentaire est compilé avec la requête ; un contrôle de sortie est une défense supplémentaire, non un substitut à la restriction à la source.

### 3.2 Interfaces et dépendances

- Conserver FastAPI, Pydantic, SQLite d'état, Jinja et le CLI existant lorsque possible. Ajouter des modules séparés `connectors/`, `discovery/`, `publication/`, `sync/`, `qualification/` selon le découpage réel ; noms indicatifs.
- Séparer la découverte de produit (Koha) de la découverte de protocole (OAI) et du moteur d'index (Solr).
- Séparer lecture et écriture par interfaces : `ReadAdapter`, `HarvestAdapter`, `OwnedIndexWriter`. Un connecteur direct n'implémente pas une méthode d'écriture source utilisable.
- Réponses normalisées indépendantes d'Elasticsearch ; aucun accès à `hits.hits`, `_source`, `_id` ni `aggregations` hors adaptateurs concernés.
- `QueryPolicyEngine` est une frontière commune ; les routes ne construisent pas de DSL natif.
- L'adaptateur doit annoncer ses capacités effectives au niveau de la collection, pas seulement celles théoriques du logiciel.
- Séparer le magasin d'état (clés, jobs, configuration) du magasin documentaire miroir. Verrouillage des migrations et exécution mono-instance par défaut.
- Préserver l'ADR-002 : compilateur documentaire riche facultatif, externalisé par contrat versionné, aucun JVM imposé. La normalisation légère nécessaire à la publication reste dans Silene.

### 3.3 Contrats internes proposés

```python
# Pseudocode contractuel, à adapter aux types existants.
class Connector(Protocol):
    def detect(self, target: Target, budget: ProbeBudget) -> DetectionResult: ...
    def connect(self, target: Target, credentials: SecretRef) -> Connection: ...
    def capabilities(self, connection: Connection) -> Capabilities: ...
    def collections(self, connection: Connection) -> list[CollectionDescriptor]: ...
    def schema(self, collection: CollectionDescriptor) -> SchemaDescriptor: ...
    def sample(self, collection: CollectionDescriptor, limit: int) -> SampleBatch: ...
    def visibility(self, collection: CollectionDescriptor) -> VisibilityEvidence: ...

class ReadAdapter(Protocol):
    def search(self, query: AuthorizedQuery) -> SearchPage: ...
    def get(self, identity: RecordIdentity, scope: PublicationScope) -> Record | None: ...
    def facets(self, query: AuthorizedQuery) -> FacetResult: ...
    def suggest(self, query: AuthorizedSuggestion) -> SuggestionResult: ...

class HarvestAdapter(Protocol):
    def begin(self, scope: PublicationScope, window: SyncWindow) -> HarvestSession: ...
    def next(self, session: HarvestSession, checkpoint: Checkpoint | None) -> HarvestPage: ...

class OwnedIndexWriter(Protocol):
    def apply(self, generation: Generation, changes: ChangeBatch) -> ApplyResult: ...
    def activate(self, generation: Generation) -> None: ...
```

Les types `AuthorizedQuery` et `PublicationScope` résultent du moteur de politique, jamais de paramètres bruts. `SearchPage` contient records, total exact ou minorant explicitement indiqué, page, facettes, diagnostics internes non sérialisés au public. `Capabilities` contient recherche texte, lookup, types de filtres/facettes/tris, précision des dates, énumération, pagination, modification, suppression, visibilité, limites et preuves. Les erreurs sont typées : accès refusé, non supporté, indisponible, configuration invalide, données invalides, quota, sécurité indéterminée.

## 4. Installation et distribution

### 4.1 Modes de déploiement

| Mode | Usage | Exigence V1 |
|---|---|---|
| Poste local | Évaluation, préparation, API locale | Windows et macOS installateurs signés ; Linux paquet/format adapté, sur OS/architectures documentés ; démarrage en un clic |
| Serveur institutionnel | Publication permanente | Une distribution serveur Linux avec runtime, moteur local, service, assistant et configuration TLS ; installation guidée par un référent si privilèges nécessaires |
| Container | Intégration DSI | Image OCI et configuration reproductible ; Docker/Kubernetes optionnels, non requis pour le parcours poste |
| Hébergé | Évolution | Pas de service SaaS requis en V1 |

- **INS-01** — Python, dépendances, SQLite/FTS5 et ressources web sont inclus dans la distribution. Vérifier réellement la disponibilité FTS5 dans chaque binaire. Aucun téléchargement implicite de moteur lourd. Un moteur externe est une option avancée.
- **INS-02** — Installateurs issus d'une CI release, signés lorsque requis par la plateforme ; macOS notarisation ; manifestes de sommes de contrôle, SBOM, provenance et versions. Ne pas demander de contourner SmartScreen/Gatekeeper comme parcours normal.
- **INS-03** — Installation sans droits administrateur pour le mode utilisateur lorsque l'OS le permet. Expliquer tout besoin de privilèges (service permanent, port privilégié, certificat, firewall). Aucun changement système non consenti.
- **INS-04** — Premier lancement sur loopback, port disponible choisi sans collision, navigateur/webview ouvert automatiquement, jeton initial aléatoire à durée courte, usage unique atomique. Aucun secret dans stdout/logs/URL persistante ; le jeton initial ne doit pas être conservé dans l'historique après échange et pas de référent externe.
- **INS-05** — Avant publication : API publique inaccessible hors session de prévisualisation ou renvoie un état non publié sans données ; configuration brouillon et active séparées. Mode d'accès privé par défaut.
- **INS-06** — Démarrage/arrêt/redémarrage depuis interface, récupération après crash ; service serveur géré par OS, redémarrage automatique. Poste local n'est jamais présenté comme hébergement 24h/24.
- **INS-07** — Afficher emplacements des données, espace requis, droits fichiers, port, version, statut. Vérifier stockage disponible avant synchronisation et mises à jour.
- **INS-08** — Mise à jour assistée : canal stable, téléchargement vérifié, sauvegarde pré-migration, reprise ou rollback documenté. Aucun changement de politique d'exposition silencieux. Pas d'auto-update non consenti.
- **INS-09** — Désinstallation avec choix de conserver/exporter les données ou de les supprimer. Expliquer l'impact sur clés, miroir et API.
- **INS-10** — Installation hors ligne possible depuis un paquet complet, hors accès éventuel au catalogue. Fonctionnement local sans dépendance à un service Silene distant.

### 4.2 Publication réseau

Assistant serveur : domaine/FQDN, URL de base externe, adresse d'écoute, vérification DNS, HTTPS via reverse proxy fourni/documenté et certificat institutionnel ou ACME si possible, trusted proxies restrictifs, validation Host, test depuis le réseau approprié. En cas d'impossibilité, état « prêt localement, publication externe non validée ». Silene ne doit pas ouvrir un port Internet, créer un tunnel public, modifier un pare-feu, obtenir un certificat ou publier un domaine sans autorisation. Interface admin séparée logiquement (et réseau dédié recommandé), accès local/VPN ou règles explicites. La publication publique nécessite une confirmation distincte de l'installation.

## 5. Assistant d'installation : parcours utilisateur normatif

### 5.1 Principes UX

FR et EN sur tous les écrans, erreurs, infobulles, documentation de démarrage et diagnostic. Langage métier, WCAG 2.2 AA comme objectif, clavier, focus, contraste, lecteurs d'écran, labels explicites, responsive. Pas d'obligation de lire du JSON ni d'utiliser des termes `index`, `keyword`, `DSL`, `env var` en mode simple. Un mode expert séparé conserve la configuration avancée. Étapes reprenables après fermeture, bouton Retour, annulation non destructive, aperçu avant tout changement. Ne pas utiliser un LLM comme interface obligatoire.

### 5.2 Écrans

| Étape | Ce que voit/fait l'utilisateur | Travail automatique | Critère de passage |
|---|---|---|---|
| 0. Bienvenue | Choix langue ; essai local ou service | Vérification système et espace | Préconditions locales satisfaites |
| 1. Connexion | Adresse du catalogue, ou choix de fichier ; « détecter » ; identifiants si nécessaire | Détection ciblée, TLS, identification et capacités | Source reconnue ou protocole générique confirmé, accès autorisé |
| 2. Collections | Noms métiers, volume estimé, exemples et état de visibilité | Liste bornée, sélection des collections, test périmètre | Au moins une collection autorisée, ou collection vide explicitement acceptée |
| 3. Notices | Aperçu réel avant/après, choix des ambiguïtés | Analyse structurelle, mapping, plans de recherche | Identifiant stable, type valide, champs obligatoires, ambiguïtés critiques résolues |
| 4. Publication | Choix accès privé/partenaires/public ; champs et droits | Politique de visibilité, vérification des risques, limites sûres | Approbation explicite du périmètre ; blocage si visibilité indéterminée |
| 5. Vérification | Rapport compréhensible, échantillon de résultats, test de recherche | Tests réels, droits, lookup, facettes, cache, quota, synchronisation | Tous contrôles bloquants passent ; avertissements acceptés séparément |
| 6. Mise en service | Résumé, URL, documentation, clés partenaires, partage | Activation atomique, santé, premier snapshot si miroir, test externe si serveur | Publication validée et réellement accessible sur le périmètre annoncé |

**INS-11** — Le bouton « publier » est indisponible si un contrôle bloquant n'a pas été effectué sur la révision actuelle du brouillon. Une modification source/mapping/politique invalide les validations dépendantes. Une configuration identique peut être republiée idempotemment.

**INS-12** — Le test live doit tester la configuration candidate complète, pas une simple recherche brute du backend. En mode miroir, afficher état de collecte, débit, progression vérifiable, espace estimé, pause/annulation et limites ; ne pas annoncer un nombre total inconnu.

**INS-13** — Si une action d'un administrateur du SIGB est nécessaire, générer une fiche d'assistance sans secret : logiciel, version probable, interface à activer, privilèges minimaux, URL à demander. Ne pas bloquer l'utilisateur sur une erreur opaque.

### 5.3 Exemples de messages

- « Votre catalogue est reconnu comme Omeka S. Nous pouvons lire ses ressources publiques. »
- « Une interface OAI-PMH a été trouvée, mais nous ne pouvons pas identifier le logiciel avec certitude. Vous pouvez continuer en mode générique. »
- « Nous ne savons pas distinguer les notices internes des notices publiques. La publication est bloquée. Demandez à votre administrateur un accès limité aux données publiques. »
- « 3 champs nécessitent votre choix. Vérifiez le titre et l'identifiant sur ces exemples. »
- « Votre API fonctionne sur cet ordinateur. Elle n'est pas encore accessible depuis Internet. »

## 6. Découverte et connecteurs

### 6.1 Registre versionné

**CON-02** — Les profils sont déclaratifs lorsque possible (JSON/YAML validé par schéma versionné), avec extensions de code auditées pour les particularités. Aucun script arbitraire téléchargé/exécuté. Une mise à jour de profil est signée ou fournie avec le paquet, réversible et soumise à une nouvelle validation si elle modifie la visibilité ou le mapping.

Exemple indicatif, non utilisable tel quel dans le code actuel :

```yaml
registry_version: 1
id: omeka-s
label: Omeka S
category: digital_collections
match:
  probe_paths: ["/api"]
  detectors: ["omeka_s_rest_signature"]
  evidence_required: ["structural_signature", "public_resource_probe"]
interfaces:
  - protocol: rest_json
    mode_preferred: mirror
    credentials: anonymous_preferred
    adapter: omeka_s_v1
visibility:
  strategy: public_api_scope
  unknown: block
mapping_profile: omeka-s-dcterms-v1
qualification:
  status: pending
  tested_versions: []
```

Ne pas exposer ces fichiers au public avec des secrets ou adresses internes. Le registre ne contient que des métadonnées publiques de compatibilité.

### 6.2 Algorithme de détection

1. Normaliser l'adresse fournie (schéma HTTPS par défaut pour adresse distante, chemin d'installation conservé, pas de secrets dans URL). Mode local séparé.
2. Probes bornées sur l'origine autorisée ; signatures déclarées (headers, réponses de version, structure JSON/XML, service description), éventuellement liens de découverte explicites ; ne pas conclure sur une seule chaîne dans une page HTML.
3. Classer les candidats : confirmé, probable, protocole reconnu, inconnu, authentification requise, non supporté. Conserver les preuves, pas les réponses sensibles complètes.
4. Demander confirmation si ambiguïté. Réessayer avec identifiants uniquement après consentement et liaison à l'origine. Une réponse 401/403 ne constitue pas une preuve de logiciel.
5. Interroger les capacités réellement accessibles ; lister les collections dans le périmètre autorisé ; mesurer les limites de pagination.
6. Choisir le mode de publication ; si un mode direct ne garantit pas les invariants de visibilité ou fonctions essentielles, proposer le miroir uniquement si extraction autorisée et visibilité vérifiable ; sinon bloquer.

**CON-03** — Découverte par défaut sur l'URL fournie, loopback et liste de services locaux explicitement autorisée. Pas de scan de sous-réseau, de ports aléatoires ni d'accès aux fichiers de configuration d'autres applications sans consentement. Les sondes ne portent aucun identifiant avant autorisation. Budget initial proposé : 16 requêtes, 4 concurrentes, 2 s par requête et 10 s globales, extensible sur action de l'utilisateur ; limites configurables et testées.

**CON-04** — Signatures et sondes par version, support des sous-chemins d'installation et reverse proxies. Ne pas inventer d'URL OAI/SRU/REST : utiliser une interface connue du profil, un lien annoncé, une réponse de découverte, ou l'adresse saisie.

**CON-05** — Authentification : anonyme préférée sur surface publique, Basic/Bearer/API key selon connecteur et HTTPS, OAuth2 client credentials uniquement si profil le requiert et le documente. Jamais de mot de passe administrateur du système source requis par défaut. Les paramètres secrets en query string imposés par certains logiciels ne doivent jamais être journalisés, redirigés ou réutilisés hors origine ; privilégier l'accès public sans clé si suffisant.

**CON-06** — Capabilities : rechercher réellement sur un échantillon autorisé ; vérifier accès aux notices, tri/facette/filtre, identifiants, pagination, compteurs, dates, suppression, limites de débit et visibilité. En cas de capacité absente, masquer la fonctionnalité ou renvoyer erreur explicite ; pas de réponse vide simulant le succès.

### 6.3 Direct ou miroir

| Condition | Direct | Miroir |
|---|---|---|
| Recherche native complète, périmètre public vérifié, charge acceptable | Recommandé | Option sur consentement |
| Source permet lecture, mais pas de facettes ou recherche suffisante | Non pour contrat complet | Recommandé si énumération fiable |
| OAI uniquement | Non | Obligatoire |
| Fichier CSV/XML | Non | Obligatoire |
| Droits publics indéterminés | Interdit | Interdit tant que périmètre non prouvé |
| Énumération incomplète / instable | Peut être possible si lookup/recherche corrects | Bloqué, ou mode explicitement partiel non qualifié |

Une transition de mode nécessite prévisualisation, estimation du stockage, consentement et migration transactionnelle. Pas de copie locale cachée ni de passage silencieux en lecture de données anciennes.

## 7. Reconnaissance documentaire et configuration automatique

### 7.1 Objectif et méthode

**MAP-01** — Le moteur de mapping propose un contrat public à partir des profils de logiciels, des vocabulaires connus, de la structure du schéma et de valeurs effectivement observées dans un échantillon autorisé. Il ne se limite pas à la similarité entre noms de champs. Les profils certifiés prennent priorité sur les heuristiques génériques, mais restent validés contre les données effectives.

Ordre de traitement :

1. Détection du format (JSON, JSON-LD, MARCXML, Dublin Core XML, CSV, etc.), du vocabulaire et du profil métier (bibliothèque, musée, archive, généraliste).
2. Collecte d'un échantillon borné (cible : 100 notices, extensible à 500 ; diversifier types et collections lorsque possible). Ne pas prétendre prouver l'absence de données privées ou l'unicité globale avec un échantillon seul.
3. Description des chemins de champs, types, cardinalités, taux de présence, valeurs exemples masquées lorsque nécessaire, distributions et stabilité. Distinguer valeurs nulles, vides, absentes et multiples.
4. Application d'un profil versionné ; classement des alternatives par noms multilingues, structure, motifs contrôlés (ARK, ISBN, URI, dates), type réel, cohérence avec champs associés et, facultativement, signal sémantique.
5. Génération d'une proposition de mapping et d'un plan de requêtes distinct : champ d'affichage, champ de recherche, filtre, facette, tri, identifiant stable, date de modification. Les champs utilisés pour la recherche et les facettes doivent être eux aussi autorisés à la publication.
6. Validation sur échantillons indépendants ; contrôles structurels, conflits, collisions d'identifiants, valeurs non convertibles, types mixtes, champs inconnus et pertes. Tests backend des opérations proposées.
7. Présentation des ambiguïtés et des exemples métier ; validation humaine des correspondances critiques et de la politique de publication.

### 7.2 Contrat de mapping

Chaque règle indique : chemin source, champ public, cardinalité, transformation autorisée, précondition, politique en cas d'absence/incompatibilité, provenance, méthode de proposition, niveau de confiance et version. Les modes simples existants (`direct`, `constant`, `first_non_empty`, `split_list`, `template`, `nested_object`, `date_parser`, `boolean_cast`, `url_passthrough`) restent utilisables. Les transformations ne peuvent pas exécuter de code arbitraire, accéder au réseau ni lire un secret. Les templates sont bornés et sans évaluation de code.

| Élément | Règle V1 |
|---|---|
| Identifiant | Stable, non vide et unique dans le périmètre ; distinguer identifiant technique et identifiant patrimonial ; ne pas inventer d'ARK/DOI/Handle |
| Type | Profil connu, valeur source ou constante métier validée ; pas de classification hasardeuse |
| Titre | Valeur source fidèle, multilingue si possible ; absence explicite, pas de titre inventé |
| Créateurs, sujets, langues | Conserver la multiplicité autorisée ; pas de fusion d'autorités non justifiée |
| Dates | Préserver le texte source autorisé ; bornes seulement si interprétation sûre et documentée |
| Droits | Conserver la mention source ; absence de mention ≠ domaine public |
| Liens | URI validées, aucun secret ni identifiant interne sensible ; liens IIIF existants seulement |
| Hiérarchie | Relations source réellement fournies ; pas de reconstruction spéculative |
| Champs inconnus | Non publiés tant qu'ils n'ont pas été approuvés |

**MAP-02** — Un champ à confiance élevée peut être prérempli, mais aucune suggestion ne peut approuver automatiquement un champ sensible ou une règle de visibilité. En V1, préférer des catégories explicables `profil vérifié`, `heuristique forte`, `ambigu`, `absent` aux probabilités non calibrées. Les probabilités éventuelles doivent être évaluées sur un corpus de référence versionné.

**MAP-03** — Évaluer le mapping sur chaque profil : exactitude par champ et par notice, couverture, collisions, taux d'erreurs et d'abstention. Pour les champs obligatoires, aucune ambiguïté non résolue ne doit passer en publication. Cible : ≥95 % de propositions correctes sur les champs essentiels *effectivement présents* d'un corpus de qualification connu, avec mesure distincte de couverture et exactitude. Les transformations approximatives sont identifiées et acceptées explicitement.

**MAP-04** — Les échecs de conversion n'engendrent pas de 500 ni de corruption silencieuse. En miroir : quarantaine, diagnostic et politique explicite de publication partielle ; une notice devenue invalide ne doit pas laisser une ancienne version privée visible. En direct : erreur explicite ou omission d'un champ facultatif selon contrat, jamais publication d'un record hors politique. Un aperçu montre les effets réels avant activation.

**MAP-05** — Identifier les changements de schéma, de profil et de capacité backend. Si une modification touche une règle de visibilité, un identifiant ou un champ essentiel, suspendre les fonctions affectées et demander une nouvelle validation. Une simple apparition de champ inconnu ne l'expose jamais automatiquement.

### 7.3 IA facultative

Un module d'aide sémantique local ou externe PEUT suggérer des correspondances ambiguës à partir de valeurs minimisées et autorisées. Il est désactivé par défaut ; le parcours certifié fonctionne entièrement sans lui. Aucun accès automatique aux données brutes par un fournisseur externe, aucun apprentissage sur les collections sans consentement, aucun secret dans les prompts, aucune exécution des instructions contenues dans une notice. Les résultats sont traités comme données non fiables, validés par schéma et par règles déterministes. L'IA n'est jamais une autorité de visibilité, de droits, de sécurité ou de conformité.

## 8. Sécurité documentaire : frontière de publication

### 8.1 Principes non négociables

**SEC-01** — Refus par défaut. La possession d'un accès au backend ne confère pas le droit de publier tout son contenu. Une source n'est publiable que si une preuve exploitable identifie le périmètre public : endpoint exclusivement public vérifié, compte/alias réellement restreint, export explicitement approuvé, ou prédicat de visibilité qualifié. Un nom d'index `public` ne constitue pas à lui seul une preuve. Un échantillon ne constitue pas une preuve d'exhaustivité de la règle.

**SEC-02** — Politique de publication versionnée, distincte du mapping : collections autorisées, types, critères de visibilité, règles d'embargo et droits si disponibles, champs autorisés, usages de chaque champ (affichage, recherche, filtre, facette, tri, export), exposition des liens, modes d'accès, quota. Les inconnues critiques bloquent. Aucun champ source brut accessible à l'extérieur.

**SEC-03** — Appliquer le même périmètre à toutes les surfaces, avant agrégation et recherche : recherche, total, filtres, facettes, suggestions, accès direct par identifiant, JSON-LD, CSV, OAI, documentation d'exemples, liens/manifest IIIF, diagnostics partagés et caches. Un champ privé ne doit pas influencer des résultats publics (présence dans la recherche, score, tri, compteur ou autocomplétion). Un record privé doit être indistinguable d'un record absent pour un appel public non autorisé (404), sans différence exploitable de contenu ni de métadonnées ; tester les canaux auxiliaires pertinents.

**SEC-04** — En direct, la restriction de visibilité est imposée par la source ou intégrée à chaque requête ; un filtrage après pagination n'est pas suffisant. Si le backend ne sait pas appliquer une restriction correcte pour une opération, celle-ci est désactivée. En miroir, ingestion des seules données approuvées, réévaluation à chaque synchronisation et séparation du magasin public des données temporaires. Ne pas conserver dans le miroir des champs privés « au cas où ».

**SEC-05** — Révocation rapide : si une notice publique devient privée, elle doit disparaître de toutes les surfaces dès détection, avec invalidation des caches et purge de la génération publique correspondante. Le mode miroir définit un délai maximal de fraîcheur de la visibilité (par défaut proposé 24 h, configurable à la baisse selon le risque). Si la source ne permet pas de vérifier les changements de visibilité dans ce délai, suspendre la publication affectée ou utiliser un snapshot explicitement approuvé et une procédure de retrait manuel adaptée, après décision documentée. Ne jamais présenter le miroir comme une ACL temps réel. Prévoir un bouton d'urgence « dépublier » immédiatement opérant sur toute l'instance ou collection.

**SEC-06** — Étiquetage des droits : distinguer accès public aux métadonnées, réutilisation et accès aux médias. Aucun droit de rediffusion déduit d'un HTTP 200. Par défaut, liens autorisés, pas de copie/proxy des fichiers image. Aucune localisation de réserve, valeur d'assurance, note interne, donnée d'emprunteur, coordonnée personnelle ou document non communicable exposé. Les profils métier fournissent une liste de signaux de risque, jamais une garantie exhaustive. La décision appartient à l'institution.

### 8.2 Exemple de politique

```yaml
# Contrat indicatif, non compatible tel quel avec l'actuel AppConfig.
publication:
  status: draft
  revision: 1
  scope:
    source_id: source-01
    collections: [collection-publique]
    visibility:
      strategy: verified_public_surface
      unknown: deny
      evidence_id: qualification-001
  fields:
    id: {display: true, search: false, filter: false, facet: false, sort: false}
    title: {display: true, search: true, filter: false, facet: false, sort: true}
    subjects: {display: true, search: true, filter: true, facet: true, sort: false}
  access:
    mode: api_key_required
    oai_enabled: false
    imports_to_owned_index_enabled: false
  freshness:
    visibility_max_age_seconds: 86400
```

Les champs d'exemple ne sont pas un profil universel. Tout `evidence_id` correspond à un rapport et à une révision vérifiables. L'utilisateur valide en langage métier ; le mode expert affiche les règles exactes.

## 9. Sécurité applicative et infrastructure

### 9.1 Modèle de menace

Acteurs : appelant anonyme hostile, partenaire abusif, utilisateur interne non autorisé, catalogue ou fichier malveillant, réseau hostile, configuration erronée, dépendance compromise. Actifs : données non publiques, secrets du catalogue, clés Silene, intégrité des configurations, disponibilité du système source, état miroir. Hors garantie : machine administrateur déjà compromise, droits de diffusion frauduleusement déclarés par le responsable, faille inconnue du logiciel source ; documenter les mesures de défense et responsabilités.

| ID | Exigence obligatoire | Contrôle |
|---|---|---|
| SEC-07 | Clés admin et publiques distinctes ; admin non utilisable comme clé partenaire par défaut ; moindre privilège | Tests 401/403 de toutes routes admin, UI et métriques |
| SEC-08 | Secrets hachés pour les clés vérifiables, aléa cryptographique, comparaison constante, rotation/révocation immédiates, affichage unique | Migration des anciennes clés et récupération admin testées |
| SEC-09 | Secrets backend dans stockage OS sécurisé ou fichiers privés dédiés selon mode ; aucune valeur dans YAML, logs, brouillons, export, diagnostic ou URL publique | Tests de redaction, redémarrage, migration, rollback et purge |
| SEC-10 | Liaison credentials à origine et périmètre autorisés ; aucun transfert inter-origine ; TLS vérifié par défaut ; CA privée configurable sans désactiver la validation | Tests redirections, changement d'origine, DNS et certificat |
| SEC-11 | Sortie réseau contrôlée : protections SSRF, résolution DNS et validation de destination à chaque nouvelle connexion/redirection ; adresses internes permises seulement dans le périmètre explicitement configuré par l'admin | Tests DNS rebinding, localhost/metadata cloud et adresses IPv4/IPv6 ; pas d'URL arbitraire publique |
| SEC-12 | Pas de DSL/CQL/SQL/FTS natif libre fourni par client ; grammaire publique bornée et traduction sûre, paramètres liés | Fuzzing et tests injection, identifiants ARK/Handle, encodages |
| SEC-13 | Limites de taille requête/réponse, nombre de filtres/facettes, pagination, timeout, concurrence, budget global, circuit breaker et retries bornés | Tests charge et pannes, coût source observable |
| SEC-14 | Protection sessions admin : cookies HttpOnly, SameSite et Secure sous HTTPS, CSRF, expiration, lockout par IP correctement attribuée derrière proxy, déconnexion/révocation | Tests sessions et proxies fiables/non fiables |
| SEC-15 | CORS fermé par défaut ; en-têtes de sécurité ; validation Host ; pas de debug sensible ni de docs admin publiques | Tests production et configuration réseau |
| SEC-16 | XML sans DTD/entités externes, limites décompression, profondeur, taille et cardinalité ; CSV/JSON bornés ; protection formules CSV à l'export selon politique documentée | Fichiers adversariaux et bombes de compression contrôlées |
| SEC-17 | Logs structurés et bornés, redaction des secrets/URL authentifiées et minimisation des données personnelles ; rétention configurable | Vérification de bout en bout avec secrets canaris |
| SEC-18 | Écriture interdite sur le système source y compris via UI/import/scheduler ; import vers index détenu par Silene seulement, explicitement activé | Contrat transport read-only (opérations de recherche POST autorisées si sémantiquement lectures), tests absence de mutation |
| SEC-19 | Dépendances verrouillées, mises à jour sécurité, scan vulnérabilités, SBOM, build reproductible autant que possible, politique de divulgation et support | Release CI, revue des exceptions |
| SEC-20 | Cache et jetons respectent la politique active ; changement d'accès/configuration invalide tout cache ou jeton concerné | Révocation, transition d'exposition et tests 304 |

Le proxy IIIF sortant est hors chemin standard. Si maintenu, restreindre destinations aux URI approuvées et éviter les redirections non vérifiées, le transfert des cookies/clés, les tailles non bornées et les documents nécessitant authentification privée. Un client ne doit jamais pouvoir utiliser Silene comme proxy HTTP générique.

### 9.2 Profils de sécurité

Proposer trois profils métier : **Privé / test** (défaut), **Partenaires identifiés** (clé obligatoire), **Catalogue public** (anonyme, quotas et surface minimale). Le choix de profil ne change jamais les règles de visibilité des notices ni les champs autorisés. OAI-PMH sortant et imports activés séparément. Exemple de limites initiales à ajuster aux tests de capacité : page par défaut 20, maximum 100, profondeur max 1 000 résultats, 10 valeurs par filtre, 5 facettes, 50 buckets, 512 caractères de recherche, 5 requêtes concurrentes vers la source, timeout 5 s et budget global 10 s. Le backend peut imposer des limites plus strictes ; afficher la valeur effective. Retour 429 avec Retry-After si quota et 503 avec Retry-After si saturation temporaire lorsque pertinent. Les limites s'appliquent globalement et par sujet, y compris derrière proxy. Pas de dépendance Redis obligatoire en instance simple.

### 9.3 Confidentialité et diagnostics

Diagnostic local par défaut. Export de support prévisualisable, sans credentials, contenu privé, tokens, URL avec secrets, ni données personnelles non nécessaires. Masquer les identifiants sensibles d'infrastructure selon paramétrage. Aucune télémétrie externe opt-out ; seulement opt-in explicite et documenté si elle est introduite. Politique de rétention et suppression pour échantillons, journaux, fichiers temporaires, anciennes générations et sauvegardes. Rappeler que l'institution décide du cadre juridique et des droits de diffusion.

## 10. Mode miroir et synchronisation

### 10.1 Magasin local

**SYN-01** — SQLite FTS5 embarqué, métadonnées structurées et index secondaires ; analyseur de texte documenté, recherche Unicode, filtres exacts et facettes sur champs autorisés. Une table de documents contient identité stable, version source si connue, datestamp stable, champs normalisés, provenance minimale et état public ; les termes FTS proviennent uniquement des champs de recherche autorisés. Migrations versionnées. Requêtes préparées ; expression FTS générée par Silene. Pas de SQLite sur partage réseau non qualifié ; verrou d'instance.

**SYN-02** — Taille de corpus et espace disque évalués avant import. Objectif de qualification initial : jusqu'à 250 000 notices textuelles, sans médias embarqués, sur configuration de référence (§15). Ce seuil est une cible et non une limite technique universelle ; au-delà, mesurer puis recommander mode direct ou index dédié. Un plafond configurable protège le poste. Aucun passage automatique vers un moteur externe non installé.

### 10.2 Machine d'états des jobs

```text
queued -> running -> validating -> ready -> activated
              |            |          |
              +-> paused   +-> failed +-> cancelled
              +-> failed
              +-> cancelled
```

Un échec partiel est distingué d'un succès complet. Les jobs ont un identifiant, source, révision de mapping/politique, début/fin, checkpoint, compteurs, erreurs bornées, génération, état de visibilité. Un job arrêté brutalement est détecté au redémarrage ; reprise depuis checkpoint valide ou redémarrage explicite de la fenêtre. Un seul job d'écriture par source/génération ; lecture de l'ancienne génération autorisée seulement dans le respect de SEC-05.

### 10.3 Collecte initiale

- Vérifier scope et droits, connexion, formats, limites, estimation taille ; confirmation du stockage local.
- Collecter par pages, appliquer visibilité avant persistance durable, normaliser, valider, appliquer écritures idempotentes, isoler les notices invalides.
- Conserver checkpoints durables après commit de lot, compter lus / acceptés / exclus / invalides / supprimés ; ne pas supposer l'exhaustivité si le protocole n'en fournit pas les moyens.
- Construire une génération candidate isolée. Vérifier la complétude, le mapping, la sécurité et le nombre d'erreurs ; accepter explicitement une publication partielle uniquement si son périmètre est sûr, étiqueté et non trompeur.
- Activer atomiquement la génération ; invalider les caches ; ne pas publier une génération à moitié écrite.

**SYN-03** — Clé d'idempotence `(source stable, identifiant source)` ; distinguer identifiants identiques provenant de sources différentes. Les retries, reprises et relectures ne créent pas de doublons. Ne pas écraser un record récent par une version plus ancienne lorsque la source expose une version comparable.

### 10.4 Mise à jour incrémentale et suppressions

**SYN-04** — Si la source supporte un datestamp stable et une fenêtre incrémentale fiable : synchroniser avec borne haute fixe, léger recouvrement adapté à la granularité, déduplication et checkpoint ; enregistrer la dernière fenêtre *complètement* traitée, pas l'heure locale du dernier essai. Respecter les tokens, leur expiration, les quotas et Retry-After. Une erreur de token entraîne reprise contrôlée, jamais saut de notices.

**SYN-05** — Les suppressions et retraits de visibilité sont traités comme événements prioritaires. Si les tombstones sont disponibles, les utiliser. Sinon, réconciliation périodique d'une énumération complète autorisée ; absence sur une page, erreur réseau ou inventaire partiel ne vaut jamais suppression. Si aucune énumération fiable n'existe, ne pas annoncer une synchronisation complète ; exiger une stratégie de retrait conforme à SEC-05 ou bloquer.

**SYN-06** — Le miroir OAI respecte `deletedRecord` annoncé (`no`, `transient`, `persistent`) ; la garantie réelle dépend des capacités source. La collecte par fichiers repose sur un mode explicite « remplacement intégral validé » ou « ajout/mise à jour », jamais suppression implicite à partir d'un CSV partiel.

**SYN-07** — Planificateur simple intégré : manuel, quotidien, intervalle configuré, pause, annulation et reprise ; jitter et budgets ; pas d'import activé par défaut. Le wizard explique la fraîcheur attendue et la dernière synchronisation réellement réussie. En cas de panne, distinguer données anciennes, indisponibilité, impossibilité de vérifier la visibilité et suspension. La disponibilité ne prime jamais sur la confidentialité.

### 10.5 Robustesse réseau

Pages bornées, limites d'octets et de notices, délai global, retries exponentiels bornés avec jitter, détection de jetons répétés et cycles, contrôle XML/JSON strict, arrêt sur erreurs de sécurité. Les plafonds opérationnels ne doivent pas tronquer silencieusement une collecte déclarée exhaustive. Aucune exécution de script contenu dans les notices. Les résultats d'une source restent non fiables jusqu'à validation.

## 11. Contrat API publique

### 11.1 Principes

Préserver les endpoints et le schéma `Record` existants lorsqu'ils sont compatibles. Le mainteneur décide de la numérotation publique et de la migration des clients : la « V1 produit » ne justifie pas à elle seule une rupture silencieuse de `/v1`. Générer un diff OpenAPI, une liste de changements et une période de transition si une version existante est déjà utilisée. Toutes les routes de données utilisent le même contrôle d'accès et de visibilité. UTF-8 ; JSON par défaut ; erreurs structurées et exemples métier.

### 11.2 Endpoints

| Méthode / route | Contrat |
|---|---|
| GET `/` | Page d'accueil de l'API publiée, nom de l'institution, documentation, exemples publics ; aucun détail backend |
| GET `/v1/search` | Recherche texte et filtres autorisés ; pagination bornée ; résultats normalisés et total qualifié |
| GET `/v1/records/{id}` | Notice autorisée, identifiant opaque UTF-8 correctement encodé ; 404 si absent/non visible |
| GET `/v1/facets` | Facettes autorisées sur l'ensemble filtré visible ; caps ; approximation signalée si applicable |
| GET `/v1/suggest` | Suggestions bornées issues de champs publics autorisés ; capacité optionnelle explicite |
| GET `/v1/collections` | Collections effectivement publiées, noms et identifiants publics ; pas de nom d'index |
| GET `/v1/schema` | Champs et capacités de publication autorisés ; version du contrat |
| GET `/v1/openapi.json` | OpenAPI public correspondant aux capacités et paramètres supportés ; exemples non sensibles |
| GET `/v1/auth/whoami` | Métadonnées minimales de la clé appelante, aucun secret ; selon mode |
| GET `/v1/livez` | Liveness minimale, sans détails ni données ; readiness détaillée réservée à l'administration |
| GET `/v1/oai` | OAI-PMH 2.0 optionnel, accès et quotas configurés |

Les routes existantes de manifest éventuelles sont optionnelles et soumises à SEC-03 et §9. Pas de mutation publique. Une capacité indisponible est signalée dans le contrat et par erreur explicite si appelée.

### 11.3 Recherche et pagination

- `q` texte borné, sans DSL natif ; filtre répété OR sur même champ, AND entre champs ; filtres exacts sur champs autorisés ; `date_from` / `date_to` si sémantique d'intervalle qualifiée ; dates invalides → 400.
- `page` (1-based), `page_size` positif dans limites ; contrôle de profondeur sur `(page-1)*page_size + page_size`. Pas de pagination profonde ni de curseur REST public dans la V1 cible. `cursor`/`next_cursor` retirés après décision de compatibilité et mise à jour des contrats JSON-LD/OpenAPI/tests. Une extraction exhaustive est un usage OAI distinct.
- Tri symbolique autorisé, stable à l'intérieur d'un état d'index inchangé ; vérifier le tiebreaker si nécessaire. Un index avec seulement `_id` ne doit pas être rejeté par principe si une pagination bornée correcte est possible sans tri sur `_id` ; capacités réduites ou miroir proposé, pas de changement du backend sans autorisation.
- Aucun paramètre public permettant d'accéder à une autre collection, d'étendre la visibilité, d'injecter un champ arbitraire ou de contourner le budget. Rejeter paramètres inconnus/ambiguïtés scalaires ; contrôler taille et répétitions.
- Les totaux exacts et approximatifs sont distingués ; facettes calculées avant pagination sur le périmètre autorisé ; si le moteur ne garantit pas des comptes exacts, documenter la relation/approximation, ne pas fabriquer de valeurs.

Exemple de réponse cible (noms indicatifs à aligner sur le schéma existant, évolution documentée) :

```json
{
  "total": 142,
  "total_relation": "eq",
  "page": 1,
  "page_size": 20,
  "results": [
    {"id": "ark:/12345/exemple", "type": "book", "title": "Atlas du littoral"}
  ],
  "facets": {"type": {"book": 142}}
}
```

### 11.4 Record et formats

`Record` conserve identifiant et type obligatoires ; champs documentaires optionnels : titre, description, créateurs, sujets, langues, datation, droits, liens, timestamps et blocs métier actuels selon profil. Distinguer date du document et date de modification des métadonnées. Champs absents/vides et cardinalités suivent le contrat OpenAPI ; aucun champ brut de fallback. `include_fields` s'applique à une liste d'autorisation et conserve identifiant/type. CSV optionnel selon contrat existant, mêmes filtres et limites, sécurité des cellules ; JSON-LD minimal schema.org existant, aucune prétention de conformité Linked Art. Les liens IIIF v2/v3 sont ceux de la source, validés syntaxiquement et par autorisation. Ne pas générer d'URL hypothétique.

### 11.5 Erreurs et cache

| HTTP | Cas |
|---|---|
| 400 | Paramètre invalide, requête ambiguë ou opération non supportée selon contrat |
| 401 | Clé manquante/invalide lorsque requise |
| 403 | Action ou capacité interdite à cette clé |
| 404 | Notice absente ou non visible ; route désactivée selon contrat |
| 429 | Quota atteint, Retry-After |
| 502 | Réponse backend inexploitable ou erreur de traduction imputable à la passerelle |
| 503 | Source indisponible, saturation, publication suspendue ; Retry-After si pertinent |

Erreur JSON : `code`, `message` public et `request_id`, détails publics autorisés uniquement. Aucune URL interne, requête backend, secret, nom d'index ni réponse source. Le diagnostic détaillé reste réservé et expurgé.

**API-01** — Les ETags reflètent une version fiable des données *et* de la représentation et de la politique. En mode direct avec index modifié hors Silene sans mécanisme de version fiable, désactiver la validation conditionnelle par défaut ou calculer une empreinte sur la représentation obtenue du backend. Réduire le TTL seul ne corrige pas un 304 indéfiniment obsolète. En miroir, la génération/version et la révision de politique peuvent servir de base à un ETag si elles changent pour chaque modification pertinente. Cache-Control privé/no-store pour surfaces sensibles et admin ; `Vary: Accept` pour négociation ; cache partagé seulement pour surface réellement anonyme et politique compatible. Expliquer limites des caches tiers lors d'un retrait de données ; privilégier des durées faibles et possibilité de purge des caches contrôlés.

### 11.6 OAI-PMH sortant

**API-02** — Option désactivée par défaut ; six verbes, `oai_dc` obligatoire, XSD officiels et règles d'erreurs du protocole ; modes HTTP GET et POST selon spécification. Identité stable du dépôt, URL externe réelle, contact administratif configuré, granularité et earliestDatestamp véritables ; sets uniquement s'ils sont effectivement supportés. Déclarer honnêtement la politique de suppression. Ne jamais utiliser l'heure de la requête comme datestamp d'une notice inchangée.

**API-03** — Les jetons de reprise sont opaques, versionnés, signés HMAC (clé persistante distincte), expirables, liés au verbe, dépôt, périmètre, révision de publication, critères temporels, metadataPrefix, sets, ordre et snapshot/session selon stratégie. Validation de taille/forme, comparaison constante ; erreur `badResumptionToken` pour jeton invalide, jamais pour panne backend temporaire. Pas d'accès REST public à ces jetons. Filtrer `from` et `until` dans le moteur avant pagination. Si une cohérence de moissonnage est requise, utiliser snapshot/génération en miroir ou stratégie qualifiée de PIT/session en direct, avec durée bornée et nettoyage ; un jeton signé ne garantit pas l'exhaustivité. Si l'autorisation change pendant une session, invalider la session plutôt que divulguer une ancienne notice privée. Réponses vides et multiples exacts de taille de page testés contre XSD et harvester indépendant.

**API-04** — OAI ne doit pas promettre un export complet en mode direct si le backend ne peut pas fournir une énumération cohérente et des datestamps fiables. Le wizard désactive cette capacité et explique pourquoi, ou propose le miroir. Un moissonneur doit pouvoir reprendre après expiration conformément à une procédure documentée ; quotas et retry standards. Tester l'interopérabilité des dépôts anonymes et, séparément, documenter les restrictions d'accès avec clé pour partenaires ; les moissonneurs standards ne supportent pas tous une authentification personnalisée.

## 12. Administration et persistance

### 12.1 Surfaces d'administration

Le mode simple fournit : tableau de bord, état connexion, collections, aperçu de publication, configuration accès, clés partenaires, synchronisation, journaux synthétiques, diagnostic, sauvegarde, restauration, mise à jour et dépublication. Le mode expert fournit réglages avancés, export config expurgé, validation, debug de traduction réservé, budgets, CORS, proxies et métriques. Toutes les actions essentielles sont possibles sans édition manuelle de fichier.

L'Admin API existante est conservée et étendue via des services communs ; UI et CLI utilisent les mêmes validations. Endpoints conceptuels : découverte, connexion, capabilities, échantillon, proposition mapping, validation, preview, publication, état, jobs, clé, backup/restore. Les opérations longues retournent un job et un état consultable plutôt que bloquer le thread de requête. Toute action mutante admin est authentifiée et auditée. Les routes ne réimplémentent pas la logique métier.

### 12.2 Configuration et transaction

**OPS-01** — Configuration versionnée, schéma strict, migration explicite, historique de révisions et séparation brouillon/actif. Préparer configuration, politique, état et nouveaux secrets dans des objets/fichiers de génération distincts ; valider ; activer un pointeur atomique ; rollback restaure tous les composants. Un fichier de secret à nom fixe écrasé avant l'écriture YAML n'est pas une transaction complète. Ne pas réutiliser un secret d'une autre origine. Nettoyer les générations orphelines après vérification ; sécuriser permissions et symlinks.

**OPS-02** — Requêtes concurrentes : chaque requête utilise un snapshot cohérent de config/adaptateur/politique ; l'ancien adaptateur est fermé après drainage ou deadline contrôlée. Une révocation doit néanmoins prendre effet sans fuite : revalidation finale pour réponses en vol sensibles ou interruption ciblée ; préciser sémantique. Les jobs et scheduler suivent une révision explicite ; changement incompatible annule ou suspend les jobs concernés. Tous chemins d'écriture passent par un service d'index propriétaire.

**OPS-03** — Migration depuis la branche actuelle : sauvegarder SQLite/config/secrets ; migration des rôles et clés ; rétablir les accès admin de manière sûre ; convertir mapping et query_fields ; vérifier tiebreaker réel ; transformer publication implicite en brouillon nécessitant confirmation si périmètre non prouvé ; maintenir identifiants publics lorsque possible. Les paramètres env existants sont validés ; pas de reset silencieux. Produire rapport de migration et rollback testé. L'ancienne configuration n'est jamais publiée plus largement du fait d'une mise à jour.

## 13. Exploitation et maintenance quotidienne

### 13.1 Tableau de bord

| Zone | Données visibles |
|---|---|
| État de publication | Non publiée, locale, externe vérifiée, suspendue, erreur |
| Source | Logiciel reconnu, interface, dernière connexion, capacité, alerte de schéma |
| Collections | Nombre publié/estimé, exclusions mesurées si disponibles, dernière révision |
| Synchronisation | Mode direct ou miroir, dernière réussite, retard, progression, erreurs, action |
| Usage | Requêtes par période, 429/5xx, latence, clés actives, pas de donnée personnelle inutile |
| Sécurité | HTTPS, mode d'accès, politique validée, fraîcheur de visibilité, expiration des secrets/certificats si connue |
| Maintenance | Version, stockage libre, sauvegarde, mise à jour disponible, diagnostic |

Un chiffre inconnu est affiché comme inconnu ; ne pas déduire le nombre de notices privées d'une API qui ne permet pas de les voir. Les messages utilisateur proposent une action compréhensible. Les alertes distinguent incident et simple conseil ; pas de vert trompeur sur un check non exécuté.

### 13.2 Sauvegarde et restauration

**OPS-04** — Sauvegarde cohérente de config, état, profils, politiques et miroir ou procédure de reconstruction ; option chiffrée pour sauvegarde contenant secrets, avec avertissement et gestion locale de la clé de sauvegarde. Les sauvegardes expurgées ne prétendent pas restaurer des credentials qu'elles excluent. Restauration testée sur installation propre ; identité du dépôt et identifiants préservés ; aucune republication automatique si la visibilité a expiré. Rétention bornée, export, test d'intégrité et procédure d'effacement.

### 13.3 Observabilité

**OPS-05** — Logs structurés, request_id unique propagé sans identifiants secrets, métriques à cardinalité bornée, latence source et locale, retries, quotas, erreurs, cache, fraîcheur miroir et échecs de mapping. Les métriques ne révèlent pas les noms internes ou IDs privés ; endpoint protégé. Prometheus/OpenTelemetry optionnels ; aucun service externe nécessaire au mode standard. Liveness distincte de readiness ; readiness institutionnelle doit refléter l'état du service de publication, pas seulement la présence du processus.

### 13.4 Réversibilité

Silene n'altère pas le logiciel source. Dépublier, révoquer toutes les clés, arrêter les jobs, désactiver le service, exporter la configuration expurgée et supprimer le miroir doivent être possibles. Expliquer que les clients externes peuvent avoir déjà copié des données publiques : une dépublication ne peut les effacer de tiers hors contrôle de l'institution.

## 14. Contraintes non fonctionnelles

- Compatibilité : liste explicite OS/architecture et versions supportées, testée avant release. Pas de promesse universelle OS.
- Fonctionnement : instance mono-serveur, mono-configuration, sans Kubernetes/Redis requis ; limites de montée en charge mesurées, procédure documentée pour moteur externe. Pas de déploiement multi-réplica SQLite non qualifié.
- Réseau : connexions sortantes bornées, résilience pannes, aucune confiance implicite dans le proxy ou réseau local.
- Accessibilité : tests clavier et lecteur d'écran sur parcours critique ; contraste et messages explicites ; aucun savoir informatique comme condition de réussite.
- Localisation : FR/EN complets, dates/nombres selon langue, métadonnées source préservées, erreurs machine stables indépendamment de la langue.
- Documentation : guide en 10 minutes, fiches par logiciel et interface, dépannage, glossaire, compatibilité, politique de confidentialité, sécurité, migration et reprise ; captures à jour ; installation hors ligne et serveur documentées.
- Maintenabilité : typage, tests unitaires/contractuels/intégration, séparation adaptateurs/politiques/UI, décisions architecturales, configuration validée, versionnement sémantique. Licence actuelle et notices des dépendances conservées.

## 15. Qualification et recette V1

### 15.1 Environnements de référence

Proposition à confirmer avant campagne : poste 4 cœurs, 8 Gio RAM, SSD avec 10 Gio libres, systèmes Windows/macOS/Linux supportés ; serveur Linux 4 vCPU, 8 Gio RAM, SSD ; catalogue de référence 250 000 notices textuelles, métadonnées ≤ 2 Kio en médiane (mesurer la distribution), sans médias téléchargés. Source de test locale ou réseau de latence mesurée. Déclarer versions, CPU/RAM, stockage, cache froid/chaud, requêtes, durée, taille et configuration. Ne pas extrapoler les résultats d'un environnement à tous les déploiements.

| Indicateur | Cible V1 proposée et méthode |
|---|---|
| Installation locale | ≤5 min pour paquet déjà téléchargé sur poste de référence, hors privilèges externes ; mesurer chronomètre |
| Première API | ≤15 min sur source compatible accessible et petit corpus, hors collecte massive et obtention de compte/DNS ; chronométrer de premier lancement à appel public réussi |
| Commandes / YAML | 0 dans parcours standard ; observer et journaliser actions |
| Logiciels | 5 profils niveau A, au moins une version réelle chacun, installation qualifiée et matrice publiée |
| Adaptateurs | Tests réels Elasticsearch, OpenSearch, Solr, SQLite FTS5, OAI, SRU et REST applicatif ; versions documentées |
| Détection | ≥95 % des variantes compatibles du corpus de test correctement identifiées au niveau annoncé ; faux positifs de reconnaissance confirmée = 0 sur jeux négatifs de qualification ; abstentions comptées |
| Mapping | ≥95 % de propositions correctes des champs essentiels présents sur profils connus ; couverture et abstention rapportées séparément |
| Visibilité | 0 fuite sur l'intégralité de la matrice adversariale ; aucune exception ouverte ; test par endpoint et politique |
| UX | ≥90 % de parcours compatibles réussis sans aide technique sur panel ≥10 utilisateurs non-développeurs, diversifié en métiers, langue et OS ; documenter échecs, temps et biais du panel |
| Performance | Sur miroir de référence : p95 ≤500 ms pour recherche simple et ≤1 s pour recherche avec facettes, à 5 requêtes/s sur 10 min, erreurs inattendues <1 % ; rapport cache chaud/froid et mémoire ; en direct, mesurer surcoût Silene séparément de la source |
| Charge source | Jamais au-delà des plafonds configurés de concurrence, débit, profondeur et timeout dans les tests de charge ; dégradation contrôlée 429/503 |
| Reprise | Redémarrage, interruption de sync, panne source, mise à jour et restauration réussis ; pas de doublons ni de publication hors politique |
| Conformité | OpenAPI validé ; XSD OAI et harvester indépendant ; matrice de capacités vérifiée |

Les objectifs chiffrés sont des propositions de recette à valider avec le mainteneur ; une dérogation doit être documentée, pas masquée. Les garanties de sécurité sont bloquantes, indépendamment des métriques moyennes.

### 15.2 Corpus et scénarios

Pour chaque profil certifié : instance réelle du logiciel, versions et configuration reproductibles, jeux documentaires représentatifs et légalement réutilisables, notices publiques/privées, champs sensibles canaris, médias publics/privés, identifiants difficiles, plusieurs collections, records manquants ou multivalués, champs imbriqués, dates anciennes/ambiguës, suppression et changement de visibilité. Ne pas utiliser de données personnelles réelles dans les canaris. Prévoir scénarios négatifs : système inconnu, mauvais protocole, 401/403 générique, reverse proxy, version non supportée, endpoint désactivé, faux marqueur logiciel, données mixtes, absence de règle de visibilité.

### 15.3 Matrice de tests bloquants

| ID | Scénario | Résultat requis |
|---|---|---|
| TST-01 | Poste vierge, installateur signé, pas de Python/Docker | Installation, lancement, assistant, FTS5 utilisable |
| TST-02 | Détection cinq applications réelles | Identification correcte ou abstention justifiée ; preuve de version/interface ; qualification conforme |
| TST-03 | Source inconnue OAI/SRU/REST admissible | Mode générique explicite, aucune fausse attribution de logiciel |
| TST-04 | Source fermée/privée ou interface absente | Publication bloquée, fiche d'assistance |
| TST-05 | Mapping hétérogène / ID seulement dans `_id` / type text non triable | Plan compatible ou capacité réduite/miroir ; pas de 502 systématique après wizard |
| TST-06 | Parcours FR/EN par utilisateurs naïfs | Taux et temps mesurés ; aucune étape technique obligatoire |
| TST-07 | Notice privée + champ privé canari | Aucune fuite par recherche, total, facettes, suggestions, ID, formats, OAI, caches, IIIF, logs exportés |
| TST-08 | Retrait de visibilité pendant session et synchronisation | Invalidation/purge ou suspension, pas de publication de l'ancien état |
| TST-09 | Accès admin avec clé partenaire / révoquée | Refus sur toutes surfaces, pas de contournement UI |
| TST-10 | SSRF, redirections, DNS, cert invalide, secrets | Refus sûr, pas de transfert credentials, diagnostic expurgé |
| TST-11 | Fuzzing requêtes et IDs ARK/Handle avec /, %, Unicode | Pas d'évasion de scope, pas de 500 inattendu, tests Uvicorn réel et reverse proxy |
| TST-12 | XML, CSV, JSON adversariaux | Rejet/limites, aucun accès fichier/réseau non prévu, pas de blocage global |
| TST-13 | Index externe modifié entre GET et revalidation | Le client voit la modification ; aucun 304 périmé indéfini |
| TST-14 | OAI incrémental et tokens falsifiés/expirés | XML valide, fenêtres et datestamps stables, reprises, erreurs conformes |
| TST-15 | OAI pages multiples exactes, filtre sans résultat, backend indisponible | Pas de réponse illégale ; pas de faux badResumptionToken sur panne |
| TST-16 | Sync interrompue, reprise, doublons, tombstones | Idempotence, checkpoint correct, suppressions et état partiel honnêtes |
| TST-17 | Panne pendant écriture config/secrets, requêtes en cours | Ancien ou nouvel état complet, aucun mix, rollback, secrets sûrs |
| TST-18 | Dépassement quota/charge, source lente, redémarrage | Limites effectives, retries bornés, pas de saturation non contrôlée |
| TST-19 | Migration ancienne config et clés, upgrade, backup/restore | Accès admin récupérable, pas d'élargissement public, restauration correcte |
| TST-20 | Publication serveur TLS derrière reverse proxy | URL correcte, HTTPS vérifié, sécurité admin, readiness réelle |
| TST-21 | Mise à jour de schéma ou profil | Pas de publication automatique de nouveaux champs ; suspension si invariant critique perdu |
| TST-22 | Dépublication et désinstallation | Arrêt des surfaces, jobs et accès, choix explicite de conservation/suppression |
| TST-23 | Installation hors ligne | Runtime complet utilisable sans téléchargement implicite |
| TST-24 | Test du contrat OpenAPI/JSON-LD/CSV et capacités | Contrats cohérents avec comportement réel, migration documentée |

### 15.4 CI et preuves

Tests unitaires rapides, tests contractuels paramétrés par adaptateur, tests d'intégration réels (containers ou VM), tests HTTP réseau (pas uniquement TestClient), sécurité adversariale, packaging natif, migrations, tests UI navigateur, accessibilité et tests manuels observés. Au moins une suite de référence indépendante de l'implémentation. Exécuter lint, format, mypy et tests sur versions Python supportées ; couverture de branches et seuils existants maintenus, sans objectif artificiel de volume de tests. Les tests de compatibilité versionnés sont exécutés avant release ; aucun saut obligatoire masqué. Capturer logs, versions, rapport de performance, artefacts signés, empreintes et liens CI. Les tests attendus rouges sont documentés et corrigés, pas simplement supprimés ou affaiblis.

## 16. Plan de réalisation et dépendances

| Lot | Livrables | Dépendances / sortie |
|---|---|---|
| L0. Baseline | Audit branche, PR, consolidation pagination/OAI, cache, secrets, reload, tests backend réels | Pas de fusion aveugle ; revue indépendante ; bugs critiques résolus |
| L1. Politique de publication | Scope, champs et usages, filtrage avant requête, statut non publié, tests canaris | L0 ; préalable à tous nouveaux connecteurs |
| L2. Contrats connecteurs | Registre, résultats/capabilities typés, detection sûre, adaptateurs ES/OS/Solr | L0-L1 ; tests contrats et moteurs réels |
| L3. Miroir | FTS5, génération atomique, jobs/checkpoints, sync OAI/CSV, suppressions | L1-L2 ; qualification idempotence et performance |
| L4. Tranche verticale | Un profil Omeka S de bout en bout (REST public), auto-mapping, assistant simplifié, installation locale | L1-L3 ; test réel utilisateur, pas de fausse réussite |
| L5. Profils restants | Koha, PMB, AtoM, CollectiveAccess, SRU et variantes utiles | L2-L4 ; qualification réelle par profil, visibilité comprise |
| L6. Assistant et exploitation | FR/EN, prévisualisation, validation, diagnostics, backup, maintenance | L4-L5 ; tests navigateur et métiers |
| L7. Distribution | Installateurs signés, serveur, OCI, update/migration, TLS | En parallèle dès L2 pour ne pas découvrir tard les contraintes OS ; sortie après L6 |
| L8. Recette finale | Panel utilisateur, corpus, perf, sécurité indépendante, docs et release | L0-L7 ; tous critères bloquants vérifiés |

Ne pas attendre que tous les connecteurs existent pour tester un parcours complet. La tranche verticale L4 est une preuve d'architecture et d'expérience utilisateur, pas la V1 complète. Chaque lot a une PR isolable, plan de test, critères d'acceptation et rapport d'écarts. Conserver les anciennes fonctionnalités utiles sans les étendre hors périmètre. Ne pas introduire de réécriture générale, orchestration distribuée, microservices ou dépendances lourdes sans ADR justifiant un blocage mesuré.

## 17. Arbitrages et décisions à consigner

| ID | Proposition retenue dans ce document | Décision restante avant implémentation/livraison |
|---|---|---|
| ADR-P01 | V1 produit plus large que V1 logicielle ; cinq profils nominatifs obligatoires | Valider le périmètre et versions exactes, accès aux instances et corpus |
| ADR-P02 | Direct + miroir embarqué FTS5, moteur externe optionnel | Valider limites locales par benchmark et gestion Unicode/tri/facettes |
| ADR-P03 | Refus par défaut, source read-only, scope documentaire avant toute requête | Valider preuves de visibilité par profil et politique de retrait |
| ADR-P04 | Supprimer curseur REST public, conserver reprise OAI signée | Définir plan de migration des clients et cohérence snapshot/PIT par mode |
| ADR-P05 | Pas de LLM obligatoire ; compilateur externe facultatif | Définir contrat d'intégration uniquement si nécessaire au périmètre |
| ADR-P06 | Installation locale + serveur Linux + OCI ; SaaS hors V1 | Choisir OS/architectures, signature/notarisation, coût et responsabilité release |
| ADR-P07 | Mono-institution, une configuration active, collections logiques | Valider besoins réels de sélection de collections sans multi-tenant |
| ADR-P08 | Profils applicatifs versionnés et déclaratifs, extensions auditées | Gouvernance des contributions, compatibilité et provenance des profils |

Ne pas interpréter ce tableau comme une autorisation d'achat, d'hébergement public ou de changement de licence. Les décisions qui engagent des coûts, la diffusion réelle de données, l'abandon d'un profil obligatoire ou une rupture d'API utilisée sont soumises au mainteneur.

## 18. Définition de terminé et dossier de livraison

La V1 produit est terminée seulement lorsque :

- les exigences obligatoires et les scénarios bloquants ont une preuve vérifiable ;
- les cinq profils sont qualifiés au niveau A, les protocoles génériques documentés et la matrice de compatibilité publiée ;
- un utilisateur non technique peut installer, connecter, valider, publier et maintenir une API dans les conditions définies ;
- les risques documentaires critiques sont traités sur toutes surfaces et audités indépendamment ;
- les distributions installables et le parcours serveur ont été réellement exécutés, y compris migration et restauration ;
- la documentation décrit limites, prérequis, droits de diffusion, fraîcheur et comportements d'échec ;
- il n'existe pas de vulnérabilité critique/élevée non traitée affectant la promesse de sécurité ;
- le mainteneur valide les arbitrages, rapports de recette et changements de contrat.

Livrables : code source, installateurs et image OCI, checksums/SBOM, registre versionné et fiches compatibilité, OpenAPI, guides FR/EN, jeu de données de qualification et scripts reproductibles, rapports de tests/UX/performance/sécurité, ADR, CHANGELOG, guide de migration, procédure sauvegarde/restauration, SECURITY.md, liste des limitations et roadmap post-V1. Une suite de tests verte seule ne vaut pas recette.

## 19. Références de conception et sources

### Dépôt (état de référence consulté)

- [SPECS.md, spécification technique d'origine](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/SPECS.md)
- [AGENTS.md, règles du projet](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/AGENTS.md)
- [Plan de remédiation](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/docs/remediation-plan.md)
- [README](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/README.md) et [INSTALL.md](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/INSTALL.md)
- [BackendAdapter](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/app/adapters/base.py), [setup_service.py](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/app/admin_ui/setup_service.py) et [documentation des adaptateurs](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/docs/backends.md)
- [ADR-002 : séparation du compilateur documentaire](https://github.com/maribakulj/mini-GLAM-API/blob/claude/wonderful-newton-6o7759/docs/adr-002-compiler-separation.md)

### Protocoles et logiciels (documents de référence consultés)

- [Koha — Web services, OAI-PMH et SRU](https://koha-community.org/manual/latest/en/html/webservices.html)
- [PMB — connecteur exportant un entrepôt OAI](https://doc.sigb.net/pmb73/co/admin_connecteurs_out_3_v42.html)
- [Omeka S — API REST, ressources publiques et authentification](https://omeka.org/s/docs/developer/api/rest_api/)
- [AtoM — OAI Repository, version 2.10](https://www.accesstomemory.org/en/docs/2.10/user-manual/import-export/oai-pmh/)
- [CollectiveAccess — APIs Providence](https://docs.collectiveaccess.org/providence/developer/APIs) et [JSON API legacy](https://docs.collectiveaccess.org/providence/developer/APIs/web_service)
- [OAI-PMH 2.0 — spécification](https://www.openarchives.org/OAI/openarchivesprotocol.html) et [recommandations pour les dépôts](https://www.openarchives.org/OAI/2.0/guidelines-repository.htm)
- [SQLite — FTS5](https://www.sqlite.org/fts5.html)

Les références attestent l'existence des interfaces, non la compatibilité effective de Silene avec chaque configuration. Les exigences, objectifs chiffrés, schémas indicatifs et décisions d'architecture sont des propositions de conception de cette nouvelle V1. La qualification des versions, des règles de visibilité et des performances reste à réaliser.

---

## Annexe A. Instruction de lancement pour un agent de développement

Après approbation par le mainteneur, traiter ce document comme contrat de produit et non comme invitation à implémenter toutes les idées en parallèle. Commencer par un audit de conformité du dépôt : pour chaque exigence, état `satisfait`, `partiel`, `absent`, `non vérifié` ou `bloqué`, avec fichiers, tests, preuves réelles, dette, dépendances et risque. Ne pas marquer satisfait uniquement à partir d'un README ou d'un test mocké. Produire un plan par lots L0-L8, avec critères d'acceptation, décisions ouvertes, budget de complexité et PR distinctes. Avant d'ajouter un connecteur, stabiliser le contrat de visibilité et les capacités. Livrer d'abord une tranche verticale réelle, puis élargir. Travailler en autonomie sur les exigences non ambiguës ; regrouper les décisions structurantes, coûts et ruptures de contrat pour le mainteneur. Ne pas fusionner automatiquement les PR ni publier de vraies données. Toute dérogation doit être explicite. À la fin de chaque lot, exécuter les vérifications, consigner les preuves et limites et demander une revue indépendante ciblée. Le succès final est la recette produit, non le nombre de lignes ou de tests.
