"""The dashboard's words, English and French (lot L6-d).

Merged into the console's catalogue by :mod:`app.i18n` (``t()``). Keys:

* ``dashboard.zone.<zone>`` and ``dashboard.ind.<indicator>``: titles;
* ``dashboard.level.<level>``: ok, advice, incident, unknown, said in
  words as well as shown by colour;
* ``dashboard.msg.<indicator>.<state>``: what was measured, with the
  action to take when there is one; ``{field}`` from the indicator's value;
* ``dashboard.action.<action>``: the link to where it is done.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "dashboard.title": "Dashboard",
    "dashboard.lead": (
        "Each line says what was measured and when. Green only follows a check that ran; "
        "what was not measured is said to be unknown."
    ),
    "dashboard.summary": "Overview",
    "dashboard.generated": "Measured on {date}.",
    "dashboard.unknown": "unknown",
    "dashboard.none": "none",
    "dashboard.yes": "yes",
    "dashboard.no": "no",
    "dashboard.measured.at": "Measured on {date}",
    "dashboard.measured.never": "Never measured",
    "dashboard.level.ok": "OK",
    "dashboard.level.conseil": "Advice",
    "dashboard.level.incident": "Incident",
    "dashboard.level.inconnu": "Unknown",
    "dashboard.zone.publication": "Publication",
    "dashboard.zone.source": "Source",
    "dashboard.zone.collections": "Collections",
    "dashboard.zone.sync": "Synchronisation",
    "dashboard.zone.usage": "Usage",
    "dashboard.zone.security": "Security",
    "dashboard.zone.maintenance": "Maintenance",
    "dashboard.status.unpublished": "not published",
    "dashboard.status.private": "private",
    "dashboard.status.partners": "partners",
    "dashboard.status.public": "public",
    "dashboard.status.suspended": "suspended",
    # Indicator titles
    "dashboard.ind.publication.status": "State of the publication",
    "dashboard.ind.source.connection": "Connection to the source",
    "dashboard.ind.source.level": "Support level",
    "dashboard.ind.source.schema": "Schema alert",
    "dashboard.ind.source.credentials": "Source credentials",
    "dashboard.ind.collections.published": "Published records",
    "dashboard.ind.collections.exclusions": "Records set aside",
    "dashboard.ind.collections.revision": "Revision in force",
    "dashboard.ind.sync.mode": "Mode",
    "dashboard.ind.sync.last_success": "Last successful synchronisation",
    "dashboard.ind.sync.delay": "Delay",
    "dashboard.ind.sync.progress": "In progress",
    "dashboard.ind.sync.errors": "Errors",
    "dashboard.ind.usage.requests": "Public requests",
    "dashboard.ind.usage.errors": "Refusals and errors",
    "dashboard.ind.usage.latency": "Response time",
    "dashboard.ind.usage.keys": "Active keys",
    "dashboard.ind.security.https": "HTTPS",
    "dashboard.ind.security.access": "Access mode",
    "dashboard.ind.security.policy": "Publication policy",
    "dashboard.ind.security.visibility": "Freshness of visibility",
    "dashboard.ind.security.expiry": "Expiry of secrets and certificates",
    "dashboard.ind.security.level_c": "Level C acknowledgement",
    "dashboard.ind.maintenance.version": "Version",
    "dashboard.ind.maintenance.update": "Updates",
    "dashboard.ind.maintenance.backup": "Last backup",
    "dashboard.ind.backups.manual_count": "Manual backups",
    "dashboard.ind.backups.free_space": "Free disk space",
    "dashboard.ind.backups.pre_migration_space": "Room for the backup before an update",
    "dashboard.ind.restore.abandoned": "Abandoned restore",
    "dashboard.ind.restore.pending": "Prepared restore",
    "dashboard.ind.maintenance.diagnostic": "Diagnostic",
    # Publication
    "dashboard.msg.publication.status.not_published": (
        "Nothing is published. Run the setup to choose what to publish."
    ),
    "dashboard.msg.publication.status.suspended_by_silene": (
        'Suspended by Silene: {reason}. Every public surface answers "unavailable". '
        "Fix the cause, then resume."
    ),
    "dashboard.msg.publication.status.suspended": (
        'Suspended: every public surface answers "unavailable" until you resume it '
        "({resume_status})."
    ),
    "dashboard.msg.publication.status.error_store": (
        "Published ({status}), but the records Silene keeps cannot be served now: see the "
        "synchronisation."
    ),
    "dashboard.msg.publication.status.error_source": (
        "Published ({status}), but the source does not answer: the public API answers "
        '"unavailable". Check that the source is running and reachable.'
    ),
    "dashboard.msg.publication.status.external_verified": (
        "Published ({status}) at {public_base_url}, checked from this server."
    ),
    "dashboard.msg.publication.status.local_unverified": (
        "Published ({status}) and ready locally; the external publication at "
        "{public_base_url} is not validated. Run the network check."
    ),
    "dashboard.msg.publication.status.local": (
        "Published ({status}) on this machine; no public address is declared."
    ),
    # Source
    "dashboard.msg.source.connection.answering": "The source ({interface}) answers a search.",
    "dashboard.msg.source.connection.not_checked": "The source was not checked.",
    "dashboard.msg.source.connection.not_answering": (
        "The source ({interface}) does not answer a search; it last did on {last_success}. "
        "Check that it is running and reachable, and its settings."
    ),
    "dashboard.msg.source.connection.never_answered": (
        "The source ({interface}) does not answer a search, and has not since Silene "
        "started. Check that it is running and reachable, and its settings."
    ),
    "dashboard.msg.source.connection.internal_not_confirmed": (
        "The source's name ({interface}) leads to the institution's internal network, which "
        "nobody confirmed: Silene does not connect to it. If it is your server, confirm it "
        "below; otherwise correct its address."
    ),
    "dashboard.msg.source.connection.store_unreadable": ("Silene's own store could not be read."),
    "dashboard.msg.source.connection.no_source": "No source is declared yet.",
    "dashboard.msg.source.connection.last_failed": (
        "The last collection from a source failed ({interface}); last success: "
        "{last_success}. See the imports."
    ),
    "dashboard.msg.source.connection.never": (
        "No collection from the source ({interface}) has succeeded yet."
    ),
    "dashboard.msg.source.connection.last_success": (
        "Last successful collection from the source ({interface}): {last_success}."
    ),
    "dashboard.msg.source.level.not_checked": (
        "Not checked since Silene started: check the source now."
    ),
    "dashboard.msg.source.level.not_checked_mirror": (
        "Measured when a source is declared; not measured since Silene started."
    ),
    "dashboard.msg.source.level.level_a": "Level A, certified: {product} {version}.",
    "dashboard.msg.source.level.level_b": (
        "Level B, compatible under conditions: {product} {version}. Validate the mapping "
        "and the visibility rule before publishing. {reasons}"
    ),
    "dashboard.msg.source.level.level_c_acknowledged": (
        "Level C, experimental: {product} {version}, published under the acknowledgement "
        "shown in Security. {reasons}"
    ),
    "dashboard.msg.source.level.level_c": (
        "Level C, experimental: {product} {version}. Publication is refused unless an "
        "expert acknowledges it, in Security. {reasons}"
    ),
    "dashboard.msg.source.level.level_d": ("Level D, not publishable: {reasons}."),
    "dashboard.msg.source.schema.not_checked": (
        "Not checked since Silene started: a check of the source compares its fields and "
        "capabilities with what Silene relies on."
    ),
    "dashboard.msg.source.schema.alert": (
        "The source no longer serves what Silene relies on: {alerts}. Validate the mapping again."
    ),
    "dashboard.msg.source.schema.none": (
        "The fields and capabilities Silene relies on are served by the source."
    ),
    "dashboard.msg.source.credentials.missing": (
        "The source's credentials are not on this installation (a backup never holds "
        "them): enter them again."
    ),
    "dashboard.msg.source.credentials.not_needed": "The source needs no credentials.",
    "dashboard.msg.source.credentials.present": "The source's credentials are in place.",
    # Collections
    "dashboard.msg.collections.published.direct": (
        "Read live from the source: Silene does not count its records. Collections: "
        "{collections}; estimated total: {estimated}."
    ),
    "dashboard.msg.collections.published.store_unreadable": (
        "Silene's own store could not be read: the number of records is unknown."
    ),
    "dashboard.msg.collections.published.nothing": (
        "Nothing is synchronised yet: run a synchronisation. Collections: {collections}."
    ),
    "dashboard.msg.collections.published.counted": (
        "{records} records published from {sources} source(s); estimated total at the "
        "source: {estimated}. Collections: {collections}."
    ),
    "dashboard.msg.collections.exclusions.direct": (
        "Read live from the source: no synchronisation measures what is set aside."
    ),
    "dashboard.msg.collections.exclusions.store_unreadable": (
        "Silene's own store could not be read."
    ),
    "dashboard.msg.collections.exclusions.not_measured": (
        "Not measured: no synchronisation has succeeded yet."
    ),
    "dashboard.msg.collections.exclusions.invalid": (
        "Last synchronisations: {read} read, {excluded} outside the publication scope, "
        "{invalid} rejected as invalid. See the imports for the rejected records."
    ),
    "dashboard.msg.collections.exclusions.measured": (
        "Last synchronisations: {read} read, {excluded} outside the publication scope."
    ),
    "dashboard.msg.collections.revision.unreadable": (
        "The active configuration revision could not be read."
    ),
    "dashboard.msg.collections.revision.seed_changed": (
        "Configuration revision {config_revision} ({created_at}), publication revision "
        "{publication_revision}. The declared configuration file changed since it was "
        "last imported; it is not applied: see the history."
    ),
    "dashboard.msg.collections.revision.active": (
        "Configuration revision {config_revision} ({created_at}), publication revision "
        "{publication_revision}."
    ),
    # Synchronisation
    "dashboard.msg.sync.mode.direct": (
        "Direct: the source is read at every request; there is nothing to synchronise."
    ),
    "dashboard.msg.sync.mode.mirror": "Mirror: Silene serves its own copy of the source.",
    "dashboard.msg.sync.last_success.store_unreadable": "Silene's own store could not be read.",
    "dashboard.msg.sync.last_success.no_source": "No source is declared yet.",
    "dashboard.msg.sync.last_success.never": (
        "{never} source(s) never synchronised successfully. Run a synchronisation."
    ),
    "dashboard.msg.sync.last_success.resync_required": (
        "The publication changed since the last synchronisation: synchronise the source "
        "again (last success: {last_success})."
    ),
    "dashboard.msg.sync.last_success.reupload_required": (
        "The publication changed since the file was loaded: load the file again (last "
        "success: {last_success})."
    ),
    "dashboard.msg.sync.last_success.done": "Last success: {last_success}.",
    "dashboard.msg.sync.delay.store_unreadable": "Silene's own store could not be read.",
    "dashboard.msg.sync.delay.not_harvested": (
        "No harvested source: files are checked when they are loaded."
    ),
    "dashboard.msg.sync.delay.never": (
        "A harvested source was never synchronised: the delay is unknown."
    ),
    "dashboard.msg.sync.delay.late": (
        "The oldest synchronisation is {age_hours} h old, beyond the {limit_hours} h "
        "allowed: run a full synchronisation."
    ),
    "dashboard.msg.sync.delay.due": (
        "The oldest synchronisation is {age_hours} h old, near the {limit_hours} h "
        "allowed: a full synchronisation is due."
    ),
    "dashboard.msg.sync.delay.on_time": (
        "The oldest synchronisation is {age_hours} h old ({limit_hours} h allowed)."
    ),
    "dashboard.msg.sync.progress.store_unreadable": "Silene's own store could not be read.",
    "dashboard.msg.sync.progress.idle": "No synchronisation is running.",
    "dashboard.msg.sync.progress.paused": (
        "{count} synchronisation(s) under way, one paused: resume or cancel it."
    ),
    "dashboard.msg.sync.progress.ready": (
        "{count} synchronisation(s) under way, one finished and waiting to be activated."
    ),
    "dashboard.msg.sync.progress.running": "{count} synchronisation(s) under way.",
    "dashboard.msg.sync.errors.store_unreadable": "Silene's own store could not be read.",
    "dashboard.msg.sync.errors.never": "No synchronisation has finished yet.",
    "dashboard.msg.sync.errors.failed": (
        "The last synchronisation of {count} source(s) failed: see the imports."
    ),
    "dashboard.msg.sync.errors.partial": (
        "The last synchronisation of {count} source(s) rejected some records."
    ),
    "dashboard.msg.sync.errors.none": "The last synchronisations ended without error.",
    # Usage
    "dashboard.msg.usage.requests.unreadable": "The activity log could not be read.",
    "dashboard.msg.usage.requests.counted": (
        "{day} in the last 24 hours, {week} in the last 7 days."
    ),
    "dashboard.msg.usage.errors.unreadable": "The activity log could not be read.",
    "dashboard.msg.usage.errors.no_traffic": "No public request in the last 24 hours.",
    "dashboard.msg.usage.errors.server_errors": (
        "{day_5xx} server errors (5xx) out of {day_total} requests in 24 hours; "
        "{day_429} refused for quota (429). See the activity."
    ),
    "dashboard.msg.usage.errors.some_server_errors": (
        "{day_5xx} server error(s) (5xx) out of {day_total} requests in 24 hours; "
        "{day_429} refused for quota (429)."
    ),
    "dashboard.msg.usage.errors.rate_limited": (
        "{day_429} request(s) refused for quota (429) in 24 hours; no server error. A "
        "partner may need a larger quota."
    ),
    "dashboard.msg.usage.errors.none": (
        "No server error (5xx) and no quota refusal (429) in 24 hours."
    ),
    "dashboard.msg.usage.latency.unreadable": "The activity log could not be read.",
    "dashboard.msg.usage.latency.no_traffic": "No public request in 24 hours to measure.",
    "dashboard.msg.usage.latency.measured": (
        "Over 24 hours: half the requests answered within {p50_ms} ms, 95% within {p95_ms} ms."
    ),
    "dashboard.msg.usage.keys.unreadable": "The keys could not be read.",
    "dashboard.msg.usage.keys.counted": "{partner} partner key(s), {admin} admin key(s).",
    # Security
    "dashboard.msg.security.https.not_declared": (
        "No public address is declared: HTTPS is not checked."
    ),
    "dashboard.msg.security.https.plain_http": (
        "The public address {public_base_url} is not HTTPS: keys and data travel in clear."
    ),
    "dashboard.msg.security.https.not_checked": (
        "HTTPS is declared ({public_base_url}) but was not checked: run the network check."
    ),
    "dashboard.msg.security.https.verified": (
        "HTTPS declared and checked from this server: {public_base_url}."
    ),
    "dashboard.msg.security.https.tls_failed": (
        "The certificate of {public_base_url} was refused: renew or fix it."
    ),
    "dashboard.msg.security.https.not_verified": (
        "HTTPS is declared ({public_base_url}) but the last network check failed."
    ),
    "dashboard.msg.security.access.unpublished": "Nothing is served.",
    "dashboard.msg.security.access.private": "Private: an API key is needed for every request.",
    "dashboard.msg.security.access.partners": "Partners: only partner keys are served.",
    "dashboard.msg.security.access.public": ("Public: anyone may use {anonymous} without a key."),
    "dashboard.msg.security.access.suspended": ("Suspended; access when resumed: {resume_status}."),
    "dashboard.msg.security.policy.undeclared": (
        "No visibility rule is declared: nothing can be published until one is."
    ),
    "dashboard.msg.security.policy.store_unreadable": "Silene's own store could not be read.",
    "dashboard.msg.security.policy.nothing": (
        "Applied at each synchronisation; nothing is synchronised yet."
    ),
    "dashboard.msg.security.policy.outdated": (
        "Part of what is kept was selected under an earlier policy: it is being rebuilt "
        "or waits for a synchronisation, and is not served meanwhile."
    ),
    "dashboard.msg.security.policy.applied": (
        "Everything kept was selected under the policy in force."
    ),
    "dashboard.msg.security.policy.not_checked": (
        "Not checked since Silene started: check the source now."
    ),
    "dashboard.msg.security.policy.validated": ("The visibility rule was checked on the source."),
    "dashboard.msg.security.policy.proof_failed": (
        "The visibility rule cannot be applied on the source: nothing is published."
    ),
    "dashboard.msg.security.visibility.live": ("Read live: the source decides at every request."),
    "dashboard.msg.security.visibility.live_unchecked": (
        "Read live, but the source did not answer: unknown."
    ),
    "dashboard.msg.security.visibility.store_unreadable": ("Silene's own store could not be read."),
    "dashboard.msg.security.visibility.nothing": "Nothing is synchronised yet.",
    "dashboard.msg.security.visibility.not_harvested": (
        "Files only: their visibility is checked when they are loaded."
    ),
    "dashboard.msg.security.visibility.expired": (
        "The visibility was last checked on {checked_at}, more than {limit_hours} h ago: "
        "the publication is suspended until a full synchronisation."
    ),
    "dashboard.msg.security.visibility.due": (
        "Visibility checked on {checked_at}; it expires on {deadline}: a full "
        "synchronisation is due."
    ),
    "dashboard.msg.security.visibility.fresh": (
        "Visibility checked on {checked_at}; next deadline {deadline}."
    ),
    "dashboard.msg.security.expiry.not_measured": (
        "Not measured: Silene does not read the expiry of the source's secrets or of the "
        "certificates."
    ),
    "dashboard.msg.security.level_c.renew": (
        "The acknowledgement of {acknowledged_at} covers another source or other reasons: "
        "check the source and acknowledge again."
    ),
    "dashboard.msg.security.level_c.acknowledged": (
        "Level C acknowledged on {acknowledged_at}: {reason}"
    ),
    "dashboard.msg.security.level_c.required": (
        "The source is level C: it is published only with an expert acknowledgement of "
        "these reasons: {reasons}."
    ),
    # Maintenance
    "dashboard.msg.maintenance.version.installed": "Silene {version}.",
    "dashboard.msg.maintenance.update.disabled": (
        "Update check disabled: Silene does not contact GitHub, so whether a newer "
        "version exists is unknown."
    ),
    "dashboard.msg.maintenance.update.no_answer": (
        "Latest version unknown: GitHub did not answer."
    ),
    "dashboard.msg.maintenance.update.available": (
        "Version {latest} is available (installed: {current})."
    ),
    "dashboard.msg.maintenance.update.current": "Up to date ({current}).",
    "dashboard.msg.maintenance.backup.unreadable": "The backups could not be read.",
    "dashboard.msg.maintenance.backup.none": (
        "No backup: back up now, then keep a copy elsewhere."
    ),
    "dashboard.msg.maintenance.backup.old": (
        "The last backup, {name}, is {age_days} days old: back up again."
    ),
    "dashboard.msg.maintenance.backup.recent": (
        "Last backup: {name} ({created_at}, {age_days} day(s) ago)."
    ),
    "dashboard.msg.backups.manual_count.ok": ("{count} manual backup(s), {total_mb} MB in all."),
    "dashboard.msg.backups.manual_count.conseil": (
        "{count} manual backups ({total_mb} MB): download the oldest, then delete them."
    ),
    "dashboard.msg.backups.free_space.ok": (
        "{free_mb} MB free; the largest backup takes {largest_backup_mb} MB."
    ),
    "dashboard.msg.backups.free_space.conseil": (
        "{free_mb} MB free, less than the largest backup ({largest_backup_mb} MB): free some space."
    ),
    "dashboard.msg.backups.free_space.inconnu": "The free disk space could not be read.",
    "dashboard.msg.backups.pre_migration_space.ok": (
        "{free_mb} MB free; the backup before an update needs {required_mb} MB."
    ),
    "dashboard.msg.backups.pre_migration_space.incident": (
        "{free_mb} MB free, less than the {required_mb} MB the backup before an update "
        "needs: the next update would be refused. Free some space."
    ),
    "dashboard.msg.backups.pre_migration_space.inconnu": (
        "The room needed by the backup before an update could not be measured."
    ),
    "dashboard.msg.restore.abandoned.incident": (
        "The restore of {archive} failed and was abandoned: the previous state is kept. "
        "Read the error on the Maintenance page."
    ),
    "dashboard.msg.restore.pending.prepared": (
        "The restore of {archive} (prepared {prepared_at}) is applied when Silene starts "
        "again; the publication is then suspended until you resume it."
    ),
    "dashboard.msg.maintenance.diagnostic.not_run": "The self-check did not run.",
    "dashboard.msg.maintenance.diagnostic.passed": (
        "SQLite, FTS5 and the data folder passed the self-check."
    ),
    "dashboard.msg.maintenance.diagnostic.failed": (
        "The self-check failed ({problem}): run silene selfcheck for the details."
    ),
    # Actions
    "dashboard.action.setup": "Open the setup",
    "dashboard.action.check_source": "Check the source",
    "dashboard.action.confirm_internal": "Confirm it is our internal server",
    "dashboard.action.credentials": "Enter the credentials again",
    "dashboard.action.config": "Open the configuration",
    "dashboard.action.network": "Open the network assistant",
    "dashboard.action.imports": "Open the imports",
    "dashboard.action.history": "Open the history",
    "dashboard.action.keys": "Open the API keys",
    "dashboard.action.usage": "Open the activity",
    "dashboard.action.resume": "Resume the publication",
    "dashboard.action.acknowledge_level_c": "Acknowledge level C",
    "dashboard.action.maintenance": "Open the Maintenance page",
    "dashboard.action.release_check": "Change the update check",
    "dashboard.action.release_notes": "Read the release notes",
    # Forms
    "dashboard.check.submit": "Check the source now",
    "dashboard.suspend.lead": (
        "Unpublish now: search, records, facets, suggestions, CSV and OAI-PMH stop at once."
    ),
    "dashboard.suspend.submit": "Suspend publication",
    "dashboard.resume.lead": 'Publication is suspended: every public surface answers "unavailable".',
    "dashboard.resume.submit": "Resume publication ({status})",
    "dashboard.release.enable": "Check for updates once a day",
    "dashboard.release.disable": "Turn off the update check",
    "dashboard.release.notes": "Release notes",
    "dashboard.level_c.title": "Acknowledge level C (expert)",
    "dashboard.level_c.lead": (
        "The source works, but Silene cannot vouch for it. Publishing it anyway is an "
        "expert decision, recorded with your reason in the publication revision. It "
        "covers these reasons only, never the visibility of records:"
    ),
    "dashboard.level_c.reason": "Why publish this source anyway (10 to 1000 characters)",
    "dashboard.level_c.confirm": (
        "I understand that this source is experimental and that I answer for publishing it"
    ),
    "dashboard.level_c.submit": "Record the acknowledgement",
    "dashboard.level_c.withdraw": "Withdraw the acknowledgement",
    "dashboard.level_c.done": "The level C acknowledgement was recorded.",
    "dashboard.level_c.withdrawn": "The level C acknowledgement was withdrawn.",
    "dashboard.level_c.unconfirmed": "Tick the box to confirm the acknowledgement.",
    "dashboard.confirm_internal.title": "Is this your internal server?",
    "dashboard.confirm_internal.lead": (
        "The source's address leads to a machine of the institution's internal network. "
        "Confirm only if it is your server: a new revision of the configuration records it."
    ),
    "dashboard.confirm_internal.submit": "It is our internal server",
    "dashboard.confirm_internal.done": "The source was recorded as your internal server.",
    "dashboard.paths.title": "Where the data is",
    "dashboard.paths.home": "Data folder",
    "dashboard.paths.config": "Configuration revisions",
    "dashboard.paths.state_db": "State database",
}

FR: dict[str, str] = {
    "dashboard.title": "Tableau de bord",
    "dashboard.lead": (
        "Chaque ligne dit ce qui a été mesuré et quand. Le vert ne suit qu'un contrôle "
        "exécuté ; ce qui n'a pas été mesuré est dit inconnu."
    ),
    "dashboard.summary": "Vue d'ensemble",
    "dashboard.generated": "Mesuré le {date}.",
    "dashboard.unknown": "inconnu",
    "dashboard.none": "aucun",
    "dashboard.yes": "oui",
    "dashboard.no": "non",
    "dashboard.measured.at": "Mesuré le {date}",
    "dashboard.measured.never": "Jamais mesuré",
    "dashboard.level.ok": "OK",
    "dashboard.level.conseil": "Conseil",
    "dashboard.level.incident": "Incident",
    "dashboard.level.inconnu": "Inconnu",
    "dashboard.zone.publication": "Publication",
    "dashboard.zone.source": "Source",
    "dashboard.zone.collections": "Collections",
    "dashboard.zone.sync": "Synchronisation",
    "dashboard.zone.usage": "Usage",
    "dashboard.zone.security": "Sécurité",
    "dashboard.zone.maintenance": "Maintenance",
    "dashboard.status.unpublished": "non publiée",
    "dashboard.status.private": "privée",
    "dashboard.status.partners": "partenaires",
    "dashboard.status.public": "publique",
    "dashboard.status.suspended": "suspendue",
    "dashboard.ind.publication.status": "État de la publication",
    "dashboard.ind.source.connection": "Connexion à la source",
    "dashboard.ind.source.level": "Niveau de prise en charge",
    "dashboard.ind.source.schema": "Alerte de schéma",
    "dashboard.ind.source.credentials": "Identifiants de la source",
    "dashboard.ind.collections.published": "Notices publiées",
    "dashboard.ind.collections.exclusions": "Notices écartées",
    "dashboard.ind.collections.revision": "Révision en vigueur",
    "dashboard.ind.sync.mode": "Mode",
    "dashboard.ind.sync.last_success": "Dernière synchronisation réussie",
    "dashboard.ind.sync.delay": "Retard",
    "dashboard.ind.sync.progress": "En cours",
    "dashboard.ind.sync.errors": "Erreurs",
    "dashboard.ind.usage.requests": "Requêtes publiques",
    "dashboard.ind.usage.errors": "Refus et erreurs",
    "dashboard.ind.usage.latency": "Temps de réponse",
    "dashboard.ind.usage.keys": "Clés actives",
    "dashboard.ind.security.https": "HTTPS",
    "dashboard.ind.security.access": "Mode d'accès",
    "dashboard.ind.security.policy": "Politique de publication",
    "dashboard.ind.security.visibility": "Fraîcheur de la visibilité",
    "dashboard.ind.security.expiry": "Expiration des secrets et certificats",
    "dashboard.ind.security.level_c": "Acquittement du niveau C",
    "dashboard.ind.maintenance.version": "Version",
    "dashboard.ind.maintenance.update": "Mises à jour",
    "dashboard.ind.maintenance.backup": "Dernière sauvegarde",
    "dashboard.ind.backups.manual_count": "Sauvegardes manuelles",
    "dashboard.ind.backups.free_space": "Place libre",
    "dashboard.ind.backups.pre_migration_space": "Place pour la sauvegarde avant mise à jour",
    "dashboard.ind.restore.abandoned": "Restauration abandonnée",
    "dashboard.ind.restore.pending": "Restauration préparée",
    "dashboard.ind.maintenance.diagnostic": "Diagnostic",
    "dashboard.msg.publication.status.not_published": (
        "Rien n'est publié. Lancez l'assistant pour choisir ce qui sera publié."
    ),
    "dashboard.msg.publication.status.suspended_by_silene": (
        "Suspendue par Silene : {reason}. Toutes les surfaces publiques répondent "
        "« indisponible ». Corrigez la cause, puis reprenez."
    ),
    "dashboard.msg.publication.status.suspended": (
        "Suspendue : toutes les surfaces publiques répondent « indisponible » jusqu'à la "
        "reprise ({resume_status})."
    ),
    "dashboard.msg.publication.status.error_store": (
        "Publiée ({status}), mais les notices que garde Silene ne peuvent pas être servies "
        "maintenant : voir la synchronisation."
    ),
    "dashboard.msg.publication.status.error_source": (
        "Publiée ({status}), mais la source ne répond pas : l'API publique répond "
        "« indisponible ». Vérifiez que la source fonctionne et qu'elle est joignable."
    ),
    "dashboard.msg.publication.status.external_verified": (
        "Publiée ({status}) à {public_base_url}, vérifiée depuis ce serveur."
    ),
    "dashboard.msg.publication.status.local_unverified": (
        "Publiée ({status}) et prête localement ; la publication externe à "
        "{public_base_url} n'est pas validée. Lancez la vérification réseau."
    ),
    "dashboard.msg.publication.status.local": (
        "Publiée ({status}) sur cette machine ; aucune adresse publique n'est déclarée."
    ),
    "dashboard.msg.source.connection.answering": (
        "La source ({interface}) répond à une recherche."
    ),
    "dashboard.msg.source.connection.not_checked": "La source n'a pas été vérifiée.",
    "dashboard.msg.source.connection.not_answering": (
        "La source ({interface}) ne répond pas à une recherche ; dernière réponse le "
        "{last_success}. Vérifiez qu'elle fonctionne, qu'elle est joignable, et ses réglages."
    ),
    "dashboard.msg.source.connection.never_answered": (
        "La source ({interface}) ne répond pas à une recherche, et n'a pas répondu depuis "
        "le démarrage de Silene. Vérifiez qu'elle fonctionne, qu'elle est joignable, et "
        "ses réglages."
    ),
    "dashboard.msg.source.connection.internal_not_confirmed": (
        "Le nom de la source ({interface}) mène au réseau interne de l'établissement, ce que "
        "personne n'a confirmé : Silene ne s'y connecte pas. Si c'est votre serveur, "
        "confirmez-le ci-dessous ; sinon corrigez son adresse."
    ),
    "dashboard.msg.source.connection.store_unreadable": (
        "Le magasin de Silene n'a pas pu être lu."
    ),
    "dashboard.msg.source.connection.no_source": "Aucune source n'est encore déclarée.",
    "dashboard.msg.source.connection.last_failed": (
        "La dernière collecte d'une source a échoué ({interface}) ; dernière réussite : "
        "{last_success}. Voir les imports."
    ),
    "dashboard.msg.source.connection.never": (
        "Aucune collecte de la source ({interface}) n'a encore réussi."
    ),
    "dashboard.msg.source.connection.last_success": (
        "Dernière collecte réussie de la source ({interface}) : {last_success}."
    ),
    "dashboard.msg.source.level.not_checked": (
        "Non vérifié depuis le démarrage de Silene : vérifiez la source maintenant."
    ),
    "dashboard.msg.source.level.not_checked_mirror": (
        "Mesuré à la déclaration d'une source ; non mesuré depuis le démarrage de Silene."
    ),
    "dashboard.msg.source.level.level_a": "Niveau A, certifié : {product} {version}.",
    "dashboard.msg.source.level.level_b": (
        "Niveau B, compatible sous conditions : {product} {version}. Validez la "
        "correspondance des champs et la règle de visibilité avant de publier. {reasons}"
    ),
    "dashboard.msg.source.level.level_c_acknowledged": (
        "Niveau C, expérimental : {product} {version}, publié sous l'acquittement affiché "
        "en Sécurité. {reasons}"
    ),
    "dashboard.msg.source.level.level_c": (
        "Niveau C, expérimental : {product} {version}. La publication est refusée sans "
        "acquittement expert, en Sécurité. {reasons}"
    ),
    "dashboard.msg.source.level.level_d": "Niveau D, non publiable : {reasons}.",
    "dashboard.msg.source.schema.not_checked": (
        "Non vérifié depuis le démarrage de Silene : vérifier la source compare ses "
        "champs et ses capacités à ce dont Silene se sert."
    ),
    "dashboard.msg.source.schema.alert": (
        "La source ne sert plus ce dont Silene se sert : {alerts}. Validez de nouveau la "
        "correspondance des champs."
    ),
    "dashboard.msg.source.schema.none": (
        "Les champs et capacités dont Silene se sert sont servis par la source."
    ),
    "dashboard.msg.source.credentials.missing": (
        "Les identifiants de la source ne sont pas sur cette installation (une sauvegarde "
        "ne les contient jamais) : ressaisissez-les."
    ),
    "dashboard.msg.source.credentials.not_needed": ("La source ne demande pas d'identifiants."),
    "dashboard.msg.source.credentials.present": "Les identifiants de la source sont en place.",
    "dashboard.msg.collections.published.direct": (
        "Lue en direct : Silene ne compte pas les notices de la source. Collections : "
        "{collections} ; total estimé : {estimated}."
    ),
    "dashboard.msg.collections.published.store_unreadable": (
        "Le magasin de Silene n'a pas pu être lu : le nombre de notices est inconnu."
    ),
    "dashboard.msg.collections.published.nothing": (
        "Rien n'est encore synchronisé : lancez une synchronisation. Collections : {collections}."
    ),
    "dashboard.msg.collections.published.counted": (
        "{records} notices publiées depuis {sources} source(s) ; total estimé à la "
        "source : {estimated}. Collections : {collections}."
    ),
    "dashboard.msg.collections.exclusions.direct": (
        "Lue en direct : aucune synchronisation ne mesure ce qui est écarté."
    ),
    "dashboard.msg.collections.exclusions.store_unreadable": (
        "Le magasin de Silene n'a pas pu être lu."
    ),
    "dashboard.msg.collections.exclusions.not_measured": (
        "Non mesuré : aucune synchronisation n'a encore réussi."
    ),
    "dashboard.msg.collections.exclusions.invalid": (
        "Dernières synchronisations : {read} lues, {excluded} hors du périmètre publié, "
        "{invalid} rejetées comme invalides. Voir les imports pour les notices rejetées."
    ),
    "dashboard.msg.collections.exclusions.measured": (
        "Dernières synchronisations : {read} lues, {excluded} hors du périmètre publié."
    ),
    "dashboard.msg.collections.revision.unreadable": (
        "La révision de configuration active n'a pas pu être lue."
    ),
    "dashboard.msg.collections.revision.seed_changed": (
        "Révision de configuration {config_revision} ({created_at}), révision de "
        "publication {publication_revision}. Le fichier de configuration déclaré a changé "
        "depuis son dernier import ; il n'est pas appliqué : voir l'historique."
    ),
    "dashboard.msg.collections.revision.active": (
        "Révision de configuration {config_revision} ({created_at}), révision de "
        "publication {publication_revision}."
    ),
    "dashboard.msg.sync.mode.direct": (
        "Direct : la source est lue à chaque requête ; il n'y a rien à synchroniser."
    ),
    "dashboard.msg.sync.mode.mirror": "Miroir : Silene sert sa propre copie de la source.",
    "dashboard.msg.sync.last_success.store_unreadable": (
        "Le magasin de Silene n'a pas pu être lu."
    ),
    "dashboard.msg.sync.last_success.no_source": "Aucune source n'est encore déclarée.",
    "dashboard.msg.sync.last_success.never": (
        "{never} source(s) jamais synchronisée(s) avec succès. Lancez une synchronisation."
    ),
    "dashboard.msg.sync.last_success.resync_required": (
        "La publication a changé depuis la dernière synchronisation : synchronisez de "
        "nouveau la source (dernière réussite : {last_success})."
    ),
    "dashboard.msg.sync.last_success.reupload_required": (
        "La publication a changé depuis le chargement du fichier : chargez-le de nouveau "
        "(dernière réussite : {last_success})."
    ),
    "dashboard.msg.sync.last_success.done": "Dernière réussite : {last_success}.",
    "dashboard.msg.sync.delay.store_unreadable": "Le magasin de Silene n'a pas pu être lu.",
    "dashboard.msg.sync.delay.not_harvested": (
        "Aucune source moissonnée : les fichiers sont contrôlés à leur chargement."
    ),
    "dashboard.msg.sync.delay.never": (
        "Une source moissonnée n'a jamais été synchronisée : le retard est inconnu."
    ),
    "dashboard.msg.sync.delay.late": (
        "La plus ancienne synchronisation date de {age_hours} h, au-delà des "
        "{limit_hours} h permises : lancez une synchronisation complète."
    ),
    "dashboard.msg.sync.delay.due": (
        "La plus ancienne synchronisation date de {age_hours} h, près des {limit_hours} h "
        "permises : une synchronisation complète est due."
    ),
    "dashboard.msg.sync.delay.on_time": (
        "La plus ancienne synchronisation date de {age_hours} h ({limit_hours} h permises)."
    ),
    "dashboard.msg.sync.progress.store_unreadable": "Le magasin de Silene n'a pas pu être lu.",
    "dashboard.msg.sync.progress.idle": "Aucune synchronisation en cours.",
    "dashboard.msg.sync.progress.paused": (
        "{count} synchronisation(s) en cours, dont une en pause : reprenez-la ou annulez-la."
    ),
    "dashboard.msg.sync.progress.ready": (
        "{count} synchronisation(s) en cours, dont une terminée qui attend d'être activée."
    ),
    "dashboard.msg.sync.progress.running": "{count} synchronisation(s) en cours.",
    "dashboard.msg.sync.errors.store_unreadable": "Le magasin de Silene n'a pas pu être lu.",
    "dashboard.msg.sync.errors.never": "Aucune synchronisation n'est encore terminée.",
    "dashboard.msg.sync.errors.failed": (
        "La dernière synchronisation de {count} source(s) a échoué : voir les imports."
    ),
    "dashboard.msg.sync.errors.partial": (
        "La dernière synchronisation de {count} source(s) a rejeté des notices."
    ),
    "dashboard.msg.sync.errors.none": "Les dernières synchronisations se sont terminées sans erreur.",
    "dashboard.msg.usage.requests.unreadable": "Le journal d'activité n'a pas pu être lu.",
    "dashboard.msg.usage.requests.counted": (
        "{day} sur les dernières 24 heures, {week} sur les 7 derniers jours."
    ),
    "dashboard.msg.usage.errors.unreadable": "Le journal d'activité n'a pas pu être lu.",
    "dashboard.msg.usage.errors.no_traffic": "Aucune requête publique sur les dernières 24 heures.",
    "dashboard.msg.usage.errors.server_errors": (
        "{day_5xx} erreurs serveur (5xx) sur {day_total} requêtes en 24 heures ; "
        "{day_429} refusées pour quota (429). Voir l'activité."
    ),
    "dashboard.msg.usage.errors.some_server_errors": (
        "{day_5xx} erreur(s) serveur (5xx) sur {day_total} requêtes en 24 heures ; "
        "{day_429} refusée(s) pour quota (429)."
    ),
    "dashboard.msg.usage.errors.rate_limited": (
        "{day_429} requête(s) refusée(s) pour quota (429) en 24 heures ; aucune erreur "
        "serveur. Un partenaire a peut-être besoin d'un quota plus large."
    ),
    "dashboard.msg.usage.errors.none": (
        "Aucune erreur serveur (5xx) ni refus pour quota (429) en 24 heures."
    ),
    "dashboard.msg.usage.latency.unreadable": "Le journal d'activité n'a pas pu être lu.",
    "dashboard.msg.usage.latency.no_traffic": ("Aucune requête publique en 24 heures à mesurer."),
    "dashboard.msg.usage.latency.measured": (
        "Sur 24 heures : la moitié des requêtes a répondu en moins de {p50_ms} ms, 95 % "
        "en moins de {p95_ms} ms."
    ),
    "dashboard.msg.usage.keys.unreadable": "Les clés n'ont pas pu être lues.",
    "dashboard.msg.usage.keys.counted": (
        "{partner} clé(s) partenaire, {admin} clé(s) d'administration."
    ),
    "dashboard.msg.security.https.not_declared": (
        "Aucune adresse publique n'est déclarée : HTTPS n'est pas vérifié."
    ),
    "dashboard.msg.security.https.plain_http": (
        "L'adresse publique {public_base_url} n'est pas en HTTPS : clés et données "
        "circulent en clair."
    ),
    "dashboard.msg.security.https.not_checked": (
        "HTTPS est déclaré ({public_base_url}) mais n'a pas été vérifié : lancez la "
        "vérification réseau."
    ),
    "dashboard.msg.security.https.verified": (
        "HTTPS déclaré et vérifié depuis ce serveur : {public_base_url}."
    ),
    "dashboard.msg.security.https.tls_failed": (
        "Le certificat de {public_base_url} a été refusé : renouvelez-le ou corrigez-le."
    ),
    "dashboard.msg.security.https.not_verified": (
        "HTTPS est déclaré ({public_base_url}) mais la dernière vérification réseau a échoué."
    ),
    "dashboard.msg.security.access.unpublished": "Rien n'est servi.",
    "dashboard.msg.security.access.private": (
        "Privé : une clé d'API est demandée à chaque requête."
    ),
    "dashboard.msg.security.access.partners": (
        "Partenaires : seules les clés partenaires sont servies."
    ),
    "dashboard.msg.security.access.public": ("Public : chacun peut utiliser {anonymous} sans clé."),
    "dashboard.msg.security.access.suspended": ("Suspendu ; accès à la reprise : {resume_status}."),
    "dashboard.msg.security.policy.undeclared": (
        "Aucune règle de visibilité n'est déclarée : rien ne peut être publié avant."
    ),
    "dashboard.msg.security.policy.store_unreadable": "Le magasin de Silene n'a pas pu être lu.",
    "dashboard.msg.security.policy.nothing": (
        "Appliquée à chaque synchronisation ; rien n'est encore synchronisé."
    ),
    "dashboard.msg.security.policy.outdated": (
        "Une partie de ce qui est gardé a été choisie sous une politique antérieure : elle "
        "est reconstruite ou attend une synchronisation, et n'est pas servie d'ici là."
    ),
    "dashboard.msg.security.policy.applied": (
        "Tout ce qui est gardé a été choisi sous la politique en vigueur."
    ),
    "dashboard.msg.security.policy.not_checked": (
        "Non vérifiée depuis le démarrage de Silene : vérifiez la source maintenant."
    ),
    "dashboard.msg.security.policy.validated": (
        "La règle de visibilité a été vérifiée sur la source."
    ),
    "dashboard.msg.security.policy.proof_failed": (
        "La règle de visibilité ne peut pas être appliquée sur la source : rien n'est publié."
    ),
    "dashboard.msg.security.visibility.live": (
        "Lue en direct : la source décide à chaque requête."
    ),
    "dashboard.msg.security.visibility.live_unchecked": (
        "Lue en direct, mais la source n'a pas répondu : inconnue."
    ),
    "dashboard.msg.security.visibility.store_unreadable": (
        "Le magasin de Silene n'a pas pu être lu."
    ),
    "dashboard.msg.security.visibility.nothing": "Rien n'est encore synchronisé.",
    "dashboard.msg.security.visibility.not_harvested": (
        "Fichiers seulement : leur visibilité est contrôlée à leur chargement."
    ),
    "dashboard.msg.security.visibility.expired": (
        "La visibilité a été vérifiée le {checked_at}, il y a plus de {limit_hours} h : "
        "la publication est suspendue jusqu'à une synchronisation complète."
    ),
    "dashboard.msg.security.visibility.due": (
        "Visibilité vérifiée le {checked_at} ; elle expire le {deadline} : une "
        "synchronisation complète est due."
    ),
    "dashboard.msg.security.visibility.fresh": (
        "Visibilité vérifiée le {checked_at} ; prochaine échéance le {deadline}."
    ),
    "dashboard.msg.security.expiry.not_measured": (
        "Non mesurée : Silene ne lit pas l'expiration des secrets de la source ni celle "
        "des certificats."
    ),
    "dashboard.msg.security.level_c.renew": (
        "L'acquittement du {acknowledged_at} couvre une autre source ou d'autres raisons : "
        "vérifiez la source et acquittez de nouveau."
    ),
    "dashboard.msg.security.level_c.acknowledged": (
        "Niveau C acquitté le {acknowledged_at} : {reason}"
    ),
    "dashboard.msg.security.level_c.required": (
        "La source est de niveau C : elle n'est publiée qu'avec un acquittement expert de "
        "ces raisons : {reasons}."
    ),
    "dashboard.msg.maintenance.version.installed": "Silene {version}.",
    "dashboard.msg.maintenance.update.disabled": (
        "Vérification des mises à jour désactivée : Silene ne contacte pas GitHub, on "
        "ignore donc si une version plus récente existe."
    ),
    "dashboard.msg.maintenance.update.no_answer": (
        "Dernière version inconnue : GitHub n'a pas répondu."
    ),
    "dashboard.msg.maintenance.update.available": (
        "La version {latest} est disponible (installée : {current})."
    ),
    "dashboard.msg.maintenance.update.current": "À jour ({current}).",
    "dashboard.msg.maintenance.backup.unreadable": "Les sauvegardes n'ont pas pu être lues.",
    "dashboard.msg.maintenance.backup.none": (
        "Aucune sauvegarde : sauvegardez maintenant, puis gardez-en une copie ailleurs."
    ),
    "dashboard.msg.maintenance.backup.old": (
        "La dernière sauvegarde, {name}, date de {age_days} jours : sauvegardez de nouveau."
    ),
    "dashboard.msg.maintenance.backup.recent": (
        "Dernière sauvegarde : {name} ({created_at}, il y a {age_days} jour(s))."
    ),
    "dashboard.msg.backups.manual_count.ok": (
        "{count} sauvegarde(s) manuelle(s), {total_mb} Mo en tout."
    ),
    "dashboard.msg.backups.manual_count.conseil": (
        "{count} sauvegardes manuelles ({total_mb} Mo) : téléchargez les plus anciennes, "
        "puis supprimez-les."
    ),
    "dashboard.msg.backups.free_space.ok": (
        "{free_mb} Mo libres ; la plus grosse sauvegarde occupe {largest_backup_mb} Mo."
    ),
    "dashboard.msg.backups.free_space.conseil": (
        "{free_mb} Mo libres, moins que la plus grosse sauvegarde ({largest_backup_mb} Mo) : "
        "libérez de la place."
    ),
    "dashboard.msg.backups.free_space.inconnu": "La place libre n'a pas pu être lue.",
    "dashboard.msg.backups.pre_migration_space.ok": (
        "{free_mb} Mo libres ; la sauvegarde avant mise à jour demande {required_mb} Mo."
    ),
    "dashboard.msg.backups.pre_migration_space.incident": (
        "{free_mb} Mo libres, moins que les {required_mb} Mo de la sauvegarde avant mise à "
        "jour : la prochaine mise à jour serait refusée. Libérez de la place."
    ),
    "dashboard.msg.backups.pre_migration_space.inconnu": (
        "La place demandée par la sauvegarde avant mise à jour n'a pas pu être mesurée."
    ),
    "dashboard.msg.restore.abandoned.incident": (
        "La restauration de {archive} a échoué et a été abandonnée : l'état précédent est "
        "gardé. Lisez l'erreur sur la page Maintenance."
    ),
    "dashboard.msg.restore.pending.prepared": (
        "La restauration de {archive} (préparée le {prepared_at}) s'applique au prochain "
        "démarrage de Silene ; la publication est alors suspendue jusqu'à sa reprise."
    ),
    "dashboard.msg.maintenance.diagnostic.not_run": "L'autodiagnostic n'a pas été lancé.",
    "dashboard.msg.maintenance.diagnostic.passed": (
        "SQLite, FTS5 et le dossier de données ont passé l'autodiagnostic."
    ),
    "dashboard.msg.maintenance.diagnostic.failed": (
        "L'autodiagnostic a échoué ({problem}) : lancez silene selfcheck pour le détail."
    ),
    "dashboard.action.setup": "Ouvrir l'assistant",
    "dashboard.action.check_source": "Vérifier la source",
    "dashboard.action.confirm_internal": "Confirmer que c'est notre serveur interne",
    "dashboard.action.credentials": "Ressaisir les identifiants",
    "dashboard.action.config": "Ouvrir la configuration",
    "dashboard.action.network": "Ouvrir l'assistant réseau",
    "dashboard.action.imports": "Ouvrir les imports",
    "dashboard.action.history": "Ouvrir l'historique",
    "dashboard.action.keys": "Ouvrir les clés d'API",
    "dashboard.action.usage": "Ouvrir l'activité",
    "dashboard.action.resume": "Reprendre la publication",
    "dashboard.action.acknowledge_level_c": "Acquitter le niveau C",
    "dashboard.action.maintenance": "Ouvrir la page Maintenance",
    "dashboard.action.release_check": "Changer la vérification des mises à jour",
    "dashboard.action.release_notes": "Lire les notes de version",
    "dashboard.check.submit": "Vérifier la source maintenant",
    "dashboard.suspend.lead": (
        "Dépublier maintenant : recherche, notices, facettes, suggestions, CSV et OAI-PMH "
        "s'arrêtent aussitôt."
    ),
    "dashboard.suspend.submit": "Suspendre la publication",
    "dashboard.resume.lead": (
        "La publication est suspendue : toutes les surfaces publiques répondent « indisponible »."
    ),
    "dashboard.resume.submit": "Reprendre la publication ({status})",
    "dashboard.release.enable": "Vérifier les mises à jour une fois par jour",
    "dashboard.release.disable": "Désactiver la vérification des mises à jour",
    "dashboard.release.notes": "Notes de version",
    "dashboard.level_c.title": "Acquitter le niveau C (expert)",
    "dashboard.level_c.lead": (
        "La source fonctionne, mais Silene ne peut pas s'en porter garant. La publier "
        "quand même est une décision experte, inscrite avec votre raison dans la révision "
        "de publication. Elle ne couvre que ces raisons, jamais la visibilité des notices :"
    ),
    "dashboard.level_c.reason": ("Pourquoi publier quand même cette source (10 à 1000 caractères)"),
    "dashboard.level_c.confirm": (
        "Je comprends que cette source est expérimentale et que je réponds de sa publication"
    ),
    "dashboard.level_c.submit": "Inscrire l'acquittement",
    "dashboard.level_c.withdraw": "Retirer l'acquittement",
    "dashboard.level_c.done": "L'acquittement du niveau C a été inscrit.",
    "dashboard.level_c.withdrawn": "L'acquittement du niveau C a été retiré.",
    "dashboard.level_c.unconfirmed": "Cochez la case pour confirmer l'acquittement.",
    "dashboard.confirm_internal.title": "Est-ce votre serveur interne ?",
    "dashboard.confirm_internal.lead": (
        "L'adresse de la source mène à une machine du réseau interne de l'établissement. "
        "Confirmez seulement si c'est votre serveur : une nouvelle révision de la "
        "configuration l'inscrit."
    ),
    "dashboard.confirm_internal.submit": "C'est notre serveur interne",
    "dashboard.confirm_internal.done": "La source est inscrite comme votre serveur interne.",
    "dashboard.paths.title": "Où sont les données",
    "dashboard.paths.home": "Dossier des données",
    "dashboard.paths.config": "Révisions de configuration",
    "dashboard.paths.state_db": "Base d'état",
}
