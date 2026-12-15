"""The « Retirer Silene » page, English and French (lot L6-g, decision I-38)."""

from __future__ import annotations

EN: dict[str, str] = {
    "admin.nav.retire": "Remove Silene",
    "retire.title": "Remove Silene",
    "retire.lead": (
        "Stop publishing, close the access of partners, stop the synchronisations, delete "
        "the copy of your records, keep what you need, then remove the program. Each step "
        "can be done on its own, in this order or another."
    ),
    "retire.unknown": "This action does not exist.",
    "retire.impact.title": "What each step changes",
    "retire.impact.source": (
        "Your catalogue is never changed: Silene only reads it. Nothing here touches it."
    ),
    "retire.impact.keys": (
        "Partners lose their access as soon as their keys are revoked; your administration "
        "key keeps the console open."
    ),
    "retire.impact.copy": (
        "Deleting the copy removes the records Silene keeps. Harvesters are told, for each "
        "record they could have collected, that it was deleted; a record never published "
        "leaves no trace."
    ),
    "retire.impact.api": (
        "Once unpublished, the search, the records, the collections, the downloads and the "
        "harvesting service answer that nothing is published."
    ),
    "retire.impact.third_parties": (
        "Copies already made by others (harvesters, aggregators, partners) are out of your "
        "hands: unpublishing cannot erase them. Ask them to delete what they hold if needed."
    ),
    "retire.status.unpublished": "not published",
    "retire.status.private": "private",
    "retire.status.partners": "partners only",
    "retire.status.public": "public",
    "retire.status.suspended": "suspended",
    "retire.unpublish.title": "Unpublish",
    "retire.unpublish.lead": (
        "Stops the publication for good: unlike the emergency suspension, nothing restarts "
        "it but the setup assistant."
    ),
    "retire.unpublish.status": "Publication now: {status}.",
    "retire.unpublish.none": "Nothing is published.",
    "retire.unpublish.submit": "Unpublish",
    "retire.keys.title": "Partner keys",
    "retire.keys.lead": "{count} partner key(s) still open the access.",
    "retire.keys.none": "No partner key opens the access.",
    "retire.keys.submit": "Revoke every partner key",
    "retire.keys.admin": "Administration keys stay: they open this console.",
    "retire.jobs.title": "Synchronisations",
    "retire.jobs.lead": (
        "{count} task(s) under way or waiting. Stopping cancels them and keeps any new "
        "synchronisation from starting, even after a restart, until you resume them."
    ),
    "retire.jobs.submit": "Stop the synchronisations",
    "retire.jobs.halted": "The synchronisations have been stopped since {date}.",
    "retire.jobs.stopping": "{count} task(s) are still stopping.",
    "retire.jobs.resume": "Resume the synchronisations",
    "retire.copy.title": "The copy of your records",
    "retire.copy.lead": "Silene keeps {records} record(s) from {sources} source(s).",
    "retire.copy.none": "Silene keeps no record.",
    "retire.copy.direct": "Silene reads your catalogue directly: it keeps no copy.",
    "retire.copy.submit": "Delete the copy",
    "retire.export.title": "Keep a copy",
    "retire.export.lead": (
        "The settings file holds the configuration without any password or key. A backup "
        "holds everything needed to start again elsewhere, apart from the passwords of the "
        "source, which are asked again."
    ),
    "retire.export.config": "Download the settings (without secrets)",
    "retire.export.backup": "Create a backup",
    "retire.export.backup.where": "Backups are downloaded from the page",
    "retire.export.backup.link": "Maintenance",
    "retire.export.backup.started": (
        "Backup started (task {job}); download it from the Maintenance page once written."
    ),
    "retire.data.title": "Where the data is",
    "retire.data.where": "Silene keeps its data in",
    "retire.data.secrets": (
        "Kept data holds the administration key, the partner keys, the key that signs the "
        "harvesting and the credentials of your source: keep it out of reach, or erase it."
    ),
    "retire.data.uninstaller": (
        "Uninstalling the program (Windows Settings, or the application moved to the Bin on "
        "a Mac) removes Silene but keeps this data: installing Silene again picks it up."
    ),
    "retire.erase.title": "Erase the data of this computer",
    "retire.erase.lead": (
        "Silene stops, erases its data directory (configuration, keys, copy, backups kept "
        "there) and closes. This cannot be undone: create a backup and download it first."
    ),
    "retire.erase.label": "Type {word} to confirm",
    "retire.erase.submit": "Erase and close Silene",
    "retire.erase.server": (
        "Here the data is erased by whoever runs the server, not from this page:"
    ),
    "retire.erase.server.backup": "keep a backup:",
    "retire.erase.server.archive": "server installed from the archive, with the data and the account:",
    "retire.erase.server.other": "any other installation: stop Silene, then delete the directory",
    "retire.erase.refused.not_desktop": "Erasing is offered by the desktop app only.",
    "retire.erase.refused.not_desktop_home": (
        "Silene uses another data directory than this computer's: erase it yourself."
    ),
    "retire.erase.refused.symlink": (
        "The data directory holds a link to elsewhere: erasing is refused, so that nothing "
        "outside it is deleted."
    ),
    "retire.erase.refused.mount_point": (
        "The data directory holds another disk: erasing is refused."
    ),
    "retire.erase.refused.special_file": (
        "The data directory holds something that is not a file: erasing is refused."
    ),
    "retire.erase.refused.foreign_layout": (
        "The data directory holds files Silene did not write: erasing is refused. Move them "
        "away, or erase the directory yourself."
    ),
    "retire.erase.refused.missing": "The data directory cannot be found.",
    "retire.erase.refused.not_a_directory": "The data directory is not a directory.",
    "retire.erasing.title": "Erasing",
    "retire.erasing.lead": (
        "Silene stops, erases its data and closes. The result is shown in a last message."
    ),
    "retire.confirm.cancel": "Cancel",
    "retire.confirm.unpublish.title": "Unpublish?",
    "retire.confirm.unpublish.lead": (
        "Every public service will answer that nothing is published. Publishing again goes "
        "through the setup assistant."
    ),
    "retire.confirm.unpublish.submit": "Yes, unpublish",
    "retire.confirm.revoke_keys.title": "Revoke every partner key?",
    "retire.confirm.revoke_keys.lead": (
        "Each partner loses the access at once, for good: a revoked key never works again."
    ),
    "retire.confirm.revoke_keys.submit": "Yes, revoke them",
    "retire.confirm.stop_jobs.title": "Stop the synchronisations?",
    "retire.confirm.stop_jobs.lead": (
        "Synchronisations under way are cancelled; none starts again until you resume "
        "them. A backup under way goes on."
    ),
    "retire.confirm.stop_jobs.submit": "Yes, stop them",
    "retire.confirm.delete_mirror.title": "Delete the copy of your records?",
    "retire.confirm.delete_mirror.lead": (
        "The synchronisations stop and the records Silene keeps are deleted. Your catalogue "
        "is not touched; copying it again needs a new synchronisation."
    ),
    "retire.confirm.delete_mirror.submit": "Yes, delete the copy",
    "retire.done.unpublish": "Unpublished: nothing is published any more.",
    "retire.done.revoke_keys": "Every partner key is revoked.",
    "retire.done.stop_jobs": "The synchronisations are stopped.",
    "retire.done.resume_jobs": "The synchronisations may run again.",
    "retire.done.delete_mirror": "The copy is deleted.",
}

FR: dict[str, str] = {
    "admin.nav.retire": "Retirer Silene",
    "retire.title": "Retirer Silene",
    "retire.lead": (
        "Cesser de publier, fermer l'accès des partenaires, arrêter les synchronisations, "
        "supprimer la copie de vos notices, garder ce qu'il vous faut, puis retirer le "
        "programme. Chaque étape se fait à part, dans cet ordre ou un autre."
    ),
    "retire.unknown": "Cette action n'existe pas.",
    "retire.impact.title": "Ce que change chaque étape",
    "retire.impact.source": (
        "Votre catalogue n'est jamais modifié : Silene ne fait que le lire. Rien ici n'y touche."
    ),
    "retire.impact.keys": (
        "Les partenaires perdent leur accès dès que leurs clés sont révoquées ; votre clé "
        "d'administration garde la console ouverte."
    ),
    "retire.impact.copy": (
        "Supprimer la copie retire les notices que garde Silene. Les moissonneurs "
        "apprennent, pour chaque notice qu'ils ont pu recueillir, qu'elle est supprimée ; "
        "une notice jamais publiée ne laisse aucune trace."
    ),
    "retire.impact.api": (
        "Une fois dépubliés, la recherche, les notices, les collections, les téléchargements "
        "et le service de moissonnage répondent que rien n'est publié."
    ),
    "retire.impact.third_parties": (
        "Les copies déjà faites par d'autres (moissonneurs, agrégateurs, partenaires) "
        "échappent à votre contrôle : une dépublication ne peut pas les effacer. Demandez-leur "
        "au besoin de supprimer ce qu'ils détiennent."
    ),
    "retire.status.unpublished": "non publiée",
    "retire.status.private": "privée",
    "retire.status.partners": "partenaires seulement",
    "retire.status.public": "publique",
    "retire.status.suspended": "suspendue",
    "retire.unpublish.title": "Dépublier",
    "retire.unpublish.lead": (
        "Arrête la publication pour de bon : à la différence de la suspension d'urgence, "
        "seul l'assistant de mise en service la relance."
    ),
    "retire.unpublish.status": "Publication actuelle : {status}.",
    "retire.unpublish.none": "Rien n'est publié.",
    "retire.unpublish.submit": "Dépublier",
    "retire.keys.title": "Clés des partenaires",
    "retire.keys.lead": "{count} clé(s) de partenaire ouvrent encore l'accès.",
    "retire.keys.none": "Aucune clé de partenaire n'ouvre l'accès.",
    "retire.keys.submit": "Révoquer toutes les clés des partenaires",
    "retire.keys.admin": "Les clés d'administration restent : elles ouvrent cette console.",
    "retire.jobs.title": "Synchronisations",
    "retire.jobs.lead": (
        "{count} tâche(s) en cours ou en attente. Arrêter les annule et empêche toute "
        "nouvelle synchronisation de démarrer, même après un redémarrage, jusqu'à ce que vous "
        "les repreniez."
    ),
    "retire.jobs.submit": "Arrêter les synchronisations",
    "retire.jobs.halted": "Les synchronisations sont arrêtées depuis le {date}.",
    "retire.jobs.stopping": "{count} tâche(s) sont encore en train de s'arrêter.",
    "retire.jobs.resume": "Reprendre les synchronisations",
    "retire.copy.title": "La copie de vos notices",
    "retire.copy.lead": "Silene garde {records} notice(s) de {sources} source(s).",
    "retire.copy.none": "Silene ne garde aucune notice.",
    "retire.copy.direct": "Silene lit directement votre catalogue : il n'en garde aucune copie.",
    "retire.copy.submit": "Supprimer la copie",
    "retire.export.title": "Garder une copie",
    "retire.export.lead": (
        "Le fichier de réglages contient la configuration sans aucun mot de passe ni clé. "
        "Une sauvegarde contient tout ce qu'il faut pour reprendre ailleurs, sauf les mots de "
        "passe de la source, redemandés."
    ),
    "retire.export.config": "Télécharger les réglages (sans secrets)",
    "retire.export.backup": "Créer une sauvegarde",
    "retire.export.backup.where": "Les sauvegardes se téléchargent depuis la page",
    "retire.export.backup.link": "Maintenance",
    "retire.export.backup.started": (
        "Sauvegarde lancée (tâche {job}) ; téléchargez-la depuis la page Maintenance une fois "
        "écrite."
    ),
    "retire.data.title": "Où sont les données",
    "retire.data.where": "Silene garde ses données dans",
    "retire.data.secrets": (
        "Les données gardées contiennent la clé d'administration, les clés des partenaires, "
        "la clé qui signe le moissonnage et les identifiants de votre source : gardez-les "
        "hors d'atteinte, ou effacez-les."
    ),
    "retire.data.uninstaller": (
        "Désinstaller le programme (Paramètres de Windows, ou application mise à la "
        "Corbeille sur Mac) retire Silene mais garde ces données : réinstaller Silene les "
        "reprend."
    ),
    "retire.erase.title": "Effacer les données de ce poste",
    "retire.erase.lead": (
        "Silene s'arrête, efface son répertoire de données (configuration, clés, copie, "
        "sauvegardes qui s'y trouvent) et se ferme. C'est sans retour : créez une sauvegarde "
        "et téléchargez-la d'abord."
    ),
    "retire.erase.label": "Tapez {word} pour confirmer",
    "retire.erase.submit": "Effacer et fermer Silene",
    "retire.erase.server": (
        "Ici, les données s'effacent par la personne qui gère le serveur, pas depuis cette page :"
    ),
    "retire.erase.server.backup": "garder une sauvegarde :",
    "retire.erase.server.archive": (
        "serveur installé depuis l'archive, avec les données et le compte :"
    ),
    "retire.erase.server.other": (
        "toute autre installation : arrêtez Silene, puis supprimez le répertoire"
    ),
    "retire.erase.refused.not_desktop": "Seule l'application de bureau propose l'effacement.",
    "retire.erase.refused.not_desktop_home": (
        "Silene utilise un autre répertoire de données que celui du poste : effacez-le vous-même."
    ),
    "retire.erase.refused.symlink": (
        "Le répertoire de données contient un lien vers ailleurs : l'effacement est refusé, "
        "pour que rien hors de lui ne soit supprimé."
    ),
    "retire.erase.refused.mount_point": (
        "Le répertoire de données contient un autre disque : l'effacement est refusé."
    ),
    "retire.erase.refused.special_file": (
        "Le répertoire de données contient autre chose qu'un fichier : l'effacement est refusé."
    ),
    "retire.erase.refused.foreign_layout": (
        "Le répertoire de données contient des fichiers que Silene n'a pas écrits : "
        "l'effacement est refusé. Déplacez-les, ou effacez le répertoire vous-même."
    ),
    "retire.erase.refused.missing": "Le répertoire de données est introuvable.",
    "retire.erase.refused.not_a_directory": "Le répertoire de données n'est pas un répertoire.",
    "retire.erasing.title": "Effacement",
    "retire.erasing.lead": (
        "Silene s'arrête, efface ses données et se ferme. Un dernier message donne le résultat."
    ),
    "retire.confirm.cancel": "Annuler",
    "retire.confirm.unpublish.title": "Dépublier ?",
    "retire.confirm.unpublish.lead": (
        "Chaque service public répondra que rien n'est publié. Publier de nouveau passe par "
        "l'assistant de mise en service."
    ),
    "retire.confirm.unpublish.submit": "Oui, dépublier",
    "retire.confirm.revoke_keys.title": "Révoquer toutes les clés des partenaires ?",
    "retire.confirm.revoke_keys.lead": (
        "Chaque partenaire perd l'accès aussitôt et pour de bon : une clé révoquée ne sert "
        "plus jamais."
    ),
    "retire.confirm.revoke_keys.submit": "Oui, les révoquer",
    "retire.confirm.stop_jobs.title": "Arrêter les synchronisations ?",
    "retire.confirm.stop_jobs.lead": (
        "Les synchronisations en cours sont annulées ; aucune ne repart avant que vous les "
        "repreniez. Une sauvegarde en cours continue."
    ),
    "retire.confirm.stop_jobs.submit": "Oui, les arrêter",
    "retire.confirm.delete_mirror.title": "Supprimer la copie de vos notices ?",
    "retire.confirm.delete_mirror.lead": (
        "Les synchronisations s'arrêtent et les notices que garde Silene sont supprimées. "
        "Votre catalogue n'est pas touché ; le recopier demande une nouvelle synchronisation."
    ),
    "retire.confirm.delete_mirror.submit": "Oui, supprimer la copie",
    "retire.done.unpublish": "Dépublié : plus rien n'est publié.",
    "retire.done.revoke_keys": "Toutes les clés des partenaires sont révoquées.",
    "retire.done.stop_jobs": "Les synchronisations sont arrêtées.",
    "retire.done.resume_jobs": "Les synchronisations peuvent reprendre.",
    "retire.done.delete_mirror": "La copie est supprimée.",
}
