Automated Sigstore-provenanced build of [KiaroSama/MegaBasterd-CLI](https://github.com/KiaroSama/MegaBasterd-CLI/releases/tag/__UPSTREAM_TAG__) (`__UPSTREAM_TAG__`, package release `__TAG__`).

## Install

With [mise](https://mise.jdx.dev):

```sh
mise use github:__REPO__@__VERSION__
```

Set `MEGABASTERD_USER_DIR` (for example `$HOME/.local/share/megabasterd-cli`) so `mise` version upgrades keep your configuration, accounts, and logs.

With [Scoop](https://scoop.sh) on Windows:

```sh
scoop bucket add megabasterd-cli https://github.com/__REPO__
scoop install megabasterd-cli/megabasterd-cli
```

## Verify

```sh
gh attestation verify megabasterd-cli-__VERSION__-x86_64-unknown-linux-gnu.tar.gz --repo __REPO__
gh attestation verify mb --repo __REPO__
```

Each shipped archive and `SHA256SUMS` also has a matching `.cosign.bundle` verifiable via `cosign verify-blob`, and binaries embed `ProvenanceRepo = __REPO__` for [sigstore-shell](https://github.com/non7top/sigstore-shell).

## License

Built binaries and `megabasterd-cli-__VERSION__-source.zip` are licensed under **GPL-3.0-or-later**.
