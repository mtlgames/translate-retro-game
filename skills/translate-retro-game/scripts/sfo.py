"""PARAM.SFO reader / in-place string editor.  usage: sfo.py FILE [KEY=VALUE ...] [-o OUT]
Library: read(bytes) -> {key: (fmt, len, maxlen, offset, value)};  set_str(bytes, key, text) -> bytes (must fit in max_len)"""
import argparse, struct

def read(b):
    assert b[:4] == b'\0PSF'
    kt, dt, n = struct.unpack_from('<III', b, 8); out = {}
    for i in range(n):
        ko, fmt, ln, mx, do = struct.unpack_from('<HHIII', b, 20 + 16 * i)
        key = b[kt + ko:b.index(b'\0', kt + ko)].decode(); raw = b[dt + do:dt + do + ln]
        if fmt == 0x0404: val = int.from_bytes(raw, 'little')
        else:   # 0x0004 is also binary (a save's SAVEDATA_PARAMS, SAVEDATA_FILE_LIST): hex when it isn't text
            try: val = raw.rstrip(b'\0').decode('utf-8')
            except UnicodeDecodeError: val = raw.hex()
        out[key] = (fmt, ln, mx, dt + do, val)
    return out

def set_str(b, key, text):
    keys = read(b)  # index from the original: re-reading with the old len cuts a new multibyte char and fails
    if key not in keys: raise ValueError(f'{key}: not in the SFO')
    fmt, ln, mx, off, _ = keys[key]; i = list(keys).index(key)
    data = text.encode('utf-8') + b'\0'
    if len(data) > mx: raise ValueError(f'{key}: {len(data)} bytes > max {mx}')
    b = bytearray(b); b[off:off + mx] = data.ljust(mx, b'\0')
    struct.pack_into('<I', b, 20 + 16 * i + 4, len(data))
    return bytes(b)

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('file'); ap.add_argument('sets', nargs='*', metavar='KEY=VALUE'); ap.add_argument('-o', dest='out')
    a = ap.parse_args(); d = open(a.file, 'rb').read(); out = a.out
    for s in a.sets:
        if '=' not in s: ap.error(f'{s}: expected KEY=VALUE')
        k, v = s.split('=', 1)
        try: d = set_str(d, k, v)
        except ValueError as e: ap.error(str(e))
    if out: open(out, 'wb').write(d)
    else:
        for k, (fmt, ln, mx, off, v) in read(d).items(): print(f'{k:20s} {fmt:#06x} len={ln} max={mx} {v!r}')
