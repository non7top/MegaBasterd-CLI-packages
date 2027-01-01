# MegaBasterd-CLI-packages

Automated, Sigstore-provenanced, `mise`-installable builds of
[KiaroSama/MegaBasterd-CLI](https://github.com/KiaroSama/MegaBasterd-CLI) for
Linux x64 (`x86_64-unknown-linux-gnu`) and Windows x64 (`x86_64-pc-windows-msvc`).

## Reasoning

Upstream releases are usable as-is for manual downloads, but several choices
get in the way of automated tool managers and Sigstore verification:

1. **No Sigstore provenance or keyless cosign signatures.** Upstream signs
   releases with a private self-signed certificate (Windows Authenticode plus
   detached `.p7s` CMS files verified via PowerShell 7). `mise`'s `github:`
   backend checks GitHub Artifact Attestations (`actions/attest-build-provenance`),
   which upstream does not publish.
2. **Nested archive layout and manual release uploads.** Upstream's workflow
   uploads workflow artifacts with `actions/upload-artifact`, producing outer
   `.zip` files containing nested `.tar.gz` payloads, and relies on manual
   `workflow_dispatch` plus manual attachment to GitHub Releases.
3. **Newer Linux runner baseline.** Upstream builds Linux binaries on
   `resolute/26.04` (`ubuntu-26.04`), linking against a newer glibc than
   `jammy/22.04` or `noble/24.04` hosts carry.
4. **Why rebuild from source instead of re-wrapping upstream tarballs.**
   Attesting re-wrapped prebuilt bytes would only prove that this workflow copied
   upstream's archive. Compiling from upstream's tagged source and `Cargo.lock`
   gives genuine source-to-binary SLSA build provenance tied to the upstream
   commit and lets us embed `sigstore-shell` provenance metadata in the binaries.

## Release pattern

A scheduled workflow (plus manual `workflow_dispatch` with optional `tag` and
`publish` inputs) mirrors upstream releases and applies any tag-scoped hotfix
patches before compiling:

1. **Track published releases, build from the Git tag.** The check job polls
   non-draft, non-prerelease releases on `KiaroSama/MegaBasterd-CLI` and
   checks out `refs/tags/vX.Y.Z` rather than the release's `target_commitish`
   field (on `v2.0.1`, upstream rewrote `main` after creating the release,
   leaving `target_commitish` pointing at an orphaned commit while the tag
   moved to `main`).
2. **Tag-scoped packaging patches (`vX.Y.Z.R`).** When an upstream release has
   patches under `patches/<upstream_tag>/` plus a `revision` file (e.g.
   `patches/v2.0.2/0001-keep-sequence-on-hashcash-retry.patch`, fixing a bug
   where `X-Hashcash` retries incremented `id=` and timed out login verification
   against MEGA), `scripts/apply_patches.py` applies them cleanly to the
   checked-out source and sets the package release tag to `vX.Y.Z.R` so
   patched builds sort after `vX.Y.Z` in `mise` and Scoop and later upstream
   releases remain unaffected.
3. **Compile from pinned source with `GITHUB_SHA` unset.** Upstream's
   `build.rs` errors if `GITHUB_SHA` differs from the checked-out commit. In
   this repo's workflow, `GITHUB_SHA` points to the packaging repo, so the build
   step unsets `GITHUB_SHA` and lets `build.rs` embed `MBCLI_SOURCE_COMMIT`
   from the upstream tag checkout. Linux builds run on `jammy/22.04` for
   broader glibc compatibility; Windows builds run natively on `windows-2025`.
   Both use Rust `1.99.1` and `cargo build --locked --release --bins -p megabasterd-cli`.
4. **Embed `sigstore-shell` claims in both Linux and Windows binaries.** Before
   compiling, `scripts/inject_provenance.py` patches `build.rs` and the three
   entrypoint files (`mb`, `mbcli`, `megabasterd-cli`) to embed
   `ProvenanceRepo = non7top/MegaBasterd-CLI-packages` when `PROVENANCE_REPO` is
   set:
   - Linux ELF: an `SHT_NOTE` section named `.note.provenance`.
   - Windows PE: `ProvenanceRepo` and `CompanyName` in `VS_VERSIONINFO`.
5. **Package for `mise` and GPL-3.0 compliance.** Each platform gets one
   archive (`megabasterd-cli-<ver>-x86_64-unknown-linux-gnu.tar.gz` or
   `megabasterd-cli-<ver>-x86_64-pc-windows-msvc.zip`) containing `mb`, `mbcli`,
   `megabasterd-cli`, `LICENSE`, `ATTRIBUTION.md`, `README.md`, and collected
   `third-party/` dependency notices. The Linux archive holds the binaries in
   `bin/` so that `mise` puts only them on `PATH`; the Windows zip is flat. `megabasterd-cli-<ver>-source.zip`
   packages the exact compiled source tree (upstream tag source plus any
   applied packaging patches and the provenance build patch) as Corresponding
   Source under GPL-3.0.
6. **Attest binaries and archives, cosign-sign shipped files.** The release job
   generates `SHA256SUMS` over the shipped archives, runs
   `actions/attest-build-provenance` on both the shipped archives/`SHA256SUMS`
   (for `mise`) and the individual extracted binaries (so
   [sigstore-shell](https://github.com/non7top/sigstore-shell) can verify `mb`,
   `mbcli`, and `megabasterd-cli` directly by digest), signs every shipped file
   and `SHA256SUMS` keyless with `cosign sign-blob`, and creates or updates the
   `vX.Y.Z` GitHub Release.

## Install with Scoop (Windows)

```sh
scoop bucket add megabasterd-cli https://github.com/non7top/MegaBasterd-CLI-packages
scoop install megabasterd-cli/megabasterd-cli
```

The manifest sets `MEGABASTERD_PROJECT_ROOT` to Scoop's `persist\megabasterd-cli`
directory directly (rather than using NTFS junction `persist` links, which
`MegaBasterd-CLI`'s Windows file checks reject as reparse points) so config,
accounts, logs, and default output stay intact across `scoop update`.

## Install with mise

```sh
mise use github:non7top/MegaBasterd-CLI-packages
```

Or pin a specific version:

```sh
mise use github:non7top/MegaBasterd-CLI-packages@2.0.2
```

### Keep user state across mise upgrades

By default, `MegaBasterd-CLI` stores `User/native-v2/` (configuration, accounts,
sessions, queues, logs) and `Output/` next to its executable. Because `mise`
installs each version into its own versioned directory, upgrading versions
strands state in the previous install directory unless you set
`MEGABASTERD_USER_DIR` (and optionally `MEGABASTERD_PROJECT_ROOT`):

```sh
export MEGABASTERD_USER_DIR="$HOME/.local/share/megabasterd-cli"
```

Or in `mise.toml`:

```toml
[env]
MEGABASTERD_USER_DIR = "{{ env.HOME }}/.local/share/megabasterd-cli"

[tools]
"github:non7top/MegaBasterd-CLI-packages" = "2.0.2"
```

## Verify a release

Verify GitHub Sigstore build provenance on any downloaded archive or extracted
binary:

```sh
gh attestation verify megabasterd-cli-2.0.2-x86_64-unknown-linux-gnu.tar.gz --repo non7top/MegaBasterd-CLI-packages
gh attestation verify mb --repo non7top/MegaBasterd-CLI-packages
```

Verify the detached keyless cosign bundle on any release file:

```sh
cosign verify-blob \
  --bundle megabasterd-cli-2.0.2-x86_64-unknown-linux-gnu.tar.gz.cosign.bundle \
  --certificate-identity-regexp '^https://github\.com/non7top/MegaBasterd-CLI-packages/\.github/workflows/release\.yml@.+$' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  megabasterd-cli-2.0.2-x86_64-unknown-linux-gnu.tar.gz
```

With [sigstore-shell](https://github.com/non7top/sigstore-shell), `sigstore-shell-cli verify mb`
(or `mb.exe`, or the **Provenance** tab in Windows Explorer Properties) reads
the embedded `ProvenanceRepo` claim and verifies the binary's SHA-256 against
this repository's GitHub attestations.

## License

The packaging scripts, workflows, and documentation in this repository are
[MIT](LICENSE) (Copyright 2026 Vladimir Berezhnoy <non7top@gmail.com>).

The built `MegaBasterd-CLI` binaries and `megabasterd-cli-<ver>-source.zip`
remain licensed under **GPL-3.0-or-later** per
[KiaroSama/MegaBasterd-CLI](https://github.com/KiaroSama/MegaBasterd-CLI).
