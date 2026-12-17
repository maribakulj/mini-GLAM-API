"""The expert configuration, English and French (decision I-36, lot L6-e).

The generic wizard in eight steps, for a collection held in
Elasticsearch, OpenSearch or Solr: the only place of the console where
the technical vocabulary of the engines is used (spec V1 §5.1).
"""

from __future__ import annotations

EN: dict[str, str] = {
    "expert.title": "Expert configuration",
    "expert.lead": (
        "For a collection in Elasticsearch, OpenSearch or Solr. Nothing reaches the active "
        "configuration before the last step."
    ),
    "expert.step.backend": "1. Engine",
    "expert.step.source": "2. Index",
    "expert.step.mapping": "3. Mapping",
    "expert.step.security": "4. Access",
    "expert.step.exposure": "5. Fields",
    "expert.step.keys": "6. Keys",
    "expert.step.test": "7. Test",
    "expert.step.done": "8. Publish",
    "expert.save_next": "Save and continue",
    "expert.back": "Back",
    "expert.continue": "Continue",
    "expert.engine.elasticsearch": "Elasticsearch",
    "expert.engine.opensearch": "OpenSearch",
    "expert.engine.solr": "Apache Solr",
    "expert.engine.mirror": "Silene's copy",
    "expert.engine.elasticsearch.versions": "Elasticsearch (7.x or later)",
    "expert.engine.opensearch.versions": "OpenSearch (1.x or later)",
    "expert.engine.solr.versions": "Apache Solr (9.x or 10.x)",
    # Step 1
    "expert.backend.title": "Step 1 — Connect to your search engine",
    "expert.backend.lead": (
        "Silene does not host this data: point it at the engine you already run "
        "(Elasticsearch, OpenSearch or Apache Solr). Silene only reads from it."
    ),
    "expert.backend.discover": "Detect an engine on this machine",
    "expert.backend.discover_help": (
        "Tries this machine on the usual ports (9200 for Elasticsearch and OpenSearch, 8983 "
        "for Solr), and the hosts listed in SILENE_DISCOVERY_HOSTS. No credentials are sent."
    ),
    "expert.backend.results": "Detection results",
    "expert.backend.col.url": "URL",
    "expert.backend.col.detected": "Detected",
    "expert.backend.col.status": "State",
    "expert.backend.col.action": "Action",
    "expert.backend.reachable": "reachable",
    "expert.backend.needs_auth": "needs credentials",
    "expert.backend.unsupported": "version not supported",
    "expert.backend.unreachable": "not reachable",
    "expert.backend.use": "Use this URL",
    "expert.backend.engine": "Engine",
    "expert.backend.engine_help": (
        "The software your index runs on. If unsure, ask whoever set up the server."
    ),
    "expert.backend.url": "Engine URL",
    "expert.backend.url_help": (
        "The full URL, with scheme and port. Credentials never go in the URL: use the "
        "authentication below."
    ),
    "expert.backend.url_solr": (
        "For Solr, the server address without /solr, such as http://localhost:8983: Silene "
        "adds /solr itself. The core or collection is chosen at the next step."
    ),
    "expert.backend.auth": "Authentication",
    "expert.backend.auth_mode": "Mode",
    "expert.backend.auth.none": "None (open engine)",
    "expert.backend.auth.basic": "Basic (user name and password)",
    "expert.backend.auth.bearer": "Bearer token",
    "expert.backend.auth.api_key": "Elasticsearch API key (base64, not for Solr)",
    "expert.backend.auth_help": (
        "Elasticsearch 8 and later have security on by default: choose Basic with the user "
        "and password your administrator gave you."
    ),
    "expert.backend.username": "User name",
    "expert.backend.username_scope": "(Basic only)",
    "expert.backend.password_env": "Password env var",
    "expert.backend.password_env_scope": "(Basic, recommended: the value is never saved)",
    "expert.backend.password": "Password",
    "expert.backend.password_scope": "(not recommended: kept apart from the configuration)",
    "expert.backend.password_help": (
        "Leave it empty if you set the env var above. A password already entered is kept "
        "from step to step even when this field is empty."
    ),
    "expert.backend.token_env": "Token env var",
    "expert.backend.token_env_scope": "(Bearer or API key, recommended)",
    "expert.backend.token": "Token",
    "expert.backend.token_scope": "(kept apart from the configuration)",
    "expert.backend.test": "Test the connection",
    "expert.backend.perimeter.question": (
        "This address leads to a machine of the institution's internal network. Is it your server?"
    ),
    "expert.backend.perimeter.yes": "Yes, it is our internal server",
    "expert.backend.perimeter.no": "No, correct the address",
    "expert.backend.perimeter.confirmed": (
        "Confirmed: this address is your server on the internal network (intranet)."
    ),
    "expert.backend.probe": "Connection test",
    "expert.backend.version": "Version detected:",
    "expert.backend.version.unreadable": (
        "not readable: the account has no cluster monitor privilege"
    ),
    "expert.backend.version.unknown": "unknown",
    "expert.backend.ok": "Connection successful.",
    "expert.backend.found": "Engines answering: {count}.",
    "expert.backend.found_none": "No engine answered. Type its URL below.",
    "expert.backend.error.unreachable": "Could not reach the engine: {reason}",
    "expert.backend.error.unexpected": (
        "Unexpected error while contacting the engine. Check the URL, the credentials and the "
        "server logs."
    ),
    "expert.backend.error.url_required": "The engine URL is required.",
    # Step 2
    "expert.source.title": "Step 2 — Choose the index",
    "expert.source.lead": (
        "The index (or Solr core or collection) holds the records Silene will expose. Scan "
        "the engine to list what it has; if nothing is listed, check that the credentials can "
        "read it."
    ),
    "expert.source.name": "Index name",
    "expert.source.name.solr": "Solr core or collection",
    "expert.source.name_help": "Type it, or choose it in the list below.",
    "expert.source.name_help.solr": (
        "The name of the Solr core (standalone Solr) or of the collection or alias "
        "(SolrCloud), as the Solr admin page shows it. Leave it empty and scan the engine to "
        "list them: a single one is chosen for you."
    ),
    "expert.source.listed": "Indices reported by the engine:",
    "expert.source.listed.solr": "Cores or collections reported by the engine:",
    "expert.source.scan": "Scan the engine",
    "expert.source.found": "Indices found: {indices}; fields found: {fields}.",
    "expert.source.found_cores": (
        "Solr cores or collections found: {count}. Choose one, then scan again to read its fields."
    ),
    "expert.source.error.scan": "Could not scan the engine: {reason}",
    "expert.source.error.unexpected": "Unexpected error while scanning the engine.",
    "expert.source.error.required": "Type or choose an index before continuing.",
    "expert.source.error.invalid": "This index name is not valid for this engine.",
    # Step 3
    "expert.mapping.title": "Step 3 — Map your fields to the public record",
    "expert.mapping.lead": (
        "Silene exposes every record in one public shape. Say which field of the index feeds "
        "each public field; a guess is filled in when a name matches"
    ),
    "expert.mapping.no_fields": (
        "No field of the index was read yet. Go back to step 2 and scan the engine."
    ),
    "expert.mapping.back_source": "Back to the index",
    "expert.mapping.profile": "Collection type",
    "expert.mapping.profile.library": "Library",
    "expert.mapping.profile.museum": "Museum",
    "expert.mapping.profile.archive": "Archive",
    "expert.mapping.profile.custom": "Custom (no guess)",
    "expert.mapping.apply_profile": "Apply and guess again",
    "expert.mapping.profile_help": (
        "Museum adds inventory number, medium, dimensions and IIIF manifest fields; Archive "
        "adds the fields of a finding aid."
    ),
    "expert.mapping.required": "Required: every record must have it.",
    "expert.mapping.recommended": (
        "Recommended: leave it empty if your records have no equivalent."
    ),
    "expert.mapping.source_field": "Index field",
    "expert.mapping.none": "(none)",
    "expert.mapping.mode": "Mode",
    "expert.mapping.submit": "Save the mapping",
    "expert.mapping.error.required": (
        "The id and type fields are required: choose an index field for each."
    ),
    # Step 4
    "expert.security.title": "Step 4 — Access and visibility",
    "expert.security.lead": (
        "A security profile caps what one public request may ask for (page size, number of "
        "facets, pagination depth). Prudent is the default; choose Standard only when the "
        "engine handles larger queries well."
    ),
    "expert.security.profile.prudent": "Prudent",
    "expert.security.profile.prudent.help": (
        "pages of 20 at most, 3 facets, limited pagination. Recommended for a new deployment."
    ),
    "expert.security.profile.standard": "Standard",
    "expert.security.profile.standard.help": (
        "pages of 100 at most, 5 facets. For established aggregator partners."
    ),
    "expert.security.access": "Who can use the public API once published?",
    "expert.security.access.private": "Private",
    "expert.security.access.private.help": (
        "only the keys allowed to preview. Recommended until you have checked the results."
    ),
    "expert.security.access.partners": "Partners",
    "expert.security.access.partners.help": "every call needs a partner key.",
    "expert.security.access.public": "Public",
    "expert.security.access.public.help": "anyone, without a key.",
    "expert.security.access.unpublished": "Not published",
    "expert.security.access.suspended": "Suspended",
    "expert.security.visibility": "How does Silene tell public records from internal ones?",
    "expert.security.visibility.lead": (
        "Having access to the index does not mean everything in it may be published. Without "
        "an answer here, publication stays blocked."
    ),
    "expert.security.visibility.field_predicate": "A field of each record says it is public",
    "expert.security.visibility.field": "Field",
    "expert.security.visibility.values": "Public values, separated by commas",
    "expert.security.visibility.field_help": (
        "Records without this field, or with another value, are never shown."
    ),
    "expert.security.visibility.verified": "This index only holds public records",
    "expert.security.visibility.evidence": "How was this checked?",
    "expert.security.visibility.evidence_example": (
        "Read-only account limited to the public alias, confirmed by the catalogue administrator"
    ),
    "expert.security.visibility.verified_help": ("An index called public is no proof on its own."),
    "expert.security.error.choose": (
        "Choose a security profile and an access mode before continuing."
    ),
    "expert.security.error.visibility": (
        "Say how Silene can tell public records from internal ones. Without it, publication "
        "is blocked."
    ),
    "expert.security.error.invalid": "This visibility rule is not valid.",
    # Step 5
    "expert.exposure.title": "Step 5 — Fields and uses",
    "expert.exposure.lead": (
        "Tick, for each mapped field, what the public API may do with it: show it, search in "
        "it, filter, count (facet), sort or suggest. A field with nothing ticked never leaves "
        "Silene, and is never used to find, count or order records. A field that appears "
        "later in the index is not published until you approve it here."
    ),
    "expert.exposure.field": "Field",
    "expert.exposure.cell": "{field}: {use}",
    "expert.exposure.help": (
        "Only one field can feed suggestions. Search, filter, facet and sort need a field "
        "mapped straight from one index field."
    ),
    "expert.exposure.error": "This choice cannot be published.",
    "expert.use.display": "show",
    "expert.use.search": "search",
    "expert.use.filter": "filter",
    "expert.use.facet": "facet",
    "expert.use.sort": "sort",
    "expert.use.suggest": "suggest",
    # Step 6
    "expert.keys.title": "Step 6 — First API key",
    "expert.keys.lead": (
        "Each integration gets its own named key (a partner aggregator, your own website). "
        "You can skip this step if the access is public."
    ),
    "expert.keys.may": (
        "This key may search and read records. Grant spreadsheet export or OAI-PMH harvesting "
        "later, on the API keys page."
    ),
    "expert.keys.may.private": (
        "This key may search and read records, and preview the private publication. Grant "
        "spreadsheet export or OAI-PMH harvesting later, on the API keys page."
    ),
    "expert.keys.created": "Key created: {key}",
    "expert.keys.secret": "Secret (copy it now, it will not be shown again):",
    "expert.keys.secret_gone": (
        "The secret was shown when the key was created and is no longer available here."
    ),
    "expert.keys.label_help": (
        "Letters, digits, dot, underscore or dash; 1 to 64 characters. Shown in the logs and "
        "on the dashboard, never to the public."
    ),
    "expert.keys.skip": "Skip this step",
    # Step 7
    "expert.test.title": "Step 7 — Live test",
    "expert.test.lead": (
        "Runs a small search with the whole configuration being prepared. It changes nothing: "
        "it confirms that the engine answers, that the index exists and that the mapping "
        "produces records."
    ),
    "expert.test.query": "Query (optional)",
    "expert.test.query_placeholder": "empty: every record",
    "expert.test.query_help": "A word from your catalogue is the quickest way to see a real record.",
    "expert.test.run": "Run the test",
    "expert.test.result": "Result",
    "expert.test.total": "Records found:",
    "expert.test.col.id": "Identifier",
    "expert.test.col.title": "Title",
    "expert.test.none": (
        "No record found: normal if the index is empty. Otherwise, try another query."
    ),
    "expert.test.done": "Test completed.",
    "expert.test.error.failed": "Test failed: {reason}",
    "expert.test.error.unexpected": (
        "Unexpected error while running the test. Check the URL and the credentials of step 1."
    ),
    # Step 8
    "expert.done.title": "Step 8 — Review and publish",
    "expert.done.lead": (
        "Look over this summary. Publishing approves this scope and switches the service onto "
        "it: engine, mapping, access mode, visibility rule and field uses apply at once."
    ),
    "expert.done.backend": "Engine",
    "expert.done.backend_at": "{engine} at",
    "expert.done.index": "Index",
    "expert.done.auth": "Authentication",
    "expert.done.profile": "Security profile",
    "expert.done.access": "Access",
    "expert.done.visibility": "Visibility",
    "expert.done.visibility.field": "records whose field {field} has the value {values}",
    "expert.done.visibility.verified": "the whole index (checked: {evidence})",
    "expert.done.visibility.none": "not declared: publication is blocked",
    "expert.done.uses": "Field uses",
    "expert.done.uses.default": "defaults",
    "expert.done.fields": "Mapped public fields",
    "expert.done.first_key": "First API key",
    "expert.done.publish": "Publish this configuration",
    "expert.done.error.build": "The draft does not make a valid configuration.",
    "expert.done.error.capability": (
        "The index cannot serve this configuration. Change the mapping, the field uses or the "
        "index, then publish again."
    ),
    "expert.done.error.verify": "The engine could not be checked before publishing: {reason}",
    "expert.done.error.publish": "Could not publish: {reason}",
    "expert.done.error.swap": "The configuration was saved, but the service could not switch to it.",
    # Published
    "expert.published.title": "Configuration published",
    "expert.published.lead": "Your API now runs on this configuration.",
    "expert.published.next": "What next",
    "expert.published.livez": "Check that the public API answers:",
    "expert.published.search": "Run a first search:",
    "expert.published.openapi": "Give your integrators the description of the API:",
    "expert.published.dashboard": (
        "Manage the keys, follow the activity and come back to this configuration from the "
        "dashboard."
    ),
    "expert.published.key": "Your first API key:",
    "expert.published.key_help": (
        "Its secret was shown once, when it was created. If it was lost, revoke the key and "
        "create a new one on the API keys page."
    ),
}

FR: dict[str, str] = {
    "expert.title": "Configuration experte",
    "expert.lead": (
        "Pour une collection dans Elasticsearch, OpenSearch ou Solr. Rien n'atteint la "
        "configuration active avant la dernière étape."
    ),
    "expert.step.backend": "1. Moteur",
    "expert.step.source": "2. Index",
    "expert.step.mapping": "3. Mapping",
    "expert.step.security": "4. Accès",
    "expert.step.exposure": "5. Champs",
    "expert.step.keys": "6. Clés",
    "expert.step.test": "7. Test",
    "expert.step.done": "8. Publication",
    "expert.save_next": "Enregistrer et continuer",
    "expert.back": "Retour",
    "expert.continue": "Continuer",
    "expert.engine.elasticsearch": "Elasticsearch",
    "expert.engine.opensearch": "OpenSearch",
    "expert.engine.solr": "Apache Solr",
    "expert.engine.mirror": "La copie de Silene",
    "expert.engine.elasticsearch.versions": "Elasticsearch (7.x ou ultérieur)",
    "expert.engine.opensearch.versions": "OpenSearch (1.x ou ultérieur)",
    "expert.engine.solr.versions": "Apache Solr (9.x ou 10.x)",
    # Étape 1
    "expert.backend.title": "Étape 1 — Se connecter au moteur de recherche",
    "expert.backend.lead": (
        "Silene n'héberge pas ces données : indiquez-lui le moteur que vous avez déjà "
        "(Elasticsearch, OpenSearch ou Apache Solr). Silene ne fait que le lire."
    ),
    "expert.backend.discover": "Détecter un moteur sur cette machine",
    "expert.backend.discover_help": (
        "Essaie cette machine sur les ports habituels (9200 pour Elasticsearch et OpenSearch, "
        "8983 pour Solr), et les hôtes listés dans SILENE_DISCOVERY_HOSTS. Aucun identifiant "
        "n'est envoyé."
    ),
    "expert.backend.results": "Résultats de la détection",
    "expert.backend.col.url": "URL",
    "expert.backend.col.detected": "Détecté",
    "expert.backend.col.status": "État",
    "expert.backend.col.action": "Action",
    "expert.backend.reachable": "joignable",
    "expert.backend.needs_auth": "identifiants nécessaires",
    "expert.backend.unsupported": "version non prise en charge",
    "expert.backend.unreachable": "injoignable",
    "expert.backend.use": "Utiliser cette URL",
    "expert.backend.engine": "Moteur",
    "expert.backend.engine_help": (
        "Le logiciel qui porte votre index. En cas de doute, demandez à qui a installé le serveur."
    ),
    "expert.backend.url": "URL du moteur",
    "expert.backend.url_help": (
        "L'URL complète, avec le protocole et le port. Les identifiants ne vont jamais dans "
        "l'URL : utilisez l'authentification ci-dessous."
    ),
    "expert.backend.url_solr": (
        "Pour Solr, l'adresse du serveur sans /solr, comme http://localhost:8983 : Silene "
        "ajoute /solr lui-même. Le cœur ou la collection se choisit à l'étape suivante."
    ),
    "expert.backend.auth": "Authentification",
    "expert.backend.auth_mode": "Mode",
    "expert.backend.auth.none": "Aucune (moteur ouvert)",
    "expert.backend.auth.basic": "Basic (nom d'utilisateur et mot de passe)",
    "expert.backend.auth.bearer": "Jeton Bearer",
    "expert.backend.auth.api_key": "Clé d'API Elasticsearch (base64, pas pour Solr)",
    "expert.backend.auth_help": (
        "Elasticsearch 8 et ultérieur ont la sécurité activée par défaut : choisissez Basic "
        "avec l'utilisateur et le mot de passe fournis par votre administrateur."
    ),
    "expert.backend.username": "Nom d'utilisateur",
    "expert.backend.username_scope": "(Basic seulement)",
    "expert.backend.password_env": "Env var du mot de passe",
    "expert.backend.password_env_scope": (
        "(Basic, recommandé : la valeur n'est jamais enregistrée)"
    ),
    "expert.backend.password": "Mot de passe",
    "expert.backend.password_scope": "(déconseillé : gardé à part de la configuration)",
    "expert.backend.password_help": (
        "Laissez-le vide si vous avez renseigné l'env var ci-dessus. Un mot de passe déjà "
        "saisi est gardé d'une étape à l'autre même si ce champ est vide."
    ),
    "expert.backend.token_env": "Env var du jeton",
    "expert.backend.token_env_scope": "(Bearer ou clé d'API, recommandé)",
    "expert.backend.token": "Jeton",
    "expert.backend.token_scope": "(gardé à part de la configuration)",
    "expert.backend.test": "Tester la connexion",
    "expert.backend.perimeter.question": (
        "Cette adresse mène à une machine du réseau interne de l'établissement. Est-ce bien "
        "votre serveur ?"
    ),
    "expert.backend.perimeter.yes": "Oui, c'est notre serveur interne",
    "expert.backend.perimeter.no": "Non, corriger l'adresse",
    "expert.backend.perimeter.confirmed": (
        "Confirmé : cette adresse est votre serveur du réseau interne (intranet)."
    ),
    "expert.backend.probe": "Test de connexion",
    "expert.backend.version": "Version détectée :",
    "expert.backend.version.unreadable": (
        "illisible : le compte n'a pas le privilège de supervision du cluster (monitor)"
    ),
    "expert.backend.version.unknown": "inconnue",
    "expert.backend.ok": "Connexion réussie.",
    "expert.backend.found": "Moteurs qui répondent : {count}.",
    "expert.backend.found_none": "Aucun moteur n'a répondu. Saisissez son URL ci-dessous.",
    "expert.backend.error.unreachable": "Le moteur est injoignable : {reason}",
    "expert.backend.error.unexpected": (
        "Erreur inattendue en contactant le moteur. Vérifiez l'URL, les identifiants et les "
        "journaux du serveur."
    ),
    "expert.backend.error.url_required": "L'URL du moteur est obligatoire.",
    # Étape 2
    "expert.source.title": "Étape 2 — Choisir l'index",
    "expert.source.lead": (
        "L'index (ou le cœur ou la collection Solr) contient les notices que Silene exposera. "
        "Analysez le moteur pour lister ce qu'il contient ; si rien n'apparaît, vérifiez que "
        "les identifiants permettent de le lire."
    ),
    "expert.source.name": "Nom de l'index",
    "expert.source.name.solr": "Cœur ou collection Solr",
    "expert.source.name_help": "Saisissez-le, ou choisissez-le dans la liste ci-dessous.",
    "expert.source.name_help.solr": (
        "Le nom du cœur Solr (Solr autonome) ou de la collection ou de l'alias (SolrCloud), "
        "tel que l'affiche la page d'administration de Solr. Laissez-le vide et analysez le "
        "moteur pour les lister : s'il n'y en a qu'un, il est choisi pour vous."
    ),
    "expert.source.listed": "Index signalés par le moteur :",
    "expert.source.listed.solr": "Cœurs ou collections signalés par le moteur :",
    "expert.source.scan": "Analyser le moteur",
    "expert.source.found": "Index trouvés : {indices} ; champs trouvés : {fields}.",
    "expert.source.found_cores": (
        "Cœurs ou collections Solr trouvés : {count}. Choisissez-en un, puis analysez de "
        "nouveau pour lire ses champs."
    ),
    "expert.source.error.scan": "Le moteur n'a pas pu être analysé : {reason}",
    "expert.source.error.unexpected": "Erreur inattendue en analysant le moteur.",
    "expert.source.error.required": "Saisissez ou choisissez un index avant de continuer.",
    "expert.source.error.invalid": "Ce nom d'index n'est pas valide pour ce moteur.",
    # Étape 3
    "expert.mapping.title": "Étape 3 — Mapper vos champs sur la notice publique",
    "expert.mapping.lead": (
        "Silene expose chaque notice sous une même forme publique. Indiquez quel champ de "
        "l'index alimente chaque champ public ; une proposition est faite quand un nom "
        "correspond"
    ),
    "expert.mapping.no_fields": (
        "Aucun champ de l'index n'a encore été lu. Revenez à l'étape 2 et analysez le moteur."
    ),
    "expert.mapping.back_source": "Revenir à l'index",
    "expert.mapping.profile": "Type de collection",
    "expert.mapping.profile.library": "Bibliothèque",
    "expert.mapping.profile.museum": "Musée",
    "expert.mapping.profile.archive": "Archives",
    "expert.mapping.profile.custom": "Personnalisé (sans proposition)",
    "expert.mapping.apply_profile": "Appliquer et proposer de nouveau",
    "expert.mapping.profile_help": (
        "Musée ajoute numéro d'inventaire, technique, dimensions et manifeste IIIF ; Archives "
        "ajoute les champs d'un instrument de recherche."
    ),
    "expert.mapping.required": "Obligatoire : chaque notice doit l'avoir.",
    "expert.mapping.recommended": (
        "Recommandé : laissez-le vide si vos notices n'ont pas d'équivalent."
    ),
    "expert.mapping.source_field": "Champ de l'index",
    "expert.mapping.none": "(aucun)",
    "expert.mapping.mode": "Mode",
    "expert.mapping.submit": "Enregistrer le mapping",
    "expert.mapping.error.required": (
        "Les champs id et type sont obligatoires : choisissez un champ de l'index pour chacun."
    ),
    # Étape 4
    "expert.security.title": "Étape 4 — Accès et visibilité",
    "expert.security.lead": (
        "Un profil de sécurité limite ce qu'une requête publique peut demander (taille de "
        "page, nombre de facettes, profondeur de pagination). Prudent est le profil par "
        "défaut ; ne choisissez Standard que si le moteur supporte bien des requêtes plus "
        "lourdes."
    ),
    "expert.security.profile.prudent": "Prudent",
    "expert.security.profile.prudent.help": (
        "pages de 20 au plus, 3 facettes, pagination limitée. Recommandé pour un nouveau "
        "déploiement."
    ),
    "expert.security.profile.standard": "Standard",
    "expert.security.profile.standard.help": (
        "pages de 100 au plus, 5 facettes. Pour des partenaires agrégateurs établis."
    ),
    "expert.security.access": "Qui pourra utiliser l'API publique une fois publiée ?",
    "expert.security.access.private": "Privé",
    "expert.security.access.private.help": (
        "seules les clés autorisées à prévisualiser. Recommandé tant que vous n'avez pas "
        "vérifié les résultats."
    ),
    "expert.security.access.partners": "Partenaires",
    "expert.security.access.partners.help": "chaque appel demande une clé de partenaire.",
    "expert.security.access.public": "Public",
    "expert.security.access.public.help": "tout le monde, sans clé.",
    "expert.security.access.unpublished": "Non publié",
    "expert.security.access.suspended": "Suspendu",
    "expert.security.visibility": (
        "Comment Silene distingue-t-il les notices publiques des notices internes ?"
    ),
    "expert.security.visibility.lead": (
        "Avoir accès à l'index ne veut pas dire que tout ce qu'il contient peut être publié. "
        "Sans réponse ici, la publication reste bloquée."
    ),
    "expert.security.visibility.field_predicate": (
        "Un champ de chaque notice indique qu'elle est publique"
    ),
    "expert.security.visibility.field": "Champ",
    "expert.security.visibility.values": "Valeurs publiques, séparées par des virgules",
    "expert.security.visibility.field_help": (
        "Les notices sans ce champ, ou avec une autre valeur, ne sont jamais montrées."
    ),
    "expert.security.visibility.verified": "Cet index ne contient que des notices publiques",
    "expert.security.visibility.evidence": "Comment cela a-t-il été vérifié ?",
    "expert.security.visibility.evidence_example": (
        "Compte en lecture seule limité à l'alias public, confirmé par l'administrateur du "
        "catalogue"
    ),
    "expert.security.visibility.verified_help": (
        "Un index nommé public ne prouve rien à lui seul."
    ),
    "expert.security.error.choose": (
        "Choisissez un profil de sécurité et un mode d'accès avant de continuer."
    ),
    "expert.security.error.visibility": (
        "Indiquez comment Silene distingue les notices publiques des notices internes. Sans "
        "cela, la publication est bloquée."
    ),
    "expert.security.error.invalid": "Cette règle de visibilité n'est pas valide.",
    # Étape 5
    "expert.exposure.title": "Étape 5 — Champs et usages",
    "expert.exposure.lead": (
        "Cochez, pour chaque champ mappé, ce que l'API publique peut en faire : l'afficher, y "
        "chercher, filtrer, compter (facette), trier ou suggérer. Un champ sans aucune case "
        "cochée ne sort jamais de Silene, et ne sert jamais à trouver, compter ou ordonner "
        "des notices. Un champ qui apparaît plus tard dans l'index n'est publié qu'après "
        "votre accord ici."
    ),
    "expert.exposure.field": "Champ",
    "expert.exposure.cell": "{field} : {use}",
    "expert.exposure.help": (
        "Un seul champ peut alimenter les suggestions. Recherche, filtre, facette et tri "
        "demandent un champ mappé directement depuis un champ de l'index."
    ),
    "expert.exposure.error": "Ce choix ne peut pas être publié.",
    "expert.use.display": "afficher",
    "expert.use.search": "chercher",
    "expert.use.filter": "filtrer",
    "expert.use.facet": "facette",
    "expert.use.sort": "trier",
    "expert.use.suggest": "suggérer",
    # Étape 6
    "expert.keys.title": "Étape 6 — Première clé d'API",
    "expert.keys.lead": (
        "Chaque intégration reçoit sa propre clé nommée (un agrégateur partenaire, votre "
        "propre site). Vous pouvez passer cette étape si l'accès est public."
    ),
    "expert.keys.may": (
        "Cette clé peut chercher et lire les notices. Accordez l'export en tableur ou la "
        "moisson OAI-PMH plus tard, sur la page Clés d'API."
    ),
    "expert.keys.may.private": (
        "Cette clé peut chercher et lire les notices, et prévisualiser la publication privée. "
        "Accordez l'export en tableur ou la moisson OAI-PMH plus tard, sur la page Clés "
        "d'API."
    ),
    "expert.keys.created": "Clé créée : {key}",
    "expert.keys.secret": "Secret (copiez-le maintenant, il ne sera plus montré) :",
    "expert.keys.secret_gone": (
        "Le secret a été montré à la création de la clé et n'est plus disponible ici."
    ),
    "expert.keys.label_help": (
        "Lettres, chiffres, point, tiret bas ou tiret ; 1 à 64 caractères. Visible dans les "
        "journaux et au tableau de bord, jamais du public."
    ),
    "expert.keys.skip": "Passer cette étape",
    # Étape 7
    "expert.test.title": "Étape 7 — Test réel",
    "expert.test.lead": (
        "Lance une petite recherche avec toute la configuration en préparation. Rien n'est "
        "modifié : le test confirme que le moteur répond, que l'index existe et que le "
        "mapping produit des notices."
    ),
    "expert.test.query": "Requête (facultative)",
    "expert.test.query_placeholder": "vide : toutes les notices",
    "expert.test.query_help": (
        "Un mot de votre catalogue est le moyen le plus rapide de voir une vraie notice."
    ),
    "expert.test.run": "Lancer le test",
    "expert.test.result": "Résultat",
    "expert.test.total": "Notices trouvées :",
    "expert.test.col.id": "Identifiant",
    "expert.test.col.title": "Titre",
    "expert.test.none": (
        "Aucune notice trouvée : normal si l'index est vide. Sinon, essayez une autre requête."
    ),
    "expert.test.done": "Test terminé.",
    "expert.test.error.failed": "Le test a échoué : {reason}",
    "expert.test.error.unexpected": (
        "Erreur inattendue pendant le test. Vérifiez l'URL et les identifiants de l'étape 1."
    ),
    # Étape 8
    "expert.done.title": "Étape 8 — Relire et publier",
    "expert.done.lead": (
        "Relisez ce résumé. Publier approuve ce périmètre et bascule le service dessus : "
        "moteur, mapping, mode d'accès, règle de visibilité et usages des champs "
        "s'appliquent aussitôt."
    ),
    "expert.done.backend": "Moteur",
    "expert.done.backend_at": "{engine} à l'adresse",
    "expert.done.index": "Index",
    "expert.done.auth": "Authentification",
    "expert.done.profile": "Profil de sécurité",
    "expert.done.access": "Accès",
    "expert.done.visibility": "Visibilité",
    "expert.done.visibility.field": "notices dont le champ {field} vaut {values}",
    "expert.done.visibility.verified": "tout l'index (vérifié : {evidence})",
    "expert.done.visibility.none": "non déclarée : la publication est bloquée",
    "expert.done.uses": "Usages des champs",
    "expert.done.uses.default": "par défaut",
    "expert.done.fields": "Champs publics mappés",
    "expert.done.first_key": "Première clé d'API",
    "expert.done.publish": "Publier cette configuration",
    "expert.done.error.build": "Le brouillon ne forme pas une configuration valide.",
    "expert.done.error.capability": (
        "L'index ne peut pas servir cette configuration. Modifiez le mapping, les usages des "
        "champs ou l'index, puis publiez de nouveau."
    ),
    "expert.done.error.verify": (
        "Le moteur n'a pas pu être vérifié avant la publication : {reason}"
    ),
    "expert.done.error.publish": "La publication a échoué : {reason}",
    "expert.done.error.swap": (
        "La configuration a été enregistrée, mais le service n'a pas pu basculer dessus."
    ),
    # Publiée
    "expert.published.title": "Configuration publiée",
    "expert.published.lead": "Votre API fonctionne désormais sur cette configuration.",
    "expert.published.next": "Et maintenant",
    "expert.published.livez": "Vérifiez que l'API publique répond :",
    "expert.published.search": "Lancez une première recherche :",
    "expert.published.openapi": "Donnez à vos intégrateurs la description de l'API :",
    "expert.published.dashboard": (
        "Gérez les clés, suivez l'activité et revenez à cette configuration depuis le tableau "
        "de bord."
    ),
    "expert.published.key": "Votre première clé d'API :",
    "expert.published.key_help": (
        "Son secret a été montré une fois, à sa création. S'il a été perdu, révoquez la clé "
        "et créez-en une nouvelle sur la page Clés d'API."
    ),
}
