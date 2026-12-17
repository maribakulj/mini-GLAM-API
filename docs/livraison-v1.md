# Dossier de livraison V1 (spec §18)

Ce dossier met en regard chaque condition de terminé et chaque livrable
du §18 de la [spécification V1](./specs/silene-v1.md) avec sa preuve, ou
avec ce qui manque. Il est écrit à la fin du lot L8 ([plan](./plan-v1.md),
L8-d), sur la branche `claude/v1-l8` partie de `main` (`dbb64b7`, lots
L0-bis à L7 fusionnés), et mis à jour après les sous-lots L8-k à L8-q
(décisions I-51 à I-61) et les deux revues de L8. Les runs CI cités ont été
vérifiés par l'API GitHub les 16 et 17 décembre 2026 (liste en fin de
dossier).

**Verdict : la V1 produit n'est pas terminée au sens du §18.** Sur les
huit conditions, une est remplie (C6), quatre le sont en partie, une
n'est pas prouvée (C7) et deux attendent des humains (C3, C8). Selon D-5 et l'acceptation de L5-k, les
livraisons restent des `1.0.0-rc.N` tant qu'un des cinq profils n'est
pas au niveau A. Les sous-lots L8-k à L8-q ont prouvé TST-10, TST-20
(pour nginx) et TST-24, et la ligne « Conformité » ; la revue de L8 a
reclassé TST-18 en partiel (redémarrage sous charge non couvert) : C1
reste partielle. La spécification V1 elle-même reste une proposition
que le mainteneur n'a pas validée (AGENTS.md). Une suite de tests verte
seule ne vaut pas recette (§18) : ce dossier ne la remplace pas.

## Conditions de terminé

| # | Condition du §18 | État | Preuves | Ce qui manque |
|---|---|---|---|---|
| C1 | les exigences obligatoires et les scénarios bloquants ont une preuve vérifiable | partiel | Tableau des scénarios ci-dessous ; CI `ci.yml` (runs 49920120902 sur `main`, 49975058546 sur L8 après la seconde revue, avec les jobs `tls-proxy` et `audit`) ; bilans L0-bis à L8 du [plan](./plan-v1.md) | TST-01 (installateur signé), TST-06 (panel), TST-12 (gros volumes adversariaux), TST-18 (redémarrage sous charge) ; voir le tableau |
| C2 | les cinq profils sont qualifiés au niveau A, les protocoles génériques documentés et la matrice de compatibilité publiée | partiel | Omeka S, Koha et AtoM en A ; OAI-PMH et SRU génériques en B ; matrice générée [docs/compatibility.md](./compatibility.md) vérifiée par `python -m app.connectors.registry --check` ; Qualification (run 49875516477) | CollectiveAccess en C (révision d'I-45, BLOQUÉ humain) ; PMB sans profil propre (générique B, TODO) |
| C3 | un utilisateur non technique peut installer, connecter, valider, publier et maintenir une API dans les conditions définies | BLOQUÉ (humain) | Parcours de l'assistant en FR et EN dans le navigateur (`tests/browser`, job `browser` de `ci.yml`) ; parcours Omeka S réel en navigateur (`qualification.yml`) | Panel d'au moins dix personnes (L8-e), lecteurs d'écran (L8-h) |
| C4 | les risques documentaires critiques sont traités sur toutes surfaces et audités indépendamment | partiel | Politique de publication et canaris sur toutes les surfaces (`tests/security/test_v1_l1_publication.py`, `tests/real_backend/test_publication_canary.py`, `tests/qualification/_surfaces.py`) ; revues internes indépendantes de chaque lot (bilans du plan) | Audit de sécurité externe (L8-g) |
| C5 | les distributions installables et le parcours serveur ont été réellement exécutés, y compris migration et restauration | partiel | Archive serveur installée hors ligne sur quatre systèmes, mise à jour, migration, restauration et retour arrière sous systemd réel (run 49875516918) ; MSI et `.pkg` installés sur runner vierge (run 49588879242) ; chaîne de release complète à blanc (run 49515413745) ; sauvegarde et restauration sur installation vierge (`tests/security/test_v1_l6c_backup.py`, `scripts/docker-e2e.sh`) | Aucune version publiée : premier tag, environnement `release`, signature Windows et macOS (BLOQUÉ humain, L7) |
| C6 | la documentation décrit limites, prérequis, droits de diffusion, fraîcheur et comportements d'échec | fait | Guides FR et EN [docs/guide/README.md](./guide/README.md) (L8-c) : limites et fraîcheur (`operations.md`), prérequis (`quickstart.md`), droits de diffusion (`privacy.md`), comportements d'échec (`troubleshooting.md`, `errors.md`) ; [INSTALL.md](../INSTALL.md), [README.md](../README.md) | Captures d'écran à jour (§14) : aucune dans les guides |
| C7 | il n'existe pas de vulnérabilité critique/élevée non traitée affectant la promesse de sécurité | non prouvé | Aucun constat critique ou élevé ouvert dans les revues des lots ; dépendances suivies par Dependabot (`.github/dependabot.yml`), verrouillées par empreinte (`requirements.txt`) et analysées à chaque PR, sur `main`, à chaque release et chaque nuit (`pip-audit --strict`, I-55) ; [SECURITY.md](../SECURITY.md) | Audit externe (L8-g). Les avis publiés sur les verrous sont corrigés et une analyse bloquante tourne en CI (`.github/workflows/audit.yml`, L8-k ; section « Vulnérabilités connues des dépendances ») |
| C8 | le mainteneur valide les arbitrages, rapports de recette et changements de contrat | BLOQUÉ (humain) | Décisions D-1 à D-9 et I-1 à I-61 consignées ([decisions-v1.md](./decisions-v1.md)) ; ce dossier | Validation de la spec V1, des décisions et des rapports par le mainteneur |

## Livrables

| Livrable du §18 | État | Où | Preuve |
|---|---|---|---|
| code source | livré | `app/`, [LICENSE](../LICENSE) (Apache-2.0, I-27) | CI run 49920120902 |
| installateurs et image OCI | construits et testés, jamais publiés | `.github/workflows/release.yml`, `.github/workflows/desktop-package.yml`, `.github/workflows/server-archive.yml`, `Dockerfile`, `packaging/` | Runs 49515413745, 49588879242, 49875516918 ; signature et publication BLOQUÉ (humain, L7) |
| checksums/SBOM | produits à blanc | `.github/workflows/release.yml` (`SHA256SUMS`, CycloneDX, provenance, cosign) | Run 49515413745 |
| registre versionné et fiches compatibilité | livré | `app/connectors/registry/profiles/`, [docs/compatibility.md](./compatibility.md), [guide FR/EN](./guide/en/compatibility.md) | `tests/security/test_v1_l2_registry.py` |
| OpenAPI | livré | `/v1/openapi.json` de chaque instance ; `tests/snapshots/openapi_paths.json` | `tests/contract/test_contract.py`, `tests/contract/test_openapi_validator.py` (validateur indépendant, I-57) |
| guides FR/EN | livré | [docs/guide/](./guide/README.md) | `tests/security/test_v1_l8c_docs.py` |
| jeu de données de qualification et scripts reproductibles | livré | `scripts/qualification/make_dataset.py` (`silene-synthetic-v1`, graine 20261214, CC0), `scripts/qualification/`, `.github/workflows/qualification.yml` | Run 49875516477 (8 jobs) |
| rapports de tests/UX/performance/sécurité | partiel | Tests : runs CI ; performance : [docs/perf/mirror-250k-2026-12.md](./perf/mirror-250k-2026-12.md) et artefacts de `.github/workflows/perf.yml` ; sécurité : revues internes (bilans du [plan](./plan-v1.md)) | UX : BLOQUÉ (L8-e) ; sécurité indépendante : BLOQUÉ (L8-g) ; performance sur le poste de référence : BLOQUÉ (L8-i) |
| ADR | livré | [docs/adr-001-async-io-strategy.md](./adr-001-async-io-strategy.md), [docs/adr-002-compiler-separation.md](./adr-002-compiler-separation.md), [docs/decisions-phase2.md](./decisions-phase2.md), [docs/decisions-v1.md](./decisions-v1.md) | — |
| CHANGELOG | livré | [CHANGELOG.md](../CHANGELOG.md) | — |
| guide de migration | livré | [INSTALL.md](../INSTALL.md) (mise à jour et retour arrière, I-12), [CHANGELOG.md](../CHANGELOG.md) (variables et fichiers renommés), guides `operations.md` | `tests/security/test_v1_l7b_update.py` |
| procédure sauvegarde/restauration | livré | [README.md](../README.md) (commandes `silene backup`), [INSTALL.md](../INSTALL.md), [guide d'exploitation](./guide/fr/operations.md) | `tests/security/test_v1_l6c_backup.py`, `scripts/docker-e2e.sh` |
| SECURITY.md | livré | [SECURITY.md](../SECURITY.md) | — |
| liste des limitations et roadmap post-V1 | livré | [app/TODO.md](../app/TODO.md), [README.md](../README.md) (*Scope & roadmap*), [guide d'exploitation, limites](./guide/fr/operations.md) | — |

## Scénarios bloquants (§15.3)

| ID | État | Preuve |
|---|---|---|
| TST-01 | partiel | MSI et `.pkg` non signés installés sur runner vierge sans Python, `selfcheck`, assistant (run 49588879242) ; installateur signé BLOQUÉ (humain, L7) |
| TST-02 | fait (abstention justifiée pour PMB) | Détection des applications réelles en CI (`tests/qualification/`, run 49875516477) ; corpus négatif `tests/security/test_v1_l5k_detection_corpus.py` |
| TST-03 | fait | Mode générique explicite, sans attribution (`tests/security/test_v1_l5a_sru.py`, `tests/qualification/oai_generic/`) |
| TST-04 | fait | Publication bloquée et fiche d'assistance (`tests/security/test_v1_l6f_wizard.py`) |
| TST-05 | fait (ES, OS, Solr) | `tests/real_backend/test_real_backend.py`, `tests/integration/test_uvicorn_heritage_ids.py` |
| TST-06 | BLOQUÉ (humain) | Panel d'utilisateurs naïfs (L8-e) |
| TST-07 | fait | Canaris sur toutes les surfaces : `tests/real_backend/test_publication_canary.py`, `tests/qualification/_surfaces.py` |
| TST-08 | fait | `tests/real_backend/test_publication_canary.py`, `tests/qualification/omeka_s/test_qualification_omeka_s.py` |
| TST-09 | fait | `tests/security/test_sprint8_features.py`, `tests/security/test_v1_l6g_retrait.py` |
| TST-10 | fait | Redirections jamais suivies (`tests/security/test_v1_l2_detection.py`), secrets liés à l'origine (`tests/security/test_audit_2026_12_phase2.py`) ; garde de destination de chaque client de source (L8-m, I-58) : métadonnées de nuage, lien local et formes IPv4 dans IPv6 refusées, DNS rebinding public puis interne refusé, certificat auto-signé refusé avant tout en-tête `Authorization`, diagnostic sans secret (`tests/security/test_v1_l8m_egress.py`) ; périmètre déclaré, plus appris (L8-p, I-60) : garde sans état, nom qualifié public sauf confirmation `address_scope: internal`, question posée une fois avant tout envoi par l'assistant technique, l'assistant et la console, confirmation depuis le tableau de bord (`tests/security/test_v1_l8p_perimeter.py`, `tests/browser/test_l8p_perimeter.py`) ; seconde revue de L8 : IPv4 portée par NAT64, 6to4 et Teredo classée, `100.100.100.200` et `192.0.0.0/24` refusées, analyse statique des sorties à neuf fonctions, garde prouvée installée, résolution et adresses sous un seul délai (`tests/security/test_v1_l8_second_review.py`). CA privée à côté du magasin système (SEC-10) non configurable |
| TST-11 | fait | `tests/real_backend/test_fuzz.py`, `tests/security/test_v1_l2s_fuzz.py`, uvicorn réel (`tests/integration/test_uvicorn_heritage_ids.py`) |
| TST-12 | partiel | XML lu par `defusedxml` : entités en cascade et externes refusées (`tests/security/test_v1_l5_review.py`) ; pas de banc de gros volumes adversariaux |
| TST-13 | fait (direct) | `tests/real_backend/test_real_backend.py` (ETag et revalidation) |
| TST-14 | fait | Jetons OAI falsifiés et expirés : `tests/security/test_audit_2026_12_phase2.py`, `tests/security/test_v1_l3_reads.py` ; XSD officiels |
| TST-15 | fait | `tests/real_backend/test_fuzz.py`, `tests/security/test_v1_l3_reads.py` |
| TST-16 | fait | `tests/security/test_v1_l3_sync.py`, qualification Omeka S, AtoM, CollectiveAccess |
| TST-17 | fait | Processus tué à chaque étape : `tests/security/test_v1_l6b_revisions.py` |
| TST-18 | partiel | Quotas, source lente et surcharge sur uvicorn réel : `tests/security/test_v1_l8b_load.py` (L8-b) ; plafond de concurrence vers la source, disjoncteur et délai global (`tests/security/test_v1_l8l_source_load.py`, L8-l, I-53) ; phase de surcharge de `.github/workflows/perf.yml` (run 49932044625 : 950 servies, 1 950 refus 429 avec `Retry-After`, 0 réponse inattendue). Redémarrage sous charge non couvert |
| TST-19 | fait (à blanc) | `tests/security/test_v1_l7b_update.py`, `tests/security/test_v1_l7c_release.py` ; TST-19 strict à la deuxième release (I-23) |
| TST-20 | fait (nginx) | Assistant réseau, `Host`, HSTS, proxy de confiance : `tests/security/test_v1_l7b_network.py` ; TLS réel derrière le gabarit nginx généré, CA jetable, uvicorn réel : liens et `Location` sur l'adresse publique, HSTS en HTTPS seulement, console hors de l'adresse publique, cookie `Secure`, readiness suivant la publication, client sans la CA refusé (`tests/integration/test_tls_reverse_proxy.py`, job `tls-proxy`, run 49975058546 ; L8-n, I-59 ; seconde revue F7 : nginx passe `Host $http_host`, sa redirection HTTP nomme l'origine déclarée, seule la redirection de barre oblique est déplacée, vérifié sur un port non standard). Gabarits Caddy et Apache non exécutés |
| TST-21 | fait | `tests/real_backend/test_publication_canary.py`, `tests/qualification/_surfaces.py` |
| TST-22 | fait | `tests/security/test_v1_l6g_retrait.py`, run 49875516918 |
| TST-23 | fait | Installation sans réseau : `tests/security/test_v1_l7a_server_archive.py`, run 49875516918 |
| TST-24 | fait | `tests/contract/test_contract.py`, instantané `tests/snapshots/openapi_paths.json` ; document et réponses réelles validés par `openapi-spec-validator` en mode direct et miroir (`tests/contract/test_openapi_validator.py`, L8-o, I-57 ; Python 3.11 et plus) |

## Indicateurs de recette (§15.1)

| Indicateur | État | Mesure ou preuve |
|---|---|---|
| Installation locale | BLOQUÉ (humain) | Chronométrage sur le poste de référence (L8-e, L8-i) |
| Première API | BLOQUÉ (humain) | Idem ; parcours complet automatisé en navigateur jusqu'à un appel public (L6-f) |
| Commandes / YAML | partiel | Aucune commande ni YAML dans l'assistant simple (test statique des mots, L6-e) ; observation humaine BLOQUÉ (L8-e) |
| Logiciels | partiel | 3 profils sur 5 en A (voir C2) |
| Adaptateurs | fait | Elasticsearch 7.17 et 8.15, OpenSearch 1.3 et 2.19, Solr 9.11 et 10.1, SQLite FTS5, OAI-PMH, SRU (Zebra), REST Omeka S en CI réelle |
| Détection | partiel | Corpus négatif sans faux positif (`tests/security/test_v1_l5k_detection_corpus.py`) ; le taux de 95 % sur des variantes réelles n'est mesuré que sur le jeu synthétique (L8-f) |
| Mapping | partiel | Auto-mapping par profil (L4-c) ; taux sur des corpus réels BLOQUÉ (L8-f) |
| Visibilité | fait | 0 canari exposé sur toutes les surfaces en qualification réelle (run 49875516477) |
| UX | BLOQUÉ (humain) | Panel (L8-e) |
| Performance | fait sur runner | Porte de PR appliquée par `--enforce` (50 000 notices, 2 min à 5 req/s, échelle réduite), après la seconde revue (F5 : 300 requêtes à chaud par type au moins, 5 req/s au moins) : run 49975058548 sur `b27b6c2`, dernier commit avant cette mise à jour du dossier (qui ne touche que la documentation) : 300 requêtes à chaud par type, p95 26,4 ms (simple) et 71,6 ms (facettes), 0 erreur, mémoire de pointe 115 908 Kio, magasin 151 Mo, surcharge 950 servies, 322 refus 429 avec `Retry-After`, 0 réponse inattendue, verdict rempli ; même verdict sur `58880fd`, dernier changement de code (run 49972511108). Mesure de nuit antérieure à `--enforce` (revue F5 : rapportée, pas jugée) : 250 000 notices, 10 min à 5 req/s sur runner GitHub (run 49810860971) : p95 à chaud 97,7 ms (simple) et 309,6 ms (facettes), 0 erreur, mémoire de pointe 239 200 Kio, magasin 755 Mo. À froid, cache système vidé, les 50 premières requêtes ont un p95 de 9,9 s (simple) et 20,6 s (facettes) : chiffres sous-estimés, mesurés avant la correction de l'omission coordonnée (revue F2 : la latence partait du début de l'envoi, pas de l'échéance), à remesurer par le job de nuit ; pas de cible à froid (décision I-56). Le job de nuit applique `--enforce` depuis L8-a, sans run sur `main` depuis ; budgets mémoire et disque dérivés, à valider (I-52) ; poste de référence BLOQUÉ (L8-i) |
| Charge source | fait | Plafond de concurrence configurable vers la source (`backend.max_concurrent_requests`), disjoncteur et délai global, prouvés sur uvicorn réel (`tests/security/test_v1_l8l_source_load.py`, L8-l, I-53) ; part de chaque appelant public (`rate_limit.public_max_inflight`, 429 `concurrency_exceeded`), délais dépassés d'un seul sujet sans effet sur le disjoncteur, opérateurs coûteux retirés d'ES et OS (`tests/security/test_v1_l8q_fair_share.py`, L8-q, I-61 ; trois sujets ou plus remplissent encore le plafond : pare-feu applicatif, hors V1) ; quotas, source lente et surcharge (`tests/security/test_v1_l8b_load.py`) ; dégradation contrôlée sur runner (run 49932044625 : 950 servies, 1 950 refus 429 avec `Retry-After`, 0 réponse inattendue). Le redémarrage sous charge (TST-18) n'est pas couvert |
| Reprise | fait | Redémarrage, synchronisation interrompue, panne de source, mise à jour et restauration : TST-16, TST-17, TST-19, `scripts/docker-e2e.sh` |
| Conformité | fait | XSD OAI officiels et moissonneur indépendant en qualification ; matrice de capacités (CON-06) ; OpenAPI et réponses réelles validés par un validateur indépendant (`tests/contract/test_openapi_validator.py`, I-57) |

## Vulnérabilités connues des dépendances

`pip-audit 2.9.0 -r requirements.txt`, lancé le 16 décembre 2026 sur le
verrou de `main`, signalait neuf avis publiés sur quatre paquets, et le
verrou de développement 55 de plus sur `virtualenv` et `filelock`, que
seul `pre-commit` amenait. L8-k (décision I-54) monte les quatre paquets
aux plus petites versions corrigées et sort `pre-commit` du verrou de
développement (extra `hooks`, non verrouillé) ; `pip-audit 2.10.1
--strict` ne signale plus aucun avis sur `requirements.txt` ni sur
`requirements-dev.txt`.

| Paquet | Version verrouillée avant | Avis | Version verrouillée (L8-k) |
|---|---|---|---|
| starlette | 1.0.0 | CVE-2026-48710 (en-tête Host), CVE-2026-54282 (chemin de `request.url`), CVE-2026-54283 (limites de `request.form()`), CVE-2026-48817, CVE-2026-48818 | 1.3.1 |
| anyio | 4.13.0 | CVE-2026-63374, CVE-2026-64847 | 4.14.2 |
| idna | 3.13 | CVE-2026-45409 | 3.15 |
| certifi | 2026.4.22 | GHSA-6q48-6c7w-9gw2 (racine emSign ECC G3) | 2026.10.18 |
| filelock (développement) | 3.29.0 | 36 avis | 4.3.0, Python 3.11 et plus, amené par `pip-audit` |
| virtualenv (développement) | 21.2.4 | 19 avis | retiré du verrou avec `pre-commit` |

Depuis L8-k (décision I-55), `.github/workflows/audit.yml` lance
`pip-audit --strict` sur les deux verrous, bloquant, sans filtre de
gravité : appelé par `ci.yml`, il garde chaque pull request, `main` et,
par `release.yml`, chaque release ; il tourne aussi chaque nuit. Une
exception ne passe que par `--ignore-vuln` cité par une décision
(`tests/security/test_v1_l8k_audit.py`). C7 reste « non prouvé » tant
que l'audit externe (L8-g) manque.

## Ce qui reste bloqué sur un humain

Détail dans le [plan](./plan-v1.md) (L8-e à L8-i) et dans la table « Ce
qui reste bloqué sur un humain » de [decisions-v1.md](./decisions-v1.md) :

- **L8-e** panel d'au moins dix utilisateurs, chronométrages et
  observation (TST-06, UX, installation, première API) ;
- **L8-f** corpus réels par profil, issus d'institutions ;
- **L8-g** audit de sécurité indépendant ;
- **L8-h** tests avec lecteur d'écran (NVDA, VoiceOver) ;
- **L8-i** mesures sur le poste de référence et validation des cibles ;
- **L7** premier tag, environnement `release`, signature Windows et
  macOS, paquet GHCR public ;
- **L5-i** révision d'I-45 (CollectiveAccess) ; instance ou export PMB
  pour un profil propre ;
- validation de la spec V1 et des décisions par le mainteneur.

## Runs CI cités

Vérifiés par `gh api repos/maribakulj/mini-GLAM-API/actions/runs/<id>`
les 16 et 17 décembre 2026 ; chacun est conclu `success`.

| Run | Workflow | Événement | Commit | Jobs |
|---|---|---|---|---|
| 49920120902 | CI | push sur `main` | `dbb64b7` | 14 réussis |
| 49875516477 | Qualification | pull request L5 | `f9372d0` | 8 réussis |
| 49875516918 | Server archive | pull request L5 | `f9372d0` | 12 réussis |
| 49588879242 | Desktop packaging | pull request L6 | `3c410a6` | 2 réussis |
| 49515413745 | Release (à blanc) | pull request L7 | `93c5748` | 35 réussis, 6 sautés par construction (signature et publication) |
| 49810860971 | Performance (nuit, 250 000 notices, antérieur à `--enforce`) | planifié sur `main` | `50c4e6d` | 1 réussi |
| 49932044625 | Performance (porte de PR, 50 000 notices, surcharge) | pull request L8 | `9e0fda5` | 1 réussi, 1 sauté (nuit) |
| 49945442042 | Performance (porte de PR, `--enforce`) | pull request L8 | `afb922b` | 1 réussi, 1 sauté (nuit) |
| 49945442181 | CI (dont `tls-proxy`, `audit`, Python 3.10 à 3.13) | pull request L8 | `afb922b` | 16 réussis |
| 49972511108 | Performance (porte de PR, `--enforce`, après la seconde revue) | pull request L8 | `58880fd` | 1 réussi, 1 sauté (nuit) |
| 49975058548 | Performance (porte de PR, `--enforce`, après la seconde revue) | pull request L8 | `b27b6c2` | 1 réussi, 1 sauté (nuit) |
| 49975058546 | CI (dont `tls-proxy`, `audit`, Solr 9.11 et 10.1, Python 3.10 à 3.13), après la seconde revue | pull request L8 | `b27b6c2` | 16 réussis |
| 49975058521 | Qualification (huit applications réelles), après la seconde revue | pull request L8 | `b27b6c2` | 8 réussis |
