# Signing: installers, image and archives

This document explains how the release artefacts are signed, what a
maintainer needs to provide to **sign the desktop installers** (so
operators stop seeing Gatekeeper / SmartScreen warnings), and how the
in-app release-info endpoint works. Verifying a release is in
[INSTALL.md](../INSTALL.md), *Verifying a release*.

## Current status (lot L7-c)

Everything is built and signed by the `release.yml` workflow, and only on
a pushed release tag (`v<version>` matching `pyproject.toml`), after
every gate (lint, tests, real-backend suites, docker-e2e, archive install
tests, upgrade from the previous release). Pull requests and manual runs
are dry runs: they build and verify the same artefacts and sign nothing.

| Artefact | Signature | Needs |
|---|---|---|
| OCI image (`ghcr.io/<owner>/silene`, amd64 + arm64) | cosign keyless, index and platforms; CycloneDX SBOM and SLSA provenance attached | nothing: the job's OIDC token |
| Server archives, `SHA256SUMS` | cosign keyless `sign-blob` (`*.sigstore.json` bundles); SLSA provenance of every file of `SHA256SUMS` | nothing: the job's OIDC token |
| Windows `.msi` | Authenticode (`signtool`) | the `WINDOWS_*` secrets below |
| macOS `.pkg` | Developer ID + notarization (Briefcase) | the `APPLE_*` secrets below |

Until the certificates exist (**BLOQUÉ (humain)** in the V1 plan, lot
L7), the installers ship as unsigned technical-evaluation previews
(decision D-6, lot L7-d), named `silene-<v>-preview-<platform>-<arch>`:

- **Windows**: `briefcase package windows app -p msi --adhoc-sign`
  produces an unsigned per-user `.msi` (Briefcase 0.4.8: the output
  format is `app`, MSI a packaging format). SmartScreen warns the first
  time an operator runs it.
- **macOS**: `briefcase package macOS app -p pkg --adhoc-sign` produces
  an arm64 `.pkg` whose app is ad-hoc signed: it launches on the building
  machine, but Gatekeeper prompts for confirmation elsewhere.

Before upload, each is installed and exercised on the runner that built
it (`scripts/desktop/`, INSTALL.md, *Desktop bundle*). There is no Linux
desktop package (the server archive and the OCI image cover Linux).

## Keyless signing (image and archives)

No key is stored anywhere. In the `publish-image` and `github-release`
jobs (`id-token: write`), cosign 3.1.6 (pinned with its SHA-256 in
`scripts/release/tools.lock`) obtains a short-lived certificate from
Sigstore's Fulcio for the workflow identity
`https://github.com/<owner>/<repo>/.github/workflows/release.yml@refs/tags/v<version>`
(issuer `https://token.actions.githubusercontent.com`) and records each
signature in the public Rekor log. The jobs verify what they signed with
the same `cosign verify` / `cosign verify-blob` commands as INSTALL.md.
Provenance comes from `actions/attest-build-provenance` (GitHub artifact
attestations, pushed to the registry for the image); the SBOMs from syft
1.57.2 (CycloneDX JSON).

Nothing has to be configured for this part. A fork that pushes a tag
publishes nothing: the publishing jobs also require the
`maribakulj` owner.

## Platform signing in `release.yml`

The `desktop` job computes two variables, because `secrets` cannot
appear in a step's `if:`:

```yaml
env:
  SIGN_MACOS: ${{ needs.plan.outputs.publish == 'true' && startsWith(github.ref, 'refs/tags/v') && secrets.APPLE_CERTIFICATE_P12 != '' }}
  SIGN_WINDOWS: ${{ needs.plan.outputs.publish == 'true' && startsWith(github.ref, 'refs/tags/v') && secrets.WINDOWS_CERTIFICATE_PFX != '' }}
```

The signing steps run only when their variable is `true` (a publishing
tag run whose secrets exist); otherwise the unsigned packaging runs and a
notice says why. Secrets reach the scripts through `env:`, never pasted
into a command line. Adding the secrets below is all it takes: no edit
of the workflow. These steps have not run yet (no certificate): the
first signed release is their first test.

### macOS signing + notarization

1. **Obtain a Developer ID certificate** from Apple ($99/y): the
   *Developer ID Application* and *Developer ID Installer* identities,
   exported together as a `.p12` with a password.
2. **Create an app-specific password** at appleid.apple.com for
   notarization uploads.
3. **Add the repository secrets:**
   - `APPLE_CERTIFICATE_P12`: base64 of the `.p12`;
   - `APPLE_CERTIFICATE_PASSWORD`;
   - `APPLE_SIGNING_IDENTITY`: the certificate name, e.g.
     `Developer ID Application: Silene Contributors (XXXXXXXXXX)`;
   - `APPLE_DEVELOPER_ID`: the team identifier (`XXXXXXXXXX`);
   - `APPLE_ID` and `APPLE_NOTARY_PASSWORD` (the app-specific password).
4. On a tag, the job imports the certificate into a temporary keychain
   (deleted at the end), stores the notary credentials under the profile
   Briefcase looks for (`briefcase-macOS-<team id>`), then runs
   `briefcase package macOS app -p pkg --identity "$APPLE_SIGNING_IDENTITY"`,
   which signs, notarizes and staples. Untested: Briefcase may also ask
   for the *Developer ID Installer* identity of the `.pkg`
   (`--installer-identity`); decision I-25 moves this step to a
   `sign-macos` job, where that is settled.
5. **Test**: download the signed `.pkg` on a clean Mac. Gatekeeper
   should either open silently or show the standard "downloaded from
   the internet" confirmation, not the red "unidentified developer"
   shield.

### Windows Authenticode

1. **Obtain a code-signing certificate.** Since June 2023 the private
   key of a publicly trusted code-signing certificate must live on a
   hardware token or an HSM. The `signtool` step below signs with a
   `.pfx` file, which only fits a certificate whose key is still
   exportable; a key held in an HSM needs a cloud signing service
   instead (SignPath or Azure Trusted Signing, both named in the V1
   plan), whose action replaces that step. The choice is pending (D-6).
2. **Add the repository secrets:**
   - `WINDOWS_CERTIFICATE_PFX`: base64 of the `.pfx`;
   - `WINDOWS_CERTIFICATE_PASSWORD`.
3. On a tag, after `briefcase package windows app -p msi`, the job signs each
   `.msi` with the newest `signtool.exe` of the Windows SDK
   (`/fd sha256`, RFC 3161 timestamp from `timestamp.digicert.com`),
   checks it with `signtool verify /pa`, and deletes the `.pfx`.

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
