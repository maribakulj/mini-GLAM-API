# Signing: installers, image and archives

This document explains how the release artefacts are signed, what a
maintainer needs to set up to **sign the desktop installers** (so
operators stop seeing SmartScreen / Gatekeeper warnings), and how the
in-app release-info endpoint works. Verifying a release is in
[INSTALL.md](../INSTALL.md), *Verifying a release*; publishing and
re-running one in INSTALL.md, *Release dry run* and *Re-running a
release*.

> **No signing secret at repository level.** The signing secrets
> (`SIGNPATH_API_TOKEN`, `APPLE_*`) live **only in the `release`
> environment** (Settings → Environments → `release` → Environment
> secrets), never under Settings → Secrets and variables → Actions →
> *Repository secrets*. A repository secret can be read by any workflow
> pushed to any branch by an account with write access; an environment
> secret only reaches the jobs that name the environment, after a
> reviewer approved them (decisions I-22, I-25, I-30).

## Current status (lots L7-c, L7-e)

Everything is built by the `release.yml` workflow and published only on a
pushed release tag (`v<version>` matching `pyproject.toml`), after every
gate (lint, tests, real-backend suites, docker-e2e, archive install tests,
upgrade from the previous release, desktop install tests) and after a
reviewer approved the `release` environment. Pull requests and manual
runs (`workflow_dispatch`, no input) are dry runs: they build and verify
the same artefacts and sign or publish nothing.

| Artefact | Signature | Needs |
|---|---|---|
| OCI image (`ghcr.io/<owner>/silene`, amd64 + arm64) | cosign keyless, index and platforms; CycloneDX SBOM and SLSA provenance attached | nothing: the job's OIDC token |
| Server archives, `SHA256SUMS` | cosign keyless `sign-blob` (`*.sigstore.json` bundles); SLSA provenance of every file of `SHA256SUMS` | nothing: the job's OIDC token |
| Windows `.msi` | Authenticode by SignPath Foundation (job `sign-windows`) | a SignPath project, `SIGNPATH_API_TOKEN` in the environment, three variables |
| macOS `.pkg` | Developer ID + notarization by Briefcase (job `sign-macos`) | an Apple Developer account, the `APPLE_*` secrets in the environment, one variable |

Until the signing services are set up (**BLOQUÉ (humain)** in the V1
plan, lot L7), the installers ship as unsigned technical-evaluation
previews (decision D-6, lot L7-d), named
`silene-<v>-preview-<platform>-<arch>`, and the release notes say so for
each file:

- **Windows**: `briefcase package windows app -p msi --adhoc-sign`
  produces an unsigned per-user `.msi` (Briefcase 0.4.8: the output
  format is `app`, MSI a packaging format). SmartScreen warns the first
  time an operator runs it.
- **macOS**: `briefcase package macOS app -p pkg --adhoc-sign` produces
  an arm64 `.pkg` whose app is ad-hoc signed: it launches on the building
  machine, but Gatekeeper prompts for confirmation elsewhere.

Before upload, each is installed and exercised on the runner that built
it (`scripts/desktop/`, INSTALL.md, *Desktop bundle*). A signed installer
keeps the same file name and passes the same install test again, signed,
before it is published. There is no Linux desktop package (the server
archive and the OCI image cover Linux).

## The `release` environment

Every job that signs or publishes names the GitHub environment `release`:
`sign-windows`, `sign-macos` and `publish`, and no other job. GitHub holds
each of them until a reviewer approves, and gives the environment's
secrets to them alone.

**Set it up once** (Settings → Environments → New environment →
`release`):

1. **Required reviewers**: tick it and add the maintainer. Leave
   *Prevent self-review* unticked while the maintainer is alone; tick it
   once a second maintainer can approve.
2. **Deployment branches and tags**: *Selected branches and tags*, then
   add a rule of type **tag** with the pattern `v*`, and nothing else.
3. **Environment secrets**: the signing secrets below, when a signing
   service is ready.

**Checked on every publishing run.** A job that names an environment that
does not exist creates it, unprotected. So the `plan` job of a tag push
reads the environment (`scripts/release/check-environment.sh`, permission
`actions: read`) before any job names it, and fails, naming the setting
to fix, when it does not exist, has no required reviewer, or does not
restrict its deployments. Nothing is built further and nothing is
published; once the environment is fixed, **Re-run all jobs** on that run.

**Who can create a `v*` tag decides who can publish.** The
environment's deployment rule admits any `v*` tag, and its reviewers
approve a run, not the tag's author: anyone with write access who can
push a `v*` tag starts a publishing run, and the approval is then the
only barrier. Two repository settings close that (BLOQUÉ (humain), V1
plan; nothing in the workflow can set them):

1. **Tag ruleset** (Settings → Rules → Rulesets → New tag ruleset):
   target `refs/tags/v*`, enforcement *Active*, rules *Restrict
   creations*, *Restrict updates* and *Restrict deletions*, bypass list
   the maintainer alone. A published tag is then never moved nor
   deleted (I-20), and only the maintainer starts a release.
2. **Branch protection of `main`** (a branch ruleset or a classic rule):
   pull request required, the CI checks required, no force push, no
   deletion. A release tag is cut from a reviewed `main`.

**Approvals.** After every gate passed, the run shows *Waiting for
review*: the signing jobs (when enabled) wait together, one approval for
both; then `publish` waits, a second approval. Without platform signing
there is a single approval. The run summary of `plan` announces them.

The Sigstore certificates name the workflow and the tag
(`…/release.yml@refs/tags/v<version>`), not the environment: the
verification in INSTALL.md does not change (to confirm on the first
release). They also carry the event that started the run: every
verification (the workflow's own, `github-release.sh verify`, TST-19's
`previous-archive.sh` and `docker-e2e.sh`, INSTALL.md) pins
`--certificate-github-workflow-trigger push`, since a manual run
(`workflow_dispatch`) on a tag ref would carry the same identity.

## Keyless signing (image and archives)

No key is stored anywhere. In the `publish` job (`id-token: write`),
cosign 3.1.6 (pinned with its SHA-256 in `scripts/release/tools.lock`)
obtains a short-lived certificate from Sigstore's Fulcio for the workflow
identity
`https://github.com/<owner>/<repo>/.github/workflows/release.yml@refs/tags/v<version>`
(issuer `https://token.actions.githubusercontent.com`) and records each
signature in the public Rekor log. The job verifies what it signed with
the same `cosign verify` / `cosign verify-blob` commands as INSTALL.md,
pinned on this tag and on the `push` trigger. Provenance comes from
`actions/attest-build-provenance` (GitHub artifact attestations, pushed
to the registry for the image); the SBOMs from syft 1.57.2 (CycloneDX
JSON).

**Sequence of `publish`** (decisions I-20, I-21, I-22):

1. the signed installers, when there are, replace the tested unsigned
   ones in the bundle under the same names; `SHA256SUMS` is recomputed
   (`bundle.py sums`) and verified (`bundle.py verify`, `sha256sum -c`);
2. refusal if a published release already exists for the tag;
3. the image index verified by `image-index` is pushed, unless the
   registry already has this version with the same digest (a re-run);
   another digest is refused;
4. cosign signs the image, attaches the SBOMs, then provenance of the
   image and of every file of `SHA256SUMS` (signed installers included);
5. cosign signs `SHA256SUMS` and each server archive;
6. the GitHub release is created as a **draft** with every file (drafts
   left by an earlier failed attempt are deleted first), downloaded again
   by the draft's id into an empty directory, and checked: same file list
   and bytes as the bundle, every Sigstore bundle verified, `sha256sum
   --strict -c SHA256SUMS`;
7. the draft is published: pre-release per the version, marked *latest*
   only for the highest final version published (`github-release.sh
   latest`, the same rule as the image's `latest` tag in step 3): a fix
   for an older line, `v1.4.3` after `v2.0.0`, leaves *latest* on
   `v2.0.0`.

A failure before the last step leaves at most a draft: nothing public on
the release side. **Releases immutable** (Settings → General → Releases)
should be ticked: then nobody can replace a published file (BLOQUÉ
(humain), V1 plan).

Nothing has to be configured for this part beyond the environment. A
fork that pushes a tag publishes nothing: `publish` and the signing jobs
also require the `maribakulj` owner.

## Platform signing in `release.yml`

The `desktop` gate always builds the installers unsigned, on every run,
and reads no secret. Signing happens in separate jobs, only on a
publishing tag push, after every gate and an approval, and only when the
platform is **enabled by a repository variable** (Settings → Secrets and
variables → Actions → *Variables*; a variable is not secret and can be
read in a job's `if:`, a secret cannot). `plan` reads the variables once
and freezes the choice for the whole run (`sign_windows`, `sign_macos`);
it fails when the SignPath variables are set in part, or `MACOS_SIGNING`
holds anything but `developer-id`.

**What the signing jobs run.** Every action of `release.yml` is pinned
by commit (with its version in a comment), first-party ones included.
Briefcase and every dependency are installed with `pip install
--require-hashes --only-binary=:all: -r
scripts/desktop/briefcase-requirements.txt`, and the one sdist the app
needs (proxy-tools) is built from `scripts/desktop/sdist-requirements.txt`
with `--require-hashes --no-build-isolation` (`build-wheels.sh`): a
re-uploaded or compromised package fails the install instead of running
next to the signing secrets. To move Briefcase, change
`briefcase-requirements.in` and regenerate the `.txt` (the command is in
its header).

| Variable | Enables | Secrets (environment `release`) |
|---|---|---|
| `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_SIGNING_POLICY_SLUG` (all three) | `sign-windows` | `SIGNPATH_API_TOKEN` |
| `MACOS_SIGNING=developer-id` | `sign-macos` | `APPLE_CERTIFICATE_P12`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_INSTALLER_IDENTITY`, `APPLE_DEVELOPER_ID`, `APPLE_ID`, `APPLE_NOTARY_PASSWORD` |

Rules common to both (decision I-25):

- the published installer is one that passed the install test: a signed
  installer is installed, self-checked, launched, probed and uninstalled
  again on a clean runner (`install-test-windows-signed`,
  `install-test-macos-signed`, no secret, no environment) before
  `publish`;
- an enabled signing job that fails stops the release: never an unsigned
  installer instead. Not enabled, the installer ships unsigned and the
  release notes say so;
- secrets reach the steps through `env:` or an action input, never pasted
  into a command line.

These jobs have not run yet (no account): the first signed release is
their first test. Until then they are checked statically (tests,
actionlint).

### Windows: SignPath Foundation

SignPath Foundation signs open-source projects for free, on application.
The key stays in SignPath's HSM: the repository holds only an API token,
and SignPath checks the origin of what it signs (repository, GitHub-hosted
runner, workflow, ref). Decision I-25 retains it; Azure Trusted Signing
(paid) is the fallback if the application fails.

1. **Apply** to SignPath Foundation for the project. Check, in its
   conditions, the publisher name the signature will show.
2. **Once accepted, in SignPath**: create the project, link the
   predefined trusted build system *GitHub.com*, enter the artifact
   configuration from the reference copy
   [`scripts/release/signpath-artifact-configuration.xml`](../scripts/release/signpath-artifact-configuration.xml)
   (the MSI inside the GitHub artifact's ZIP, every `.exe` it installs,
   then the MSI itself, Authenticode with a timestamp), and a signing
   policy limited to tags `v*` if SignPath allows it. Keep the reference
   copy and the project in step.
3. **In GitHub**: `SIGNPATH_API_TOKEN` (a submitter's API token) as a
   secret of the `release` environment; the variables
   `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG` and
   `SIGNPATH_SIGNING_POLICY_SLUG`.
4. **On a tag**, `sign-windows` (Ubuntu runner) submits the artifact
   `desktop-Windows` that the `desktop` gate uploaded and tested, by its
   id, with the SignPath action pinned by commit
   (`SignPath/github-action-submit-signing-request` v3.2); it waits up to
   an hour (a release policy may ask a SignPath approver), checks that
   SignPath returned one MSI under the expected name carrying an
   Authenticode signature, and uploads it as `signed-Windows`. The MSI is
   not rebuilt.
5. `install-test-windows-signed` (Windows runner) requires
   `Get-AuthenticodeSignature` to say `Valid` with a timestamp, against
   the Windows trust store, then runs the install test on it.

### macOS: Developer ID and notarization

1. **Obtain the Developer ID certificates** from Apple (99 USD a year):
   the *Developer ID Application* and *Developer ID Installer*
   identities, exported together as a `.p12` with a password. Apple still
   allows an exportable key for these.
2. **Create an app-specific password** at appleid.apple.com for
   notarization uploads.
3. **Add the secrets to the `release` environment** (never to the
   repository):
   - `APPLE_CERTIFICATE_P12`: base64 of the `.p12`;
   - `APPLE_CERTIFICATE_PASSWORD`;
   - `APPLE_SIGNING_IDENTITY`: the application identity, e.g.
     `Developer ID Application: Silene Contributors (XXXXXXXXXX)`;
   - `APPLE_INSTALLER_IDENTITY`: the installer identity, e.g.
     `Developer ID Installer: Silene Contributors (XXXXXXXXXX)`;
   - `APPLE_DEVELOPER_ID`: the team identifier (`XXXXXXXXXX`);
   - `APPLE_ID` and `APPLE_NOTARY_PASSWORD` (the app-specific password).

   Then set the variable `MACOS_SIGNING=developer-id`.
4. **On a tag**, `sign-macos` (macOS runner) builds the app again from
   the same commit and pins as the `desktop` gate (Briefcase signs while
   it packages, and packaging the gate's build tree elsewhere is not
   supported reliably), and only then imports the certificates into a
   temporary keychain (deleted at the end, whatever happens) and stores
   the notary credentials under the profile Briefcase looks for
   (`briefcase-macOS-<team id>`). It runs
   `briefcase package macOS app -p pkg --identity "$APPLE_SIGNING_IDENTITY" --installer-identity "$APPLE_INSTALLER_IDENTITY"`,
   which signs, notarizes and staples, then checks
   `pkgutil --check-signature`, `xcrun stapler validate` and
   `spctl --assess --type install`.
5. `install-test-macos-signed` (a clean macOS runner) checks the
   signature and Gatekeeper's assessment again, then runs the install
   test on that `.pkg`.
6. **Test by hand**: download the signed `.pkg` on a clean Mac.
   Gatekeeper should either open silently or show the standard
   "downloaded from the internet" confirmation, not the "unidentified
   developer" shield.

## Auto-update flow

Silene does **not** ship an in-process auto-updater. The desktop
launcher exposes a small GET endpoint that tells the admin dashboard
whether a newer version exists; downloading it and running the
platform-native installer is the operator's choice.

- `GET /admin/v1/releases` — admin-gated; returns:
  ```json
  {
    "current_version": "2.0.0",
    "platform": "linux",
    "python": "3.12.3",
    "latest_version": "2.0.1",
    "update_available": true,
    "html_url": "https://github.com/maribakulj/mini-GLAM-API/releases/tag/v2.0.1",
    "assets": [ ... ],
    "repository": "maribakulj/mini-GLAM-API"
  }
  ```
- The check is off by default (decision D-8): turn it on with
  `maintenance.release_check: true` or the dashboard's *Maintenance*
  card. Off, the endpoint reports `current_version` and
  `update_available: null` (unknown), and nothing leaves the machine.
- On, it sends `User-Agent: Silene` with no version or instance
  identifier, and caches the answer for 24 hours in-process.

Briefcase also ships its own platform-native auto-update machinery
(macOS Sparkle integration, Windows MSI upgrade tables) that can be
wired on later if / when we invest in signing.
