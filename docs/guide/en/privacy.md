# Privacy

This page says what Silene records, why, for how long, and what it never
does. The institution that runs Silene remains responsible for what it
publishes and for informing its users.

## What Silene records

- **Usage log:** for each request, its date, path, status, duration and
  the caller: the key's identifier when a key is used, otherwise the
  caller's IP address. It feeds the *Usage* page and the dashboard.
- **Logs:** one line per request (identifier, path, status, duration,
  key identifier). Secrets, passwords, tokens and one-time links are
  removed before writing.
- **Keys:** only a fingerprint of each key; the key itself is shown
  once, at its creation.
- **The copy of your records:** only what the source serves to the
  public, or what you approved.

## How long

The usage log is deleted after 30 days by default
(`storage.usage_events_retention_days`). Logs follow the rotation of
your system or container. Backups keep what existed when they were made:
delete the ones you no longer need.

## What Silene never does

- It sends nothing to the project or to a third party: no telemetry. The
  check for a new version is off by default and only reads the public
  list of releases when you turn it on.
- It never writes to your source.
- It never puts a credential of your source in a backup, an export or a
  support sheet.

## Your obligations

Publishing a catalogue may involve personal data (authors, donors,
people represented) and rights on the records. Check, before
publishing, that you may distribute what you publish, and tell your
users who to contact. Silene's publication is a choice you make field by
field; nothing is published by default.

## Removing everything

The *Remove Silene* page unpublishes, revokes the keys and deletes the
copy; the procedure to erase all data is in
[INSTALL, removing Silene](../../../INSTALL.md#removing-silene).
