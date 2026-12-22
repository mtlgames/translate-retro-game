"""Compare dialogue frames of one scene with the lines the script says it shows, glyph by glyph, with no AI.

    python -X utf8 boxcmp.py FRAMES_DIR LINES.tsv FONT.tsv --at 65,196 --pitch 17 --area 60,190,350,60
                             [--ink 255,255,255] [--tol 40] [--keep-off x,y,w,h ...] [--paper R,G,B]
                             [--edge R,G,B] [--out FRAMES.tsv]

LINES.tsv  "id<TAB>text" in play order, breaks as the two characters \\n: written from the reviewed translation, never
           read back from the ROM or the build, or a wrong table and a stale string pass.
FONT.tsv   "char<TAB>advance<TAB>rows", from the font's source (TTF/BDF/PNG) by character, not by ROM code. rows = one
           string per pixel row from the line top, joined with "/": # = ink, . = not ink, ? = blended, not compared.
           Antialiased font: # above 95% coverage, ? from 50%, . below. Wider ? lets lookalikes through (, for .),
           narrower fails good frames: run it on frames known good, then on a line with one letter swapped.
--at       native pixel where the first glyph's cell starts; --area = where text may be drawn, inside the ornaments.
--keep-off a rect with the game's own art (page-advance icon, name tag): not compared, and no line may reach it.
           Measure both on original frames.
--paper    the box's one background colour: a pixel in --area that is neither ink nor paper is a MISMATCH (a portrait
           showing through a widened name plate). Not for see-through, shaded or highlighted boxes.
--edge     the window frame's colour: prints every different frame shape with one frame to look at. Finds the pieces of
           an earlier, wider plate that stay on screen, which lie outside --area. Not for frames with that colour in the art.

Frame states: ok ID (every glyph, nothing extra), typing ID (a correct start of the line), blank (no ink in the area),
MISMATCH. Problems: MISMATCH frames; CUT OFF (a line starts typing and is gone before it is complete); OVERFLOW; lines
NOT SHOWN, which stay open until another scene shows them ok. Exit 1 on any problem: that is what visual QA looks at.
ok proves the drawing of that text area only. A typo, a wrong line in LINES.tsv or a weak break passes, and so does a
defect in the font itself: review the lines as text and the font as a sheet, and look at everything outside --area.
"""
import argparse
import os
import re
import sys

import numpy as np
from PIL import Image

MIN_INK = 0.97  # share of a glyph's ink pixels that must be ink


def read_font(path):
    """-> {char: (advance, ink ys, ink xs, soft ys, soft xs)}; soft = ink and blended pixels, where ink is allowed."""
    font = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            ch, adv, rows = line.rstrip("\r\n").split("\t")
            font[ch] = glyph(int(adv), rows)
    return font


def glyph(adv, rows):
    cell = np.array([list(r) for r in rows.split("/")])
    return adv, *np.nonzero(cell == "#"), *np.nonzero(cell != ".")


def area_mask(shape, area):
    m = np.zeros(shape, bool)
    x, y, w, h = area
    m[y:y + h, x:x + w] = True
    return m


def lay_out(text, font, at, pitch, in_area):
    """-> (flat ink pixels, first index of each glyph in them, glyph sizes, soft pixels in the area), or why it can't
    be drawn there."""
    h, w = in_area.shape
    ink, soft = [], []
    for n, row in enumerate(text.replace("\\n", "\n").split("\n")):
        x, y = at[0], at[1] + n * pitch
        for ch in row:
            if ch not in font:
                return f"no glyph for {ch!r}"
            adv, iy, ix, sy, sx = font[ch]
            if not iy.size and sy.size:
                return f"glyph {ch!r} has only blended pixels: it can't be checked"
            if iy.size:
                if iy.max() + y >= h or ix.max() + x >= w:
                    return "runs off the screen"
                ink.append((iy + y) * w + ix + x)
                keep = (sy + y < h) & (sx + x < w)
                soft.append((sy[keep] + y) * w + sx[keep] + x)
            x += adv
    if not ink:
        return "no ink"
    flat, sizes = np.concatenate(ink), np.array([len(g) for g in ink])
    if not in_area.ravel()[flat].all():
        return "OVERFLOW: runs out of the text area or into a keep-off rect"
    soft = np.unique(np.concatenate(soft))
    return flat, np.r_[0, sizes.cumsum()[:-1]], sizes, soft[in_area.ravel()[soft]]


def compare(is_ink, in_area_ink, line):
    """-> 'ok', 'typing' or None. is_ink: the frame's flat ink mask; in_area_ink: how much of it is in the area."""
    flat, first, sizes, soft = line
    if is_ink[flat[:sizes[0]]].mean() < MIN_INK or is_ink[soft].sum() != in_area_ink:  # wrong start, or stray ink
        return None
    share = np.add.reduceat(is_ink[flat].astype(int), first) / sizes
    n = next((i for i, v in enumerate(share) if v < MIN_INK), None)
    # typing = a correct start of the line, with nothing drawn yet where the later glyphs go
    return "ok" if n is None else None if share[n + 1:].any() else "typing"


def near(a, colour, tol):
    return (np.abs(a.astype(int) - colour) <= tol).all(axis=2)


def shapes(frames, edge):
    """Frames grouped by where the window frame's colour is: [[name, ...]], most common first."""
    groups = {}
    for name, a in frames:
        groups.setdefault(near(a, edge, 0).tobytes(), []).append(name)
    return sorted(groups.values(), key=len, reverse=True)


def check(frames, lines, font, at, pitch, area, ink=(255, 255, 255), tol=40, keep_off=(), paper=None):
    """frames: [(name, HxWx3 array)]. -> [(name, state, id)], [problem]"""
    if not frames:
        return [], ["no frames"]
    in_area = area_mask(frames[0][1].shape[:2], area)
    for r in keep_off:
        in_area &= ~area_mask(in_area.shape, r)
    laid, out, problems = {}, [], []
    for id_, text in lines:
        got = lay_out(text, font, at, pitch, in_area)
        if isinstance(got, str):
            problems.append(f"{id_}: {got}")
            continue
        laid[id_] = got
    order = {id_: i for i, (id_, _) in enumerate(lines)}
    last, typed = -1, None
    for name, a in frames:
        is_ink = near(a, ink, tol).ravel()
        n = is_ink[in_area.ravel()].sum()
        stray = None if paper is None else np.flatnonzero(in_area.ravel() & ~is_ink & ~near(a, paper, 0).ravel())
        found = {}
        for id_ in laid if n else ():
            s = compare(is_ink, n, laid[id_])
            if s and (stray is None or np.isin(stray, laid[id_][3]).all()):  # a glyph's blended pixels are no stray art
                found.setdefault(s, []).append(id_)
        if typed and not typed[1] & {i for ids in found.values() for i in ids}:
            problems.append(f"{typed[0]}: CUT OFF: the line it starts is gone before it is complete")
        typed = (name, set(found["typing"])) if "typing" in found and "ok" not in found else None
        if not n and (stray is None or not stray.size):
            out.append((name, "blank", ""))
            continue
        state = "ok" if "ok" in found else "typing" if "typing" in found else "MISMATCH"
        ids = found.get(state, [])
        # the same words twice in a scene: take the next one in play order
        id_ = min(ids, key=lambda i: (order[i] < last, abs(order[i] - last)), default="")
        if state == "ok":
            last = order[id_]
        out.append((name, state, id_))
        if state == "MISMATCH":
            problems.append(f"{name}: MISMATCH: matches no line of this scene")
    if typed:
        problems.append(f"{typed[0]}: CUT OFF: the capture ends while the line is typing")
    shown = {i for _, s, i in out if s == "ok"}
    problems += [f"{i}: NOT SHOWN complete in this scene" for i in laid if i not in shown]
    return out, problems


def ints(n):
    def parse(s):
        v = tuple(int(x) for x in s.split(","))
        if len(v) != n:
            raise argparse.ArgumentTypeError(f"want {n} numbers, got {s!r}")
        return v
    return parse


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frames")
    ap.add_argument("lines")
    ap.add_argument("font")
    ap.add_argument("--at", type=ints(2), required=True)
    ap.add_argument("--pitch", type=int, required=True)
    ap.add_argument("--area", type=ints(4), required=True)
    ap.add_argument("--ink", type=ints(3), default=(255, 255, 255))
    ap.add_argument("--tol", type=int, default=40)
    ap.add_argument("--keep-off", type=ints(4), action="append", default=[])
    ap.add_argument("--paper", type=ints(3))
    ap.add_argument("--edge", type=ints(3))
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    frames = [(n, np.asarray(Image.open(os.path.join(a.frames, n)).convert("RGB")))
              for n in sorted(os.listdir(a.frames)) if re.fullmatch(r"f\d+\.png", n)]
    with open(a.lines, encoding="utf-8") as f:
        lines = [tuple(row.rstrip("\r\n").split("\t")[:2]) for row in f if row.strip() and not row.startswith("#")]
    out, problems = check(frames, lines, read_font(a.font), a.at, a.pitch, a.area, a.ink, a.tol, a.keep_off,
                          a.paper)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.writelines("\t".join(r) + "\n" for r in out)
    print("\n".join(problems))
    for names in shapes(frames, a.edge) if a.edge else ():
        print(f"window shape in {len(names)} frames, look at {names[0]}")
    states = [s for _, s, _ in out]
    print(f"{len(out)} frames: " + ", ".join(f"{states.count(s)} {s}" for s in ("ok", "typing", "blank", "MISMATCH"))
          + f"; {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
