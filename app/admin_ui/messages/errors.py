"""The error catalogue of the console, English and French (decision I-35, lot L6-e).

The API, the OAI-PMH provider and the command line keep their English
message and their stable code; the console shows, for that code, the text
of this catalogue in the operator's language, with what to do next.

Keys:

* ``errors.<code>``: one per code that can reach the interface (the
  static test of L6-e lists them from the code of ``app/``);
* ``errors.<code>.<subject>``: when :mod:`app.user_errors` tells a
  subject apart (the ``details`` key that names it);
* ``errors.unknown``: a code missing here, said with the code, never the
  English message alone (a missing entry is an anomaly the test catches).

No text here uses the technical words banned from the simple mode
(spec V1 §5.1): the same error reaches both modes.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "errors.title": "Action refused",
    "errors.back": "Back to the dashboard",
    "errors.code": "Code: {code}",
    "errors.detail": "Technical detail (expert mode):",
    "errors.unknown": (
        "Silene refused this action (code {code}). Try again; if it persists, the server "
        "logs say more."
    ),
    # Access and sign-in
    "errors.csrf": (
        "This form has expired. Reload the page and send it again; if it persists, sign in again."
    ),
    "errors.login.invalid": "This administration key is not valid.",
    "errors.login.too_many": "Too many attempts. Wait a moment, then try again.",
    "errors.login.link_expired": (
        "This one-time link has expired or was already used. Sign in with the administration "
        "key (the command silene start says where it is kept), or ask for a new link."
    ),
    "errors.forbidden": "This action needs an administration key. Sign in again.",
    "errors.invalid_api_key": "This administration key is not valid. Check it and sign in again.",
    "errors.quota_exceeded": "Too many requests in a short time. Wait a moment, then try again.",
    "errors.concurrency_exceeded": (
        "Too many requests at once from the same caller. Wait for the previous ones to "
        "finish, then try again."
    ),
    "errors.rate_limited": "Too many requests in a short time. Wait a moment, then try again.",
    "errors.invalid_host": "This address is not one under which Silene is published.",
    # Values sent
    "errors.invalid_parameter": "A value was refused. Check the form, then send it again.",
    "errors.invalid_parameter.field": (
        "A value of the configuration was refused. Check the field named in the form."
    ),
    "errors.invalid_parameter.key_id": (
        "This key name is not valid: 1 to 64 characters, letters, digits, dot, underscore or dash."
    ),
    "errors.invalid_parameter.parameter": (
        "A search parameter is missing or not valid. Check it, then try again."
    ),
    "errors.invalid_parameter.internal_not_confirmed": (
        "This address leads to a machine of the institution's internal network. If it is "
        "your server, tick “Internal network server (intranet)”; otherwise correct "
        "the address."
    ),
    "errors.invalid_parameter.public_not_expected": (
        "This address was declared on the internal network, but its name leads to a public "
        "address: Silene does not connect to it. Check the address and the name server, or "
        "untick “Internal network server (intranet)”."
    ),
    "errors.invalid_parameter.special_address": (
        "This address is a reserved one (such as a cloud metadata address): Silene never "
        "connects to it. Correct the address."
    ),
    "errors.missing_parameter": "A required value is missing. Fill it in, then try again.",
    "errors.unsupported_operation": "Silene does not offer this operation.",
    "errors.payload_too_large": "This file is too large (200 MiB at most).",
    "errors.invalid_file": "This file is empty or no longer available. Send it again.",
    "errors.not_found": "What you asked for does not exist (any more). Reload the page.",
    "errors.not_found.key_id": "No key has this name. Reload the list of keys.",
    "errors.conflict": (
        "Something changed in the meantime. Reload the page, check, then try again."
    ),
    "errors.conflict.key_id": (
        "A key already has this name. Choose another one, or renew the existing key."
    ),
    "errors.internal_error": (
        "Something unexpected went wrong. Try again; if it persists, the server logs say more."
    ),
    "errors.not_ready": "Silene is starting. Wait a moment, then reload the page.",
    # The source
    "errors.backend_unavailable": (
        "Silene could not reach the source. Check that it is running, and its address and "
        "credentials, then try again."
    ),
    "errors.backend_unavailable.address_class": (
        "Silene did not connect to this source: its address is a reserved one (such as a "
        "cloud metadata address). Check the source's address and its name server."
    ),
    "errors.backend_unavailable.internal_not_confirmed": (
        "Silene did not connect to this source: its name leads to the institution's internal "
        "network, which nobody confirmed. If it is your server, confirm it (dashboard, or "
        "“Internal network server (intranet)”); otherwise check its address and "
        "its name server."
    ),
    "errors.backend_unavailable.public_not_expected": (
        "Silene did not connect to this source: declared on the internal network, its name "
        "now leads to a public address. Check its name server, or its address."
    ),
    "errors.backend_access_denied": (
        "The source refused Silene's credentials. Check them, or ask its administrator for "
        "read access."
    ),
    "errors.backend_rejected_request": (
        "The source refused what Silene asked. Check that the configuration matches the source."
    ),
    "errors.backend_quota_exceeded": (
        "The source asks Silene to slow down. Wait a moment, then try again."
    ),
    "errors.backend_saturated": (
        "Silene already has as many requests at the source as it allows at once. Wait a "
        "moment, then try again."
    ),
    "errors.bad_gateway": (
        "The source answered something Silene cannot use. Check that the address is the right "
        "one and that the source works."
    ),
    "errors.unsupported_backend": (
        "This address does not answer like the declared software. Check the type of source "
        "and its address."
    ),
    "errors.unsupported_backend_version": (
        "This version of the source is not supported. The compatibility list in the "
        "documentation says which ones are."
    ),
    "errors.invalid_configuration": (
        "The configuration does not fit the source. Check it in the expert configuration."
    ),
    "errors.configuration_error": (
        "The configuration is incomplete or inconsistent. Review it in the assistant."
    ),
    "errors.security_undetermined": (
        "Silene cannot tell the public records from the others: publication is blocked. Ask the "
        "source's administrator for an access limited to the public records."
    ),
    "errors.capability_check_failed": (
        "The source cannot serve this configuration. Change the field uses, or the source, "
        "then publish again."
    ),
    "errors.mapping_invalid": (
        "The correspondence of the fields is not valid. Check the required fields, then try again."
    ),
    "errors.mapping_failed": "A record could not be converted. Check the correspondence of the fields.",
    "errors.sample_unavailable": (
        "Silene keeps no copy of an uploaded file: there is no example to show. Upload the "
        "file again."
    ),
    "errors.other_sources_declared": (
        "Silene already has other sources: this assistant sets up a single source. Use the "
        "Data imports and Mapping pages instead."
    ),
    # The simple assistant (lot L6-f)
    "errors.acknowledgement_required": (
        "Confirm that what this source holds may be published: Silene cannot tell it by itself."
    ),
    "errors.source_not_recognised": (
        "This address does not answer as a source this assistant can set up: check it, or "
        "prepare the support sheet."
    ),
    "errors.collection_selection_required": "Tick at least one collection to publish.",
    "errors.empty_collection_not_accepted": (
        "A collection you ticked holds no record: tick Publish it even though it is empty, "
        "or untick it."
    ),
    "errors.record_identifier_missing": (
        "The records have no identifier Silene can rely on: without one they cannot be kept "
        "apart. Choose it on the field correspondence page."
    ),
    "errors.publication_invalid": (
        "These settings could not be published as they are: go back over the previous screens."
    ),
    "errors.sync_pending": (
        "The copy of your source with the information you chose is not finished yet: "
        "follow it on the copy screen."
    ),
    "errors.verification_required": (
        "Run the checks on the settings as they stand now before publishing."
    ),
    "errors.system_not_ready": (
        "This computer is not ready for Silene yet: fix the points marked To fix above."
    ),
    # Publication
    "errors.unpublished": "Nothing is published yet.",
    "errors.publication_suspended": (
        "Publication is suspended. Resume it from the dashboard when the cause is dealt with."
    ),
    "errors.publication_in_service": (
        "Silene already publishes a collection: this action would replace it. Suspend or "
        "withdraw the publication first."
    ),
    "errors.publication_changed": "The publication changed during this action. Try again.",
    "errors.publication_rebuilding": (
        "The publication changed: Silene is rebuilding what it serves. Wait a moment."
    ),
    "errors.marc_flavour_mismatch": (
        "The Koha records read are not in the MARC flavour confirmed for this source "
        "(MARC21 or UNIMARC). Confirm the flavour again; nothing was written."
    ),
    "errors.koha_format_unavailable": (
        "Koha's OAI-PMH server announces no MARCXML format. Enable it in Koha's OAI-PMH "
        "configuration, then try again."
    ),
    "errors.koha_items_unavailable": (
        "Koha's OAI-PMH server serves no MARCXML format with items. Enable include_items in "
        "Koha's OAI-PMH configuration, or keep items unpublished."
    ),
    "errors.support_level_refused": (
        "This source cannot be published at its measured level. The dashboard says why and "
        "what to do."
    ),
    "errors.level_c_not_measured": (
        "The last check of the source did not measure level C. Check the source again, then "
        "acknowledge the reasons it gives."
    ),
    "errors.visibility_stale": (
        "Which records are public was not checked in time. Run a full synchronisation of the "
        "source first."
    ),
    "errors.visibility_undeclared": (
        "Say how Silene knows a record is public before synchronising."
    ),
    "errors.mirror_empty": "The copy holds no public record yet: there is nothing to publish.",
    "errors.mirror_full": (
        "The copy has reached the largest number of records it may hold. Raise the limit, or "
        "publish fewer collections."
    ),
    "errors.target_unservable": (
        "This version of the configuration cannot take the present state of the publication. "
        "Suspend the publication, then try again."
    ),
    # Synchronisations and jobs
    "errors.imports_unavailable": (
        "Imports go to Silene's own copy, which this configuration does not read. Use the "
        "assistant to switch to a copy first."
    ),
    "errors.source_busy": (
        "A synchronisation of this source is not finished, or can resume. Let it finish, "
        "resume or cancel it first."
    ),
    "errors.source_changed": (
        "The source changed while it was read. Nothing was withdrawn: run the synchronisation "
        "again."
    ),
    "errors.duplicate_identifier": (
        "Two records of the source share one identifier, which Silene keys records on. "
        "Nothing was withdrawn, and running again gives the same result: have the "
        "identifiers corrected in the catalogue."
    ),
    "errors.full_only": "This source is synchronised in full only.",
    "errors.source_access_breach": (
        "The source sent records it marks as not public, although Silene asked for public "
        "ones only: its access filter does not work. Nothing from this run is published; "
        "have the source's administrator check its access settings."
    ),
    "errors.source_credentials_missing": (
        "Silene holds no account for this source at its address. Delete the source and add it "
        "again with its dedicated account."
    ),
    "errors.enumeration_refused": (
        "The SRU server refuses to list all its records (cql.allRecords): Silene cannot read "
        "this database reliably. Nothing was withdrawn; use the catalogue's OAI-PMH provider."
    ),
    "errors.record_schema_mismatch": (
        "The SRU server returned records in another format than the one asked for. Nothing was "
        "withdrawn: check the record format of the source."
    ),
    "errors.id_index_unusable": (
        "The SRU server cannot find its own records by identifier. Nothing was withdrawn: "
        "change the identifier setting of the source, or leave it empty."
    ),
    "errors.run_required": "This source is synchronised by running it, not by sending a file.",
    "errors.upload_required": "This source is synchronised by sending its file again.",
    "errors.resync_required": (
        "The publication changed since this source was synchronised: run a full "
        "synchronisation, or send the file again."
    ),
    "errors.no_active_generation": (
        "Nothing is published from this source yet. Run a full synchronisation first."
    ),
    "errors.empty_generation": (
        "The source gave no record that can be published: what was published is kept."
    ),
    "errors.projection_changed": (
        "The publication changed during the synchronisation: it will run again."
    ),
    "errors.config_changed": (
        "The configuration changed during the synchronisation: it stopped. Run it again."
    ),
    "errors.bad_resumption_token": (
        "The source no longer accepts where the harvest had stopped. Run the synchronisation again."
    ),
    "errors.executor_busy": "Another task is writing. Try again once it has finished.",
    "errors.jobs_unfinished": "A task is not finished. Wait for it, or cancel it, then try again.",
    "errors.job_failed": "The task failed. The server logs say why; run it again.",
    "errors.interrupted": "The task was interrupted when Silene stopped. Resume it, or run it again.",
    "errors.upload_interrupted": "The sending of the file was interrupted. Send the file again.",
    "errors.cancelled": "The task was cancelled.",
    # Silene's own store
    "errors.store_busy": "Silene is saving records. Try again in a moment.",
    "errors.store_corrupt": (
        "Silene's copy holds two records under one identifier. Run a full synchronisation."
    ),
    "errors.store_unavailable": "Silene's copy is not available. Restart Silene, then try again.",
    # Configuration history
    "errors.no_revision": (
        "There is no version of the configuration yet. Start Silene once, then try again."
    ),
    "errors.revision_unreadable": "This version of the configuration cannot be used here.",
    "errors.rollback_widens": (
        "This version publishes more than the active one: confirm it explicitly."
    ),
    "errors.import_widens": (
        "The configuration to import publishes more than the active one: confirm it explicitly."
    ),
    "errors.seed_not_declared": "No initial configuration file is declared: there is nothing to import.",
    "errors.config_file_invalid": "The configuration file is not valid. Correct it, then try again.",
    "errors.config_file_unreadable": "The configuration file cannot be read. Check it, then try again.",
    "errors.config_locked": "The configuration is being written by something else. Try again.",
    "errors.config_store_invalid": (
        "The saved versions of the configuration are in a state Silene cannot trust. Restore "
        "a backup."
    ),
    "errors.config_path_renamed": (
        "A setting of the installation is no longer read. The installation guide says what "
        "replaces it."
    ),
    "errors.config_service_running": (
        "Silene is running: change the configuration from the console instead."
    ),
    # Backups and restores
    "errors.backup_not_found": "No backup has this name. Reload the Maintenance page.",
    "errors.backup_invalid": "This backup is damaged or incomplete: it cannot be restored.",
    "errors.backup_in_use": (
        "This backup is the way back of the prepared restore. Cancel the restore first."
    ),
    "errors.backup_insufficient_space": (
        "Not enough free disk space for this backup. Free some space, then try again."
    ),
    "errors.backup_schema_newer": (
        "This backup comes from a newer version of Silene. Update Silene before restoring it."
    ),
    "errors.backup_config_invalid": (
        "The configuration in this backup is not valid for this version of Silene."
    ),
    "errors.backup_without_configuration": (
        "This backup holds no configuration: restoring it is refused."
    ),
    "errors.restore_pending": (
        "A restore is already prepared. Cancel it, or restart Silene to apply it."
    ),
    "errors.restore_locked": "Another restore is being prepared or cancelled. Try again.",
    "errors.restore_switching": "The restore is being applied: it can no longer be cancelled.",
    "errors.restore_not_applied": (
        "A restore is prepared, or was interrupted. Start Silene to apply it."
    ),
    "errors.restore_insufficient_space": (
        "Not enough free disk space to prepare this restore. Free some space, then try again."
    ),
    "errors.restore_cross_device": (
        "The data of Silene is spread over several disks: a restore cannot be applied safely."
    ),
    "errors.restore_staging_failed": (
        "The restore could not be prepared: nothing Silene serves was changed."
    ),
    "errors.restore_failed": "The restore failed and was abandoned: the previous state is kept.",
    "errors.restore_undo_failed": (
        "The restore failed, and so did putting the previous state back. The next start tries "
        "again; the installation guide says what to do."
    ),
    "errors.restore_state_invalid": (
        "The state of the prepared restore cannot be read. Cancel the restore."
    ),
    "errors.restart_unavailable": (
        "Nothing here would start Silene again: stop it, then start it yourself."
    ),
    # Updates
    "errors.update_insufficient_space": (
        "Not enough free disk space for the backup taken before updating. Free some space."
    ),
    "errors.update_config_unreadable": (
        "The configuration cannot be read: the update was not started."
    ),
    "errors.update_migration_failed": (
        "The update of the data failed; the data was put back from the backup."
    ),
    "errors.update_restore_failed": (
        "The update failed, and putting the backup back failed too. Restore it by hand: the "
        "installation guide says how."
    ),
    "errors.update_schema_newer": (
        "The data comes from a newer version of Silene. Install that version again."
    ),
    "errors.update_service_running": "Silene is running: stop it before this operation.",
    "errors.update_refused": "This update cannot be applied to this installation.",
    "errors.update_unexpected": "The update failed unexpectedly. The server logs say more.",
    # Credentials
    "errors.credentials_missing": (
        "The source's credentials are not on this installation. Enter them again before publishing."
    ),
    "errors.credentials_not_carried": (
        "This revision reads the source's password from a server variable the active "
        "configuration does not use for this source: going back to it could send that "
        "password elsewhere. Change the configuration instead, with the credentials entered "
        "in it."
    ),
    # Removing Silene (lot L6-g)
    "errors.jobs_halted": (
        "The synchronisations are stopped. Resume them on the page « Remove Silene » first."
    ),
    "errors.jobs_running": "A task is still stopping. Try again in a moment.",
    "errors.no_mirror": "Silene reads your catalogue directly: it keeps no copy to delete.",
    "errors.erase_unavailable": (
        "Only the desktop app erases its data. On a server, whoever runs it erases it."
    ),
    "errors.erase_not_confirmed": "Type the confirmation word exactly as shown to erase.",
    "errors.erase_refused": (
        "Erasing is refused: the data directory is not one Silene can erase safely. Nothing "
        "was erased."
    ),
}

FR: dict[str, str] = {
    "errors.title": "Action refusée",
    "errors.back": "Retour au tableau de bord",
    "errors.code": "Code : {code}",
    "errors.detail": "Détail technique (mode expert) :",
    "errors.unknown": (
        "Silene a refusé cette action (code {code}). Réessayez ; si le problème persiste, "
        "les journaux du serveur en disent plus."
    ),
    # Accès et connexion
    "errors.csrf": (
        "Ce formulaire a expiré. Rechargez la page et envoyez-le de nouveau ; si le problème "
        "persiste, reconnectez-vous."
    ),
    "errors.login.invalid": "Cette clé d'administration n'est pas valide.",
    "errors.login.too_many": "Trop de tentatives. Patientez un instant, puis réessayez.",
    "errors.login.link_expired": (
        "Ce lien à usage unique a expiré ou a déjà servi. Connectez-vous avec la clé "
        "d'administration (la commande silene start indique où elle est rangée), ou "
        "demandez un nouveau lien."
    ),
    "errors.forbidden": "Cette action demande une clé d'administration. Reconnectez-vous.",
    "errors.invalid_api_key": (
        "Cette clé d'administration n'est pas valide. Vérifiez-la et reconnectez-vous."
    ),
    "errors.quota_exceeded": "Trop de requêtes en peu de temps. Patientez un instant, puis réessayez.",
    "errors.concurrency_exceeded": (
        "Trop de requêtes à la fois depuis le même appelant. Attendez la fin des "
        "précédentes, puis réessayez."
    ),
    "errors.rate_limited": "Trop de requêtes en peu de temps. Patientez un instant, puis réessayez.",
    "errors.invalid_host": "Cette adresse n'est pas une de celles sous lesquelles Silene est publié.",
    # Valeurs envoyées
    "errors.invalid_parameter": (
        "Une valeur a été refusée. Vérifiez le formulaire, puis envoyez-le de nouveau."
    ),
    "errors.invalid_parameter.field": (
        "Une valeur de la configuration a été refusée. Vérifiez le champ indiqué dans le "
        "formulaire."
    ),
    "errors.invalid_parameter.key_id": (
        "Ce nom de clé n'est pas valide : 1 à 64 caractères, lettres, chiffres, point, tiret "
        "bas ou tiret."
    ),
    "errors.invalid_parameter.parameter": (
        "Un paramètre de recherche manque ou n'est pas valide. Vérifiez-le, puis réessayez."
    ),
    "errors.invalid_parameter.internal_not_confirmed": (
        "Cette adresse mène à une machine du réseau interne de l'établissement. Si c'est votre "
        "serveur, cochez « Serveur du réseau interne (intranet) » ; sinon corrigez "
        "l'adresse."
    ),
    "errors.invalid_parameter.public_not_expected": (
        "Cette adresse a été déclarée sur le réseau interne, mais son nom mène à une adresse "
        "publique : Silene ne s'y connecte pas. Vérifiez l'adresse et le serveur de noms, ou "
        "décochez « Serveur du réseau interne (intranet) »."
    ),
    "errors.invalid_parameter.special_address": (
        "Cette adresse est réservée (comme une adresse de métadonnées de nuage) : Silene ne s'y "
        "connecte jamais. Corrigez l'adresse."
    ),
    "errors.missing_parameter": "Une valeur obligatoire manque. Renseignez-la, puis réessayez.",
    "errors.unsupported_operation": "Silene ne propose pas cette opération.",
    "errors.payload_too_large": "Ce fichier est trop gros (200 Mio au plus).",
    "errors.invalid_file": "Ce fichier est vide ou n'est plus disponible. Envoyez-le de nouveau.",
    "errors.not_found": "Ce que vous demandez n'existe pas (ou plus). Rechargez la page.",
    "errors.not_found.key_id": "Aucune clé ne porte ce nom. Rechargez la liste des clés.",
    "errors.conflict": (
        "Quelque chose a changé entre-temps. Rechargez la page, vérifiez, puis réessayez."
    ),
    "errors.conflict.key_id": (
        "Une clé porte déjà ce nom. Choisissez-en un autre, ou renouvelez la clé existante."
    ),
    "errors.internal_error": (
        "Une erreur inattendue s'est produite. Réessayez ; si elle persiste, les journaux du "
        "serveur en disent plus."
    ),
    "errors.not_ready": "Silene démarre. Patientez un instant, puis rechargez la page.",
    # La source
    "errors.backend_unavailable": (
        "Silene n'a pas pu joindre la source. Vérifiez qu'elle fonctionne, ainsi que son "
        "adresse et ses identifiants, puis réessayez."
    ),
    "errors.backend_unavailable.address_class": (
        "Silene ne s'est pas connecté à cette source : son adresse est réservée (comme une "
        "adresse de métadonnées de nuage). Vérifiez l'adresse de la source et son serveur "
        "de noms."
    ),
    "errors.backend_unavailable.internal_not_confirmed": (
        "Silene ne s'est pas connecté à cette source : son nom mène au réseau interne de "
        "l'établissement, ce que personne n'a confirmé. Si c'est votre serveur, confirmez-le "
        "(tableau de bord, ou « Serveur du réseau interne (intranet) ») ; sinon "
        "vérifiez son adresse et son serveur de noms."
    ),
    "errors.backend_unavailable.public_not_expected": (
        "Silene ne s'est pas connecté à cette source : déclarée sur le réseau interne, son nom "
        "mène maintenant à une adresse publique. Vérifiez son serveur de noms, ou son adresse."
    ),
    "errors.backend_access_denied": (
        "La source a refusé les identifiants de Silene. Vérifiez-les, ou demandez à son "
        "administrateur un accès en lecture."
    ),
    "errors.backend_rejected_request": (
        "La source a refusé ce que Silene lui demandait. Vérifiez que la configuration "
        "correspond à la source."
    ),
    "errors.backend_quota_exceeded": (
        "La source demande à Silene de ralentir. Patientez un instant, puis réessayez."
    ),
    "errors.backend_saturated": (
        "Silene a déjà auprès de la source autant de requêtes qu'il en permet à la fois. "
        "Patientez un instant, puis réessayez."
    ),
    "errors.bad_gateway": (
        "La source a répondu quelque chose que Silene ne peut pas utiliser. Vérifiez que "
        "l'adresse est la bonne et que la source fonctionne."
    ),
    "errors.unsupported_backend": (
        "Cette adresse ne répond pas comme le logiciel déclaré. Vérifiez le type de source et "
        "son adresse."
    ),
    "errors.unsupported_backend_version": (
        "Cette version de la source n'est pas prise en charge. La liste de compatibilité de "
        "la documentation indique lesquelles le sont."
    ),
    "errors.invalid_configuration": (
        "La configuration ne correspond pas à la source. Vérifiez-la dans la configuration experte."
    ),
    "errors.configuration_error": (
        "La configuration est incomplète ou incohérente. Revoyez-la dans l'assistant."
    ),
    "errors.security_undetermined": (
        "Silene ne sait pas distinguer les notices publiques des autres : la publication est "
        "bloquée. Demandez à l'administrateur de la source un accès limité aux notices "
        "publiques."
    ),
    "errors.capability_check_failed": (
        "La source ne peut pas servir cette configuration. Modifiez les usages des champs, ou "
        "la source, puis publiez de nouveau."
    ),
    "errors.mapping_invalid": (
        "La correspondance des champs n'est pas valide. Vérifiez les champs obligatoires, puis "
        "réessayez."
    ),
    "errors.mapping_failed": (
        "Une notice n'a pas pu être convertie. Vérifiez la correspondance des champs."
    ),
    "errors.sample_unavailable": (
        "Silene ne garde aucune copie d'un fichier envoyé : il n'y a pas d'exemple à montrer. "
        "Envoyez de nouveau le fichier."
    ),
    "errors.other_sources_declared": (
        "Silene a déjà d'autres sources : cet assistant configure une seule source. "
        "Utilisez plutôt les pages Imports de données et Mapping."
    ),
    # L'assistant simple (lot L6-f)
    "errors.acknowledgement_required": (
        "Confirmez que ce que contient cette source peut être publié : Silene ne peut pas "
        "le savoir seul."
    ),
    "errors.source_not_recognised": (
        "Cette adresse ne répond pas comme une source que cet assistant sait configurer : "
        "vérifiez-la, ou préparez la fiche d'assistance."
    ),
    "errors.collection_selection_required": "Cochez au moins une collection à publier.",
    "errors.empty_collection_not_accepted": (
        "Une collection cochée ne contient aucune notice : cochez La publier même si elle "
        "est vide, ou décochez-la."
    ),
    "errors.record_identifier_missing": (
        "Les notices n'ont pas d'identifiant sur lequel Silene puisse compter : sans lui, "
        "elles ne peuvent pas être distinguées. Choisissez-le sur la page de "
        "correspondance des champs."
    ),
    "errors.publication_invalid": (
        "Ces réglages ne peuvent pas être publiés tels quels : revenez sur les écrans précédents."
    ),
    "errors.sync_pending": (
        "La copie de votre source avec les informations choisies n'est pas encore "
        "terminée : suivez-la sur l'écran de la copie."
    ),
    "errors.verification_required": (
        "Lancez les vérifications sur les réglages tels qu'ils sont maintenant avant de publier."
    ),
    "errors.system_not_ready": (
        "Cet ordinateur n'est pas encore prêt pour Silene : corrigez les points marqués "
        "À corriger ci-dessus."
    ),
    # Publication
    "errors.unpublished": "Rien n'est encore publié.",
    "errors.publication_suspended": (
        "La publication est suspendue. Reprenez-la depuis le tableau de bord une fois la cause "
        "traitée."
    ),
    "errors.publication_in_service": (
        "Silene publie déjà une collection : cette action la remplacerait. Suspendez ou "
        "retirez d'abord la publication."
    ),
    "errors.publication_changed": "La publication a changé pendant cette action. Réessayez.",
    "errors.publication_rebuilding": (
        "La publication a changé : Silene reconstruit ce qu'il sert. Patientez un instant."
    ),
    "errors.marc_flavour_mismatch": (
        "Les notices Koha lues ne sont pas dans la variante MARC confirmée pour cette source "
        "(MARC21 ou UNIMARC). Confirmez de nouveau la variante ; rien n'a été écrit."
    ),
    "errors.koha_format_unavailable": (
        "Le serveur OAI-PMH de Koha n'annonce aucun format MARCXML. Activez-le dans la "
        "configuration OAI-PMH de Koha, puis réessayez."
    ),
    "errors.koha_items_unavailable": (
        "Le serveur OAI-PMH de Koha ne sert aucun format MARCXML avec exemplaires. Activez "
        "include_items dans la configuration OAI-PMH de Koha, ou ne publiez pas les exemplaires."
    ),
    "errors.support_level_refused": (
        "Cette source ne peut pas être publiée au niveau mesuré. Le tableau de bord dit "
        "pourquoi et quoi faire."
    ),
    "errors.level_c_not_measured": (
        "La dernière vérification de la source n'a pas mesuré le niveau C. Vérifiez de "
        "nouveau la source, puis acquittez les raisons qu'elle donne."
    ),
    "errors.visibility_stale": (
        "Les notices publiques n'ont pas été vérifiées à temps. Lancez d'abord une "
        "synchronisation complète de la source."
    ),
    "errors.visibility_undeclared": (
        "Indiquez comment Silene sait qu'une notice est publique avant de synchroniser."
    ),
    "errors.mirror_empty": (
        "La copie ne contient encore aucune notice publique : il n'y a rien à publier."
    ),
    "errors.mirror_full": (
        "La copie a atteint le nombre de notices le plus grand qu'elle peut contenir. Relevez "
        "la limite, ou publiez moins de collections."
    ),
    "errors.target_unservable": (
        "Cette version de la configuration ne peut pas reprendre l'état actuel de la "
        "publication. Suspendez la publication, puis réessayez."
    ),
    # Synchronisations et tâches
    "errors.imports_unavailable": (
        "Les imports vont dans la copie propre à Silene, que cette configuration ne lit pas. "
        "Passez d'abord à une copie avec l'assistant."
    ),
    "errors.source_busy": (
        "Une synchronisation de cette source n'est pas terminée, ou peut reprendre. Laissez-la "
        "finir, reprenez-la ou annulez-la d'abord."
    ),
    "errors.source_changed": (
        "La source a changé pendant sa lecture. Rien n'a été retiré : relancez la synchronisation."
    ),
    "errors.duplicate_identifier": (
        "Deux notices de la source partagent un identifiant, sur lequel Silene les repère. "
        "Rien n'a été retiré, et relancer donne le même résultat : faites corriger les "
        "identifiants dans le catalogue."
    ),
    "errors.full_only": "Cette source se synchronise seulement en entier.",
    "errors.source_access_breach": (
        "La source a envoyé des notices qu'elle marque non publiques, alors que Silene ne "
        "demandait que les publiques : son filtre d'accès ne fonctionne pas. Rien de cette "
        "synchronisation n'est publié ; faites vérifier ses réglages d'accès par son "
        "administrateur."
    ),
    "errors.source_credentials_missing": (
        "Silene n'a pas de compte pour cette source à son adresse. Supprimez la source et "
        "ajoutez-la de nouveau avec son compte dédié."
    ),
    "errors.enumeration_refused": (
        "Le serveur SRU refuse de lister toutes ses notices (cql.allRecords) : Silene ne peut "
        "pas lire cette base de façon sûre. Rien n'a été retiré ; utilisez l'entrepôt OAI-PMH "
        "du catalogue."
    ),
    "errors.record_schema_mismatch": (
        "Le serveur SRU a renvoyé des notices dans un autre format que celui demandé. Rien n'a "
        "été retiré : vérifiez le format des notices de la source."
    ),
    "errors.id_index_unusable": (
        "Le serveur SRU ne retrouve pas ses propres notices par identifiant. Rien n'a été "
        "retiré : changez le réglage d'identifiant de la source, ou laissez-le vide."
    ),
    "errors.run_required": (
        "Cette source se synchronise en la lançant, pas en envoyant un fichier."
    ),
    "errors.upload_required": "Cette source se synchronise en envoyant de nouveau son fichier.",
    "errors.resync_required": (
        "La publication a changé depuis la synchronisation de cette source : lancez une "
        "synchronisation complète, ou envoyez de nouveau le fichier."
    ),
    "errors.no_active_generation": (
        "Rien n'est encore publié depuis cette source. Lancez d'abord une synchronisation complète."
    ),
    "errors.empty_generation": (
        "La source n'a donné aucune notice publiable : ce qui était publié est conservé."
    ),
    "errors.projection_changed": (
        "La publication a changé pendant la synchronisation : elle sera relancée."
    ),
    "errors.config_changed": (
        "La configuration a changé pendant la synchronisation : elle s'est arrêtée. Relancez-la."
    ),
    "errors.bad_resumption_token": (
        "La source n'accepte plus le point où la moisson s'était arrêtée. Relancez la "
        "synchronisation."
    ),
    "errors.executor_busy": "Une autre tâche écrit. Réessayez une fois qu'elle sera terminée.",
    "errors.jobs_unfinished": (
        "Une tâche n'est pas terminée. Attendez-la, ou annulez-la, puis réessayez."
    ),
    "errors.job_failed": (
        "La tâche a échoué. Les journaux du serveur disent pourquoi ; relancez-la."
    ),
    "errors.interrupted": (
        "La tâche a été interrompue par l'arrêt de Silene. Reprenez-la, ou relancez-la."
    ),
    "errors.upload_interrupted": (
        "L'envoi du fichier a été interrompu. Envoyez de nouveau le fichier."
    ),
    "errors.cancelled": "La tâche a été annulée.",
    # La copie de Silene
    "errors.store_busy": "Silene enregistre des notices. Réessayez dans un instant.",
    "errors.store_corrupt": (
        "La copie de Silene contient deux notices sous un même identifiant. Lancez une "
        "synchronisation complète."
    ),
    "errors.store_unavailable": (
        "La copie de Silene n'est pas disponible. Redémarrez Silene, puis réessayez."
    ),
    # Historique de la configuration
    "errors.no_revision": (
        "Il n'y a encore aucune version de la configuration. Démarrez Silene une fois, puis "
        "réessayez."
    ),
    "errors.revision_unreadable": (
        "Cette version de la configuration ne peut pas être utilisée ici."
    ),
    "errors.rollback_widens": (
        "Cette version publie plus que la version active : confirmez-la explicitement."
    ),
    "errors.import_widens": (
        "La configuration à importer publie plus que la version active : confirmez-la "
        "explicitement."
    ),
    "errors.seed_not_declared": (
        "Aucun fichier de configuration initiale n'est déclaré : il n'y a rien à importer."
    ),
    "errors.config_file_invalid": (
        "Le fichier de configuration n'est pas valide. Corrigez-le, puis réessayez."
    ),
    "errors.config_file_unreadable": (
        "Le fichier de configuration ne peut pas être lu. Vérifiez-le, puis réessayez."
    ),
    "errors.config_locked": (
        "La configuration est en cours d'écriture par autre chose. Réessayez."
    ),
    "errors.config_store_invalid": (
        "Les versions enregistrées de la configuration sont dans un état auquel Silene ne peut "
        "pas se fier. Restaurez une sauvegarde."
    ),
    "errors.config_path_renamed": (
        "Un réglage de l'installation n'est plus lu. Le guide d'installation indique ce qui "
        "le remplace."
    ),
    "errors.config_service_running": (
        "Silene est en marche : modifiez plutôt la configuration depuis la console."
    ),
    # Sauvegardes et restaurations
    "errors.backup_not_found": (
        "Aucune sauvegarde ne porte ce nom. Rechargez la page Maintenance."
    ),
    "errors.backup_invalid": (
        "Cette sauvegarde est abîmée ou incomplète : elle ne peut pas être restaurée."
    ),
    "errors.backup_in_use": (
        "Cette sauvegarde est le retour en arrière de la restauration préparée. Annulez "
        "d'abord la restauration."
    ),
    "errors.backup_insufficient_space": (
        "Pas assez de place libre sur le disque pour cette sauvegarde. Libérez de la place, "
        "puis réessayez."
    ),
    "errors.backup_schema_newer": (
        "Cette sauvegarde vient d'une version plus récente de Silene. Mettez Silene à jour "
        "avant de la restaurer."
    ),
    "errors.backup_config_invalid": (
        "La configuration de cette sauvegarde n'est pas valide pour cette version de Silene."
    ),
    "errors.backup_without_configuration": (
        "Cette sauvegarde ne contient aucune configuration : sa restauration est refusée."
    ),
    "errors.restore_pending": (
        "Une restauration est déjà préparée. Annulez-la, ou redémarrez Silene pour l'appliquer."
    ),
    "errors.restore_locked": (
        "Une autre restauration est en cours de préparation ou d'annulation. Réessayez."
    ),
    "errors.restore_switching": (
        "La restauration est en cours d'application : elle ne peut plus être annulée."
    ),
    "errors.restore_not_applied": (
        "Une restauration est préparée, ou a été interrompue. Démarrez Silene pour l'appliquer."
    ),
    "errors.restore_insufficient_space": (
        "Pas assez de place libre sur le disque pour préparer cette restauration. Libérez de "
        "la place, puis réessayez."
    ),
    "errors.restore_cross_device": (
        "Les données de Silene sont réparties sur plusieurs disques : une restauration ne peut "
        "pas être appliquée sans risque."
    ),
    "errors.restore_staging_failed": (
        "La restauration n'a pas pu être préparée : rien de ce que sert Silene n'a changé."
    ),
    "errors.restore_failed": (
        "La restauration a échoué et a été abandonnée : l'état précédent est conservé."
    ),
    "errors.restore_undo_failed": (
        "La restauration a échoué, et la remise en place de l'état précédent aussi. Le "
        "prochain démarrage réessaie ; le guide d'installation dit quoi faire."
    ),
    "errors.restore_state_invalid": (
        "L'état de la restauration préparée ne peut pas être lu. Annulez la restauration."
    ),
    "errors.restart_unavailable": (
        "Rien ici ne relancerait Silene : arrêtez-le, puis relancez-le vous-même."
    ),
    # Mises à jour
    "errors.update_insufficient_space": (
        "Pas assez de place libre sur le disque pour la sauvegarde faite avant la mise à "
        "jour. Libérez de la place."
    ),
    "errors.update_config_unreadable": (
        "La configuration ne peut pas être lue : la mise à jour n'a pas commencé."
    ),
    "errors.update_migration_failed": (
        "La mise à jour des données a échoué ; les données ont été remises depuis la sauvegarde."
    ),
    "errors.update_restore_failed": (
        "La mise à jour a échoué, et la remise en place de la sauvegarde aussi. Restaurez-la "
        "à la main : le guide d'installation explique comment."
    ),
    "errors.update_schema_newer": (
        "Les données viennent d'une version plus récente de Silene. Réinstallez cette version."
    ),
    "errors.update_service_running": "Silene est en marche : arrêtez-le avant cette opération.",
    "errors.update_refused": "Cette mise à jour ne peut pas s'appliquer à cette installation.",
    "errors.update_unexpected": (
        "La mise à jour a échoué de façon inattendue. Les journaux du serveur en disent plus."
    ),
    # Identifiants
    "errors.credentials_missing": (
        "Les identifiants de la source ne sont pas sur cette installation. Ressaisissez-les "
        "avant de publier."
    ),
    "errors.credentials_not_carried": (
        "Cette révision lit le mot de passe de la source dans une variable du serveur que la "
        "configuration active n'utilise pas pour cette source : y revenir pourrait envoyer ce "
        "mot de passe ailleurs. Modifiez plutôt la configuration, en y saisissant les "
        "identifiants."
    ),
    # Retirer Silene (lot L6-g)
    "errors.jobs_halted": (
        "Les synchronisations sont arrêtées. Reprenez-les d'abord depuis la page « Retirer "
        "Silene »."
    ),
    "errors.jobs_running": "Une tâche est encore en train de s'arrêter. Réessayez dans un instant.",
    "errors.no_mirror": (
        "Silene lit directement votre catalogue : il n'en garde aucune copie à supprimer."
    ),
    "errors.erase_unavailable": (
        "Seule l'application de bureau efface ses données. Sur un serveur, la personne qui le "
        "gère les efface."
    ),
    "errors.erase_not_confirmed": "Tapez le mot de confirmation exactement comme indiqué.",
    "errors.erase_refused": (
        "Effacement refusé : le répertoire de données n'est pas un répertoire que Silene peut "
        "effacer sans risque. Rien n'a été effacé."
    ),
}
