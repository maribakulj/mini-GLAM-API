"""The public home page's lists, English and French (lot L6-e).

Merged into the catalogue of :mod:`app.i18n`; the headings of the page
stay in :mod:`app.i18n` itself. Everything the page shows goes through
``t()``: no text is written in a template.
"""

from __future__ import annotations

EN: dict[str, str] = {
    "landing.profile.library.name": "Library",
    "landing.profile.library.body": (
        "a lean Dublin Core shape (identifier, type, title, description, creators). Fits Koha, "
        "PMB, Orphée, Aleph and every OAI-PMH catalogue."
    ),
    "landing.profile.museum.name": "Museum",
    "landing.profile.museum.body": (
        "adds a museum block (inventory number, artist, medium, dimensions, acquisition date, "
        "current location) and passes IIIF manifests through. Fits Axiell, TMS, Micromusée, "
        "Mobydoc."
    ),
    "landing.profile.archive.name": "Archive",
    "landing.profile.archive.body": (
        "adds an archive block (unit identifier, level, extent, repository, scope and content, "
        "access conditions, parent). Fits AtoM, Mnesys, Ligeo, ArchivesSpace, PLEADE."
    ),
    "landing.importer.oai_dc.name": "OAI-PMH — Dublin Core",
    "landing.importer.oai_dc.body": ": the universal path for library and OAI catalogues.",
    "landing.importer.oai_lido.name": "OAI-PMH — LIDO",
    "landing.importer.oai_lido.body": ": museums, through their collections software.",
    "landing.importer.oai_marcxml.name": "OAI-PMH — MARCXML",
    "landing.importer.oai_marcxml.body": ": libraries that publish MARC over OAI.",
    "landing.importer.oai_ead.name": "OAI-PMH — EAD",
    "landing.importer.oai_ead.body": ": archive finding aids over OAI.",
    "landing.importer.lido_file.name": "LIDO file",
    "landing.importer.lido_file.body": ": one-off XML exports.",
    "landing.importer.marc_file.name": "MARC (.mrc, ISO 2709) and MARCXML files",
    "landing.importer.marc_file.body": ": MARC21 or UNIMARC.",
    "landing.importer.ead_file.name": "EAD file",
    "landing.importer.ead_file.body": ": EAD 2002 and EAD3.",
    "landing.importer.csv_file.name": "CSV spreadsheet",
    "landing.importer.csv_file.body": (
        ": save it as UTF-8 CSV with an identifier column, Silene takes it in."
    ),
    "landing.not.website": (
        "Not an end-user website or a discovery front-end: it is the data API underneath "
        "whichever front-end you already use (or the one a provider builds on top)."
    ),
    "landing.not.engine": (
        "Not a replacement for your search engine: it reads the engine you already run, never "
        "writes to it, or serves its own copy of your public records."
    ),
    "landing.not.cms": (
        "Not a content management system: your library, museum or archive software stays the "
        "source of truth; Silene only republishes."
    ),
    "landing.next.setup.link": "Run the setup assistant",
    "landing.next.setup.body": (
        "— it recognises your catalogue and helps you publish a first configuration."
    ),
    "landing.next.imports.link": "Connect an import source",
    "landing.next.imports.body": (
        "— an OAI-PMH catalogue, a MARC, LIDO or EAD export, or a CSV spreadsheet."
    ),
    "landing.next.oai.link": "Announce your OAI-PMH address",
    "landing.next.oai.body": "to aggregators, so that they can harvest you directly.",
    "about.fits.run": "You run {brand} beside your catalogue, on a computer or a server.",
    "about.fits.connect": (
        "You connect your catalogue (library, museum or archive software) through the "
        "assistant or one of the importers."
    ),
    "about.fits.serve": (
        "{brand} reads your public records, without ever writing to your systems, and serves "
        "them through a public API and an OAI-PMH provider."
    ),
    "about.fits.harvest": ("Aggregators harvest you; your website (or a provider's) uses the API."),
}

FR: dict[str, str] = {
    "landing.profile.library.name": "Bibliothèque",
    "landing.profile.library.body": (
        "un schéma Dublin Core épuré (identifiant, type, titre, description, auteurs). "
        "Convient à Koha, PMB, Orphée, Aleph et à tout catalogue OAI-PMH."
    ),
    "landing.profile.museum.name": "Musée",
    "landing.profile.museum.body": (
        "ajoute un bloc musée (numéro d'inventaire, artiste, technique, dimensions, date "
        "d'acquisition, localisation) et transmet les manifestes IIIF. Convient à Axiell, TMS, "
        "Micromusée, Mobydoc."
    ),
    "landing.profile.archive.name": "Archives",
    "landing.profile.archive.body": (
        "ajoute un bloc archives (cote de l'unité, niveau, importance matérielle, service "
        "d'archives, présentation du contenu, conditions d'accès, unité parente). Convient à "
        "AtoM, Mnesys, Ligeo, ArchivesSpace, PLEADE."
    ),
    "landing.importer.oai_dc.name": "OAI-PMH — Dublin Core",
    "landing.importer.oai_dc.body": " : la voie universelle des SIGB et des catalogues OAI.",
    "landing.importer.oai_lido.name": "OAI-PMH — LIDO",
    "landing.importer.oai_lido.body": " : les musées, par leur logiciel de collections.",
    "landing.importer.oai_marcxml.name": "OAI-PMH — MARCXML",
    "landing.importer.oai_marcxml.body": " : les bibliothèques qui publient du MARC par OAI.",
    "landing.importer.oai_ead.name": "OAI-PMH — EAD",
    "landing.importer.oai_ead.body": " : les instruments de recherche archivistiques par OAI.",
    "landing.importer.lido_file.name": "Fichier LIDO",
    "landing.importer.lido_file.body": " : les exports XML ponctuels.",
    "landing.importer.marc_file.name": "Fichiers MARC (.mrc, ISO 2709) et MARCXML",
    "landing.importer.marc_file.body": " : MARC21 ou UNIMARC.",
    "landing.importer.ead_file.name": "Fichier EAD",
    "landing.importer.ead_file.body": " : EAD 2002 et EAD3.",
    "landing.importer.csv_file.name": "Tableur CSV",
    "landing.importer.csv_file.body": (
        " : enregistrez-le en CSV UTF-8 avec une colonne d'identifiants, Silene l'intègre."
    ),
    "landing.not.website": (
        "Pas un site grand public ni une interface de découverte : c'est l'API de données "
        "sous l'interface que vous utilisez déjà (ou que votre prestataire construira "
        "par-dessus)."
    ),
    "landing.not.engine": (
        "Pas un remplaçant de votre moteur de recherche : il lit le moteur que vous avez déjà, "
        "sans jamais y écrire, ou sert sa propre copie de vos notices publiques."
    ),
    "landing.not.cms": (
        "Pas un système de gestion de contenu : votre SIGB, votre logiciel de musée ou "
        "d'archives reste la source de vérité ; Silene se contente de republier."
    ),
    "landing.next.setup.link": "Lancez l'assistant de configuration",
    "landing.next.setup.body": (
        "— il reconnaît votre catalogue et vous aide à publier une première configuration."
    ),
    "landing.next.imports.link": "Connectez une source d'import",
    "landing.next.imports.body": ("— catalogue OAI-PMH, export MARC, LIDO ou EAD, ou tableur CSV."),
    "landing.next.oai.link": "Annoncez votre adresse OAI-PMH",
    "landing.next.oai.body": "aux agrégateurs, pour qu'ils puissent vous moissonner directement.",
    "about.fits.run": (
        "Vous lancez {brand} à côté de votre catalogue, sur un ordinateur ou un serveur."
    ),
    "about.fits.connect": (
        "Vous connectez votre catalogue (SIGB, logiciel de musée ou d'archives) par "
        "l'assistant ou l'un des importeurs."
    ),
    "about.fits.serve": (
        "{brand} lit vos notices publiques, sans jamais écrire dans vos systèmes, et les sert "
        "par une API publique et un fournisseur OAI-PMH."
    ),
    "about.fits.harvest": (
        "Les agrégateurs vous moissonnent ; votre site (ou celui d'un prestataire) utilise l'API."
    ),
}
