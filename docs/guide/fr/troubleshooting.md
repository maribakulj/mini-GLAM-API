# Dépannage

Chaque refus porte un code ; le [catalogue des erreurs](errors.md) dit
ce que chacun veut dire et que faire. Les cas les plus fréquents
suivent.

## Connexion à la console

- **La clé d'administration est perdue.** Elle est gardée dans
  `data/bootstrap_admin.key` sous `SILENE_HOME` (sur un serveur,
  `sudo cat /var/lib/silene/data/bootstrap_admin.key`).
- **Le lien à usage unique a expiré.** Il vaut cinq minutes, une fois :
  `silene start` en donne un nouveau, ou connectez-vous avec la clé sur
  `/admin/login`.
- **Trop de tentatives.** Patientez une minute : la connexion est
  limitée.

## La source

- **Silene ne reconnaît pas la source.** L'assistant explique pourquoi
  et propose une fiche d'assistance, sans aucun secret, à transmettre à
  qui gère la source : quelle interface activer, quels droits donner.
- **Niveau C ou D.** C est expérimental : la publication reste bloquée
  sauf acquittement d'un expert. D n'est jamais publiable : pas
  d'interface utilisable, accès refusé, ou visibilité impossible à
  établir. Voir [Compatibilité](compatibility.md).
- **`backend_unavailable`.** Silene ne joint pas la source : vérifiez
  qu'elle fonctionne, son adresse et les identifiants, puis réessayez.
  Après plusieurs échecs de suite, Silene cesse d'appeler la source un
  moment (30 s par défaut) et le dit dans `Retry-After` : le premier
  appel suivant dit si elle est revenue.
- **Silene refuse exprès de joindre une source.** Une adresse réservée
  (comme l'adresse de métadonnées de nuage `169.254.169.254`) n'est
  jamais jointe. Une source au nom complet (`catalogue.musee.fr`)
  compte comme sur internet : si ce nom mène à votre réseau local,
  Silene vous demande une fois s'il s'agit de votre serveur (« Serveur
  du réseau interne (intranet) ») ; répondez oui dans l'assistant, le mode
  expert, la console ou le tableau de bord. Une source
  confirmée sur le réseau local qui mène ensuite à internet est refusée
  aussi : vérifiez l'adresse et le serveur de noms. Un certificat auquel le
  système ne fait pas confiance arrête la connexion avant l'envoi de
  tout mot de passe.
- **`backend_saturated`.** Silene a déjà auprès de la source autant de
  recherches que `backend.max_concurrent_requests` le permet (5 par
  défaut) : la source est lente, ou la charge forte. Les appelants
  réessaient après `Retry-After` ; ne relevez le réglage que si la
  source le supporte.

## La publication

- **Tout appel public répond 503.** La publication est suspendue,
  dépubliée ou en reconstruction. Le tableau de bord dit laquelle et
  propose l'action. Après une restauration, la publication reste
  suspendue à dessein jusqu'à ce que vous la repreniez.
- **La reprise est refusée par `visibility_stale`.** Silene n'a pas
  vérifié depuis plus de 24 heures ce qui est encore public dans la
  source : lancez d'abord une synchronisation complète.
- **Les appelants reçoivent 429.** Avec `quota_exceeded`, ils dépassent
  le quota : attendre `Retry-After`, ou donner au partenaire une clé à
  son propre quota. Avec `concurrency_exceeded`, un appelant (une clé,
  une adresse) a déjà `rate_limit.public_max_inflight` requêtes en cours
  (2 par défaut) : il doit attendre qu'elles finissent. Derrière un proxy
  inverse, déclarez-le dans les réglages réseau, sinon tous les
  appelants partagent l'adresse du proxy. Beaucoup d'appelants ensemble
  peuvent encore remplir la source : un pare-feu applicatif devant
  Silene y répond.

## Le poste

- **`silene selfcheck` échoue.** La copie exige SQLite 3.37 ou plus avec
  FTS5, un `SILENE_HOME` sur un disque local (pas un partage réseau) et
  aucun autre processus Silene sur le même dossier.
- **La configuration est refusée au démarrage.** `silene check-config`
  nomme le champ ; `silene config revisions` et `silene config rollback N`
  reviennent à une version qui fonctionnait.
- **Windows ou macOS avertissent sur l'installateur.** Les aperçus ne
  sont pas encore signés : voir le [premier lancement](../../first-launch.md).
- **Les premières recherches sont lentes après un redémarrage.** Après
  un redémarrage de la machine, les premières recherches lisent la copie
  de Silene sur le disque et peuvent prendre plusieurs secondes sur un
  grand catalogue ; la vitesse habituelle revient ensuite. Rien à faire.
- **Le disque est plein.** La zone maintenance du tableau de bord montre
  la place libre et les sauvegardes ; Silene refuse une sauvegarde ou une
  mise à jour qui ne tiendrait pas, avant d'écrire quoi que ce soit.

## Demander de l'aide

Téléchargez la fiche d'assistance que l'assistant propose sur son écran
de connexion (`/admin/ui/setup/support-sheet`) : elle décrit la source
et ce qu'il faut y activer, sans aucune clé, aucun mot de passe ni
jeton. Ajoutez le `request_id` de la réponse en échec, que les journaux
reprennent.
