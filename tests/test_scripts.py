import json
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import apply_patches, check_provenance, inject_provenance, package_release


SAMPLE_BUILD_RS = '''fn main() -> Result<(), Box<dyn std::error::Error>> {
    let revision = "0123456789abcdef0123456789abcdef01234567";
    println!("cargo:rustc-env=MBCLI_SOURCE_COMMIT={revision}");
    #[cfg(windows)]
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        let mut resource = winresource::WindowsResource::new();
        resource
            .set("CompanyName", env!("CARGO_PKG_AUTHORS"))
            .set("ProductName", "MegaBasterd CLI");
        for binary in ["mb", "mbcli", "megabasterd-cli"] {
            resource.compile_for(binary)?;
        }
    }
    Ok(())
}
'''


def build_elf_with_note(notes: list[tuple[str, str]]) -> bytes:
    note_bytes = bytearray()
    for name, desc in notes:
        nb = name.encode("utf-8") + b"\x00"
        db = desc.encode("utf-8")
        note_bytes += struct.pack("<III", len(nb), len(db), 1)
        note_bytes += nb + b"\x00" * ((-len(nb)) % 4)
        note_bytes += db + b"\x00" * ((-len(db)) % 4)

    ehdr_size = 64
    note_off = ehdr_size
    shoff = note_off + len(note_bytes)
    ehdr = bytearray(ehdr_size)
    ehdr[0:4] = b"\x7fELF"
    ehdr[4] = 2
    ehdr[5] = 1
    struct.pack_into("<Q", ehdr, 0x28, shoff)
    struct.pack_into("<HH", ehdr, 0x3A, 64, 2)

    sh0 = bytearray(64)
    sh1 = bytearray(64)
    struct.pack_into("<I", sh1, 4, 7)  # SHT_NOTE
    struct.pack_into("<QQ", sh1, 0x18, note_off, len(note_bytes))
    return bytes(ehdr) + bytes(note_bytes) + bytes(sh0) + bytes(sh1)


class ProvenanceScriptsTest(unittest.TestCase):
    def test_inject_provenance_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "build.rs").write_text(SAMPLE_BUILD_RS, encoding="utf-8")
            for ep in ("src/main.rs", "src/mbcli.rs", "src/megabasterd-cli.rs"):
                (root / ep).write_text("fn main() {}\n", encoding="utf-8")

            inject_provenance.patch_build_rs(root)
            inject_provenance.patch_entrypoints(root)
            first_build = (root / "build.rs").read_text(encoding="utf-8")
            first_main = (root / "src/main.rs").read_text(encoding="utf-8")

            inject_provenance.patch_build_rs(root)
            inject_provenance.patch_entrypoints(root)
            self.assertEqual(first_build, (root / "build.rs").read_text(encoding="utf-8"))
            self.assertEqual(first_main, (root / "src/main.rs").read_text(encoding="utf-8"))
            self.assertIn("write_elf_provenance()?;", first_build)
            self.assertIn('.set("ProvenanceRepo", &repo)', first_build)
            self.assertIn(inject_provenance.INCLUDE_LINE, first_main)

    def test_parse_elf_notes_reads_provenance_repo(self) -> None:
        elf = build_elf_with_note([("ProvenanceRepo", "non7top/MegaBasterd-CLI-packages")])
        notes = check_provenance.parse_elf_notes(elf)
        self.assertEqual(notes, {"ProvenanceRepo": ["non7top/MegaBasterd-CLI-packages"]})

    def test_expect_single_rejects_missing_or_conflicting(self) -> None:
        with self.assertRaises(ValueError):
            check_provenance.expect_single({}, "ProvenanceRepo", "non7top/a", "mb")
        with self.assertRaises(ValueError):
            check_provenance.expect_single(
                {"ProvenanceRepo": ["non7top/a", "other/b"]},
                "ProvenanceRepo",
                "non7top/a",
                "mb",
            )

    def test_scoop_manifest_matches_release_layout(self) -> None:
        manifest_path = Path(__file__).resolve().parent.parent / "bucket" / "megabasterd-cli.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(data["bin"], ["mb.exe", "mbcli.exe", "megabasterd-cli.exe"])
        self.assertNotIn("persist", data)
        self.assertEqual(data["env_set"], {"MEGABASTERD_PROJECT_ROOT": "$persist_dir"})
        self.assertEqual(list(data["architecture"].keys()), ["64bit"])
        self.assertEqual(data["checkver"], "github")
        auto = data["autoupdate"]["architecture"]["64bit"]
        self.assertTrue(auto["url"].endswith("megabasterd-cli-$version-x86_64-pc-windows-msvc.zip"))
        self.assertTrue(auto["hash"]["url"].endswith("/SHA256SUMS"))


class PackageReleaseTest(unittest.TestCase):
    def test_archive_layout_per_platform(self) -> None:
        for target, suffix, prefix in (
            ("x86_64-unknown-linux-gnu", "", "bin/"),
            ("x86_64-pc-windows-msvc", ".exe", ""),
        ):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                upstream = Path(tmp) / "upstream"
                bin_dir = upstream / "target" / "release"
                bin_dir.mkdir(parents=True)
                names = [f"{name}{suffix}" for name in package_release.BIN_NAMES]
                for name in names:
                    (bin_dir / name).write_bytes(b"binary")
                for doc in ("LICENSE", "ATTRIBUTION.md", "README.md"):
                    (upstream / doc).write_text(doc, encoding="utf-8")
                out = Path(tmp) / "out"
                argv = ["package_release.py", str(upstream), "1.0.0", target, str(out)]
                with mock.patch.object(sys, "argv", argv), mock.patch.object(
                    package_release, "collect_third_party_notices"
                ):
                    package_release.main()
                archive = next((out / "assets").iterdir())
                if suffix:
                    with zipfile.ZipFile(archive) as handle:
                        members = handle.namelist()
                else:
                    with tarfile.open(archive) as handle:
                        members = handle.getnames()
                        for name in names:
                            self.assertEqual(handle.getmember(prefix + name).mode, 0o755)
                for name in names:
                    self.assertIn(prefix + name, members)


class ApplyPatchesTest(unittest.TestCase):
    def test_resolve_version_handles_unpatched_and_patched_tags(self) -> None:
        repo_patches = Path(__file__).resolve().parent.parent / "patches"
        self.assertEqual(apply_patches.resolve_version(repo_patches, "v2.0.2"), ("v2.0.2.1", "2.0.2.1"))
        self.assertEqual(apply_patches.resolve_version(repo_patches, "v2.9.9"), ("v2.9.9", "2.9.9"))

    def test_resolve_version_rejects_missing_or_invalid_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tag_dir = root / "v2.0.2"
            tag_dir.mkdir()
            (tag_dir / "0001-fix.patch").write_text("patch\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                apply_patches.resolve_version(root, "v2.0.2")
            (tag_dir / "revision").write_text("0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                apply_patches.resolve_version(root, "v2.0.2")

    def test_apply_patches_modifies_checked_out_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            patches = base / "patches" / "v2.0.2"
            patches.mkdir(parents=True)
            (patches / "revision").write_text("1\n", encoding="utf-8")
            repo = base / "upstream"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            target = repo / "hello.txt"
            target.write_text("before\n", encoding="utf-8")
            subprocess.run(["git", "add", "hello.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
            target.write_text("after\n", encoding="utf-8")
            diff = subprocess.run(["git", "diff"], cwd=repo, capture_output=True, text=True, check=True).stdout
            target.write_text("before\n", encoding="utf-8")
            (patches / "0001-update.patch").write_text(diff, encoding="utf-8")

            applied = apply_patches.apply_patches(base / "patches", "v2.0.2", repo)
            self.assertEqual([p.name for p in applied], ["0001-update.patch"])
            self.assertEqual(target.read_text(encoding="utf-8"), "after\n")

    def test_repo_patches_use_lf_and_gitattributes_keeps_eol_lf(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        attrs = (repo_root / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.patch text eol=lf", attrs)
        self.assertNotIn("* text=auto eol=lf", attrs)
        for patch in (repo_root / "patches").rglob("*.patch"):
            self.assertNotIn(b"\r\n", patch.read_bytes(), f"{patch} must use LF line endings")


if __name__ == "__main__":
    unittest.main()
