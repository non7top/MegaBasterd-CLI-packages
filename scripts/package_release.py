#!/usr/bin/env python3
"""Package built MegaBasterd-CLI binaries, third-party notices, and Corresponding Source."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

BIN_NAMES = ("mb", "mbcli", "megabasterd-cli")
NOTICE_PREFIXES = (
    "license",
    "licence",
    "copying",
    "notice",
    "copyright",
    "authors",
    "unlicense",
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def copy_notice_tree(base: Path, source: Path, dest_root: Path, recorded: list[dict]) -> None:
    if source.is_symlink():
        raise RuntimeError(f"Refusing symlinked notice file: {source}")
    if source.is_dir():
        for entry in sorted(source.iterdir()):
            copy_notice_tree(base, entry, dest_root, recorded)
        return
    if source.is_file():
        rel = source.relative_to(base)
        target = dest_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        content = source.read_bytes()
        target.write_bytes(content)
        recorded.append({"path": rel.as_posix(), "sha256": sha256_bytes(content)})


def collect_third_party_notices(upstream: Path, stage: Path) -> None:
    cargo = os.environ.get("CARGO", "cargo")
    proc = subprocess.run(
        [cargo, "metadata", "--locked", "--format-version=1"],
        cwd=upstream,
        capture_output=True,
        text=True,
        check=True,
    )
    metadata = json.loads(proc.stdout)
    notices_dir = stage / "third-party"
    notices_dir.mkdir(parents=True, exist_ok=True)
    index = []

    for pkg in metadata["packages"]:
        if pkg.get("source") is None:
            continue
        pkg_id = f"{pkg['name']}-{pkg['version']}"
        pkg_dir = Path(pkg["manifest_path"]).parent
        files: list[dict] = []
        seen_paths: set[str] = set()

        def record_unique(base: Path, item: Path) -> None:
            tmp: list[dict] = []
            copy_notice_tree(base, item, notices_dir / pkg_id, tmp)
            for row in tmp:
                if row["path"] not in seen_paths:
                    seen_paths.add(row["path"])
                    files.append(row)

        for entry in sorted(pkg_dir.iterdir()):
            if entry.name.lower().startswith(NOTICE_PREFIXES):
                record_unique(pkg_dir, entry)

        license_file = pkg.get("license_file")
        if license_file:
            lf_path = pkg_dir / license_file
            if lf_path.is_file():
                record_unique(pkg_dir, lf_path)

        if not files:
            supplement = upstream / "licenses" / "third-party" / pkg_id
            if supplement.is_dir():
                record_unique(supplement, supplement)

        if not files:
            raise RuntimeError(f"Dependency {pkg_id} has no packaged license text")

        files.sort(key=lambda item: item["path"])
        index.append(
            {
                "package": pkg_id,
                "license": pkg.get("license"),
                "source": pkg.get("source"),
                "files": files,
            }
        )

    (notices_dir / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    provenance = upstream / "licenses" / "third-party" / "provenance.json"
    if provenance.is_file():
        shutil.copy2(provenance, notices_dir / "supplemental-provenance.json")


def build_tar_gz(stage: Path, archive_path: Path, exe_names: set[str]) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "w:gz") as tar:
        for path in sorted(stage.rglob("*")):
            rel = path.relative_to(stage).as_posix()
            info = tar.gettarinfo(path, arcname=rel)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            if path.is_file():
                info.mode = 0o755 if rel in exe_names else 0o644
                with path.open("rb") as handle:
                    tar.addfile(info, handle)
            elif path.is_dir():
                info.mode = 0o755
                tar.addfile(info)


def build_zip(stage: Path, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(stage).as_posix())


def build_source_zip(upstream: Path, version: str, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    tracked = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=upstream,
        capture_output=True,
        check=True,
    ).stdout.split(b"\x00")
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=upstream,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    prefix = f"megabasterd-cli-{version}"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for raw_rel in sorted(tracked):
            if not raw_rel:
                continue
            rel = raw_rel.decode("utf-8")
            src = upstream / rel
            if src.is_file():
                zf.write(src, arcname=f"{prefix}/{rel}")
        zf.writestr(f"{prefix}/UPSTREAM_COMMIT", commit + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("upstream", type=Path)
    parser.add_argument("version")
    parser.add_argument("target")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--bin-dir", type=Path, default=None)
    parser.add_argument("--source-zip", action="store_true")
    args = parser.parse_args()

    is_windows = "windows" in args.target
    suffix = ".exe" if is_windows else ""
    bin_dir = args.bin_dir or (args.upstream / "target" / "release")

    stage = args.out_dir / "stage" / args.target
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)

    raw_bin_out = args.out_dir / "binaries" / args.target
    raw_bin_out.mkdir(parents=True, exist_ok=True)

    # mise puts only bin/ on PATH when it exists. The zip stays flat for the Scoop manifest.
    exe_dir = stage if is_windows else stage / "bin"
    exe_dir.mkdir(exist_ok=True)

    exe_names = set()
    for name in BIN_NAMES:
        filename = f"{name}{suffix}"
        src = bin_dir / filename
        if not src.is_file():
            raise FileNotFoundError(f"Built binary missing: {src}")
        shutil.copy2(src, exe_dir / filename)
        shutil.copy2(src, raw_bin_out / filename)
        exe_names.add((exe_dir / filename).relative_to(stage).as_posix())

    for doc in ("LICENSE", "ATTRIBUTION.md", "README.md"):
        shutil.copy2(args.upstream / doc, stage / doc)

    collect_third_party_notices(args.upstream, stage)

    assets_dir = args.out_dir / "assets"
    if is_windows:
        archive = assets_dir / f"megabasterd-cli-{args.version}-{args.target}.zip"
        build_zip(stage, archive)
    else:
        archive = assets_dir / f"megabasterd-cli-{args.version}-{args.target}.tar.gz"
        build_tar_gz(stage, archive, exe_names)

    print(f"Created {archive}")

    if args.source_zip:
        src_archive = assets_dir / f"megabasterd-cli-{args.version}-source.zip"
        build_source_zip(args.upstream, args.version, src_archive)
        print(f"Created {src_archive}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
