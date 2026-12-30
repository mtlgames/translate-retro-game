"""CRI CPK archive reader/rebuilder (header, TOC and ETOC are patched in place, file data is re-laid out).
usage: cpk.py list CPK | cpk.py info CPK | cpk.py rebuild CPK OUT NAME=FILE [NAME=FILE ...]   (NAME = file name inside the CPK, or DIR/NAME as `list` prints it; an ITOC-only CPK has no names: NAME = the file's ID)
Library: open_cpk(path) -> (info, [Entry]);  rebuild(cpk_path, {name: bytes}) -> bytes"""
import argparse, struct
from collections import namedtuple

Entry = namedtuple('Entry', 'dir name off size csize id')
SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 8, 7: 8, 8: 4, 9: 8, 0xA: 4, 0xB: 8}

class Utf:
    """@UTF table. rows[i][col] = value; pos[i][col] = absolute file offset of the row cell (for in-place patching)."""
    def __init__(self, b, base=0):
        assert b[base:base + 4] == b'@UTF', b[base:base + 4]
        self.base = base; t = base + 8
        size, rows_off, str_off, data_off, name_off, ncols, rowlen, nrows = struct.unpack_from('>IIIIIHHI', b, base + 4)
        self.t = t; self.rows_off = rows_off; self.rowlen = rowlen
        strs = b[t + str_off:t + data_off]
        self.s = lambda o: strs[o:strs.index(b'\0', o)].decode('utf-8', 'replace')
        p = base + 32; self.cols = []
        for _ in range(ncols):
            flag = b[p]; p += 1
            nm = self.s(struct.unpack_from('>I', b, p)[0]); p += 4
            ty, st = flag & 0xF, flag & 0xF0
            const = None
            if st == 0x30: const, p = self.val(b, p, ty, data_off)
            self.cols.append((nm, ty, st, const))
        self.rows, self.pos = [], []
        for r in range(nrows):
            q = t + rows_off + r * rowlen; row, pos = {}, {}
            for nm, ty, st, const in self.cols:
                if st == 0x30: row[nm] = const
                elif st == 0x50:
                    pos[nm] = q; row[nm], q = self.val(b, q, ty, data_off)
                else: row[nm] = None
            self.rows.append(row); self.pos.append(pos)
        self.types = {nm: ty for nm, ty, st, c in self.cols}

    def val(self, b, p, ty, data_off):
        if ty in (0, 1): return b[p], p + 1
        if ty in (2, 3): return struct.unpack_from('>H', b, p)[0], p + 2
        if ty in (4, 5): return struct.unpack_from('>I', b, p)[0], p + 4
        if ty in (6, 7): return struct.unpack_from('>Q', b, p)[0], p + 8
        if ty == 8: return struct.unpack_from('>f', b, p)[0], p + 4
        if ty == 0xA: return self.s(struct.unpack_from('>I', b, p)[0]), p + 4
        if ty == 0xB:
            o, n = struct.unpack_from('>II', b, p); return ('data', self.t + data_off + o, n), p + 8
        raise ValueError(ty)

    def set(self, buf, i, col, v):
        """Patch row i's cell in bytearray buf (only row-stored numeric columns)."""
        ty = self.types[col]; p = self.pos[i][col]
        buf[p:p + SIZES[ty]] = v.to_bytes(SIZES[ty], 'big')

def utf_table(b, base=0): return Utf(b, base).rows

def parse(h, f):
    """-> info Utf, toc Utf|None, entries"""
    info = Utf(h, 16); r = info.rows[0]
    toc = None; ents = []
    if r.get('TocOffset'):
        f.seek(r['TocOffset']); tb = f.read(r['TocSize']); assert tb[:4] == b'TOC '
        toc = Utf(tb, 16)
        content = min(x for x in (r['ContentOffset'], r['TocOffset']) if x)  # FileOffset is relative to the lower of the two
        for t in toc.rows:
            ents.append(Entry(t['DirName'], t['FileName'], content + t['FileOffset'], t['ExtractSize'], t['FileSize'], t.get('ID')))
    elif r.get('ItocOffset'):   # ITOC only (no names): NAME = the ID; files in ID order, each at the next Align boundary
        f.seek(r['ItocOffset']); ib = f.read(r['ItocSize']); u = Utf(ib, 16).rows[0]
        rows = sorted((t for k in ('DataL', 'DataH') if u[k] and u[k][2] for t in Utf(ib, u[k][1]).rows),
                      key=lambda t: t['ID'])
        pos = r['ContentOffset']
        for t in rows:
            ents.append(Entry('', str(t['ID']), pos, t['ExtractSize'], t['FileSize'], t['ID']))
            pos += -(-t['FileSize'] // r['Align']) * r['Align']
    return info, toc, ents

def _subtable(old, rows):
    """ITOC DataL/DataH @UTF table `old` with new row bytes: strings kept, sizes updated, padded to 8 as CRI writes it."""
    rows_off = struct.unpack_from('>I', old, 8)[0]; rowlen = struct.unpack_from('>H', old, 26)[0]
    strs = old[8 + struct.unpack_from('>I', old, 12)[0]:].rstrip(b'\0') + b'\0'
    out = bytearray(old[:8 + rows_off] + rows + strs); out += bytes(-len(out) % 8)
    struct.pack_into('>IIII', out, 4, len(out) - 8, rows_off, rows_off + len(rows), len(out) - 8)
    struct.pack_into('>I', out, 28, len(rows) // rowlen)
    return bytes(out)

def rebuild_itoc(f, info, ents, repl):
    """ITOC-only CPK: replaced files are stored plain (the game read former CRILAYLA files plain), IDs keep their order
    and Align, a size over 0xFFFF moves its row to DataH. The ITOC is before the content or after it."""
    r = info.rows[0]; base, align = r['ItocOffset'], r['Align']; trailing = base >= r['ContentOffset']
    f.seek(0); head = bytearray(f.read(r['ContentOffset'])); f.seek(base); ib = f.read(r['ItocSize'])
    u = Utf(ib, 16); row = u.rows[0]
    rows = [(e.id, *((len(repl[e.name]),) * 2 if e.name in repl else (e.csize, e.size))) for e in ents]
    low = [x for x in rows if max(x[1:]) < 0x10000]; high = [x for x in rows if max(x[1:]) >= 0x10000]
    old_l, old_h = (ib[row[k][1]:row[k][1] + row[k][2]] for k in ('DataL', 'DataH'))
    data_l = _subtable(old_l, b''.join(struct.pack('>HHH', *x) for x in low))
    data_h = _subtable(old_h, b''.join(struct.pack('>HII', *x) for x in high))
    data_off = struct.unpack_from('>I', ib, 32)[0]; size = data_off + len(data_l) + len(data_h)
    outer = bytearray(ib[16:24 + data_off]); struct.pack_into('>I', outer, 4, size)
    struct.pack_into('>IIIIII', outer, 8 + u.rows_off, len(low), len(high), 0, len(data_l), len(data_l), len(data_h))
    itoc = ib[:8] + struct.pack('<I', size + 8) + ib[12:16] + bytes(outer) + data_l + data_h
    if not trailing:
        if base + len(itoc) > r['ContentOffset']: raise ValueError('the new ITOC outgrew its gap before ContentOffset')
        head[base:] = itoc + bytes(r['ContentOffset'] - base - len(itoc))
    sizes = [x[1] for x in rows]; ends = sum(-(-n // align) * align for n in sizes)
    for col, v in (('ItocSize', len(itoc)), ('ContentSize', ends), ('EnabledDataSize', sum(sizes)),
                   ('EnabledPackedSize', sum(x[2] for x in rows))):   # the sums as CRI fills them (identity-tested)
        if col in info.pos[0]: info.set(head, 0, col, v)
    out = bytearray(head)
    for e in ents:
        if e.name in repl: data = repl[e.name]
        else: f.seek(e.off); data = f.read(e.csize)
        out += data + bytes(0 if e is ents[-1] else -len(data) % align)
    if trailing:
        out += bytes(-len(out) % align); info.set(out, 0, 'ItocOffset', len(out)); out += itoc
    return bytes(out)

def open_cpk(path):
    with open(path, 'rb') as f:
        info, toc, ents = parse(f.read(0x800), f)
    return info.rows[0], ents

def rebuild(path, repl):
    """Return the CPK with files named in repl replaced. Files keep their order and 2048-byte alignment; the TOC offsets and
    size fields are rewritten, everything else (ACB/AWB/PMF data, GTOC, ETOC) is copied. Rows that share one copy of a file
    still do. Tables behind the content (ETOC, in some games TOC and GTOC too) move with its end."""
    f = open(path, 'rb'); h = bytearray(f.read(0x800))
    info, toc, ents = parse(bytes(h), f)
    r = info.rows[0]
    unknown = set(repl) - {e.name for e in ents} - {f'{e.dir}/{e.name}' for e in ents if e.dir}
    if unknown: raise ValueError(f'not in the CPK: {", ".join(sorted(unknown))}')
    if not toc:
        if not ents: raise ValueError('no TOC or ITOC entries: not a CPK this tool can rebuild')
        with f: return rebuild_itoc(f, info, ents, repl)
    f.seek(r['TocOffset']); tb = bytearray(f.read(r['TocSize']))
    content = min(r['ContentOffset'], r['TocOffset'])
    order = sorted(range(len(ents)), key=lambda i: ents[i].off)
    keys = lambda e: (e.name, f'{e.dir}/{e.name}' if e.dir else e.name)   # NAME, or DIR/NAME as `list` prints it
    out = bytearray(); newoff = {}; pos = r['ContentOffset'] - content   # relative to `content`
    newfiles = {}; replaced = set(); last = None   # last: the row whose data was copied last
    for i in order:
        e = ents[i]
        k = next((k for k in reversed(keys(e)) if k in repl), None)
        if k is None and last is not None and (e.off, e.csize) == (ents[last].off, ents[last].csize):
            newoff[i], newfiles[i] = newoff[last], e.csize; continue
        if k is None: last = i
        if k is not None: data = repl[k]; replaced.add(i)
        else: f.seek(e.off); data = f.read(e.csize)
        newfiles[i] = len(data)
        newoff[i] = pos; out += data
        pad = -len(data) % r['Align']; out += b'\0' * pad; pos += len(data) + pad
    for i, e in enumerate(ents):
        toc.set(tb, i, 'FileOffset', newoff[i]); toc.set(tb, i, 'FileSize', newfiles[i])
        if i in replaced: toc.set(tb, i, 'ExtractSize', newfiles[i])   # stored raw; a kept compressed file keeps its own
    behind = [c for c in ('TocOffset', 'GtocOffset', 'EtocOffset', 'ItocOffset') if (r.get(c) or 0) > r['ContentOffset']]
    f.seek(0, 2); end = min([r[c] for c in behind] + [f.tell()])   # of the old content
    if end % r['Align']: del out[len(out) - pad:]   # this packer leaves the last file unpadded
    # leading region (header, padding, mostly TOC and GTOC) copied, then the new content, then what stood behind the old one
    f.seek(0); head = bytearray(f.read(r['ContentOffset'])); f.seek(end); tail = bytearray(f.read())
    part, at = (tail, r['TocOffset'] - end) if 'TocOffset' in behind else (head, r['TocOffset'])
    part[at:at + len(tb)] = tb
    # size fields: keep the original's bookkeeping (padding conventions) and add the change
    d_content = r['ContentOffset'] + len(out) - end
    d_data = sum(newfiles.values()) - sum(e.csize for e in ents)
    if 'ContentSize' in info.pos[0]: info.set(head, 0, 'ContentSize', r['ContentSize'] + d_content)
    for col in ('EnabledPackedSize', 'EnabledDataSize'):
        if col in info.pos[0]: info.set(head, 0, col, r[col] + d_data)
    for col in behind:
        if col in info.pos[0]: info.set(head, 0, col, r[col] + d_content)
    f.close()
    return bytes(head) + bytes(out) + bytes(tail)

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for c in ('list', 'info', 'rebuild'): sub.add_parser(c).add_argument('cpk')
    sub.choices['rebuild'].add_argument('out'); sub.choices['rebuild'].add_argument('repl', nargs='*', metavar='NAME=FILE')
    a = ap.parse_args()
    info, ents = open_cpk(a.cpk)
    if a.cmd == 'info':
        for k, v in info.items(): print(k, v)
    elif a.cmd == 'list':
        for e in ents: print(f'{e.off:10d} {e.csize:9d} {e.size:9d} {e.dir + "/" if e.dir else ""}{e.name}')
    elif a.cmd == 'rebuild':
        repl = {r.split('=')[0]: open(r.split('=', 1)[1], 'rb').read() for r in a.repl}
        try: data = rebuild(a.cpk, repl)
        except ValueError as e: raise SystemExit(str(e))
        open(a.out, 'wb').write(data)
