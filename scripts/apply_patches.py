#!/usr/bin/env python3
"""Resolve revisioned release versions and apply upstream-tag patches."""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

UPSTREAM_TAG_RE = re.compile(r"^v([0-9]+\.[0-9]+\.[0-9]+)$")


def resolve_version(patches_root: Path, upstream_tag: str) -> tuple[str, str]:
    match = UPSTREAM_TAG_RE.fullmatch(upstream_tag)
    if not match:
        raise ValueError(f"Upstream tag must match vX.Y.Z, got {upstream_tag!r}")
    base_version = match.group(1)
    patch_dir = patches_root / upstream_tag
    if not patch_dir.is_dir():
        return upstream_tag, base_version

    patches = sorted(patch_dir.glob("*.patch"))
    rev_file = patch_dir / "revision"
    if not patches:
        raise ValueError(f"{patch_dir} exists but contains no .patch files")
    if not rev_file.is_file():
        raise ValueError(f"{patch_dir} has patches but is missing a revision file")

    raw_rev = rev_file.read_text(encoding="utf-8").strip()
    if not raw_rev.isdigit() or int(raw_rev) < 1:
        raise ValueError(f"{rev_file} must contain a positive integer, got {raw_rev!r}")

    version = f"{base_version}.{int(raw_rev)}"
    return f"v{version}", version


def apply_patches(patches_root: Path, upstream_tag: str, upstream_dir: Path) -> list[Path]:
    resolve_version(patches_root, upstream_tag)
    patch_dir = patches_root / upstream_tag
    if not patch_dir.is_dir():
        return []

    patches = sorted(patch_dir.glob("*.patch"))
    for patch in patches:
        patch_abs = patch.resolve()
        subprocess.run(["git", "apply", "--check", str(patch_abs)], cwd=upstream_dir, check=True)
        subprocess.run(["git", "apply", "--index", str(patch_abs)], cwd=upstream_dir, check=True)
        print(f"Applied {patch}")
    return patches


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("tag", "version", "resolve"):
        p = sub.add_parser(name)
        p.add_argument("patches_root", type=Path)
        p.add_argument("upstream_tag")
        if name == "resolve":
            p.add_argument("--github-output", type=Path, default=None)

    p_apply = sub.add_parser("apply")
    p_apply.add_argument("patches_root", type=Path)
    p_apply.add_argument("upstream_tag")
    p_apply.add_argument("upstream_dir", type=Path)

    args = parser.parse_args()
    if args.cmd == "apply":
        apply_patches(args.patches_root, args.upstream_tag, args.upstream_dir)
        return 0

    tag, version = resolve_version(args.patches_root, args.upstream_tag)
    if args.cmd == "tag":
        print(tag)
    elif args.cmd == "version":
        print(version)
    else:
        lines = (
            f"upstream_tag={args.upstream_tag}\n"
            f"tag={tag}\n"
            f"version={version}\n"
        )
        if args.github_output is not None:
            with args.github_output.open("a", encoding="utf-8") as fh:
                fh.write(lines)
        print(lines, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
