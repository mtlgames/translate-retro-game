"""PSP GIM (MIG.00.1PSP) reader/writer for 4/8-bit indexed and 16/32-bit images.
Library: parse(bytes) -> list of Image(w,h,fmt,swz,pix_off,pal) ; to_rgba(img,data) ; replace(data, idx, rgba_rows)
usage: gim.py info FILE.gim [OUT.png]       prints info; writes the first image as PNG (Pillow)
       gim.py scan FILE|DIR.. --out work/gim  finds GIMs by magic anywhere in the files (size from the header at
           +0x14); writes each unique one (by md5) as OUT/<file index>_<HEX offset>.gim, file index = position in the
           sorted file list; OUT/index.tsv lists every copy (key, source, offset, size, md5, copy_of = the key written)
           so a replacement goes to every copy
       gim.py roundtrip work/gim               decode -> encode every image of every .gim under the folder: "bytes"
           (identical file), "pixels" (bytes differ, pixels identical with transparent pixels normalised), FAIL, or
           unsupported (gim.py can't re-encode it); exit 1 on any FAIL"""
import argparse, hashlib, os, struct, sys

FMT = {0: 'rgb565', 1: 'rgba5551', 2: 'rgba4444', 3: 'rgba8888', 4: 'idx4', 5: 'idx8', 6: 'idx16', 7: 'idx32',
       0x40: 'dxt1', 0x41: 'dxt3', 0x42: 'dxt5'}
BPP = {0: 16, 1: 16, 2: 16, 3: 32, 4: 4, 5: 8, 6: 16, 7: 32}

class Img:
    pass

def walk(d, p, end, out, ctx):
    pending = None
    while p < end:
        t, _, sz, nx, off = struct.unpack_from('<HHIII', d, p)
        if sz == 0: break
        if t in (2, 3): walk(d, p + off, p + sz, out, [] if t == 3 else ctx)
        elif t == 4:
            b = p + off
            hs, _, fmt, order, w, h, bpp, pa, ha = struct.unpack_from('<HHHHHHHHH', d, b)
            idx_start, pix_start, pix_end = struct.unpack_from('<III', d, b + 0x18)
            i = Img(); i.w, i.h, i.fmt, i.swz, i.bpp = w, h, fmt, order, BPP.get(fmt)
            i.pix = b + pix_start; i.pix_end = b + pix_end; i.block = p; i.pal = pending
            pending = None
            ctx.append(i); out.append(i)
        elif t == 5:
            b = p + off
            hs, _, fmt, order, w, h = struct.unpack_from('<HHHHHH', d, b)
            idx_start, pix_start, pix_end = struct.unpack_from('<III', d, b + 0x18)
            pal = (fmt, w, h, b + pix_start)
            if ctx and ctx[-1].pal is None and ctx[-1].fmt in (4, 5, 6, 7): ctx[-1].pal = pal
            else: pending = pal
        p += sz

def parse(d):
    assert d[:11] == b'MIG.00.1PSP'
    out = []; walk(d, 16, len(d), out, [])
    return out

def unswizzle(raw, rowbytes, h):
    """PSP swizzle: blocks of 16 bytes x 8 rows, left to right, top to bottom."""
    out = bytearray(rowbytes * h); bw = rowbytes // 16; i = 0
    for by in range(0, h, 8):
        for bx in range(bw):
            for y in range(8):
                o = (by + y) * rowbytes + bx * 16
                out[o:o + 16] = raw[i:i + 16]; i += 16
    return bytes(out)

def swizzle(lin, rowbytes, h):
    out = bytearray(len(lin)); bw = rowbytes // 16; i = 0
    for by in range(0, h, 8):
        for bx in range(bw):
            for y in range(8):
                o = (by + y) * rowbytes + bx * 16
                out[i:i + 16] = lin[o:o + 16]; i += 16
    return bytes(out)

def conv(fmt, v):
    if fmt == 0: return ((v & 31) * 255 // 31, (v >> 5 & 63) * 255 // 63, (v >> 11) * 255 // 31, 255)
    if fmt == 1: return ((v & 31) * 255 // 31, (v >> 5 & 31) * 255 // 31, (v >> 10 & 31) * 255 // 31, 255 if v >> 15 else 0)
    if fmt == 2: return ((v & 15) * 17, (v >> 4 & 15) * 17, (v >> 8 & 15) * 17, (v >> 12) * 17)
    return (v & 255, v >> 8 & 255, v >> 16 & 255, v >> 24)

def palette(d, img):
    fmt, n, _, off = img.pal
    if fmt == 3: return [tuple(d[off + 4 * i:off + 4 * i + 4]) for i in range(n)]
    return [conv(fmt, struct.unpack_from('<H', d, off + 2 * i)[0]) for i in range(n)]

def to_rgba(d, img):
    """-> (w, h, [bytes RGBA row,...]) ; the stored pitch is rounded up to 16 bytes."""
    bits = img.bpp; rowb = (img.w * bits // 8 + 15) // 16 * 16
    h = (img.h + 7) // 8 * 8 if img.swz else img.h
    raw = d[img.pix:img.pix + rowb * h]
    if img.swz: raw = unswizzle(raw, rowb, h)
    pal = palette(d, img) if img.pal else None
    rows = []
    for y in range(img.h):
        r = raw[y * rowb:(y + 1) * rowb]; line = bytearray()
        for x in range(img.w):
            if img.fmt == 4: v = r[x >> 1] >> (4 * (x & 1)) & 15; line += bytes(pal[v])
            elif img.fmt == 5: line += bytes(pal[r[x]])
            elif img.fmt in (0, 1, 2): line += bytes(conv(img.fmt, r[2 * x] | r[2 * x + 1] << 8))
            elif img.fmt == 3: line += r[4 * x:4 * x + 4]
            else: raise NotImplementedError(FMT.get(img.fmt, img.fmt))
        rows.append(bytes(line))
    return img.w, img.h, rows

def _nearest(pal, px, cache):
    r = cache.get(px)
    if r is None:
        a = px[3]; best = None
        for i, c in enumerate(pal):
            # alpha-weighted colour distance: invisible pixels only need to match alpha
            wgt = (a + c[3]) / 510
            d = wgt * sum((x - y) ** 2 for x, y in zip(px[:3], c[:3])) + 3 * (a - c[3]) ** 2
            if best is None or d < best[0]: best = (d, i)
        r = cache[px] = best[1]
    return r

def quantize(rows, n):
    """Median-cut palette of at most n RGBA entries (uses Pillow when available)."""
    from PIL import Image
    w = len(rows[0]) // 4; h = len(rows)
    im = Image.frombytes('RGBA', (w, h), b''.join(rows)).quantize(colors=n, method=Image.Quantize.FASTOCTREE)
    pal = im.getpalette()[:3 * n]; pal += [0] * (3 * n - len(pal))
    # FASTOCTREE on RGBA keeps alpha in the palette only through convert; rebuild per-index alpha as the mean of members
    idx = list(im.getdata()); src = b''.join(rows); acc = [[0, 0] for _ in range(n)]
    for k, i in enumerate(idx): acc[i][0] += src[4 * k + 3]; acc[i][1] += 1
    return [(pal[3 * i], pal[3 * i + 1], pal[3 * i + 2], acc[i][0] // acc[i][1] if acc[i][1] else 0) for i in range(n)]

def encode(d, img, rows, repalette=None):
    """Return GIM bytes (same length as d) with the image data replaced by rows (RGBA, same w/h as the original).
    Indexed images keep their palette unless repalette is True (or None: only when the original palette fits badly)."""
    out = bytearray(d); w, h = img.w, img.h
    rowb = (w * img.bpp // 8 + 15) // 16 * 16; hh = (h + 7) // 8 * 8 if img.swz else h
    lin = bytearray(rowb * hh)
    if img.fmt in (4, 5):
        pal = palette(d, img); n = len(pal); cache = {}
        if repalette is None:
            err = 0; px = set()
            for r in rows:
                for x in range(w): px.add(tuple(r[4 * x:4 * x + 4]))
            for q in px:
                c = pal[_nearest(pal, q, cache)]; err = max(err, abs(q[3] - c[3]) + (sum(abs(a - b) for a, b in zip(q[:3], c[:3])) if q[3] > 16 else 0))
            repalette = err > 48
        if repalette:
            pal = quantize(rows, n); cache = {}
            fmt, cnt, _, off = img.pal
            for i, c in enumerate(pal):
                if fmt == 3: out[off + 4 * i:off + 4 * i + 4] = bytes(c)
                else: raise NotImplementedError('palette format %d' % fmt)
        for y in range(h):
            r = rows[y]
            for x in range(w):
                i = _nearest(pal, tuple(r[4 * x:4 * x + 4]), cache)
                if img.fmt == 5: lin[y * rowb + x] = i
                else: lin[y * rowb + (x >> 1)] |= i << (4 * (x & 1))
    elif img.fmt == 3:
        for y in range(h): lin[y * rowb:y * rowb + 4 * w] = rows[y]
    else: raise NotImplementedError(FMT.get(img.fmt, img.fmt))
    raw = swizzle(bytes(lin), rowb, hh) if img.swz else bytes(lin)
    out[img.pix:img.pix + len(raw)] = raw
    return bytes(out)

def save_png(path, w, h, rows):
    from PIL import Image
    Image.frombytes('RGBA', (w, h), b''.join(rows)).save(path)

def _files(paths):
    out = []
    for p in paths:
        if os.path.isdir(p): out += sorted(os.path.join(r, f) for r, _, fs in os.walk(p) for f in fs)
        else: out.append(p)
    return out

def scan(paths, out):
    """Embedded GIMs -> index rows (key, source, offset, size, md5, copy_of) and skipped (key, source, reason)."""
    os.makedirs(out, exist_ok=True); rows, skipped, first = [], [], {}
    for n, f in enumerate(_files(paths)):
        d = open(f, 'rb').read(); o = d.find(b'MIG.00.1PSP')
        while o >= 0:
            key = f'{n:03d}_{o:X}'
            size = 16 + struct.unpack_from('<I', d, o + 0x14)[0] if o + 0x18 <= len(d) else 0
            blob = d[o:o + size]
            try:
                if size <= 16 or len(blob) < size: raise ValueError(f'size {size:#x} runs past the end of the file')
                if not parse(blob): raise ValueError('no image block')
            except Exception as e:
                skipped.append((key, f, str(e) or type(e).__name__))
            else:
                md5 = hashlib.md5(blob).hexdigest()
                if md5 not in first:
                    first[md5] = key; open(os.path.join(out, key + '.gim'), 'wb').write(blob)
                rows.append((key, f, f'{o:X}', size, md5, first[md5]))
            o = d.find(b'MIG.00.1PSP', o + 1)
    with open(os.path.join(out, 'index.tsv'), 'w', encoding='utf-8') as fh:
        fh.write('key\tsource\toffset\tsize\tmd5\tcopy_of\n')
        fh.writelines('\t'.join(map(str, r)) + '\n' for r in rows)
    return rows, skipped

def _norm(rows):
    return [b''.join(b'\0\0\0\0' if r[i + 3] == 0 else r[i:i + 4] for i in range(0, len(r), 4)) for r in rows]

def roundtrip(folder):
    """-> [(path, image index, 'bytes'|'pixels'|'FAIL ...'|'unsupported ...')]"""
    res = []
    for f in _files([folder]):
        if not f.endswith('.gim'): continue
        d = open(f, 'rb').read()
        for i, im in enumerate(parse(d)):
            try:
                w, h, rows = to_rgba(d, im); new = encode(d, im, rows)
                st = 'bytes' if new == d else 'pixels' if _norm(to_rgba(new, im)[2]) == _norm(rows) else 'FAIL pixels differ'
            except NotImplementedError as e: st = f'unsupported {e}'
            except Exception as e: st = f'FAIL {type(e).__name__}: {e}'
            res.append((f, i, st))
    return res

def main():
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('info'); p.add_argument('file'); p.add_argument('png', nargs='?')
    p = sub.add_parser('scan'); p.add_argument('files', nargs='+'); p.add_argument('--out', default='work/gim')
    p = sub.add_parser('roundtrip'); p.add_argument('folder', nargs='?', default='work/gim')
    a = ap.parse_args()
    if a.cmd == 'info':
        d = open(a.file, 'rb').read()
        for i, im in enumerate(parse(d)):
            print(i, im.w, im.h, FMT.get(im.fmt, im.fmt), 'swz' if im.swz else 'lin', 'pal' if im.pal else '')
            if a.png and i == 0: save_png(a.png, *to_rgba(d, im))
    elif a.cmd == 'scan':
        rows, skipped = scan(a.files, a.out)
        for key, f, why in skipped: print(f'skipped {key} ({f}): {why}')
        from collections import Counter
        uniq = Counter(r[5] for r in rows); multi = sum(v > 1 for v in uniq.values())
        print(f'{len(rows)} GIMs, {len(uniq)} unique -> {a.out}/ ({multi} with copies: see copy_of in index.tsv; '
              f'{len(skipped)} skipped)')
    else:
        if not os.path.isdir(a.folder): sys.exit(f'{a.folder} not found: run gim.py scan FILES.. --out {a.folder} first')
        res = roundtrip(a.folder); bad = [r for r in res if r[2].startswith('FAIL')]
        if not res: sys.exit(f'no .gim images under {a.folder}')
        for f, i, st in res:
            if st != 'bytes': print(f'{f} #{i}: {st}')
        print(f'{len(res)} images: {sum(r[2] == "bytes" for r in res)} byte-identical, '
              f'{sum(r[2] == "pixels" for r in res)} pixel-identical, {len(bad)} FAIL, '
              f'{sum(r[2].startswith("unsupported") for r in res)} unsupported')
        sys.exit(1 if bad else 0)

if __name__ == '__main__':
    main()
