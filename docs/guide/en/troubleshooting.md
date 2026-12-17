# Troubleshooting

Each refusal comes with a code; the [error catalogue](errors.md) says
what each one means and what to do. The most frequent cases follow.

## Signing in

- **The administration key is lost.** It is kept in
  `data/bootstrap_admin.key` under `SILENE_HOME` (on a server,
  `sudo cat /var/lib/silene/data/bootstrap_admin.key`).
- **The one-time link has expired.** It is valid five minutes, once:
  `silene start` again gives a new one, or sign in with the key at
  `/admin/login`.
- **Too many attempts.** Wait a minute: the sign-in is limited.

## The source

- **Silene does not recognise the source.** The assistant explains why
  and offers a support sheet, without any secret, to send to whoever
  runs the source: which interface to enable, which rights to give.
- **Level C or D.** C is experimental: publication stays blocked unless
  an expert acknowledges it. D is never publishable: no usable
  interface, access refused, or visibility impossible to determine. See
  [Compatibility](compatibility.md).
- **`backend_unavailable`.** Silene cannot reach the source: check it
  runs, its address and the credentials, then try again. After several
  failures in a row, Silene stops calling the source for a while (30 s
  by default) and says so in `Retry-After`: the first call after that
  tells whether it is back.
- **Silene does not connect to a source on purpose.** A reserved
  address (such as the cloud metadata address `169.254.169.254`) is
  never reached. A source with a full name (`catalogue.museum.org`)
  counts as on the internet: if that name leads to your local network,
  Silene asks you once whether it is your server ("Internal network
  server (intranet)"); answer yes in the assistant, expert mode, the
  console or the dashboard. A source you confirmed on the local network
  that then leads to the internet is refused too: check the address and
  the name server. A certificate the system does not trust stops the connection
  before any password is sent.
- **`backend_saturated`.** Silene already has as many searches at the
  source as `backend.max_concurrent_requests` allows (5 by default):
  the source is slow, or the load high. Callers retry after
  `Retry-After`; raise the setting only if the source can take it.

## Publication

- **Every public call answers 503.** The publication is suspended,
  unpublished, or being rebuilt. The dashboard says which and offers the
  action. After a restore, the publication stays suspended on purpose
  until you resume it.
- **Resuming is refused with `visibility_stale`.** Silene has not checked
  for more than 24 hours what is still public at the source: run a full
  synchronisation first.
- **Callers get 429.** With `quota_exceeded`, they exceed the quota:
  wait for `Retry-After`, or give the partner a key with its own quota.
  With `concurrency_exceeded`, one caller (one key, one address) already
  has `rate_limit.public_max_inflight` requests running (2 by default):
  it should wait for them. Behind a reverse proxy, declare it in the
  network settings, or every caller shares the proxy's address. Many
  callers together can still fill the source: an application firewall
  in front of Silene is the answer to that.

## The machine

- **`silene selfcheck` fails.** The copy needs SQLite 3.37 or later with
  FTS5, a `SILENE_HOME` on a local disk (not a network share) and no
  other Silene process on the same home.
- **The configuration is refused at start.** `silene check-config` names
  the field; `silene config revisions` and `silene config rollback N`
  return to a version that worked.
- **Windows or macOS warn about the installer.** The previews are not
  signed yet: see [first launch](../../first-launch.md).
- **The first searches are slow after a restart.** After the machine
  restarts, the first searches read Silene's copy from the disk and can
  take several seconds on a large catalogue; the usual speed comes back
  after them. Nothing to do.
- **The disk is full.** The dashboard's maintenance zone shows the free
  space and the backups; Silene refuses a backup or an update that
  would not fit, before writing anything.

## Asking for help

Download the support sheet the assistant offers on its connection
screen (`/admin/ui/setup/support-sheet`): it describes the source and
what to enable on it, without any key, password or token. Add the
`request_id` of the failed answer, which the logs share.
