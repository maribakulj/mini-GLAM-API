# Confidentialité

Cette page dit ce que Silene enregistre, pourquoi, pour combien de
temps, et ce qu'il ne fait jamais. L'institution qui exploite Silene
reste responsable de ce qu'elle publie et de l'information de ses
usagers.

## Ce que Silene enregistre

- **Journal d'usage :** pour chaque requête, sa date, son chemin, son
  statut, sa durée et l'appelant : l'identifiant de la clé quand une clé
  est utilisée, sinon l'adresse IP de l'appelant. Il alimente la page
  *Usage* et le tableau de bord.
- **Journaux :** une ligne par requête (identifiant, chemin, statut,
  durée, identifiant de clé). Secrets, mots de passe, jetons et liens à
  usage unique sont retirés avant l'écriture.
- **Clés :** seulement une empreinte de chaque clé ; la clé elle-même
  n'est montrée qu'une fois, à sa création.
- **La copie de vos notices :** seulement ce que la source sert au
  public, ou ce que vous avez approuvé.

## Pour combien de temps

Le journal d'usage est effacé après 30 jours par défaut
(`storage.usage_events_retention_days`). Les journaux suivent la
rotation de votre système ou de votre conteneur. Les sauvegardes gardent
ce qui existait au moment où elles ont été faites : supprimez celles
dont vous n'avez plus besoin.

## Ce que Silene ne fait jamais

- Il n'envoie rien au projet ni à un tiers : aucune télémétrie. La
  recherche d'une nouvelle version est désactivée par défaut et ne lit
  que la liste publique des versions quand vous l'activez.
- Il n'écrit jamais dans votre source.
- Il ne met jamais un identifiant de votre source dans une sauvegarde,
  un export ou une fiche d'assistance.

## Vos obligations

Publier un catalogue peut toucher des données personnelles (auteurs,
donateurs, personnes représentées) et des droits sur les notices.
Vérifiez, avant de publier, que vous pouvez diffuser ce que vous
publiez, et dites à vos usagers qui contacter. La publication de Silene
est un choix que vous faites champ par champ ; rien n'est publié par
défaut.

## Tout effacer

La page *Retirer Silene* dépublie, révoque les clés et supprime la
copie ; la procédure pour effacer toutes les données est dans
[INSTALL, retirer Silene](../../../INSTALL.md#removing-silene).
