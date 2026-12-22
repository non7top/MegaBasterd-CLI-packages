#!/usr/bin/env python3
"""Patch an upstream MegaBasterd-CLI checkout to embed sigstore-shell provenance claims.

Linux ELF binaries receive a .note.provenance SHT_NOTE section with ProvenanceRepo
when PROVENANCE_REPO is set. Windows PE binaries receive ProvenanceRepo and
CompanyName in VS_VERSIONINFO when PROVENANCE_REPO is set.
"""

import re
import sys
from pathlib import Path

BIN_ENTRYPOINTS = ("src/main.rs", "src/mbcli.rs", "src/megabasterd-cli.rs")
INCLUDE_LINE = 'include!(concat!(env!("OUT_DIR"), "/elf_claim.rs"));'

ELF_HELPER = r'''
fn write_elf_provenance() -> Result<(), Box<dyn std::error::Error>> {
    println!("cargo:rerun-if-env-changed=PROVENANCE_REPO");
    let os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let repo = std::env::var("PROVENANCE_REPO")
        .ok()
        .filter(|value| !value.is_empty());
    let mut src = String::new();
    if os == "linux"
        && let Some(repo) = &repo
    {
        let valid = repo.len() <= 256
            && repo.split('/').count() == 2
            && repo.split('/').all(|part| {
                !part.is_empty()
                    && part
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-'))
            });
        if !valid {
            return Err("PROVENANCE_REPO must be owner/repo".into());
        }
        let big = std::env::var("CARGO_CFG_TARGET_ENDIAN").as_deref() == Ok("big");
        let word = |n: usize| -> [u8; 4] {
            let n = u32::try_from(n).expect("note field fits u32");
            if big { n.to_be_bytes() } else { n.to_le_bytes() }
        };
        let mut bytes = Vec::new();
        let name = b"ProvenanceRepo";
        bytes.extend(word(name.len() + 1));
        bytes.extend(word(repo.len()));
        bytes.extend(word(1));
        bytes.extend(name);
        bytes.push(0);
        bytes.resize(bytes.len().div_ceil(4) * 4, 0);
        bytes.extend(repo.as_bytes());
        bytes.resize(bytes.len().div_ceil(4) * 4, 0);
        src = format!(
            "#[repr(C, align(4))]\nstruct ProvenanceNote([u8; {len}]);\n\
             #[used]\n#[unsafe(link_section = \".note.provenance\")]\n\
             static PROVENANCE_NOTE: ProvenanceNote = ProvenanceNote({bytes:?});\n",
            len = bytes.len(),
        );
    }
    let out = std::path::PathBuf::from(std::env::var("OUT_DIR")?).join("elf_claim.rs");
    std::fs::write(out, src)?;
    Ok(())
}
'''

WINDOWS_PROVENANCE = '''
        if let Some(repo) = std::env::var("PROVENANCE_REPO")
            .ok()
            .filter(|value| !value.is_empty())
        {
            resource
                .set("CompanyName", &repo)
                .set("ProvenanceRepo", &repo);
        }
'''


def patch_build_rs(upstream: Path) -> None:
    path = upstream / "build.rs"
    text = path.read_text(encoding="utf-8")
    if "write_elf_provenance" in text:
        return

    commit_anchor = '    println!("cargo:rustc-env=MBCLI_SOURCE_COMMIT={revision}");\n'
    if commit_anchor not in text:
        raise RuntimeError("Missing MBCLI_SOURCE_COMMIT anchor in build.rs")
    text = text.replace(
        commit_anchor,
        commit_anchor + "    write_elf_provenance()?;\n",
        1,
    )

    win_anchor = '        for binary in ["mb", "mbcli", "megabasterd-cli"] {'
    if win_anchor not in text:
        raise RuntimeError("Missing winresource loop anchor in build.rs")
    text = text.replace(
        win_anchor,
        WINDOWS_PROVENANCE.lstrip("\n") + win_anchor,
        1,
    )

    if not text.endswith("\n"):
        text += "\n"
    text += ELF_HELPER
    path.write_text(text, encoding="utf-8")


def patch_entrypoints(upstream: Path) -> None:
    for rel in BIN_ENTRYPOINTS:
        path = upstream / rel
        text = path.read_text(encoding="utf-8")
        if INCLUDE_LINE in text:
            continue
        path.write_text(INCLUDE_LINE + "\n" + text, encoding="utf-8")


def validate_repo_env(repo: str) -> None:
    if repo and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError(f"Invalid owner/repo: {repo!r}")


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: inject_provenance.py <upstream-dir>", file=sys.stderr)
        return 2
    upstream = Path(sys.argv[1])
    patch_build_rs(upstream)
    patch_entrypoints(upstream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
