#!/usr/bin/env python3
"""Verify embedded sigstore-shell provenance claims and basic execution on built binaries."""

import re
import struct
import subprocess
import sys
from pathlib import Path

BIN_NAMES = ("mb", "mbcli", "megabasterd-cli")


class ParseError(Exception):
    pass


def u(fmt: str, data: bytes, offset: int):
    try:
        return struct.unpack_from(fmt, data, offset)
    except struct.error as exc:
        raise ParseError(f"truncated at offset {offset}") from exc


def pad4(offset: int) -> int:
    return (offset + 3) & ~3


def read_utf16_str(buf: bytes, offset: int) -> tuple[str, int]:
    chars = []
    while True:
        if offset + 2 > len(buf):
            raise ParseError("unterminated UTF-16 string")
        chunk = buf[offset : offset + 2]
        offset += 2
        if chunk == b"\x00\x00":
            return "".join(chars), offset
        chars.append(chunk.decode("utf-16-le", "replace"))


def parse_version_blob(vdata: bytes) -> dict[str, list[str]]:
    v_len, v_val_len, _ = u("<HHH", vdata, 0)
    key, cur = read_utf16_str(vdata, 6)
    if key != "VS_VERSION_INFO":
        raise ParseError("not a VS_VERSION_INFO block")
    cur = pad4(cur)
    end = min(v_len, len(vdata))
    if v_val_len >= 52:
        (sig,) = u("<I", vdata, cur)
        if sig != 0xFEEF04BD:
            raise ParseError("bad VS_FIXEDFILEINFO signature")
    cur = pad4(cur + v_val_len)

    strings: dict[str, list[str]] = {}
    while cur + 6 <= end:
        child_len, _, _ = u("<HHH", vdata, cur)
        if child_len < 6 or cur + child_len > end:
            raise ParseError("bad child block length")
        child_key, child_cur = read_utf16_str(vdata, cur + 6)
        child_end = cur + child_len
        if child_key == "StringFileInfo":
            table = pad4(child_cur)
            while table + 6 <= child_end:
                t_len, _, _ = u("<HHH", vdata, table)
                if t_len < 6 or table + t_len > child_end:
                    raise ParseError("bad string table length")
                _, entry = read_utf16_str(vdata, table + 6)
                table_end = table + t_len
                entry = pad4(entry)
                while entry + 6 <= table_end:
                    s_len, _, _ = u("<HHH", vdata, entry)
                    if s_len < 6 or entry + s_len > table_end:
                        raise ParseError("bad string entry length")
                    s_key, val_at = read_utf16_str(vdata, entry + 6)
                    s_val, _ = read_utf16_str(vdata, pad4(val_at))
                    strings.setdefault(s_key, []).append(s_val)
                    entry = pad4(entry + s_len)
                table = pad4(table_end)
        cur = pad4(child_end)
    return strings


def parse_pe_resources(data: bytes) -> dict[str, list[str]]:
    if len(data) < 64 or data[:2] != b"MZ":
        raise ParseError("not a PE file")
    (pe_offset,) = u("<I", data, 0x3C)
    if data[pe_offset : pe_offset + 4] != b"PE\x00\x00":
        raise ParseError("no PE signature")
    (num_sections,) = u("<H", data, pe_offset + 6)
    (opt_size,) = u("<H", data, pe_offset + 20)
    opt = pe_offset + 24
    (magic,) = u("<H", data, opt)
    if magic == 0x10B:
        rvas_at, dirs_at = opt + 92, opt + 96
    elif magic == 0x20B:
        rvas_at, dirs_at = opt + 108, opt + 112
    else:
        raise ParseError("unknown optional header")
    (num_rvas,) = u("<I", data, rvas_at)
    if num_rvas < 3:
        raise ParseError("no resource directory")
    rsrc_rva, rsrc_size = u("<II", data, dirs_at + 2 * 8)
    if rsrc_rva == 0 or rsrc_size == 0:
        raise ParseError("no resource directory")

    sections = []
    for i in range(num_sections):
        _, _, virt_addr, raw_size, raw_ptr = u("<8sIIII", data, opt + opt_size + i * 40)
        sections.append((virt_addr, raw_size, raw_ptr))

    def rva_to_offset(rva: int) -> int:
        for va, raw_size, ptr in sections:
            if va <= rva < va + raw_size:
                return ptr + (rva - va)
        raise ParseError(f"RVA {rva:#x} is not backed by file data")

    rsrc = rva_to_offset(rsrc_rva)

    def read_dir(rel: int):
        base = rsrc + rel
        named, ids = u("<HH", data, base + 12)
        if named + ids > 4096:
            raise ParseError("unreasonable resource directory")
        return [u("<II", data, base + 16 + i * 8) for i in range(named + ids)]

    version_dirs = [sub for ident, sub in read_dir(0) if ident == 16 and sub & 0x80000000]
    if not version_dirs:
        raise ParseError("missing RT_VERSION resource")

    strings: dict[str, list[str]] = {}
    for sub in version_dirs:
        for _, name_sub in read_dir(sub & 0x7FFFFFFF):
            if not name_sub & 0x80000000:
                raise ParseError("RT_VERSION entry has no language level")
            for _, leaf in read_dir(name_sub & 0x7FFFFFFF):
                if leaf & 0x80000000:
                    raise ParseError("resource tree is deeper than expected")
                data_rva, data_size = u("<II", data, rsrc + leaf)
                if not (rsrc_rva <= data_rva and data_rva + data_size <= rsrc_rva + rsrc_size):
                    raise ParseError("version data lies outside resource directory")
                start = rva_to_offset(data_rva)
                if start + data_size > len(data):
                    raise ParseError("version data is truncated")
                found = parse_version_blob(data[start : start + data_size])
                for key, values in found.items():
                    strings.setdefault(key, []).extend(values)
    return strings


def parse_elf_notes(data: bytes) -> dict[str, list[str]]:
    if len(data) < 16 or data[:4] != b"\x7fELF":
        raise ParseError("not an ELF file")
    is_64 = data[4] == 2
    endian = ">" if data[5] == 2 else "<"
    if is_64:
        (shoff,) = u(endian + "Q", data, 0x28)
        shentsize, shnum = u(endian + "HH", data, 0x3A)
    else:
        (shoff,) = u(endian + "I", data, 0x20)
        shentsize, shnum = u(endian + "HH", data, 0x2E)

    notes: dict[str, list[str]] = {}
    for i in range(shnum):
        sh = shoff + i * shentsize
        (sh_type,) = u(endian + "I", data, sh + 4)
        if sh_type != 7:  # SHT_NOTE
            continue
        if is_64:
            offset, size = u(endian + "QQ", data, sh + 0x18)
        else:
            offset, size = u(endian + "II", data, sh + 0x10)
        if offset + size > len(data):
            raise ParseError("note section is truncated")
        section = data[offset : offset + size]
        at = 0
        while at + 12 <= len(section):
            namesz, descsz, ntype = u(endian + "III", section, at)
            name_at = at + 12
            desc_at = name_at + ((namesz + 3) & ~3)
            next_at = desc_at + ((descsz + 3) & ~3)
            if next_at > len(section):
                raise ParseError("note is truncated")
            if ntype == 1:
                name = section[name_at : name_at + namesz].rstrip(b"\x00").decode("utf-8", "replace")
                desc = section[desc_at : desc_at + descsz].rstrip(b"\x00").decode("utf-8", "replace")
                notes.setdefault(name, []).append(desc)
            at = next_at
    return notes


def expect_single(values: dict[str, list[str]], key: str, expected: str, label: str) -> None:
    found = values.get(key, [])
    if not found:
        raise ValueError(f"{label}: {key} is missing")
    if len(set(found)) > 1:
        raise ValueError(f"{label}: {key} has conflicting values {sorted(set(found))!r}")
    if found[0] != expected:
        raise ValueError(f"{label}: {key} mismatch: expected {expected!r}, got {found[0]!r}")
    print(f"{label}: {key} = {found[0]} (ok)")


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: check_provenance.py <owner/repo> <bin-dir>", file=sys.stderr)
        return 2
    repo, bin_dir = sys.argv[1], Path(sys.argv[2])
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print(f"Invalid owner/repo: {repo!r}", file=sys.stderr)
        return 2

    is_windows = (bin_dir / "mb.exe").is_file()
    suffix = ".exe" if is_windows else ""
    for name in BIN_NAMES:
        path = bin_dir / f"{name}{suffix}"
        if not path.is_file():
            raise FileNotFoundError(f"Missing binary: {path}")
        data = path.read_bytes()
        if is_windows:
            strings = parse_pe_resources(data)
            expect_single(strings, "ProvenanceRepo", repo, path.name)
            expect_single(strings, "CompanyName", repo, path.name)
        else:
            notes = parse_elf_notes(data)
            expect_single(notes, "ProvenanceRepo", repo, path.name)

    entry = bin_dir / f"mb{suffix}"
    res = subprocess.run([str(entry), "--version"], capture_output=True, text=True, check=True)
    print(f"{entry.name} --version: {res.stdout.strip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
