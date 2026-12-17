"""The simple assistant, English and French (spec V1 §5.2, §5.3; lot L6-f).

The seven screens, the system check, the verification report, the
support sheet (INS-13) and the operator's names of the public fields.
Simple mode: none of the technical words banned by spec V1 §5.1.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "assistant.title": "Publish your collection with Silene",
    "assistant.steps": "Steps",
    "assistant.step.welcome": "0. Welcome",
    "assistant.step.connect": "1. Source",
    "assistant.step.collections": "2. Collections",
    "assistant.step.records": "3. Records",
    "assistant.step.publication": "4. Access",
    "assistant.step.verification": "5. Verification",
    "assistant.step.service": "6. Go live",
    "assistant.unknown": "unknown",
    "assistant.back.welcome": "Back to the welcome screen",
    "assistant.back.connect": "Back to the source",
    "assistant.back.collections": "Back to the collections",
    "assistant.back.publication": "Back to the access",
    "assistant.back.dashboard": "Back to the dashboard",
    "assistant.check.ok": "Ready",
    "assistant.check.blocking": "To fix:",
    "assistant.check.advice": "Advice:",
    "assistant.check.warning": "To check",
    "assistant.resume.title": "Continue",
    "assistant.resume.lead": "You have already started with this source:",
    "assistant.resume.link": "Continue where you were",
    "assistant.error.suspended": (
        "Publication is suspended (emergency stop). This assistant does not lift a "
        "suspension: once its cause is dealt with, use Resume publication on the dashboard."
    ),
    "assistant.error.records_in_service": (
        "Your collection is published: what it shows does not change here without the "
        "checks before publishing. To change it, unpublish first (page Remove Silene), "
        "then choose, check and publish again."
    ),
    # Screen 0
    "assistant.welcome.lead": (
        "Seven short screens put Silene in front of your collection: Silene reads it, "
        "keeps its own copy and publishes only what you choose. Your source is never changed."
    ),
    "assistant.welcome.submit": "Start",
    "assistant.system.title": "This computer",
    "assistant.system.lead": "Silene checks where it keeps its data before reading anything.",
    "assistant.system.writable": "Silene can write in its data folder",
    "assistant.system.writable.fix": (
        "Silene cannot write in its data folder: give it a folder it can write to."
    ),
    "assistant.system.space": "Free space for a first copy",
    "assistant.system.space.fix": "Free some space, or move the data folder to a larger disk.",
    "assistant.system.engine": "Silene's search engine works on this computer",
    "assistant.system.engine.fix": (
        "The search library of this computer is too old for Silene: use the packaged "
        "version of Silene, which brings its own."
    ),
    "assistant.system.local_disk": "The data folder is on a disk of this computer",
    "assistant.system.local_disk.fix": (
        "The data folder is on a network share: Silene needs a disk of this computer."
    ),
    "assistant.system.private": "Only this account can read the data folder",
    "assistant.system.private.fix": (
        "Other accounts of this computer can read the data folder: restrict it to this account."
    ),
    "assistant.system.home": "Data folder",
    "assistant.system.free": "Free space",
    "assistant.system.needed": "needed at least:",
    "assistant.system.port": "Port",
    "assistant.system.version": "Version",
    "assistant.system.version_value": "Silene {version}",
    "assistant.deployment.title": "Where does Silene run?",
    "assistant.deployment.legend": "Silene runs",
    "assistant.deployment.local": "On this computer, to try it or for a small collection.",
    "assistant.deployment.service": (
        "As a service, on a server your institution keeps running (Internet access is "
        "set up afterwards, on the Network page)."
    ),
    # Screen 1
    "assistant.connect.lead": (
        "Give the address of your collection online, or a file. Silene recognises Omeka S "
        "sites and OAI-PMH catalogues; for anything else, it prepares a sheet for the "
        "person who runs your software."
    ),
    "assistant.connect.address.title": "An address",
    "assistant.connect.address.label": "Address of your collection",
    "assistant.connect.address.help": (
        "The address you open in a browser, for example https://collections.example.org. "
        "Never a password, nothing after a question mark."
    ),
    "assistant.connect.address.submit": "Check this address",
    "assistant.connect.file.title": "A file",
    "assistant.connect.file.lead": (
        "A spreadsheet saved as CSV, or a Dublin Core XML file, of 200 MiB at most. "
        "Silene keeps it only until it is copied."
    ),
    "assistant.connect.file.format": "Kind of file",
    "assistant.connect.file.format.csv": "Spreadsheet (CSV)",
    "assistant.connect.file.format.dc_xml": "Dublin Core (XML)",
    "assistant.connect.file.label": "File",
    "assistant.connect.file.acknowledge": "Every record of this file may be published.",
    "assistant.connect.file.submit": "Send this file",
    "assistant.connect.withdraw": "Start again with another source",
    "assistant.found.address": "Address read:",
    "assistant.found.local_network": "Source on the local network.",
    "assistant.perimeter.question": (
        "This address leads to a machine of the institution's internal network. Is it your server?"
    ),
    "assistant.perimeter.yes": "Yes, it is our internal server",
    "assistant.perimeter.no": "No, correct the address",
    "assistant.found.omeka": "We recognised Omeka S {version}.",
    "assistant.found.omeka.reads": (
        "Silene will read its public items and their public values only: never a private "
        "item or value, never a media file, never anything behind a password."
    ),
    "assistant.found.koha": (
        "We recognised Koha {version}: Silene reads its OAI-PMH server, in MARCXML."
    ),
    "assistant.found.koha.reads": (
        "This version serves over OAI-PMH only what its OPAC shows: a record hidden from the "
        "OPAC (942$n, or every item hidden by the OpacHiddenItems rules) is left out. Silene "
        "never reads items (952, 995) or local fields (9XX), and checks the version again "
        "before each copy. A change of the OpacHiddenItems rules does not change the records: "
        "Silene sees it at its next full synchronisation, within 24 hours."
    ),
    "assistant.found.koha.flavour": "MARC flavour of this catalogue",
    "assistant.found.koha.flavour.proposed": (
        "Its first records are in {flavour}: confirm it, or choose the other one."
    ),
    "assistant.found.koha.flavour.unknown": (
        "Its first records do not say: choose the flavour this catalogue uses."
    ),
    "assistant.found.koha.flavour.marc21": "MARC 21",
    "assistant.found.koha.flavour.unimarc": "UNIMARC",
    "assistant.found.oai": "We recognised an OAI-PMH catalogue: Silene reads it in generic mode.",
    "assistant.found.oai.reads": (
        "In generic mode, Silene reads what the catalogue serves to everyone, without a "
        "password. It cannot tell an internal record from a public one by itself: you say "
        "that what it serves is public. Some library systems serve over OAI-PMH records "
        "their OPAC hides, for example Koha before 25.11.05. Others serve more to the "
        "addresses they trust (CollectiveAccess: privileged_networks): Silene's must not be "
        "one of them."
    ),
    "assistant.found.oai.acknowledge": (
        "What this catalogue serves without a password is public and may be published. "
        "Some library systems serve over OAI-PMH records their OPAC hides, for example "
        "Koha before 25.11.05: I checked that this one does not, and that Silene's address "
        "is not among the addresses it trusts (CollectiveAccess: privileged_networks)."
    ),
    "assistant.found.next": "Continue with this source",
    "assistant.found.expert": (
        "This address answers as {product}, a search engine. It is set up in the expert "
        "configuration, which explains each setting; the support sheet can help you ask "
        "for a read-only access."
    ),
    "assistant.found.expert.link": "Open the expert configuration",
    "assistant.found.expert_sru": (
        "This address answers the SRU protocol (version {version}). SRU knows neither public "
        "nor private: Silene publishes every record it answers anonymously, so an SRU source "
        "is set up on the expert Data imports page, one database at a time, with an explicit "
        "acknowledgement. Some servers answer what the catalogue hides (Koha's Zebra "
        "serves suppressed records and internal item notes, bug 42952): if the catalogue "
        "has an OAI-PMH provider, prefer it (for Koha, 25.11.05 or later)."
    ),
    "assistant.found.expert_sru.link": "Open the Data imports page",
    "assistant.found.sheet.unknown": (
        "Silene does not recognise the software at this address. The support sheet says "
        "what to ask the person who runs it."
    ),
    "assistant.found.sheet.auth_required": (
        "This address asks for a password. Silene only reads what is open to everyone: the "
        "support sheet says what access to ask for."
    ),
    "assistant.found.sheet.unsupported_version": (
        "This software runs a version Silene has not been tested with. The support sheet "
        "says which versions are."
    ),
    "assistant.found.sheet.not_supported": (
        "Silene recognises this software, but this assistant does not read it yet. The "
        "support sheet says what to ask for."
    ),
    "assistant.found.sheet.unsafe_version": (
        "This Koha version serves over OAI-PMH records its OPAC hides (Koha bug 37713): "
        "Silene does not read it. Koha 25.11.05 or later leaves them out; the support sheet "
        "says what to ask for."
    ),
    "assistant.found.sheet.version_unknown": (
        "Silene recognises Koha here, but cannot read its version: some versions serve over "
        "OAI-PMH records the OPAC hides, so Silene does not read it. The support sheet says "
        "what to ask for."
    ),
    "assistant.found.sheet.link": "Prepare the support sheet",
    # Support sheet (INS-13)
    "assistant.sheet.title": "Support sheet",
    "assistant.sheet.lead": (
        "For the person who runs the software of your collection: what Silene found, and "
        "what it needs to read the public records."
    ),
    "assistant.sheet.why": "Why this sheet",
    "assistant.sheet.reason.unknown": "Silene does not recognise the software at this address.",
    "assistant.sheet.reason.auth_required": "The address asks for a password.",
    "assistant.sheet.reason.unsupported_version": (
        "The software runs a version Silene has not been tested with."
    ),
    "assistant.sheet.reason.not_supported": "The simple assistant does not read this software yet.",
    "assistant.sheet.reason.expert": "This search engine is set up in the expert configuration.",
    "assistant.sheet.reason.expert_sru": (
        "An SRU source is set up on the expert Data imports page, with an acknowledgement."
    ),
    "assistant.sheet.reason.unsafe_version": (
        "This version serves over OAI-PMH records its OPAC hides: update to a version that "
        "does not (for Koha, 25.11.05 or later)."
    ),
    "assistant.sheet.reason.version_unknown": (
        "The version cannot be read at this address: Silene does not read a catalogue whose "
        "version may serve hidden records."
    ),
    "assistant.sheet.address": "Address tried",
    "assistant.sheet.software": "Software recognised",
    "assistant.sheet.version": "Probable version",
    "assistant.sheet.tested": "Versions Silene was tested with",
    "assistant.sheet.unknown": "unknown",
    "assistant.sheet.interface": "Interface to enable",
    "assistant.sheet.interface.oai_pmh": (
        "The OAI-PMH interface of the software (Dublin Core records), open to everyone "
        "for the public records."
    ),
    "assistant.sheet.interface.koha": (
        "Koha's OAI-PMH server, Koha 25.11.05 or later (earlier versions serve over OAI-PMH "
        "the records hidden from the OPAC, bug 37713). In the staff interface: "
        "Administration, System preferences, Web services: set OAI-PMH to Enable and "
        "OAI-PMH:DeletedRecord to persistent, then send back the address "
        "https://<your OPAC>/cgi-bin/koha/oai.pl. Not SRU (Zebra): it serves the records "
        "hidden from the OPAC and the non-public item notes (bug 42952)."
    ),
    "assistant.sheet.interface.rest_json": "The public REST API of the software.",
    "assistant.sheet.interface.graphql": (
        "The GraphQL services of the software, read with a dedicated account whose role "
        "only searches."
    ),
    "assistant.sheet.interface.sru": "The SRU interface of the software, open for reading.",
    "assistant.sheet.interface.es_rest": (
        "The REST API of the search engine, reachable from the computer where Silene runs."
    ),
    "assistant.sheet.interface.solr_rest": (
        "The REST API of Solr, reachable from the computer where Silene runs."
    ),
    "assistant.sheet.interface.file": "An export of the public records, as a CSV or XML file.",
    "assistant.sheet.interface.sqlite_fts5": "Nothing: this is Silene's own store.",
    "assistant.sheet.interface.unknown": (
        "If the software can, an OAI-PMH interface (Dublin Core records) open to everyone "
        "for the public records; otherwise, an export of the public records as a CSV file."
    ),
    "assistant.sheet.access": "Access to grant",
    "assistant.sheet.access.anonymous_preferred": (
        "None: Silene reads what is open to everyone. Make sure only public records are "
        "served that way."
    ),
    "assistant.sheet.access.anonymous_only": "None: Silene only reads what is open to everyone.",
    "assistant.sheet.access.basic_or_bearer": (
        "A read-only account, limited to the public records Silene may publish; never an "
        "administrator account."
    ),
    "assistant.sheet.access.none": "None.",
    "assistant.sheet.access.unknown": (
        "A read-only access, limited to the public records; never an administrator account."
    ),
    "assistant.sheet.ask": "What to send back",
    "assistant.sheet.ask.body": (
        "The address of the interface once it is enabled, to type into Silene's assistant."
    ),
    "assistant.sheet.never": (
        "Never send a password by email: the expert configuration of Silene asks for it in "
        "its own form, if one is needed at all."
    ),
    "assistant.sheet.download": "Download this sheet as a text file",
    "assistant.sheet.print": "To print it, use the Print command of your browser.",
    # Screen 2
    "assistant.collections.title": "Which collections do you publish?",
    "assistant.collections.lead": (
        "Silene copies your whole source; only the collections you tick are published. "
        "Nothing is ticked for you. Ticking or unticking one later needs no new copy."
    ),
    "assistant.collections.legend": "Collections to publish",
    "assistant.collections.none": "Records without collection",
    "assistant.collections.all": "All the records",
    "assistant.collections.count.source": "{count} records (counted by your source)",
    "assistant.collections.count.copy": "{count} records (counted in Silene's copy)",
    "assistant.collections.count.unknown": "number not known yet: counted by the copy",
    "assistant.collections.examples": "For example:",
    "assistant.collections.accept_empty": "Publish it even though it is empty",
    "assistant.collections.copy_all": (
        "Silene keeps every record of the source in its copy, published or not: what is "
        "published is only what you tick here."
    ),
    "assistant.collections.serving": (
        "Your collection is published: a change here applies at once, as a new version "
        "of the settings."
    ),
    "assistant.collections.submit": "Save these collections",
    "assistant.collections.refresh": "Read the list again",
    # Screen 3
    "assistant.records.title": "Your records, before and after",
    "assistant.records.lead": (
        "Nothing is shown until you tick it. Every record keeps its identifier and its "
        "type. The public can also search the information you show."
    ),
    "assistant.records.sampled": "Proposed from {count} records of your source.",
    "assistant.records.invalid": "{count} of these records could not be read: they would be set aside.",
    "assistant.records.undecided": "{count} pieces of information need your choice:",
    "assistant.records.undecided.link": "Choose them on the field correspondence page",
    "assistant.records.check": "Check the title and the identifier on these examples.",
    "assistant.records.show": "Show to the public",
    "assistant.records.category.profile_verified": "found where your software keeps it",
    "assistant.records.category.strong_heuristic": "recognised from its values",
    "assistant.records.category.ambiguous": "to confirm",
    "assistant.records.category.absent": "not found",
    "assistant.records.missing": "Not found in your source:",
    "assistant.records.none": "Silene found no information it can propose to show.",
    "assistant.records.examples": "Examples from your source",
    "assistant.records.before": "In your source",
    "assistant.records.after": "In the public API, once shown",
    "assistant.records.submit": "Save and copy my collection",
    "assistant.records.retry": "Try this step again",
    "assistant.records.again": "Give the file again",
    "assistant.copy.title": "Copy of your records",
    "assistant.copy.lead": (
        "Silene keeps its own copy of your source. The public API answers from this "
        "copy, never from your source, and your source is never changed."
    ),
    "assistant.copy.none": "No copy has run yet.",
    "assistant.copy.running": "The copy is running.",
    "assistant.copy.refresh": "Show the progress",
    "assistant.copy.done": "The copy is ready.",
    "assistant.copy.outdated": (
        "The information to show changed since the last copy: your source must be copied again."
    ),
    "assistant.copy.paused": "The copy is paused or was interrupted. Resume or cancel it from this page:",
    "assistant.copy.failed": "The copy did not finish, and nothing was published.",
    "assistant.copy.unactivated": (
        "Your source was read, but the copy could not be put in service, and nothing was "
        "published. Run the copy again."
    ),
    "assistant.copy.reference": "Reference for support:",
    "assistant.copy.read": "Records read:",
    "assistant.copy.accepted": "Records copied:",
    "assistant.copy.excluded": "Records left out:",
    "assistant.copy.invalid": "Records set aside (unreadable):",
    "assistant.copy.again": "Run the copy",
    "assistant.copy.next": "Go on to the access",
    "assistant.copy.back": "Change the information to show",
    # Screen 4
    "assistant.publication.title": "Who may use the API?",
    "assistant.publication.visibility_unknown": (
        "We cannot tell internal records from public ones: publication is blocked. Ask "
        "the administrator of your software for an access limited to public data."
    ),
    "assistant.publication.not_ready": "The copy is not ready yet.",
    "assistant.publication.to_copy": "Follow it here.",
    "assistant.publication.summary": "{count} records are ready to publish.",
    "assistant.publication.collections": "Collections published:",
    "assistant.publication.fields": "Information shown:",
    "assistant.publication.access": "Access",
    "assistant.publication.private": (
        "Only you, with a key that has preview access. Recommended until you have checked "
        "the results."
    ),
    "assistant.publication.partners": "Partners, each with their own key.",
    "assistant.publication.public": "Everyone, without a key.",
    "assistant.publication.not_yet": (
        "Nothing is published yet: the next screen tests this choice first."
    ),
    "assistant.publication.submit": "Save and verify",
    # Screen 5
    "assistant.verify.title": "Verification",
    "assistant.verify.lead": (
        "Silene tests the publication you prepared, whole, on its copy, as the public API "
        "would answer. Publishing needs these checks on the settings as they stand now."
    ),
    "assistant.verify.report": "Checks",
    "assistant.verify.access": "An access is chosen",
    "assistant.verify.candidate": "The settings to publish are valid",
    "assistant.verify.visibility": "Silene knows which records are public",
    "assistant.verify.collections": "Collections published: {value}",
    "assistant.verify.copy": "The copy matches the settings",
    "assistant.verify.identifier": "Every record has a stable identifier",
    "assistant.verify.records": "Records to publish: {value}",
    "assistant.verify.records_empty": "The collections chosen are empty, as you accepted",
    "assistant.verify.lookup": "A record opens by its address",
    "assistant.verify.search": "A search finds it",
    "assistant.verify.facets": "The filters count records",
    "assistant.verify.invalid": "Records set aside by the copy: {value}",
    "assistant.verify.excluded": "Records left out by the copy: {value}",
    "assistant.verify.keys_private": "A key with preview access exists, to try it",
    "assistant.verify.keys_partners": "A partner key exists",
    "assistant.verify.sample": "Records found by the test search:",
    "assistant.verify.passed": "Every check passed.",
    "assistant.verify.failed": "A check failed: fix it, then run the checks again.",
    "assistant.verify.warnings": (
        "Every blocking check passed, but some points need your attention: accept them "
        "to go on, or fix them first."
    ),
    "assistant.verify.accept": "Accept these points and go on",
    "assistant.verify.run": "Run the checks",
    "assistant.verify.next": "Go on to the go-live",
    # Screen 6
    "assistant.service.title": "Go live",
    "assistant.service.count": "Records published: {count}",
    "assistant.service.access": "Access:",
    "assistant.service.submit": "Publish",
    "assistant.service.to_verify": "Go to the verification",
    "assistant.service.reason.access": "Choose who may use the API first.",
    "assistant.service.reason.not_verified": "Run the checks before publishing.",
    "assistant.service.reason.stale": (
        "The settings changed since the last checks: run them again before publishing."
    ),
    "assistant.service.reason.failed": "A check failed: fix it, then run the checks again.",
    "assistant.service.reason.warnings": "Accept the points to check, or fix them, before publishing.",
    "assistant.published.title": "Your collection is published",
    "assistant.published.status.private": (
        "Published privately: only keys with preview access see it."
    ),
    "assistant.published.status.partners": "Published for partners: every call needs a key.",
    "assistant.published.status.public": "Published for everyone.",
    "assistant.published.unchanged": "These settings were already published: nothing changed.",
    "assistant.published.health": "Published collection, tested now",
    "assistant.published.try": "Try it:",
    "assistant.published.record": "One record:",
    "assistant.published.search": "A search (add your words at the end):",
    "assistant.published.key.private": (
        "To try it, create a key with preview access and send it with each call:"
    ),
    "assistant.published.key.partners": "Each partner needs a key:",
    "assistant.published.local": (
        "Your API works on this computer, but is not yet accessible from the Internet."
    ),
    "assistant.published.service": "To open it to the Internet, check the network:",
    "assistant.published.refresh": (
        "Silene copies your source again at least once a day to keep what is public up to "
        "date; if a copy cannot run in time, publication is suspended rather than out of date."
    ),
    # The operator's names of the public fields
    "assistant.field.title": "Title",
    "assistant.field.description": "Description",
    "assistant.field.creators": "Creators",
    "assistant.field.contributors": "Contributors",
    "assistant.field.subjects": "Subjects",
    "assistant.field.languages": "Languages",
    "assistant.field.date.display": "Date",
    "assistant.field.rights.label": "Rights",
    "assistant.field.collection.label": "Collection",
    "assistant.field.timestamps.updated_at": "Last change in your source",
    "assistant.field.holding_institution.label": "Holding institution",
    "assistant.field.identifiers.ark": "ARK identifier",
    "assistant.field.identifiers.isbn": "ISBN",
    "assistant.field.identifiers.issn": "ISSN",
    "assistant.field.identifiers.doi": "DOI",
    "assistant.field.identifiers.call_number": "Call number",
    "assistant.field.links.source": "Link to the record in your source",
    "assistant.field.id": "Identifier",
    "assistant.field.type": "Type",
}

FR: dict[str, str] = {
    "assistant.title": "Publier votre collection avec Silene",
    "assistant.steps": "Étapes",
    "assistant.step.welcome": "0. Accueil",
    "assistant.step.connect": "1. Source",
    "assistant.step.collections": "2. Collections",
    "assistant.step.records": "3. Notices",
    "assistant.step.publication": "4. Accès",
    "assistant.step.verification": "5. Vérification",
    "assistant.step.service": "6. Mise en service",
    "assistant.unknown": "inconnu",
    "assistant.back.welcome": "Revenir à l'accueil",
    "assistant.back.connect": "Revenir à la source",
    "assistant.back.collections": "Revenir aux collections",
    "assistant.back.publication": "Revenir à l'accès",
    "assistant.back.dashboard": "Revenir au tableau de bord",
    "assistant.check.ok": "Prêt",
    "assistant.check.blocking": "À corriger :",
    "assistant.check.advice": "Conseil :",
    "assistant.check.warning": "À vérifier",
    "assistant.resume.title": "Reprendre",
    "assistant.resume.lead": "Vous avez déjà commencé avec cette source :",
    "assistant.resume.link": "Reprendre là où vous en étiez",
    "assistant.error.suspended": (
        "La publication est suspendue (arrêt d'urgence). Cet assistant ne lève pas une "
        "suspension : une fois sa cause traitée, utilisez Reprendre la publication sur le "
        "tableau de bord."
    ),
    "assistant.error.records_in_service": (
        "Votre collection est publiée : ce qu'elle montre ne change pas ici sans les "
        "vérifications d'avant publication. Pour le changer, dépubliez d'abord (page "
        "Retirer Silene), puis choisissez, vérifiez et publiez de nouveau."
    ),
    # Écran 0
    "assistant.welcome.lead": (
        "Sept écrans courts placent Silene devant votre collection : Silene la lit, en "
        "garde sa propre copie et ne publie que ce que vous choisissez. Votre source n'est "
        "jamais modifiée."
    ),
    "assistant.welcome.submit": "Commencer",
    "assistant.system.title": "Cet ordinateur",
    "assistant.system.lead": "Silene vérifie où il garde ses données avant de lire quoi que ce soit.",
    "assistant.system.writable": "Silene peut écrire dans son dossier de données",
    "assistant.system.writable.fix": (
        "Silene ne peut pas écrire dans son dossier de données : donnez-lui un dossier où "
        "il peut écrire."
    ),
    "assistant.system.space": "Espace libre pour une première copie",
    "assistant.system.space.fix": (
        "Libérez de la place, ou déplacez le dossier de données sur un disque plus grand."
    ),
    "assistant.system.engine": "Le moteur de recherche de Silene fonctionne sur cet ordinateur",
    "assistant.system.engine.fix": (
        "La bibliothèque de recherche de cet ordinateur est trop ancienne pour Silene : "
        "utilisez la version empaquetée de Silene, qui apporte la sienne."
    ),
    "assistant.system.local_disk": "Le dossier de données est sur un disque de cet ordinateur",
    "assistant.system.local_disk.fix": (
        "Le dossier de données est sur un partage réseau : Silene a besoin d'un disque de "
        "cet ordinateur."
    ),
    "assistant.system.private": "Seul ce compte peut lire le dossier de données",
    "assistant.system.private.fix": (
        "D'autres comptes de cet ordinateur peuvent lire le dossier de données : "
        "réservez-le à ce compte."
    ),
    "assistant.system.home": "Dossier de données",
    "assistant.system.free": "Espace libre",
    "assistant.system.needed": "nécessaire au moins :",
    "assistant.system.port": "Port",
    "assistant.system.version": "Version",
    "assistant.system.version_value": "Silene {version}",
    "assistant.deployment.title": "Où Silene fonctionne-t-il ?",
    "assistant.deployment.legend": "Silene fonctionne",
    "assistant.deployment.local": (
        "Sur cet ordinateur, pour l'essayer ou pour une petite collection."
    ),
    "assistant.deployment.service": (
        "En service, sur un serveur que votre établissement garde en marche (l'accès "
        "depuis Internet se règle ensuite, sur la page Réseau)."
    ),
    # Écran 1
    "assistant.connect.lead": (
        "Donnez l'adresse de votre collection en ligne, ou un fichier. Silene reconnaît "
        "les sites Omeka S et les catalogues OAI-PMH ; pour le reste, il prépare une "
        "fiche pour la personne qui gère votre logiciel."
    ),
    "assistant.connect.address.title": "Une adresse",
    "assistant.connect.address.label": "Adresse de votre collection",
    "assistant.connect.address.help": (
        "L'adresse que vous ouvrez dans un navigateur, par exemple "
        "https://collections.example.org. Jamais de mot de passe, rien après un point "
        "d'interrogation."
    ),
    "assistant.connect.address.submit": "Vérifier cette adresse",
    "assistant.connect.file.title": "Un fichier",
    "assistant.connect.file.lead": (
        "Un tableur enregistré en CSV, ou un fichier Dublin Core XML, de 200 Mio au plus. "
        "Silene ne le garde que jusqu'à sa copie."
    ),
    "assistant.connect.file.format": "Sorte de fichier",
    "assistant.connect.file.format.csv": "Tableur (CSV)",
    "assistant.connect.file.format.dc_xml": "Dublin Core (XML)",
    "assistant.connect.file.label": "Fichier",
    "assistant.connect.file.acknowledge": "Toutes les notices de ce fichier peuvent être publiées.",
    "assistant.connect.file.submit": "Envoyer ce fichier",
    "assistant.connect.withdraw": "Recommencer avec une autre source",
    "assistant.found.address": "Adresse lue :",
    "assistant.found.local_network": "Source sur le réseau local.",
    "assistant.perimeter.question": (
        "Cette adresse mène à une machine du réseau interne de l'établissement. Est-ce bien "
        "votre serveur ?"
    ),
    "assistant.perimeter.yes": "Oui, c'est notre serveur interne",
    "assistant.perimeter.no": "Non, corriger l'adresse",
    "assistant.found.omeka": "Nous avons reconnu Omeka S {version}.",
    "assistant.found.omeka.reads": (
        "Silene ne lira que ses contenus publics et leurs valeurs publiques : jamais un "
        "contenu ou une valeur privés, jamais un fichier média, jamais rien derrière un "
        "mot de passe."
    ),
    "assistant.found.koha": (
        "Nous avons reconnu Koha {version} : Silene lit son entrepôt OAI-PMH, en MARCXML."
    ),
    "assistant.found.koha.reads": (
        "Cette version ne sert en OAI-PMH que ce que son OPAC montre : une notice masquée à "
        "l'OPAC (942$n, ou tous ses exemplaires masqués par les règles OpacHiddenItems) est "
        "laissée de côté. Silene ne lit jamais les exemplaires (952, 995) ni les champs "
        "locaux (9XX), et vérifie de nouveau la version avant chaque copie. Un changement des "
        "règles OpacHiddenItems ne modifie pas les notices : Silene le voit à sa prochaine "
        "synchronisation complète, dans les 24 heures."
    ),
    "assistant.found.koha.flavour": "Variante MARC de ce catalogue",
    "assistant.found.koha.flavour.proposed": (
        "Ses premières notices sont en {flavour} : confirmez-le, ou choisissez l'autre."
    ),
    "assistant.found.koha.flavour.unknown": (
        "Ses premières notices ne le disent pas : choisissez la variante de ce catalogue."
    ),
    "assistant.found.koha.flavour.marc21": "MARC 21",
    "assistant.found.koha.flavour.unimarc": "UNIMARC",
    "assistant.found.oai": (
        "Nous avons reconnu un catalogue OAI-PMH : Silene le lit en mode générique."
    ),
    "assistant.found.oai.reads": (
        "En mode générique, Silene lit ce que le catalogue sert à tout le monde, sans mot "
        "de passe. Il ne sait pas distinguer seul une notice interne d'une notice "
        "publique : c'est vous qui dites que ce qu'il sert est public. Certains SIGB "
        "servent en OAI les notices masquées à l'OPAC, par exemple Koha avant 25.11.05. "
        "D'autres servent davantage aux adresses en qui ils ont confiance (CollectiveAccess : "
        "privileged_networks) : celle de Silene ne doit pas en faire partie."
    ),
    "assistant.found.oai.acknowledge": (
        "Ce que ce catalogue sert sans mot de passe est public et peut être publié. "
        "Certains SIGB servent en OAI les notices masquées à l'OPAC, par exemple Koha "
        "avant 25.11.05 : j'ai vérifié que ce n'est pas le cas de celui-ci, et que l'adresse "
        "de Silene ne fait pas partie de celles en qui il a confiance (CollectiveAccess : "
        "privileged_networks)."
    ),
    "assistant.found.next": "Continuer avec cette source",
    "assistant.found.expert": (
        "Cette adresse répond comme {product}, un moteur de recherche. Il se règle dans "
        "la configuration experte, qui explique chaque réglage ; la fiche d'assistance "
        "peut vous aider à demander un accès en lecture seule."
    ),
    "assistant.found.expert.link": "Ouvrir la configuration experte",
    "assistant.found.expert_sru": (
        "Cette adresse répond au protocole SRU (version {version}). SRU ne connaît ni public "
        "ni privé : Silene publie chaque notice qu'il répond anonymement, donc une source SRU "
        "se règle dans la page experte Imports de données, une base à la fois, avec une "
        "confirmation explicite. Certains serveurs répondent ce que le catalogue masque "
        "(le Zebra de Koha sert les notices supprimées et les notes internes d'exemplaire, "
        "bogue 42952) : si le catalogue a un entrepôt OAI-PMH, préférez-le (pour Koha, "
        "25.11.05 ou plus)."
    ),
    "assistant.found.expert_sru.link": "Ouvrir la page Imports de données",
    "assistant.found.sheet.unknown": (
        "Silene ne reconnaît pas le logiciel à cette adresse. La fiche d'assistance dit "
        "quoi demander à la personne qui le gère."
    ),
    "assistant.found.sheet.auth_required": (
        "Cette adresse demande un mot de passe. Silene ne lit que ce qui est ouvert à "
        "tous : la fiche d'assistance dit quel accès demander."
    ),
    "assistant.found.sheet.unsupported_version": (
        "Ce logiciel est dans une version avec laquelle Silene n'a pas été testé. La fiche "
        "d'assistance dit lesquelles l'ont été."
    ),
    "assistant.found.sheet.not_supported": (
        "Silene reconnaît ce logiciel, mais cet assistant ne le lit pas encore. La fiche "
        "d'assistance dit quoi demander."
    ),
    "assistant.found.sheet.unsafe_version": (
        "Cette version de Koha sert en OAI-PMH des notices que son OPAC masque (bogue Koha "
        "37713) : Silene ne la lit pas. Koha 25.11.05 ou plus les laisse de côté ; la fiche "
        "d'assistance dit quoi demander."
    ),
    "assistant.found.sheet.version_unknown": (
        "Silene reconnaît Koha ici, mais ne lit pas sa version : certaines versions servent "
        "en OAI-PMH des notices que l'OPAC masque, donc Silene ne la lit pas. La fiche "
        "d'assistance dit quoi demander."
    ),
    "assistant.found.sheet.link": "Préparer la fiche d'assistance",
    # Fiche d'assistance (INS-13)
    "assistant.sheet.title": "Fiche d'assistance",
    "assistant.sheet.lead": (
        "Pour la personne qui gère le logiciel de votre collection : ce que Silene a "
        "trouvé, et ce dont il a besoin pour lire les notices publiques."
    ),
    "assistant.sheet.why": "Pourquoi cette fiche",
    "assistant.sheet.reason.unknown": "Silene ne reconnaît pas le logiciel à cette adresse.",
    "assistant.sheet.reason.auth_required": "L'adresse demande un mot de passe.",
    "assistant.sheet.reason.unsupported_version": (
        "Le logiciel est dans une version avec laquelle Silene n'a pas été testé."
    ),
    "assistant.sheet.reason.not_supported": "L'assistant simple ne lit pas encore ce logiciel.",
    "assistant.sheet.reason.expert": (
        "Ce moteur de recherche se règle dans la configuration experte."
    ),
    "assistant.sheet.reason.expert_sru": (
        "Une source SRU se règle dans la page experte Imports de données, avec une confirmation."
    ),
    "assistant.sheet.reason.unsafe_version": (
        "Cette version sert en OAI-PMH des notices que son OPAC masque : passez à une version "
        "qui ne le fait pas (pour Koha, 25.11.05 ou plus)."
    ),
    "assistant.sheet.reason.version_unknown": (
        "La version ne se lit pas à cette adresse : Silene ne lit pas un catalogue dont la "
        "version peut servir des notices masquées."
    ),
    "assistant.sheet.address": "Adresse essayée",
    "assistant.sheet.software": "Logiciel reconnu",
    "assistant.sheet.version": "Version probable",
    "assistant.sheet.tested": "Versions avec lesquelles Silene a été testé",
    "assistant.sheet.unknown": "inconnu",
    "assistant.sheet.interface": "Interface à activer",
    "assistant.sheet.interface.oai_pmh": (
        "L'interface OAI-PMH du logiciel (notices Dublin Core), ouverte à tous pour les "
        "notices publiques."
    ),
    "assistant.sheet.interface.koha": (
        "Le serveur OAI-PMH de Koha, Koha 25.11.05 ou plus (les versions antérieures "
        "servent en OAI les notices masquées à l'OPAC, bogue 37713). Dans l'interface "
        "professionnelle : Administration, Préférences système, Services web : mettre "
        "OAI-PMH à Activer et OAI-PMH:DeletedRecord à persistent, puis renvoyer "
        "l'adresse https://<votre OPAC>/cgi-bin/koha/oai.pl. Pas le SRU (Zebra) : il sert "
        "les notices masquées à l'OPAC et les notes internes d'exemplaire (bogue 42952)."
    ),
    "assistant.sheet.interface.rest_json": "L'API REST publique du logiciel.",
    "assistant.sheet.interface.graphql": (
        "Les services GraphQL du logiciel, lus avec un compte dédié dont le rôle ne fait que "
        "chercher."
    ),
    "assistant.sheet.interface.sru": "L'interface SRU du logiciel, ouverte en lecture.",
    "assistant.sheet.interface.es_rest": (
        "L'API REST du moteur de recherche, joignable depuis l'ordinateur où Silene fonctionne."
    ),
    "assistant.sheet.interface.solr_rest": (
        "L'API REST de Solr, joignable depuis l'ordinateur où Silene fonctionne."
    ),
    "assistant.sheet.interface.file": ("Un export des notices publiques, en fichier CSV ou XML."),
    "assistant.sheet.interface.sqlite_fts5": "Rien : c'est le stockage propre de Silene.",
    "assistant.sheet.interface.unknown": (
        "Si le logiciel le permet, une interface OAI-PMH (notices Dublin Core) ouverte à "
        "tous pour les notices publiques ; sinon, un export des notices publiques en "
        "fichier CSV."
    ),
    "assistant.sheet.access": "Accès à accorder",
    "assistant.sheet.access.anonymous_preferred": (
        "Aucun : Silene lit ce qui est ouvert à tous. Vérifiez que seules les notices "
        "publiques sont servies ainsi."
    ),
    "assistant.sheet.access.anonymous_only": "Aucun : Silene ne lit que ce qui est ouvert à tous.",
    "assistant.sheet.access.basic_or_bearer": (
        "Un compte en lecture seule, limité aux notices publiques que Silene peut publier ; "
        "jamais un compte d'administration."
    ),
    "assistant.sheet.access.none": "Aucun.",
    "assistant.sheet.access.unknown": (
        "Un accès en lecture seule, limité aux notices publiques ; jamais un compte "
        "d'administration."
    ),
    "assistant.sheet.ask": "Ce qu'il faut renvoyer",
    "assistant.sheet.ask.body": (
        "L'adresse de l'interface une fois activée, à saisir dans l'assistant de Silene."
    ),
    "assistant.sheet.never": (
        "N'envoyez jamais de mot de passe par courriel : la configuration experte de "
        "Silene le demande dans son propre formulaire, si besoin."
    ),
    "assistant.sheet.download": "Télécharger cette fiche en fichier texte",
    "assistant.sheet.print": "Pour l'imprimer, utilisez la commande Imprimer de votre navigateur.",
    # Écran 2
    "assistant.collections.title": "Quelles collections publiez-vous ?",
    "assistant.collections.lead": (
        "Silene copie toute votre source ; seules les collections cochées sont publiées. "
        "Rien n'est coché à votre place. En cocher ou décocher une plus tard ne demande "
        "pas de nouvelle copie."
    ),
    "assistant.collections.legend": "Collections à publier",
    "assistant.collections.none": "Notices sans collection",
    "assistant.collections.all": "Toutes les notices",
    "assistant.collections.count.source": "{count} notices (comptées par votre source)",
    "assistant.collections.count.copy": "{count} notices (comptées dans la copie de Silene)",
    "assistant.collections.count.unknown": "nombre pas encore connu : compté par la copie",
    "assistant.collections.examples": "Par exemple :",
    "assistant.collections.accept_empty": "La publier même si elle est vide",
    "assistant.collections.copy_all": (
        "Silene garde toutes les notices de la source dans sa copie, publiées ou non : "
        "n'est publié que ce que vous cochez ici."
    ),
    "assistant.collections.serving": (
        "Votre collection est publiée : un changement ici s'applique aussitôt, comme une "
        "nouvelle version des réglages."
    ),
    "assistant.collections.submit": "Enregistrer ces collections",
    "assistant.collections.refresh": "Relire la liste",
    # Écran 3
    "assistant.records.title": "Vos notices, avant et après",
    "assistant.records.lead": (
        "Rien n'est affiché tant que vous ne l'avez pas coché. Chaque notice garde son "
        "identifiant et son type. Le public peut aussi chercher dans ce que vous affichez."
    ),
    "assistant.records.sampled": "Proposé d'après {count} notices de votre source.",
    "assistant.records.invalid": (
        "{count} de ces notices n'ont pas pu être lues : elles seraient mises de côté."
    ),
    "assistant.records.undecided": "{count} informations demandent votre choix :",
    "assistant.records.undecided.link": "Les choisir sur la page de correspondance des champs",
    "assistant.records.check": "Vérifiez le titre et l'identifiant sur ces exemples.",
    "assistant.records.show": "Afficher au public",
    "assistant.records.category.profile_verified": "trouvée là où votre logiciel la range",
    "assistant.records.category.strong_heuristic": "reconnue d'après ses valeurs",
    "assistant.records.category.ambiguous": "à confirmer",
    "assistant.records.category.absent": "introuvable",
    "assistant.records.missing": "Introuvable dans votre source :",
    "assistant.records.none": "Silene n'a trouvé aucune information à proposer d'afficher.",
    "assistant.records.examples": "Exemples tirés de votre source",
    "assistant.records.before": "Dans votre source",
    "assistant.records.after": "Dans l'API publique, une fois affiché",
    "assistant.records.submit": "Enregistrer et copier ma collection",
    "assistant.records.retry": "Réessayer cette étape",
    "assistant.records.again": "Redonner le fichier",
    "assistant.copy.title": "Copie de vos notices",
    "assistant.copy.lead": (
        "Silene garde sa propre copie de votre source. L'API publique répond depuis cette "
        "copie, jamais depuis votre source, et votre source n'est jamais modifiée."
    ),
    "assistant.copy.none": "Aucune copie n'a encore eu lieu.",
    "assistant.copy.running": "La copie est en cours.",
    "assistant.copy.refresh": "Voir l'avancement",
    "assistant.copy.done": "La copie est prête.",
    "assistant.copy.outdated": (
        "Les informations à afficher ont changé depuis la dernière copie : votre source "
        "doit être copiée à nouveau."
    ),
    "assistant.copy.paused": (
        "La copie est en pause ou a été interrompue. Reprenez-la ou annulez-la depuis cette page :"
    ),
    "assistant.copy.failed": "La copie ne s'est pas terminée, et rien n'a été publié.",
    "assistant.copy.unactivated": (
        "Votre source a été lue, mais la copie n'a pas pu être mise en service, et rien "
        "n'a été publié. Relancez la copie."
    ),
    "assistant.copy.reference": "Référence pour l'assistance :",
    "assistant.copy.read": "Notices lues :",
    "assistant.copy.accepted": "Notices copiées :",
    "assistant.copy.excluded": "Notices écartées :",
    "assistant.copy.invalid": "Notices mises de côté (illisibles) :",
    "assistant.copy.again": "Lancer la copie",
    "assistant.copy.next": "Passer à l'accès",
    "assistant.copy.back": "Changer les informations à afficher",
    # Écran 4
    "assistant.publication.title": "Qui peut utiliser l'API ?",
    "assistant.publication.visibility_unknown": (
        "Nous ne savons pas distinguer les notices internes des notices publiques : la "
        "publication est bloquée. Demandez à l'administrateur de votre logiciel un accès "
        "limité aux données publiques."
    ),
    "assistant.publication.not_ready": "La copie n'est pas encore prête.",
    "assistant.publication.to_copy": "Suivez-la ici.",
    "assistant.publication.summary": "{count} notices sont prêtes à être publiées.",
    "assistant.publication.collections": "Collections publiées :",
    "assistant.publication.fields": "Informations affichées :",
    "assistant.publication.access": "Accès",
    "assistant.publication.private": (
        "Vous seul, avec une clé qui a l'accès en avant-première. Recommandé tant que vous "
        "n'avez pas vérifié les résultats."
    ),
    "assistant.publication.partners": "Des partenaires, chacun avec sa clé.",
    "assistant.publication.public": "Tout le monde, sans clé.",
    "assistant.publication.not_yet": (
        "Rien n'est encore publié : l'écran suivant teste d'abord ce choix."
    ),
    "assistant.publication.submit": "Enregistrer et vérifier",
    # Écran 5
    "assistant.verify.title": "Vérification",
    "assistant.verify.lead": (
        "Silene teste la publication préparée, en entier, sur sa copie, comme l'API "
        "publique répondrait. Publier demande ces vérifications sur les réglages tels "
        "qu'ils sont maintenant."
    ),
    "assistant.verify.report": "Vérifications",
    "assistant.verify.access": "Un accès est choisi",
    "assistant.verify.candidate": "Les réglages à publier sont valides",
    "assistant.verify.visibility": "Silene sait quelles notices sont publiques",
    "assistant.verify.collections": "Collections publiées : {value}",
    "assistant.verify.copy": "La copie correspond aux réglages",
    "assistant.verify.identifier": "Chaque notice a un identifiant stable",
    "assistant.verify.records": "Notices à publier : {value}",
    "assistant.verify.records_empty": "Les collections choisies sont vides, comme vous l'avez accepté",
    "assistant.verify.lookup": "Une notice s'ouvre par son adresse",
    "assistant.verify.search": "Une recherche la retrouve",
    "assistant.verify.facets": "Les filtres comptent les notices",
    "assistant.verify.invalid": "Notices mises de côté par la copie : {value}",
    "assistant.verify.excluded": "Notices écartées par la copie : {value}",
    "assistant.verify.keys_private": "Une clé avec l'accès en avant-première existe, pour l'essayer",
    "assistant.verify.keys_partners": "Une clé de partenaire existe",
    "assistant.verify.sample": "Notices trouvées par la recherche d'essai :",
    "assistant.verify.passed": "Toutes les vérifications sont passées.",
    "assistant.verify.failed": (
        "Une vérification a échoué : corrigez-la, puis relancez les vérifications."
    ),
    "assistant.verify.warnings": (
        "Toutes les vérifications bloquantes sont passées, mais certains points demandent "
        "votre attention : acceptez-les pour continuer, ou corrigez-les d'abord."
    ),
    "assistant.verify.accept": "Accepter ces points et continuer",
    "assistant.verify.run": "Lancer les vérifications",
    "assistant.verify.next": "Passer à la mise en service",
    # Écran 6
    "assistant.service.title": "Mise en service",
    "assistant.service.count": "Notices publiées : {count}",
    "assistant.service.access": "Accès :",
    "assistant.service.submit": "Publier",
    "assistant.service.to_verify": "Aller à la vérification",
    "assistant.service.reason.access": "Choisissez d'abord qui peut utiliser l'API.",
    "assistant.service.reason.not_verified": "Lancez les vérifications avant de publier.",
    "assistant.service.reason.stale": (
        "Les réglages ont changé depuis les dernières vérifications : relancez-les avant "
        "de publier."
    ),
    "assistant.service.reason.failed": (
        "Une vérification a échoué : corrigez-la, puis relancez les vérifications."
    ),
    "assistant.service.reason.warnings": (
        "Acceptez les points à vérifier, ou corrigez-les, avant de publier."
    ),
    "assistant.published.title": "Votre collection est publiée",
    "assistant.published.status.private": (
        "Publiée en privé : seules les clés avec l'accès en avant-première la voient."
    ),
    "assistant.published.status.partners": (
        "Publiée pour les partenaires : chaque appel demande une clé."
    ),
    "assistant.published.status.public": "Publiée pour tout le monde.",
    "assistant.published.unchanged": "Ces réglages étaient déjà publiés : rien n'a changé.",
    "assistant.published.health": "Collection publiée, testée à l'instant",
    "assistant.published.try": "Essayez-la :",
    "assistant.published.record": "Une notice :",
    "assistant.published.search": "Une recherche (ajoutez vos mots à la fin) :",
    "assistant.published.key.private": (
        "Pour l'essayer, créez une clé avec l'accès en avant-première et envoyez-la avec "
        "chaque appel :"
    ),
    "assistant.published.key.partners": "Chaque partenaire a besoin d'une clé :",
    "assistant.published.local": (
        "Votre API fonctionne sur cet ordinateur, mais n'est pas encore accessible depuis Internet."
    ),
    "assistant.published.service": "Pour l'ouvrir à Internet, vérifiez le réseau :",
    "assistant.published.refresh": (
        "Silene copie à nouveau votre source au moins une fois par jour pour tenir à jour "
        "ce qui est public ; si une copie ne peut pas avoir lieu à temps, la publication "
        "est suspendue plutôt que périmée."
    ),
    # Les noms des champs publics pour l'opérateur
    "assistant.field.title": "Titre",
    "assistant.field.description": "Description",
    "assistant.field.creators": "Auteurs",
    "assistant.field.contributors": "Contributeurs",
    "assistant.field.subjects": "Sujets",
    "assistant.field.languages": "Langues",
    "assistant.field.date.display": "Date",
    "assistant.field.rights.label": "Droits",
    "assistant.field.collection.label": "Collection",
    "assistant.field.timestamps.updated_at": "Dernière modification dans votre source",
    "assistant.field.holding_institution.label": "Établissement de conservation",
    "assistant.field.identifiers.ark": "Identifiant ARK",
    "assistant.field.identifiers.isbn": "ISBN",
    "assistant.field.identifiers.issn": "ISSN",
    "assistant.field.identifiers.doi": "DOI",
    "assistant.field.identifiers.call_number": "Cote",
    "assistant.field.links.source": "Lien vers la notice dans votre source",
    "assistant.field.id": "Identifiant",
    "assistant.field.type": "Type",
}
