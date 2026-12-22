import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import check_provenance, inject_provenance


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


if __name__ == "__main__":
    unittest.main()
