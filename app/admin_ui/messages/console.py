"""The console's pages outside the assistants, English and French (lot L6-e).

Navigation and modes, sign-in, configuration, keys, field
correspondence, activity, data imports, help and glossaries, the setup
home page. The dashboard, History, Maintenance, Network and the Omeka S
assistant keep their own entries (:mod:`app.i18n`,
:mod:`app.dashboard.messages`).
"""

from __future__ import annotations

EN: dict[str, str] = {
    # Navigation and modes
    "admin.nav.expert": "Expert mode",
    "admin.nav.expert_setup": "Expert configuration",
    "admin.nav.expert_help": "Expert glossary",
    "admin.expert.label": "Expert mode.",
    "admin.expert.lead": (
        "Advanced settings, in the technical words of search engines and of the API. "
        "Nothing here is needed to publish an Omeka S site, an OAI-PMH catalogue or a file."
    ),
    "admin.expert.back": "Back to the simple mode",
    # Sign-in
    "login.title": "Sign in to the console",
    "login.lead": "Use your administration key to open the console.",
    "login.key": "Administration key",
    "login.submit": "Sign in",
    # Configuration form (expert)
    "config.title": "Configuration",
    "config.lead": (
        "Core settings of the active configuration. Saving writes a new version, which the "
        "History page keeps."
    ),
    "config.backend_url": "Backend URL",
    "config.backend_index": "Source index",
    "config.security_profile": "Security profile",
    "config.publication": (
        "Publication: {status} (revision {revision}). The access mode and the field uses are "
        "set by the expert configuration; suspension is on the dashboard."
    ),
    "config.sqlite_path": "State database path",
    "config.default_language": "Default interface language",
    "config.default_language.auto": "Automatic (the visitor's browser, else English)",
    "config.allow_empty_query": "Allow an empty query",
    "config.yes": "Yes",
    "config.no": "No",
    "config.page_size_default": "Default page size",
    "config.page_size_max": "Largest page size",
    "config.max_depth": "Largest pagination depth",
    "config.advanced": "Advanced settings",
    "address_scope.label": "Internal network server (intranet)",
    "address_scope.help": (
        "Tick only if this address, a full name such as catalogue.example.org, leads to your "
        "server on the institution's internal network. Not needed for localhost, an address "
        "such as 10.0.0.5, a name without a dot, or a name ending in .local, .internal or "
        ".home.arpa."
    ),
    "imports.add.advanced": "Advanced settings",
    "config.submit": "Save the configuration",
    "config.saved": "Configuration saved.",
    "config.error.unsaved": (
        "The configuration could not be saved. Check the values; the server logs say more."
    ),
    # API keys
    "keys.title": "API keys",
    "keys.lead": (
        "Each partner gets its own key. Silene keeps only a fingerprint of it, and shows the "
        "secret once, when it is created."
    ),
    "keys.label": "Key name",
    "keys.may": "This key may",
    "keys.cap.search": "search and read records",
    "keys.cap.csv": "export a spreadsheet (CSV)",
    "keys.cap.oai": "harvest with OAI-PMH",
    "keys.cap.preview": "preview a private publication",
    "keys.quota.label": "Requests per period",
    "keys.quota.default": "default",
    "keys.create": "Create the key",
    "keys.new.created": "New key created:",
    "keys.new.secret": "Secret (copy it now):",
    "keys.col.label": "Name",
    "keys.col.role": "Role",
    "keys.col.may": "May",
    "keys.col.quota": "Quota",
    "keys.col.status": "State",
    "keys.col.created": "Created",
    "keys.col.last_used": "Last used",
    "keys.col.actions": "Actions",
    "keys.role.admin": "administration",
    "keys.role.public": "partner",
    "keys.status.active": "active",
    "keys.status.suspended": "suspended",
    "keys.status.revoked": "revoked",
    "keys.action.activate": "Activate",
    "keys.action.suspend": "Suspend",
    "keys.action.revoke": "Revoke",
    "keys.action.rotate": "Renew",
    "keys.action.rotate.title": "Generate a new secret and revoke the old one",
    "keys.action.save_access": "Save the access",
    "keys.created": "Key created. Copy its secret now: it will not be shown again.",
    "keys.access_updated": "Access of the key {key} updated.",
    "keys.rotated": (
        "Key {key} renewed. Copy the new secret now: it will not be shown again. The sessions "
        "opened with this key were closed."
    ),
    "keys.error.create": "The key could not be created. The server logs say more.",
    # Field correspondence (expert)
    "mapping.title": "Mapping and exposure",
    "mapping.lead": (
        "How each public field is read from the source, and what the public API lets callers "
        "do with it. The expert configuration changes it."
    ),
    "mapping.fields": "Mapped public fields",
    "mapping.col.field": "Public field",
    "mapping.col.mode": "Mode",
    "mapping.col.source": "Source field",
    "mapping.col.criticality": "Importance",
    "mapping.criticality.required": "required",
    "mapping.criticality.recommended": "recommended",
    "mapping.criticality.optional": "optional",
    "mapping.filters": "Allowed filters",
    "mapping.facets": "Allowed facets",
    "mapping.sorts": "Allowed sorts",
    "mapping.include": "Fields a caller may ask for",
    # Recent activity (expert)
    "usage.title": "Recent activity",
    "usage.lead": "The last hundred requests to the public API, newest first.",
    "usage.col.date": "Date",
    "usage.col.endpoint": "Endpoint",
    "usage.col.method": "Method",
    "usage.col.status": "Status",
    "usage.col.subject": "Caller",
    "usage.col.error": "Error code",
    "usage.col.latency": "Latency (ms)",
    "usage.empty": "No request yet.",
    # Data imports (expert): what the catalogue of L3 did not have
    "imports.add.label_placeholder": "My catalogue",
    "imports.add.kind_help": (
        "OAI-PMH — Dublin Core fits any library catalogue with OAI. The LIDO variants fit "
        "museum software (Axiell, Micromusée, TMS, Mobydoc). MARC and MARCXML fit libraries "
        "that export MARC files (Koha, PMB, Orphée, Aleph, Symphony). EAD fits archive finding "
        "aids (AtoM, Mnesys, Ligeo, ArchivesSpace, PLEADE). CSV fits software that only "
        "exports spreadsheets: save as UTF-8 CSV with an id column."
    ),
    "imports.add.url": (
        "OAI-PMH endpoint URL, Omeka S or CollectiveAccess address, or SRU database address"
    ),
    "imports.add.url_help": (
        "For OAI-PMH, the base URL that answers ?verb=Identify: Silene publishes what it "
        "serves anonymously (some library systems serve records their OPAC hides, for "
        "example Koha before 25.11.05; others serve more to the addresses they trust, such "
        "as CollectiveAccess's privileged_networks: Silene's must not be one of them). A "
        "CollectiveAccess source is the address of its installation. A file source needs "
        "none: its file is uploaded to "
        "POST /admin/v1/imports/upload?source_id=…"
    ),
    "imports.add.prefix": "Metadata prefix",
    "imports.add.prefix_scope": "(OAI-PMH Dublin Core only)",
    "imports.add.prefix_help": (
        "Used only by the OAI-PMH Dublin Core kind; the other kinds set it themselves."
    ),
    "imports.add.flavor": "MARC flavour",
    "imports.add.flavor_scope": "(MARC and MARCXML kinds only)",
    "imports.add.flavor_help": (
        "Says how the tags are read (245$a or 200$a for the title, 100$a or 700$a for the "
        "author, …)."
    ),
    "imports.add.set": "Set (optional, OAI-PMH only)",
    "imports.add.set_help": "An OAI-PMH set identifier, to harvest only a part of the repository.",
    "imports.add.profile": "Collection profile",
    "imports.add.profile_help": "LIDO imports usually go with the museum profile.",
    "imports.add.schedule_help": (
        "Silene runs the import at the chosen pace. Keep it manual for a one-off catalogue; "
        "choose a pace for a catalogue that keeps changing."
    ),
    "imports.kind.oaipmh": "OAI-PMH — Dublin Core (any library or OAI catalogue)",
    "imports.kind.oaipmh_lido": "OAI-PMH — LIDO (museums)",
    "imports.kind.oaipmh_marcxml": "OAI-PMH — MARCXML (Koha, Aleph, Symphony…)",
    "imports.kind.oaipmh_ead": "OAI-PMH — EAD (archives: AtoM, Ligeo…)",
    "imports.kind.lido_file": "LIDO — XML file",
    "imports.kind.marc_file": "MARC — binary file .mrc (ISO 2709)",
    "imports.kind.marcxml_file": "MARCXML — XML file",
    "imports.kind.csv_file": "CSV — spreadsheet with named columns",
    "imports.kind.ead_file": "EAD — XML file (finding aid)",
    "imports.kind.dc_xml_file": "Dublin Core — XML file",
    "imports.kind.omeka_s": "Omeka S — public API (address of the site)",
    "imports.kind.sru": "SRU 1.1 / 1.2 — one database (expert, mirror)",
    "imports.kind.koha": "Koha 25.11 — OAI-PMH, MARCXML (address of the OPAC; MARC flavour)",
    "imports.kind.atom": "AtoM 2.10 — OAI-PMH, Dublin Core (address of the site)",
    "imports.kind.collectiveaccess": (
        "CollectiveAccess 2.0 — GraphQL, dedicated account (expert, experimental)"
    ),
    "imports.add.ca": "CollectiveAccess source (CollectiveAccess kind only)",
    "imports.add.ca_help": (
        "The address is that of the Providence installation, over HTTPS (or on this "
        "machine), with its GraphQL services enabled. Silene reads it with a dedicated "
        "account, sends the public access codes with every request and reads every "
        "object, relation, collection and representation again: what is not public is "
        "removed, and an object that is not public stops the synchronisation with nothing "
        "published. In CollectiveAccess 2.0.12 such an account can still write: guard its "
        "password as you would an editor's. Synchronised in full only."
    ),
    "imports.add.ca_username": "Dedicated account: user name",
    "imports.add.ca_password": "Dedicated account: password",
    "imports.add.ca_token": "Or its token",
    "imports.add.ca_credentials_help": (
        "A user name and its password, or a token; never an administrator's account. "
        "Kept by Silene in a file only it reads, never shown again; deleted with the source."
    ),
    "imports.add.ca_access_codes": "Public access codes",
    "imports.add.ca_access_codes_help": (
        "1 (public_access) by default. Another code, separated by commas, publishes every "
        "object carrying it: a widening you acknowledge below."
    ),
    "imports.add.ca_acknowledge": (
        "I understand: every object with one of these access codes is published, and "
        "CollectiveAccess does not treat these codes as public."
    ),
    "imports.add.sru": "SRU source (SRU kind only)",
    "imports.add.sru_help": (
        "The address is that of one database: http://server:port/database. Silene reads "
        "the server's explain, lists every record with cql.allRecords and synchronises in "
        "full; a record the server no longer lists is withdrawn once the count read matches "
        "the server's."
    ),
    "imports.add.sru_format": "Record format",
    "imports.format.dc": "Dublin Core",
    "imports.format.marc21": "MARCXML — MARC 21",
    "imports.format.unimarc": "MARCXML — UNIMARC",
    "imports.add.sru_format_help": (
        "Silene asks for the schema the explain announces for this format, never a guessed name."
    ),
    "imports.add.sru_id_index": "Exact identifier index (optional)",
    "imports.add.sru_id_index_help": (
        "A CQL index the explain announces, such as rec.id: before withdrawing a record, "
        "Silene asks for it again with it. Leave empty to rely on the count alone."
    ),
    "imports.add.sru_acknowledge": (
        "I understand: SRU knows neither public nor private, Silene publishes every record "
        "this database answers anonymously, including what the catalogue hides from its "
        "OPAC. Some index servers serve hidden records and internal notes (Koha with Zebra: "
        "bug 42952; for Koha, use its OAI-PMH provider, 25.11.05 or later). I checked what "
        "the server answers."
    ),
    "imports.prefix.oai_dc": "oai_dc (Dublin Core, universal)",
    "imports.prefix.lido": "lido (LIDO, museums)",
    "imports.prefix.marcxml": "marcxml (MARC)",
    "imports.flavor.marc21": "MARC21 (Library of Congress, Koha by default)",
    "imports.flavor.unimarc": "UNIMARC (BnF, PMB, many French-speaking libraries)",
    "imports.profile.library": "Library",
    "imports.profile.museum": "Museum",
    "imports.profile.archive": "Archive",
    "imports.profile.custom": "Custom",
    "imports.sources.heading": "Configured sources",
    "imports.table.never": "never",
    "imports.runs.heading": "Recent synchronisations",
    "imports.runs.source": "Source",
    "imports.runs.started": "Started",
    "imports.runs.finished": "Finished",
    "imports.runs.status": "State",
    "imports.runs.ingested": "Accepted",
    "imports.runs.failed": "Rejected",
    "imports.runs.error": "Error",
    "imports.state.queued": "queued",
    "imports.state.running": "running",
    "imports.state.paused": "paused",
    "imports.state.validating": "checking",
    "imports.state.ready": "ready",
    "imports.state.activated": "published",
    "imports.state.failed": "failed",
    "imports.state.cancelled": "cancelled",
    "imports.added": "Source added: {label}",
    "imports.queued": (
        "Synchronisation queued as task {job} ({mode}). It writes to Silene's own copy, never "
        "to your source."
    ),
    "imports.removed": "Source removed.",
    "imports.error.label": (
        "A label is required, and the address of an OAI-PMH, Omeka S or SRU source."
    ),
    "imports.error.kind": "Unknown kind of import.",
    "imports.error.profile": "Unknown collection profile.",
    "imports.error.flavor": "Unknown MARC flavour.",
    "imports.error.prefix": "Unsupported metadata prefix.",
    "imports.error.schedule": "Unknown pace.",
    "imports.error.not_found": "This import source does not exist (any more).",
    "imports.error.sru_format": "Choose the record format of the SRU source.",
    "imports.error.sru_index": "The identifier index is a CQL index name, such as rec.id.",
    "imports.error.ca_transport": (
        "A CollectiveAccess account is only sent over HTTPS (or to this machine): use an "
        "https:// address."
    ),
    "imports.error.ca_codes": (
        "Access codes are positive whole numbers separated by commas (1 by default; 0 means "
        "not accessible to the public)."
    ),
    "imports.error.ca_credentials": (
        "Give the dedicated account's user name and password, or its token (not both)."
    ),
    # Help: the simple glossary
    "help.title": "Help and glossary",
    "help.lead": "The words of this console, in plain language.",
    "help.term.source": "Source",
    "help.def.source": (
        "The catalogue Silene publishes from: an Omeka S site, an OAI-PMH repository, a file, "
        "or a search engine in the expert configuration."
    ),
    "help.term.collection": "Collection",
    "help.def.collection": (
        "A set of records of the source. You choose which collections are published."
    ),
    "help.term.record": "Record",
    "help.def.record": "A single entry — a book, an object, a photograph, a file — of your catalogue.",
    "help.term.copy": "Copy",
    "help.def.copy": (
        "The records Silene keeps on its own disk, read from the source, so that the public "
        "never reaches your source itself."
    ),
    "help.term.synchronisation": "Synchronisation",
    "help.def.synchronisation": (
        "Silene reading the source again to bring its copy up to date. Silene never writes to "
        "your source."
    ),
    "help.term.publication": "Publication",
    "help.def.publication": (
        "What Silene serves to the public, and to whom: not published, private, partners or public."
    ),
    "help.term.access": "Access",
    "help.def.access": (
        "Private: only the keys allowed to preview. Partners: every call needs a partner key. "
        "Public: anyone, without a key."
    ),
    "help.term.key": "API key",
    "help.def.key": (
        "A secret given to one partner. Silene keeps only its fingerprint, and shows it once, "
        "on creation."
    ),
    "help.term.suspension": "Suspension",
    "help.def.suspension": (
        "Stops the publication at once, everywhere, until you resume it from the dashboard."
    ),
    "help.term.revision": "Version of the configuration",
    "help.def.revision": (
        "Each change of the configuration is kept as a numbered version, to which you can come "
        "back."
    ),
    "help.term.backup": "Backup",
    "help.def.backup": (
        "An archive of Silene's data, to restore on this computer or another. It never holds "
        "the source's credentials."
    ),
    "help.term.expert": "Expert mode",
    "help.def.expert": (
        "The advanced settings, in technical words, for search engines run by an IT team. "
        "The expert glossary explains its words."
    ),
    # Help: the expert glossary
    "help.expert.title": "Expert glossary",
    "help.expert.lead": "The technical words of the expert configuration.",
    "help.expert.back": "Back to the glossary",
    "help.expert.term.backend": "Backend",
    "help.expert.def.backend": (
        "The search engine that stores your records: Elasticsearch, OpenSearch or Solr. "
        "Silene reads it and never writes to it."
    ),
    "help.expert.term.index": "Index",
    "help.expert.def.index": (
        "The pool of records inside the engine (a Solr core or collection). One Silene "
        "exposes one index."
    ),
    "help.expert.term.mapping": "Mapping",
    "help.expert.def.mapping": (
        "The correspondence between the fields of the engine (such as creator_csv) and the "
        "public fields Silene exposes (such as creators)."
    ),
    "help.expert.term.facet": "Facet",
    "help.expert.def.facet": (
        "A count of the records by value — per type, per language — that callers use to build "
        "navigation."
    ),
    "help.expert.term.security_profile": "Security profile",
    "help.expert.def.security_profile": (
        "Limits applied to every public request: page size, number of facets, pagination "
        "depth. Prudent is the default; Standard is looser."
    ),
    "help.expert.term.public_mode": "Access mode",
    "help.expert.def.public_mode": (
        "Who may call /v1/*: anyone, partners with a key, or the keys allowed to preview."
    ),
    "help.expert.term.rate_limit": "Rate limit",
    "help.expert.def.rate_limit": (
        "How many requests one caller may make per period: keeps the engine safe from a "
        "misbehaving integrator."
    ),
    "help.expert.term.draft": "Draft",
    "help.expert.def.draft": (
        "The configuration being prepared by the expert configuration. Nothing changes until "
        "you publish it."
    ),
    "help.expert.term.yaml": "YAML",
    "help.expert.def.yaml": (
        "The text format of Silene's configuration file. The console spares you from editing it."
    ),
    "help.expert.term.env_var": "Environment variable (env var)",
    "help.expert.def.env_var": (
        "A setting given to Silene by its service (SILENE_*), such as the name of the "
        "variable that holds the engine's password."
    ),
    # Setup home page
    "setup.language.title": "Language of the console",
    "setup.language.lead": (
        "Your choice applies to you at once. Making it the default for every visitor (the "
        "console and the public home page) is a change of the configuration, shown before it "
        "is made."
    ),
    "setup.language.legend": "Language",
    "setup.language.submit": "Choose",
    "setup.language.unsupported": "This language is not offered.",
    "setup.language.preview.title": "Also make it the default for every visitor?",
    "setup.language.preview.lead": (
        "Your console is now in this language. The default language is a setting of the "
        "configuration: it changes the language of anyone who has not chosen one."
    ),
    "setup.language.preview.now": "Default today",
    "setup.language.preview.after": "Default after the change",
    "setup.language.preview.submit": "Make it the default",
    "setup.language.preview.keep": "Keep it for me only",
    "setup.language.default_saved": "The default language of the console is saved.",
    "setup.expert.title": "Expert configuration",
    "setup.expert.lead": (
        "For a collection in Elasticsearch, OpenSearch or Solr, run by an IT team: eight steps "
        "in the technical words of the engine."
    ),
    "setup.expert.active": (
        "A configuration is active: the service keeps running on it until you publish a new one."
    ),
    "setup.expert.resume_lead": (
        "You started an expert configuration earlier: continue where you left off, or start over."
    ),
    "setup.expert.resume": "Resume at the step: {step}",
    "setup.expert.discard": "Discard the draft and start over",
    "setup.expert.start": "Start the expert configuration",
}

FR: dict[str, str] = {
    # Navigation et modes
    "admin.nav.expert": "Mode expert",
    "admin.nav.expert_setup": "Configuration experte",
    "admin.nav.expert_help": "Glossaire expert",
    "admin.expert.label": "Mode expert.",
    "admin.expert.lead": (
        "Réglages avancés, dans le vocabulaire technique des moteurs de recherche et de l'API. "
        "Rien ici n'est nécessaire pour publier un site Omeka S, un catalogue OAI-PMH ou un "
        "fichier."
    ),
    "admin.expert.back": "Revenir au mode simple",
    # Connexion
    "login.title": "Connexion à la console",
    "login.lead": "Utilisez votre clé d'administration pour ouvrir la console.",
    "login.key": "Clé d'administration",
    "login.submit": "Se connecter",
    # Formulaire de configuration (expert)
    "config.title": "Configuration",
    "config.lead": (
        "Réglages principaux de la configuration active. Enregistrer écrit une nouvelle "
        "version, que garde la page Historique."
    ),
    "config.backend_url": "URL du moteur",
    "config.backend_index": "Index source",
    "config.security_profile": "Profil de sécurité",
    "config.publication": (
        "Publication : {status} (révision {revision}). Le mode d'accès et les usages des "
        "champs se règlent dans la configuration experte ; la suspension, au tableau de bord."
    ),
    "config.sqlite_path": "Chemin de la base d'état",
    "config.default_language": "Langue par défaut de l'interface",
    "config.default_language.auto": "Automatique (le navigateur du visiteur, sinon l'anglais)",
    "config.allow_empty_query": "Autoriser une requête vide",
    "config.yes": "Oui",
    "config.no": "Non",
    "config.page_size_default": "Taille de page par défaut",
    "config.page_size_max": "Taille de page la plus grande",
    "config.max_depth": "Profondeur de pagination la plus grande",
    "config.advanced": "Réglages avancés",
    "address_scope.label": "Serveur du réseau interne (intranet)",
    "address_scope.help": (
        "Cochez seulement si cette adresse, un nom complet comme catalogue.exemple.fr, mène à "
        "votre serveur sur le réseau interne de l'établissement. Inutile pour localhost, une "
        "adresse comme 10.0.0.5, un nom sans point, ou un nom finissant par .local, .internal "
        "ou .home.arpa."
    ),
    "imports.add.advanced": "Réglages avancés",
    "config.submit": "Enregistrer la configuration",
    "config.saved": "Configuration enregistrée.",
    "config.error.unsaved": (
        "La configuration n'a pas pu être enregistrée. Vérifiez les valeurs ; les journaux du "
        "serveur en disent plus."
    ),
    # Clés d'API
    "keys.title": "Clés d'API",
    "keys.lead": (
        "Chaque partenaire reçoit sa propre clé. Silene n'en garde qu'une empreinte, et montre "
        "le secret une seule fois, à sa création."
    ),
    "keys.label": "Nom de la clé",
    "keys.may": "Cette clé peut",
    "keys.cap.search": "chercher et lire les notices",
    "keys.cap.csv": "exporter un tableur (CSV)",
    "keys.cap.oai": "moissonner en OAI-PMH",
    "keys.cap.preview": "prévisualiser une publication privée",
    "keys.quota.label": "Requêtes par période",
    "keys.quota.default": "par défaut",
    "keys.create": "Créer la clé",
    "keys.new.created": "Nouvelle clé créée :",
    "keys.new.secret": "Secret (copiez-le maintenant) :",
    "keys.col.label": "Nom",
    "keys.col.role": "Rôle",
    "keys.col.may": "Peut",
    "keys.col.quota": "Quota",
    "keys.col.status": "État",
    "keys.col.created": "Créée le",
    "keys.col.last_used": "Dernier usage",
    "keys.col.actions": "Actions",
    "keys.role.admin": "administration",
    "keys.role.public": "partenaire",
    "keys.status.active": "active",
    "keys.status.suspended": "suspendue",
    "keys.status.revoked": "révoquée",
    "keys.action.activate": "Activer",
    "keys.action.suspend": "Suspendre",
    "keys.action.revoke": "Révoquer",
    "keys.action.rotate": "Renouveler",
    "keys.action.rotate.title": "Créer un nouveau secret et révoquer l'ancien",
    "keys.action.save_access": "Enregistrer l'accès",
    "keys.created": "Clé créée. Copiez son secret maintenant : il ne sera plus montré.",
    "keys.access_updated": "Accès de la clé {key} mis à jour.",
    "keys.rotated": (
        "Clé {key} renouvelée. Copiez le nouveau secret maintenant : il ne sera plus montré. "
        "Les sessions ouvertes avec cette clé ont été fermées."
    ),
    "keys.error.create": "La clé n'a pas pu être créée. Les journaux du serveur en disent plus.",
    # Correspondance des champs (expert)
    "mapping.title": "Mapping et exposition",
    "mapping.lead": (
        "Comment chaque champ public est lu dans la source, et ce que l'API publique permet "
        "d'en faire. La configuration experte le modifie."
    ),
    "mapping.fields": "Champs publics mappés",
    "mapping.col.field": "Champ public",
    "mapping.col.mode": "Mode",
    "mapping.col.source": "Champ source",
    "mapping.col.criticality": "Importance",
    "mapping.criticality.required": "obligatoire",
    "mapping.criticality.recommended": "recommandé",
    "mapping.criticality.optional": "facultatif",
    "mapping.filters": "Filtres autorisés",
    "mapping.facets": "Facettes autorisées",
    "mapping.sorts": "Tris autorisés",
    "mapping.include": "Champs qu'un appelant peut demander",
    # Activité récente (expert)
    "usage.title": "Activité récente",
    "usage.lead": "Les cent dernières requêtes à l'API publique, les plus récentes d'abord.",
    "usage.col.date": "Date",
    "usage.col.endpoint": "Point d'accès",
    "usage.col.method": "Méthode",
    "usage.col.status": "Statut",
    "usage.col.subject": "Appelant",
    "usage.col.error": "Code d'erreur",
    "usage.col.latency": "Latence (ms)",
    "usage.empty": "Aucune requête pour l'instant.",
    # Imports de données (expert)
    "imports.add.label_placeholder": "Mon catalogue",
    "imports.add.kind_help": (
        "OAI-PMH — Dublin Core convient à tout catalogue de bibliothèque doté d'OAI. Les "
        "variantes LIDO conviennent aux logiciels de musée (Axiell, Micromusée, TMS, Mobydoc). "
        "MARC et MARCXML conviennent aux bibliothèques qui exportent des fichiers MARC (Koha, "
        "PMB, Orphée, Aleph, Symphony). EAD convient aux instruments de recherche d'archives "
        "(AtoM, Mnesys, Ligeo, ArchivesSpace, PLEADE). CSV convient aux logiciels qui "
        "n'exportent que des tableurs : enregistrez en CSV UTF-8 avec une colonne id."
    ),
    "imports.add.url": (
        "URL du point d'accès OAI-PMH, adresse Omeka S ou CollectiveAccess, ou adresse "
        "d'une base SRU"
    ),
    "imports.add.url_help": (
        "Pour l'OAI-PMH, l'URL de base qui répond à ?verb=Identify : Silene publie ce qu'elle "
        "sert anonymement (certains SIGB servent en OAI les notices masquées à l'OPAC, par "
        "exemple Koha avant 25.11.05 ; d'autres servent davantage aux adresses en qui ils ont "
        "confiance, comme les privileged_networks de CollectiveAccess : celle de Silene ne "
        "doit pas en faire partie). Une source CollectiveAccess est l'adresse de son "
        "installation. Une source fichier n'en a pas besoin : son fichier "
        "est envoyé à POST /admin/v1/imports/upload?source_id=…"
    ),
    "imports.add.prefix": "Préfixe de métadonnées",
    "imports.add.prefix_scope": "(OAI-PMH Dublin Core seulement)",
    "imports.add.prefix_help": (
        "Utilisé seulement par le type OAI-PMH Dublin Core ; les autres types le fixent eux-mêmes."
    ),
    "imports.add.flavor": "Variante MARC",
    "imports.add.flavor_scope": "(types MARC et MARCXML seulement)",
    "imports.add.flavor_help": (
        "Indique comment lire les zones (245$a ou 200$a pour le titre, 100$a ou 700$a pour "
        "l'auteur, …)."
    ),
    "imports.add.set": "Ensemble (facultatif, OAI-PMH seulement)",
    "imports.add.set_help": (
        "Un identifiant d'ensemble (set) OAI-PMH, pour ne moissonner qu'une partie de l'entrepôt."
    ),
    "imports.add.profile": "Profil de collection",
    "imports.add.profile_help": "Les imports LIDO vont en général avec le profil musée.",
    "imports.add.schedule_help": (
        "Silene lance l'import au rythme choisi. Gardez le mode manuel pour un catalogue "
        "ponctuel ; choisissez un rythme pour un catalogue qui évolue."
    ),
    "imports.kind.oaipmh": "OAI-PMH — Dublin Core (tout catalogue de bibliothèque ou OAI)",
    "imports.kind.oaipmh_lido": "OAI-PMH — LIDO (musées)",
    "imports.kind.oaipmh_marcxml": "OAI-PMH — MARCXML (Koha, Aleph, Symphony…)",
    "imports.kind.oaipmh_ead": "OAI-PMH — EAD (archives : AtoM, Ligeo…)",
    "imports.kind.lido_file": "LIDO — fichier XML",
    "imports.kind.marc_file": "MARC — fichier binaire .mrc (ISO 2709)",
    "imports.kind.marcxml_file": "MARCXML — fichier XML",
    "imports.kind.csv_file": "CSV — tableur à colonnes nommées",
    "imports.kind.ead_file": "EAD — fichier XML (instrument de recherche)",
    "imports.kind.dc_xml_file": "Dublin Core — fichier XML",
    "imports.kind.omeka_s": "Omeka S — API publique (adresse du site)",
    "imports.kind.sru": "SRU 1.1 / 1.2 — une base (expert, miroir)",
    "imports.kind.koha": "Koha 25.11 — OAI-PMH, MARCXML (adresse de l'OPAC ; variante MARC)",
    "imports.kind.atom": "AtoM 2.10 — OAI-PMH, Dublin Core (adresse du site)",
    "imports.kind.collectiveaccess": (
        "CollectiveAccess 2.0 — GraphQL, compte dédié (expert, expérimental)"
    ),
    "imports.add.ca": "Source CollectiveAccess (type CollectiveAccess seulement)",
    "imports.add.ca_help": (
        "L'adresse est celle de l'installation Providence, en HTTPS (ou sur cette machine), "
        "avec ses services GraphQL activés. Silene la lit avec un compte dédié, envoie les "
        "codes d'accès publics à chaque requête et relit chaque objet, relation, collection "
        "et représentation : ce qui n'est pas public est retiré, et un objet non public "
        "arrête la synchronisation sans rien publier. Dans CollectiveAccess 2.0.12, un tel "
        "compte peut encore écrire : protégez son mot de passe comme celui d'un "
        "éditeur. Synchronisation en entier seulement."
    ),
    "imports.add.ca_username": "Compte dédié : identifiant",
    "imports.add.ca_password": "Compte dédié : mot de passe",
    "imports.add.ca_token": "Ou son jeton",
    "imports.add.ca_credentials_help": (
        "Un identifiant et son mot de passe, ou un jeton ; jamais le compte d'un "
        "administrateur. Gardé par Silene dans un fichier qu'elle seule lit, jamais "
        "réaffiché ; supprimé avec la source."
    ),
    "imports.add.ca_access_codes": "Codes d'accès publics",
    "imports.add.ca_access_codes_help": (
        "1 (public_access) par défaut. Un autre code, séparé par des virgules, publie chaque "
        "objet qui le porte : un élargissement que vous reconnaissez ci-dessous."
    ),
    "imports.add.ca_acknowledge": (
        "J'ai compris : chaque objet portant l'un de ces codes d'accès est publié, et "
        "CollectiveAccess ne traite pas ces codes comme publics."
    ),
    "imports.add.sru": "Source SRU (type SRU seulement)",
    "imports.add.sru_help": (
        "L'adresse est celle d'une base : http://serveur:port/base. Silene lit l'explain du "
        "serveur, liste chaque notice avec cql.allRecords et synchronise en entier ; une "
        "notice que le serveur ne liste plus est retirée une fois le compte lu égal à celui "
        "du serveur."
    ),
    "imports.add.sru_format": "Format des notices",
    "imports.format.dc": "Dublin Core",
    "imports.format.marc21": "MARCXML — MARC 21",
    "imports.format.unimarc": "MARCXML — UNIMARC",
    "imports.add.sru_format_help": (
        "Silene demande le schéma que l'explain annonce pour ce format, jamais un nom deviné."
    ),
    "imports.add.sru_id_index": "Index d'identifiant exact (facultatif)",
    "imports.add.sru_id_index_help": (
        "Un index CQL annoncé par l'explain, comme rec.id : avant de retirer une notice, "
        "Silene la redemande avec lui. Laisser vide pour s'en tenir au compte."
    ),
    "imports.add.sru_acknowledge": (
        "J'ai compris : SRU ne connaît ni public ni privé, Silene publie chaque notice que "
        "cette base répond anonymement, y compris ce que le catalogue masque à son OPAC. "
        "Certains serveurs d'index servent notices masquées et notes internes (Koha avec "
        "Zebra : bogue 42952 ; pour Koha, utilisez son entrepôt OAI-PMH, 25.11.05 ou plus). "
        "J'ai vérifié ce que le serveur répond."
    ),
    "imports.prefix.oai_dc": "oai_dc (Dublin Core, universel)",
    "imports.prefix.lido": "lido (LIDO, musées)",
    "imports.prefix.marcxml": "marcxml (MARC)",
    "imports.flavor.marc21": "MARC21 (Bibliothèque du Congrès, Koha par défaut)",
    "imports.flavor.unimarc": "UNIMARC (BnF, PMB, nombreuses bibliothèques francophones)",
    "imports.profile.library": "Bibliothèque",
    "imports.profile.museum": "Musée",
    "imports.profile.archive": "Archives",
    "imports.profile.custom": "Personnalisé",
    "imports.sources.heading": "Sources configurées",
    "imports.table.never": "jamais",
    "imports.runs.heading": "Synchronisations récentes",
    "imports.runs.source": "Source",
    "imports.runs.started": "Début",
    "imports.runs.finished": "Fin",
    "imports.runs.status": "État",
    "imports.runs.ingested": "Acceptées",
    "imports.runs.failed": "Rejetées",
    "imports.runs.error": "Erreur",
    "imports.state.queued": "en attente",
    "imports.state.running": "en cours",
    "imports.state.paused": "en pause",
    "imports.state.validating": "vérification",
    "imports.state.ready": "prête",
    "imports.state.activated": "publiée",
    "imports.state.failed": "échouée",
    "imports.state.cancelled": "annulée",
    "imports.added": "Source ajoutée : {label}",
    "imports.queued": (
        "Synchronisation mise en file comme tâche {job} ({mode}). Elle écrit dans la copie "
        "propre à Silene, jamais dans votre source."
    ),
    "imports.removed": "Source supprimée.",
    "imports.error.label": (
        "Un libellé est obligatoire, ainsi que l'adresse d'une source OAI-PMH, Omeka S ou SRU."
    ),
    "imports.error.kind": "Type d'import inconnu.",
    "imports.error.profile": "Profil de collection inconnu.",
    "imports.error.flavor": "Variante MARC inconnue.",
    "imports.error.prefix": "Préfixe de métadonnées non pris en charge.",
    "imports.error.schedule": "Rythme inconnu.",
    "imports.error.not_found": "Cette source d'import n'existe pas (ou plus).",
    "imports.error.sru_format": "Choisissez le format des notices de la source SRU.",
    "imports.error.sru_index": "L'index d'identifiant est un nom d'index CQL, comme rec.id.",
    "imports.error.ca_transport": (
        "Un compte CollectiveAccess n'est envoyé qu'en HTTPS (ou à cette machine) : "
        "utilisez une adresse https://."
    ),
    "imports.error.ca_codes": (
        "Les codes d'accès sont des nombres entiers positifs séparés par des virgules (1 par "
        "défaut ; 0 signifie non accessible au public)."
    ),
    "imports.error.ca_credentials": (
        "Donnez l'identifiant et le mot de passe du compte dédié, ou son jeton (pas les deux)."
    ),
    # Aide : le glossaire simple
    "help.title": "Aide et glossaire",
    "help.lead": "Les mots de cette console, en langage courant.",
    "help.term.source": "Source",
    "help.def.source": (
        "Le catalogue que Silene publie : un site Omeka S, un entrepôt OAI-PMH, un fichier, "
        "ou un moteur de recherche dans la configuration experte."
    ),
    "help.term.collection": "Collection",
    "help.def.collection": (
        "Un ensemble de notices de la source. Vous choisissez les collections publiées."
    ),
    "help.term.record": "Notice",
    "help.def.record": (
        "Une entrée de votre catalogue : un livre, un objet, une photographie, un dossier."
    ),
    "help.term.copy": "Copie",
    "help.def.copy": (
        "Les notices que Silene garde sur son propre disque, lues dans la source, pour que le "
        "public n'atteigne jamais votre source elle-même."
    ),
    "help.term.synchronisation": "Synchronisation",
    "help.def.synchronisation": (
        "Silene relit la source pour mettre sa copie à jour. Silene n'écrit jamais dans votre "
        "source."
    ),
    "help.term.publication": "Publication",
    "help.def.publication": (
        "Ce que Silene sert au public, et à qui : non publiée, privée, partenaires ou publique."
    ),
    "help.term.access": "Accès",
    "help.def.access": (
        "Privé : seules les clés autorisées à prévisualiser. Partenaires : chaque appel "
        "demande une clé de partenaire. Public : tout le monde, sans clé."
    ),
    "help.term.key": "Clé d'API",
    "help.def.key": (
        "Un secret remis à un partenaire. Silene n'en garde que l'empreinte, et le montre une "
        "seule fois, à sa création."
    ),
    "help.term.suspension": "Suspension",
    "help.def.suspension": (
        "Arrête aussitôt la publication, partout, jusqu'à ce que vous la repreniez depuis le "
        "tableau de bord."
    ),
    "help.term.revision": "Version de la configuration",
    "help.def.revision": (
        "Chaque modification de la configuration est gardée comme une version numérotée, à "
        "laquelle vous pouvez revenir."
    ),
    "help.term.backup": "Sauvegarde",
    "help.def.backup": (
        "Une archive des données de Silene, à restaurer sur cet ordinateur ou un autre. Elle "
        "ne contient jamais les identifiants de la source."
    ),
    "help.term.expert": "Mode expert",
    "help.def.expert": (
        "Les réglages avancés, en termes techniques, pour les moteurs de recherche gérés par "
        "un service informatique. Le glossaire expert en explique les mots."
    ),
    # Aide : le glossaire expert
    "help.expert.title": "Glossaire expert",
    "help.expert.lead": "Les mots techniques de la configuration experte.",
    "help.expert.back": "Revenir au glossaire",
    "help.expert.term.backend": "Moteur (backend)",
    "help.expert.def.backend": (
        "Le moteur de recherche qui contient vos notices : Elasticsearch, OpenSearch ou Solr. "
        "Silene le lit et n'y écrit jamais."
    ),
    "help.expert.term.index": "Index",
    "help.expert.def.index": (
        "L'ensemble des notices dans le moteur (un cœur ou une collection Solr). Un Silene "
        "expose un index."
    ),
    "help.expert.term.mapping": "Mapping",
    "help.expert.def.mapping": (
        "La correspondance entre les champs du moteur (comme creator_csv) et les champs "
        "publics que Silene expose (comme creators)."
    ),
    "help.expert.term.facet": "Facette",
    "help.expert.def.facet": (
        "Un décompte des notices par valeur — par type, par langue — dont les appelants se "
        "servent pour construire une navigation."
    ),
    "help.expert.term.security_profile": "Profil de sécurité",
    "help.expert.def.security_profile": (
        "Les limites appliquées à chaque requête publique : taille de page, nombre de "
        "facettes, profondeur de pagination. Prudent par défaut ; Standard est plus souple."
    ),
    "help.expert.term.public_mode": "Mode d'accès",
    "help.expert.def.public_mode": (
        "Qui peut appeler /v1/* : tout le monde, les partenaires munis d'une clé, ou les clés "
        "autorisées à prévisualiser."
    ),
    "help.expert.term.rate_limit": "Limite de débit",
    "help.expert.def.rate_limit": (
        "Combien de requêtes un appelant peut faire par période : protège le moteur d'un "
        "intégrateur mal réglé."
    ),
    "help.expert.term.draft": "Brouillon",
    "help.expert.def.draft": (
        "La configuration en préparation dans la configuration experte. Rien ne change avant "
        "que vous la publiiez."
    ),
    "help.expert.term.yaml": "YAML",
    "help.expert.def.yaml": (
        "Le format texte du fichier de configuration de Silene. La console vous évite de le "
        "modifier."
    ),
    "help.expert.term.env_var": "Variable d'environnement (env var)",
    "help.expert.def.env_var": (
        "Un réglage donné à Silene par son service (SILENE_*), comme le nom de la variable qui "
        "contient le mot de passe du moteur."
    ),
    # Page d'accueil de la configuration
    "setup.language.title": "Langue de la console",
    "setup.language.lead": (
        "Votre choix s'applique aussitôt à vous. En faire la langue par défaut de tous les "
        "visiteurs (la console et la page d'accueil publique) est une modification de la "
        "configuration, montrée avant d'être faite."
    ),
    "setup.language.legend": "Langue",
    "setup.language.submit": "Choisir",
    "setup.language.unsupported": "Cette langue n'est pas proposée.",
    "setup.language.preview.title": "En faire aussi la langue par défaut de tous les visiteurs ?",
    "setup.language.preview.lead": (
        "Votre console est maintenant dans cette langue. La langue par défaut est un réglage "
        "de la configuration : elle change la langue de quiconque n'en a pas choisi."
    ),
    "setup.language.preview.now": "Langue par défaut aujourd'hui",
    "setup.language.preview.after": "Langue par défaut après la modification",
    "setup.language.preview.submit": "En faire la langue par défaut",
    "setup.language.preview.keep": "La garder pour moi seulement",
    "setup.language.default_saved": "La langue par défaut de la console est enregistrée.",
    "setup.expert.title": "Configuration experte",
    "setup.expert.lead": (
        "Pour une collection dans Elasticsearch, OpenSearch ou Solr, gérée par un service "
        "informatique : huit étapes dans le vocabulaire technique du moteur."
    ),
    "setup.expert.active": (
        "Une configuration est active : le service continue de fonctionner sur elle jusqu'à "
        "ce que vous en publiiez une nouvelle."
    ),
    "setup.expert.resume_lead": (
        "Vous avez commencé une configuration experte : reprenez où vous en étiez, ou recommencez."
    ),
    "setup.expert.resume": "Reprendre à l'étape : {step}",
    "setup.expert.discard": "Abandonner le brouillon et recommencer",
    "setup.expert.start": "Commencer la configuration experte",
}
