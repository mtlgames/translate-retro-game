"""ndsrom.py ROM.nds   -- ndspy rebuild with no edits; exit 0 if byte-identical, else print the first diffs, exit 1.

In a build: `out = ndsrom.save(rom, orig)` instead of `rom.save()` (copy this file into tools/). ndspy's save is not
byte-exact against a retail dump; save() undoes it:
  - ndspy writes its RSA-signature offset into the zero gap at 0x1000;
  - it trims the image to the used size, a cart is 0xFF-padded to its full size;
  - it zero-pads the last file to 0x20 and rounds header 0x80 (used size) up, where a retail ROM with no
    signature (0xFF there) ends at the last file's unaligned end. Header 0x80 must still follow an edit (trimmers
    cut at 0x80), so it is recomputed, not copied;
  - it moves an empty file that shares its offset with another to the ROM end, and pads with 0xFF where some dumps
    have 0x00;
  - the header CRC (0x15E) stays the dump's: nds-bootstrap (anti-piracy fixes) and flashcart menus (AKAIO
    savelist.bin) look games up by game code + header CRC. Two reserved zero bytes (0xBE) are solved so the CRC
    still checks.
"""
import bisect
import struct
import sys

import ndspy.rom
from ndspy import _common


def regions(rom):
	"""[(start, end)] of the parts padding follows, in the same order for every build of a game."""
	at = lambda o: struct.unpack_from("<I", rom, o)[0]
	parts = [(at(o), at(o) + at(o + s)) for o, s in ((0x20, 12), (0x30, 12), (0x40, 4), (0x48, 4), (0x50, 4), (0x58, 4))]
	if rom[parts[0][1]:parts[0][1] + 4] == b"\x21\x06\xc0\xde":  # ARM9 footer, 12 bytes past its size
		parts[0] = parts[0][0], parts[0][1] + 12
	parts.append((at(0x68), at(0x68) + 0x840))
	return parts + [struct.unpack_from("<II", rom, i) for i in range(at(0x48), at(0x48) + at(0x4C), 8)]


def save(rom, orig):
	was = regions(orig)
	files = was[7:]
	rom.sortedFileIds = sorted(range(len(files)), key=files.__getitem__)
	out = bytearray(rom.save())
	now = regions(out)
	starts = sorted(a for a, b in now if b)
	for (_, end), (_, new) in zip(was, now):  # pad after each part with the byte the dump has there
		i = bisect.bisect_left(starts, new)
		gap = starts[i] - new if i < len(starts) else 0
		if end % 0x200 and end < len(orig) and 0 < gap < 0x200 and set(out[new:new + gap]) == {0xFF} and orig[end] == 0:
			out[new:new + gap] = bytes(gap)
	out[0x1000:0x1004] = orig[0x1000:0x1004]
	used = struct.unpack_from("<I", orig, 0x80)[0]
	if set(orig[used:used + 0x88]) in ({0xFF}, {0}, set()):  # no signature: shortcut, a signed (download play) ROM keeps ndspy's layout
		fat, size = struct.unpack_from("<II", out, 0x48)
		end = max(struct.unpack_from("<%dI" % (size // 4), out, fat)[1::2], default=used)
		del out[end:]
		struct.pack_into("<I", out, 0x80, end)
	if orig[0xBE:0xC0] == b"\0\0":  # reserved in retail headers
		out[0xBE:0xC0] = crc_fill(out[:0xBE], out[0xC0:0x15E], struct.unpack_from("<H", orig, 0x15E)[0])
	struct.pack_into("<H", out, 0x15E, _common.crc16(out[:0x15E]))
	return bytes(out + (b"\0" if orig[-1] == 0 else b"\xff") * (len(orig) - len(out)))


def crc_fill(head, tail, want):
	"""The 2 bytes that make the header CRC-16 (0xA001, init 0xFFFF) of head + them + tail equal `want`."""
	def back(c, bits):  # undo `bits` zero-input steps
		for _ in range(bits):
			c = ((c ^ 0xA001) << 1 | 1) if c & 0x8000 else c << 1
		return c
	for b in reversed(tail):
		want = back(want, 8) ^ b
	return (back(want, 16) ^ _common.crc16(head)).to_bytes(2, "little")


if __name__ == "__main__":
	if sys.argv[1:] in (["-h"], ["--help"]):
		sys.exit(print(__doc__))
	if len(sys.argv) != 2:
		sys.exit(__doc__)
	orig = open(sys.argv[1], "rb").read()
	new = save(ndspy.rom.NintendoDSRom(orig), orig)
	if new == orig:
		sys.exit(print("identical"))
	diffs = [c for c in range(0, max(len(new), len(orig)), 0x1000) if new[c:c + 0x1000] != orig[c:c + 0x1000]]
	print("sizes %#x %#x; %d differing 4 KiB blocks, first at %s" % (len(orig), len(new), len(diffs), ", ".join(hex(c) for c in diffs[:8])))
	sys.exit(1)
