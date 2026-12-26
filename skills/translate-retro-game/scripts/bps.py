"""BPS patches without dependencies, plus the SNES header checksum fix.

    python bps.py make ORIG BUILT OUT.bps     # writes the patch, then re-applies it and checks the result
    python bps.py apply ORIG PATCH OUT        # what a player's patcher does (flips, RomPatcher.js, beat)
    python bps.py snes-checksum ROM [--out FILE]   # recompute $FFDC/$FFDE (HiROM) or $7FDC/$7FDE (LoROM)

    python bps.py audit ORIG PATCH            # exit 1 if the patch carries 64+ byte runs of the original ROM

The patch holds no original ROM data: bytes equal to the original are SourceRead, data the build moved is
SourceCopy, long runs of one byte TargetCopy, only new bytes TargetRead; `make` audits its own output. Use xdelta3 instead for disc images and >16 MiB files: `xdelta3 -e -s ORIG BUILT OUT`,
verify with `xdelta3 -d -s ORIG OUT check.bin` and compare hashes.
"""
import sys, zlib


def num(n):
    out = bytearray()
    while True:
        x = n & 0x7F
        n >>= 7
        if n == 0:
            out.append(0x80 | x)
            return bytes(out)
        out.append(x)
        n -= 1


def read_num(p, i):
    n, shift = 0, 1
    while True:
        x = p[i]
        i += 1
        n += (x & 0x7F) * shift
        if x & 0x80:
            return n, i
        shift <<= 7
        n += shift


K = 32  # a moved block this long or longer is SourceCopied from the player's ROM, never carried in the patch


def signed(n):
    return (n << 1) if n >= 0 else ((-n << 1) | 1)


def make(src, tgt):
    out = bytearray(b"BPS1" + num(len(src)) + num(len(tgt)) + num(0))
    lim, i, trel, srel = min(len(src), len(tgt)), 0, 0, 0
    idx = {}  # every K/2-th K-byte window of the original: any moved run of 1.5*K+ bytes contains one
    for o in range(0, len(src) - K + 1, K // 2):
        w = src[o:o + K]
        if w.count(w[0]) != K:  # fills are TargetCopy runs below
            idx.setdefault(w, o)

    def carry(a, b):
        if b > a:
            out.extend(num(((b - a - 1) << 2) | 1) + tgt[a:b])

    while i < len(tgt):
        same = i < lim and src[i] == tgt[i]
        j = i + 1
        while j < len(tgt) and (j < lim and src[j] == tgt[j]) == same:
            j += 1
        if same:
            out += num((j - i - 1) << 2)
        else:
            a = k = i
            while k < j:
                r = k + 1
                while r < j and tgt[r] == tgt[k]:
                    r += 1
                o = idx.get(tgt[k:k + K]) if r - k < 8 and k + K <= j else None
                if o is not None:  # original data the build moved: SourceCopy it
                    back = 0
                    while k - back > a and o - back > 0 and src[o - back - 1] == tgt[k - back - 1]:
                        back += 1
                    k, o = k - back, o - back
                    m = 0
                    while k + m < j and o + m < len(src) and src[o + m] == tgt[k + m]:
                        m += 1
                    carry(a, k)
                    out += num(((m - 1) << 2) | 2) + num(signed(o - srel))
                    srel = o + m
                    a = k = k + m
                    continue
                if r - k >= 8:  # a run: carry its first byte, TargetCopy the rest from it
                    carry(a, k + 1)
                    out += num(((r - k - 2) << 2) | 3) + num(signed(k - trel))
                    trel = r - 1
                    a = r
                k = r
            carry(a, j)
        i = j
    out += zlib.crc32(src).to_bytes(4, "little") + zlib.crc32(tgt).to_bytes(4, "little")
    return bytes(out + zlib.crc32(out).to_bytes(4, "little"))


def rom_data(src, p, w=64):
    """Target offsets where the patch's TargetRead payload holds w+ bytes found verbatim in the original."""
    seen = {src[o:o + w] for o in range(len(src) - w + 1)}
    i = 4
    for _ in range(2):
        _, i = read_num(p, i)
    mlen, i = read_num(p, i)
    i += mlen
    found, pos = [], 0
    while i < len(p) - 12:
        d, i = read_num(p, i)
        cmd, n = d & 3, (d >> 2) + 1
        if cmd == 1:
            data = p[i:i + n]
            found += [pos + q for q in range(0, n - w + 1, w)
                      if data[q:q + w].count(data[q]) != w and data[q:q + w] in seen]
            i += n
        elif cmd in (2, 3):
            _, i = read_num(p, i)
        pos += n
    return found


def apply(src, p):
    if p[:4] != b"BPS1":
        raise ValueError("not a BPS patch")
    if zlib.crc32(p[:-4]) != int.from_bytes(p[-4:], "little"):
        raise ValueError("patch checksum mismatch (corrupt patch)")
    if zlib.crc32(src) != int.from_bytes(p[-12:-8], "little"):
        raise ValueError("source checksum mismatch: wrong base ROM (headered? different revision?)")
    i = 4
    slen, i = read_num(p, i)
    tlen, i = read_num(p, i)
    mlen, i = read_num(p, i)
    i += mlen
    out, srel, trel = bytearray(), 0, 0
    while i < len(p) - 12:
        d, i = read_num(p, i)
        cmd, n = d & 3, (d >> 2) + 1
        if cmd == 0:
            out += src[len(out):len(out) + n]
        elif cmd == 1:
            out += p[i:i + n]
            i += n
        else:
            o, i = read_num(p, i)
            o = -(o >> 1) if o & 1 else o >> 1
            if cmd == 2:
                srel += o
                out += src[srel:srel + n]
                srel += n
            else:
                trel += o
                for _ in range(n):  # byte by byte: TargetCopy may overlap what it is writing
                    out.append(out[trel])
                    trel += 1
    if len(out) != tlen or zlib.crc32(out) != int.from_bytes(p[-8:-4], "little"):
        raise ValueError("result checksum mismatch")
    return bytes(out)


def snes_checksum(rom):
    """Recompute the header checksum. Picks LoROM/HiROM by which header has a sane map-mode byte.
    A ROM past a power of two (10, 12, 20, 24 Mbit) counts its tail as often as it mirrors into the next one."""
    rom = bytearray(rom)
    base = 0xFFB0 if len(rom) > 0xFFFF and (rom[0xFFD5] & 0xEF) in (0x21, 0x25, 0x31, 0x35) else 0x7FB0
    rom[base + 0x2C:base + 0x30] = b"\xff\xff\x00\x00"
    def mirrored(part):
        top = 1 << (len(part).bit_length() - 1)
        tail = len(part) - top
        return sum(part[:top]) + (mirrored(part[top:]) * (top >> (tail - 1).bit_length()) if tail else 0)
    total = mirrored(rom) & 0xFFFF
    rom[base + 0x2C:base + 0x30] = (total ^ 0xFFFF).to_bytes(2, "little") + total.to_bytes(2, "little")
    return bytes(rom), total


def main(argv):
    if len(argv) >= 4 and argv[0] == "make":
        src, tgt = open(argv[1], "rb").read(), open(argv[2], "rb").read()
        p = make(src, tgt)
        assert apply(src, p) == tgt, "patch does not reproduce the build"
        assert not rom_data(src, p), "patch carries original ROM data"
        open(argv[3], "wb").write(p)
        print(f"{argv[3]}: {len(p)} bytes, verified. base crc32 {zlib.crc32(src):08X} ({len(src)} bytes), "
              f"result crc32 {zlib.crc32(tgt):08X}")
    elif len(argv) == 4 and argv[0] == "apply":
        out = apply(open(argv[1], "rb").read(), open(argv[2], "rb").read())
        open(argv[3], "wb").write(out)
        print(f"{argv[3]}: crc32 {zlib.crc32(out):08X}")
    elif len(argv) == 3 and argv[0] == "audit":
        src, p = open(argv[1], "rb").read(), open(argv[2], "rb").read()
        found = rom_data(src, p)
        print(f"{argv[2]}: {len(found) * 64} bytes of the original ROM in TargetRead"
              + "".join(f"\n  target 0x{o:06X}" for o in found[:10]))
        sys.exit(1 if found else 0)
    elif len(argv) >= 2 and argv[0] == "snes-checksum":
        rom, total = snes_checksum(open(argv[1], "rb").read())
        dst = argv[3] if len(argv) == 4 and argv[2] == "--out" else argv[1]
        open(dst, "wb").write(rom)
        print(f"{dst}: checksum {total:04X}")
    elif argv == ["--selftest"]:
        import random
        rnd = random.Random(1)
        src = bytes(rnd.randrange(256) for _ in range(5000))
        tgt = bytearray(src) + b"\xff" * 3000 + bytes(rnd.randrange(256) for _ in range(100))
        tgt[100:110] = b"English..."
        tgt[2000:2040] = b"\x00" * 40
        assert apply(src, make(src, bytes(tgt))) == bytes(tgt)
        assert apply(src, make(src, src[:4000])) == src[:4000]
        moved = bytes(tgt[:3000]) + src[3100:4900] + b"new text" + bytes(tgt[3000:])  # the build relocated a block
        p = make(src, moved)
        assert apply(src, p) == moved and not rom_data(src, p) and len(p) < 3000, len(p)
        print("selftest ok")
    elif argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
