"""What a release patch carries itself, rather than copies from the player's own dump. Exit 1 on a problem.

    python -X utf8 patchaudit.py ORIG PATCH [--built IMAGE] [--max-carry MB] [--xdelta EXE]

A patch may carry only what the translation made: text, fonts, graphics, code. Fails when
  - it carries original data verbatim (moved files, relocated graphics: bps.py audit finds this for BPS),
  - it carries more than --max-carry MB (default 16): original data moved and then re-encrypted or recompressed
    comes out as new bytes, so the verbatim test misses it; gloria-union v1.0 shipped 448 MB, 379 MB of it the
    game's own files re-encrypted at new offsets, decryptable with the repo's public tools,
  - a PSP image's PSP_GAME/SYSDIR/EBOOT.BIN is a plain ELF: the decrypted executable, which only PPSSPP boots.
Carried bytes: BPS TargetRead payload; xdelta, the bytes that come out the same when the patch is decoded against a
zero-filled source (00 and FF bytes are not counted: xdelta stores padding as a run). Disc images list the files the carried bytes land in, largest first.
"""
import argparse, hashlib, os, shutil, struct, subprocess, sys, tempfile, zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import bps, iso9660, nostdin

CHUNK = 1 << 24


def fill_both(a, b):
    """(positions where a == b, positions where both are 0 or both FF) for two equal-length byte strings."""
    n = len(a)
    x, o = int.from_bytes(a, "big"), int.from_bytes(b, "big")
    return (x ^ o).to_bytes(n, "big").count(0), (x | o).to_bytes(n, "big").count(0) + (x & o).to_bytes(n, "big").count(255)


def block_size(path):
    with open(path, "rb") as f:
        f.seek(16 * 2048)
        if f.read(6)[1:] == b"CD001":
            return 2048, 0
    size = os.path.getsize(path)
    if size % 2352 == 0:  # raw CD sectors (PS1 .bin): compare the 2048-byte user data, the header carries the address
        return 2352, 24
    return 512, 0          # cartridges and NDS: files sit on 512-byte boundaries


def blocks(path, bs, off):
    with open(path, "rb") as f:
        while blk := f.read(bs):
            yield blk[off:off + 2048] if bs == 2352 else blk


def ARMOR(exe):
    """["-a"] where this xdelta3 checks a whole-source BLAKE3 (the 3.2.x fork): a zero-filled source must get past it."""
    r = subprocess.run([exe, "-h"], capture_output=True, text=True)
    return ["-a"] if "disable armor" in r.stdout + r.stderr else []


def xdelta_decode(exe, src, patch, out):
    # no -B: it only costs memory here, and above 2 GiB xdelta3 calls the right source incorrect
    r = subprocess.run([exe, "-f", "-d", "-n", *ARMOR(exe), "-s", str(src), str(patch), str(out)],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"xdelta3 could not decode {patch}: {r.stderr.strip()[:300]}")


def carried_xdelta(exe, orig, patch, built, tmp):
    """bytearray: carried byte count per block of the built image (block size from block_size)."""
    zero = Path(tmp, "zero")
    with open(zero, "wb") as f:
        f.truncate(os.path.getsize(orig))
    out = Path(tmp, "from-zero")
    xdelta_decode(exe, zero, patch, out)
    zero.unlink()
    if os.path.getsize(out) != os.path.getsize(built):
        sys.exit(f"{patch} does not produce {built}: sizes differ")
    bs, _ = block_size(built)
    per = []
    with open(out, "rb") as a, open(built, "rb") as b:
        # whole blocks per read: 16 MiB is not a multiple of 2352, and a split sector shifted every count after it
        while ca := a.read(CHUNK // bs * bs):
            cb = b.read(len(ca))
            for i in range(0, len(ca), bs):
                eq, fill = fill_both(ca[i:i + bs], cb[i:i + bs])
                per.append(eq - fill)
    return per, out


def filler(b):
    """Padding or blank tiles, which a translation's own files hold too: one byte value fills 7/8 of the block, or it
    packs to 1/12 (00s that turn to FF, "DMY " all through a PS1 dummy file, a two-colour tile row)."""
    return max(map(b.count, set(b))) * 8 >= len(b) * 7 or len(zlib.compress(b, 9)) * 12 <= len(b)


def verbatim(orig, built, per):
    """Bytes in wholly carried blocks of the build whose content is a block of the original, filler aside."""
    bs, off = block_size(built)
    seen = {hashlib.blake2b(b, digest_size=8).digest() for b in blocks(orig, bs, off)}
    return [len(b) if n < len(per) and per[n] >= len(b) // 2
            and hashlib.blake2b(b, digest_size=8).digest() in seen and not filler(b) else 0
            for n, b in enumerate(blocks(built, bs, off))]


class RawCD:
    """A raw 2352-byte-sector image read as its 2048-byte user data, so iso9660.listing works on a PS1 .bin."""
    def __init__(self, f):
        self.f, self.pos = f, 0

    def seek(self, pos):
        self.pos = pos

    def read(self, n):
        out = bytearray()
        while len(out) < n:
            lba, off = divmod(self.pos, 2048)
            self.f.seek(lba * 2352 + 24 + off)
            got = self.f.read(min(n - len(out), 2048 - off))
            if not got:
                break
            out += got
            self.pos += len(got)
        return bytes(out)


def files_in(built):
    bs, _ = block_size(built)
    with open(built, "rb") as f:
        try:
            return iso9660.listing(RawCD(f) if bs == 2352 else f) if bs in (2048, 2352) else []
        except (ValueError, struct.error, IndexError):
            return []


def by_file(built, per):
    bs, _ = block_size(built)
    files = files_in(built)
    rows = []
    for path, lba, size, _ in files:
        first, last = lba, lba + max(1, (size + 2047) // 2048)
        n = sum(per[first:last])
        if n:
            rows.append((n, path))
    return sorted(rows, reverse=True)


def plain_eboot(built):
    try:
        with open(built, "rb") as f:
            hit = [(lba, size) for path, lba, size, _ in iso9660.listing(f) if path.upper() == "/PSP_GAME/SYSDIR/EBOOT.BIN"]
            if not hit:
                return False
            f.seek(hit[0][0] * 2048)
            return f.read(4) == b"\x7fELF"
    except (ValueError, struct.error, IndexError):
        return False


def bps_carried(p):
    """Bytes the BPS patch writes from its own payload (TargetRead)."""
    i = 4
    for _ in range(2):
        _, i = bps.read_num(p, i)
    mlen, i = bps.read_num(p, i)
    i, total = i + mlen, 0
    while i < len(p) - 12:
        d, i = bps.read_num(p, i)
        cmd, n = d & 3, (d >> 2) + 1
        if cmd == 1:
            total, i = total + n, i + n
        elif cmd in (2, 3):
            _, i = bps.read_num(p, i)
    return total


def mb(n):
    return f"{n / (1 << 20):,.1f} MB"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orig", help="the clean dump the patch applies to")
    ap.add_argument("patch", help=".bps or .xdelta")
    ap.add_argument("--built", help="the patched image (default: decode the patch against ORIG)")
    ap.add_argument("--max-carry", type=float, default=16, help="MB the patch may carry (default 16). Raise it only "
                    "for content the translation made, such as re-encoded subtitled video, and say why in docs/decisions.md")
    ap.add_argument("--xdelta", default="xdelta3", help="xdelta3 executable (default: xdelta3 on PATH)")
    a = ap.parse_args(argv)
    orig, patch = Path(a.orig), Path(a.patch)
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        with open(patch, "rb") as f:
            magic = f.read(4)
        if magic == b"BPS1":
            p, src = patch.read_bytes(), orig.read_bytes()
            built = Path(a.built) if a.built else None
            if built is None:
                built = Path(tmp, "built")
                built.write_bytes(bps.apply(src, p))
            found = bps.rom_data(src, p)
            carried = bps_carried(p)
            if found:
                problems.append(f"{len(found) * 64:,} bytes of the original carried verbatim, first at target "
                                f"0x{found[0]:X}: remake it with the skill's bps.py make (SourceCopy)")
            per = []
        else:
            exe = shutil.which(a.xdelta) or (a.xdelta if Path(a.xdelta).is_file() else None)
            if not exe:
                sys.exit(f"no {a.xdelta}: pass --xdelta, or run fetch_emu.py xdelta3")
            built = Path(a.built) if a.built else None
            if built is None:
                built = Path(tmp, "built")
                xdelta_decode(exe, orig, patch, built)
            per, scratch = carried_xdelta(exe, orig, patch, built, tmp)
            scratch.unlink()
            carried = sum(per)
            same = verbatim(orig, built, per)
            if sum(same):
                where = ", ".join(f"{path} {mb(n)}" for n, path in by_file(built, same)[:5])
                problems.append(f"{mb(sum(same))} of the original carried verbatim ({where or 'moved data'}): copy it "
                                "from the player's dump (xdelta3 -B <image size>), or keep it at its offset")
        if carried is not None:
            print(f"{patch.name}: carries {mb(carried)} ({carried:,} bytes) of its own; patch file {mb(patch.stat().st_size)}")
            for n, path in by_file(built, per)[:8]:
                print(f"  {mb(n):>12}  {path}")
            if carried > a.max_carry * (1 << 20):
                problems.append(f"carries {mb(carried)}, over --max-carry {a.max_carry:g} MB. A translation carries "
                                "text, fonts, graphics and code; this much is usually the game's own data that moved "
                                "and was re-encrypted or recompressed (keep unchanged files at their original offsets: append "
                                "changed ones, repoint the table), or re-encoded video, which carries the game's own "
                                "footage (subtitle it at runtime, or record the owner's ruling and pass --max-carry)")
        if plain_eboot(built):
            problems.append("PSP_GAME/SYSDIR/EBOOT.BIN is a plain ELF: the decrypted executable, and only PPSSPP boots "
                            "it. Re-sign it into a ~PSP EBOOT (references/platform-psp.md)")
    for p in problems:
        print("FAIL", p)
    if not problems:
        print("ok: no original data found in the patch")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
