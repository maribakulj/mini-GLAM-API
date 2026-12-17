# Exploiter Silene

Ce guide s'adresse à la personne qui fait vivre Silene. Les commandes
sont celles de `silene` ; chacune a aussi sa page dans la console. La
référence complète est dans [README, Operator CLI](../../../README.md#operator-cli)
et [INSTALL](../../../INSTALL.md) (en anglais).

## Où Silene garde ses données

Tout est sous `SILENE_HOME` (`/var/lib/silene` sur un serveur) : les
versions de la configuration, la base d'état (clés, tâches, usage), la
copie de vos notices (le magasin miroir), les sauvegardes et les
secrets. `SILENE_HOME` doit être sur un disque local : un partage réseau
est refusé. `silene print-paths` montre les chemins utilisés ;
`silene selfcheck` vérifie ce dont le magasin a besoin.

## Le tableau de bord

La console s'ouvre sur un tableau de bord en sept zones : publication,
source, collections, synchronisation, usage, sécurité et maintenance.
Chaque indicateur vaut *ok*, *conseil*, *incident* ou *inconnu*, avec la
date de sa mesure et l'action à mener. *ok* veut toujours dire qu'un
contrôle a eu lieu ; ce qui n'a pas été mesuré reste *inconnu*.

## La synchronisation

Avec une copie (Omeka S, OAI-PMH, SRU, fichiers), Silene lit la source
selon un calendrier et sert sa propre copie. Une synchronisation peut
être mise en pause, reprise ou annulée ; celle qu'un arrêt brutal a
coupée reprend à son dernier point de reprise. Silene revérifie sous
24 heures ce qui est encore public dans la source (sauf pour les
fichiers) : au-delà, il suspend
la publication plutôt que de servir une notice devenue peut-être privée.

## Versions de la configuration et retour arrière

Chaque changement de la configuration est une version numérotée. La page
*Historique*, ou `silene config revisions` et `silene config rollback N`,
reviennent à une version antérieure en écrivant une nouvelle version au
même contenu. Un retour arrière qui exposerait plus qu'aujourd'hui
demande une confirmation explicite. Voir
[INSTALL, révisions de configuration](../../../INSTALL.md#configuration-revisions-seed-and-rollback).

## Sauvegarde et restauration

- `silene backup create` (ou *Maintenance* dans la console) écrit une
  archive `.silene-backup`, service arrêté ou non, la copie de vos
  notices comprise sauf avec `--without-mirror`.
- `silene backup verify NOM` contrôle chaque fichier d'une archive.
- `silene backup restore NOM` la restaure, sur ce poste ou sur un poste
  neuf. Après une restauration, la publication reste suspendue jusqu'à
  ce que vous la repreniez : d'abord vérifier, ensuite republier.
- Silene ne supprime jamais une sauvegarde manuelle ; le tableau de bord
  prévient quand elles prennent trop de place.

Une sauvegarde ne contient aucun identifiant de votre source : ils sont
ressaisis après une restauration sur une autre installation.

## Mises à jour

Une mise à jour sauvegarde d'abord les données, puis les migre ; une
migration en échec restaure la sauvegarde. Sur un serveur,
`install.sh --upgrade` installe la nouvelle version à côté de l'ancienne
et peut y revenir. Voir
[INSTALL, mise à jour et retour arrière](../../../INSTALL.md#updating-and-rolling-back-decision-i-12).

## Publier sur un réseau

Sur un serveur, la page *Réseau* déclare l'adresse publique, le HTTPS et
le proxy inverse auquel vous faites confiance ; Silene refuse ensuite
toute autre adresse. Les exemples de proxy (Caddy, nginx, Apache,
Traefik) sont dans
[INSTALL, proxy inverse](../../../INSTALL.md#deploying-behind-a-reverse-proxy).

## Surveillance

- `/v1/livez` dit que le processus répond ; `/v1/readyz` qu'il peut
  servir.
- `/metrics` (Prometheus) exige la clé d'administration ou un jeton
  dédié.
- Les journaux sont une ligne JSON par requête, sans secret.
- Le journal d'usage, montré par la page *Usage*, est gardé 30 jours par
  défaut.

## Suspendre, dépublier et retirer

La suspension du tableau de bord arrête toutes les surfaces publiques
d'un coup, jusqu'à la reprise. La page *Retirer Silene* dépublie,
révoque toutes les clés partenaires, arrête les tâches, supprime la
copie (les notices supprimées répondent alors comme supprimées aux
agrégateurs) et exporte vos données. Voir
[INSTALL, retirer Silene](../../../INSTALL.md#removing-silene).

## Limites

- Un serveur, une configuration, une institution : pas de multi-tenant.
- La copie est un fichier SQLite : un seul processus Silene par
  `SILENE_HOME`.
- La pagination s'arrête à la profondeur du profil de sécurité
  (2 000 notices par défaut) ; l'OAI-PMH sert à tout moissonner.
- La performance est mesurée sur 250 000 notices synthétiques sur un
  runner de CI, pas sur le poste de référence : voir
  [docs/perf](../../perf/mirror-250k-2026-12.md).
- Disque : prévoyez sur le disque de `SILENE_HOME` trois fois la taille
  de la copie (une synchronisation complète construit la génération
  nouvelle à côté de l'active, et une sauvegarde en fait une copie de
  plus). Mesuré : 755 Mo pour 250 000 notices synthétiques.
- Après un redémarrage de la machine, les premières recherches lisent la
  copie sur le disque et peuvent prendre plusieurs secondes sur un grand
  catalogue ; la vitesse habituelle revient ensuite.
- En lecture directe d'un moteur de recherche, Silene lui envoie au plus
  `backend.max_concurrent_requests` recherches à la fois (5 par défaut,
  configuration experte), par processus Silene : avec plusieurs workers,
  la source en reçoit jusqu'à workers × cette valeur (`/admin/v1/status`
  l'affiche). Un appel qui ne trouve pas de place libre en une seconde
  répond `503 backend_saturated`. Après
  `backend.circuit_breaker.failure_threshold` échecs de suite (5),
  Silene cesse d'appeler la source pendant `open_seconds` (30 s), puis
  essaie une fois. Des recherches plus lentes que le délai ne l'arrêtent
  que si elles viennent d'au moins deux appelants : un appelant aux
  recherches coûteuses ne ralentit que lui-même. Chaque appelant public a
  au plus `rate_limit.public_max_inflight` requêtes en cours à la fois
  (2), par processus.
