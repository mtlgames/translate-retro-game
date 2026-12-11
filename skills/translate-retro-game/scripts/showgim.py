"""Stack GIMs (or their gfx/ replacements) into one PNG for reading/checking.
usage: showgim.py OUT.png ID [ID ...] [--zoom 2] [--cols 1] [--new]
ID = a .gim's path under work/gim without the extension (gim.py scan writes <NNN>_<HEXoff>); a glob is allowed (e.g. '003_*'); --new shows gfx/<ID>.png when it exists
(original left, replacement right). Fill work/gim first with gim.py scan."""
import argparse, sys, os, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import gim
from PIL import Image, ImageDraw

def load(id_):
    d = open(f'work/gim/{id_}.gim', 'rb').read(); im = gim.parse(d)[0]; w, h, rows = gim.to_rgba(d, im)
    return Image.frombytes('RGBA', (w, h), b''.join(rows))

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out'); ap.add_argument('ids', nargs='+', metavar='ID')
    ap.add_argument('--zoom', type=int, default=2); ap.add_argument('--cols', type=int, default=1)
    ap.add_argument('--new', action='store_true')
    a = ap.parse_args(); out, zoom, cols, new = a.out, a.zoom, a.cols, a.new
    if not glob.glob('work/gim/**/*.gim', recursive=True):
        sys.exit(f'work/gim/ is missing or has no .gim files (cwd {os.getcwd()}): '
                 'run gim.py scan <unpacked files> --out work/gim from the repo root first')
    ids = []
    for x in a.ids: ids += sorted(os.path.relpath(p, 'work/gim').replace('\\', '/')[:-4] for p in glob.glob(f'work/gim/{x}.gim'))
    if not ids: sys.exit(f'no work/gim/<ID>.gim matches {" ".join(a.ids)}')
    cells = []
    for i in ids:
        parts = [load(i)]
        if new and os.path.exists(f'gfx/{i}.png'): parts.append(Image.open(f'gfx/{i}.png').convert('RGBA'))
        w = sum(p.width for p in parts) + 6 * (len(parts) - 1); h = max(p.height for p in parts)
        c = Image.new('RGBA', (w, h), (70, 70, 110, 255)); x = 0
        for p in parts:
            bg = Image.new('RGBA', p.size, (70, 70, 110, 255)); bg.alpha_composite(p); c.paste(bg, (x, 0)); x += p.width + 6
        cells.append((i, c.resize((c.width * zoom, c.height * zoom), Image.NEAREST)))
    cw = max(c.width for _, c in cells) + 8; rh = max(c.height for _, c in cells) + 14
    rows = (len(cells) + cols - 1) // cols
    sheet = Image.new('RGB', (cw * cols, rh * rows), (20, 20, 20)); dr = ImageDraw.Draw(sheet)
    for k, (i, c) in enumerate(cells):
        x, y = (k % cols) * cw, (k // cols) * rh; dr.text((x + 2, y), i, fill=(255, 255, 0)); sheet.paste(c.convert('RGB'), (x + 4, y + 14))
    sheet.save(out); print(len(cells), 'images ->', out)

if __name__ == '__main__':
    main()
