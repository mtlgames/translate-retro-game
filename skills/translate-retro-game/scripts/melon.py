"""NDS release gate: play a route from a cold boot in melonDS, which stops on a bad memory access like the console does.

    python -X utf8 melon.py BUILT.nds --route tools/routes/opening.txt [--mash 60] [--tail 3600] [--out work/melonds]

The route is emu.py's (buttons and t<x>,<y> touches): from power-on, no save, into the first dialogue. After it, A is
pressed every --mash frames for --tail frames, to page through that dialogue. Windows only; needs `fetch_emu.py melonds`
(tools/melonds/, else env MELONDS). JIT off, new game, idle priority, one emulator slot; needs no focus.

Exit 1: melonDS logged an ARM9 abort, or the last 6 shots (60 frames apart) are the same picture. Play ORIGINAL the same
way: if that fails too, the route or the game itself is the cause. 2: it could not run, or it ran clean and nobody has
looked yet: open OUT/look.png, and only if it shows dialogue run the same command with --confirm. A route that stopped
at a name entry runs clean too, and proves nothing. 0: confirmed for this build and route (OUT/passed.txt; not replayed).
melonDS loads slower than DeSmuME: a route made there may need longer waits; OUT/f*.png show where it slipped.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import emu
import sheet

# button: (Windows virtual key, Qt key, melonDS config name)
KEYS = {"a": (0x41, 65, "A"), "b": (0x42, 66, "B"), "x": (0x58, 88, "X"), "y": (0x59, 89, "Y"), "l": (0x4C, 76, "L"),
        "r": (0x52, 82, "R"), "select": (0x53, 83, "Select"), "start": (0x0D, 16777220, "Start"),
        "left": (0x25, 16777234, "Left"), "up": (0x26, 16777235, "Up"), "right": (0x27, 16777236, "Right"),
        "down": (0x28, 16777237, "Down")}
FPS, EVERY, STILL = 120, 60, 6
W, H = 256, 384
LOOK = "look at {}: if it shows dialogue, run this again with --confirm"
# SDL's gamepad scan hung melonDS before its window opened (a device that didn't answer); a run takes no pad input anyway
NO_PADS = dict.fromkeys(("SDL_DIRECTINPUT_ENABLED", "SDL_XINPUT_ENABLED", "SDL_JOYSTICK_HIDAPI", "SDL_JOYSTICK_RAWINPUT"), "0")
CONFIG = """LimitFPS = true
TargetFPS = {fps}.0
AudioSync = false
PauseLostFocus = false
[Emu]
ConsoleType = 0
DirectBoot = true
ExternalBIOSEnable = false
[JIT]
Enable = false
[Screen]
UseGL = false
[3D]
Renderer = 0
[Instance0]
# melonDS dies on saving its settings when this table holds no value of its own
EnableCheats = false
[Instance0.Audio]
Volume = 0
[Instance0.Keyboard]
{keys}
[Instance0.Window0]
Enabled = true
ShowOSD = false
"""


class Window:
    """melonDS's main window: posted keys and touches, screenshots without focus, the speed in its title."""

    def __init__(self, proc):
        import ctypes
        from ctypes import wintypes as w
        self.c, self.w = ctypes, w
        self.user, self.gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        h, i, p = ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p
        for lib, name, res, args in (
                (self.user, "GetDC", h, [h]), (self.user, "ReleaseDC", i, [h, h]), (self.user, "PrintWindow", i, [h, h, w.UINT]),
                (self.user, "GetClientRect", i, [h, p]), (self.user, "GetWindowTextW", i, [h, w.LPWSTR, i]),
                (self.user, "PostMessageW", i, [h, w.UINT, w.WPARAM, w.LPARAM]), (self.user, "IsWindowVisible", i, [h]),
                (self.user, "GetWindowThreadProcessId", w.DWORD, [h, p]),
                (self.gdi, "CreateCompatibleDC", h, [h]), (self.gdi, "CreateCompatibleBitmap", h, [h, i, i]),
                (self.gdi, "SelectObject", h, [h, h]), (self.gdi, "DeleteObject", i, [h]), (self.gdi, "DeleteDC", i, [h]),
                (self.gdi, "GetDIBits", i, [h, h, w.UINT, w.UINT, p, p, w.UINT])):
            f = getattr(lib, name)
            f.restype, f.argtypes = res, args
        self.user.SetProcessDPIAware()      # else shots are cropped and touches miss at 125 % display scaling
        self.hwnd, end = None, time.time() + 300        # at idle priority on a full machine 60 s was too short
        while not self.hwnd and time.time() < end and proc.poll() is None:
            time.sleep(0.3)
            self.hwnd = self.find(proc.pid)

    def find(self, pid):
        found = []

        @self.c.WINFUNCTYPE(self.w.BOOL, self.c.c_void_p, self.w.LPARAM)
        def each(hwnd, _):
            owner = self.w.DWORD()
            self.user.GetWindowThreadProcessId(hwnd, self.c.byref(owner))
            if owner.value == pid and self.user.IsWindowVisible(hwnd) and self.size(hwnd)[1] >= H:
                found.append(hwnd)
            return True
        self.user.EnumWindows(each, 0)
        return found[0] if found else None

    def size(self, hwnd):
        r = self.w.RECT()
        self.user.GetClientRect(hwnd, self.c.byref(r))
        return r.right, r.bottom

    def fps(self):
        title = self.c.create_unicode_buffer(100)
        self.user.GetWindowTextW(self.hwnd, title, 100)
        m = re.match(r"\[(\d+)/", title.value)
        return int(m[1]) if m and int(m[1]) else FPS

    def press(self, spec, down):
        for button in spec.split("+") if spec != "-" else ():
            if button[0] == "t" and "," in button:
                x, y = map(int, button[1:].split(","))
                wide, high = self.size(self.hwnd)       # the window is as wide as the screens; the lower one is touched
                at = int(high - (H // 2 - y) * wide / W) << 16 | int(x * wide / W)
                self.user.PostMessageW(self.hwnd, 0x201 if down else 0x202, int(down), at)
            else:
                self.user.PostMessageW(self.hwnd, 0x100 if down else 0x101, KEYS[button][0], 1 if down else 0xC0000001)

    def shot(self):
        """(w, h, 3, rows) as sheet.py's images, the menu bar cut off."""
        wide, high = self.size(self.hwnd)
        dc = self.user.GetDC(self.hwnd)
        mem, bmp = self.gdi.CreateCompatibleDC(dc), self.gdi.CreateCompatibleBitmap(dc, wide, high)
        old = self.gdi.SelectObject(mem, bmp)
        self.user.PrintWindow(self.hwnd, mem, 3)      # client area, also when covered
        self.gdi.SelectObject(mem, old)
        head = (self.c.c_uint32 * 10)(40, wide, 2**32 - high, 32 << 16 | 1)
        data = self.c.create_string_buffer(wide * high * 4)
        self.gdi.GetDIBits(mem, bmp, 0, high, data, head, 0)
        self.gdi.DeleteObject(bmp), self.gdi.DeleteDC(mem), self.user.ReleaseDC(self.hwnd, dc)
        rgb = bytearray(wide * high * 3)
        for k in range(3):
            rgb[k::3] = data.raw[2 - k::4]
        tall = min(high, H * wide // W)
        return wide, tall, 3, [bytes(rgb[y * wide * 3:(y + 1) * wide * 3]) for y in range(high - tall, high)]

    def close(self):
        self.user.PostMessageW(self.hwnd, 0x10, 0, 0)


def play(win, proc, steps, out):
    """Frames are counted from the speed in the title, so a busy machine doesn't outrun the route. The shots' rows."""
    frame, due, shots = 0.0, EVERY, []
    for n, spec in steps:
        end, held = frame + n, time.time() + (0.1 if spec != "-" else 0)     # shorter presses were lost in a stutter
        win.press(spec, True)
        while frame < end or time.time() < held:
            began = time.time()
            time.sleep(min(0.05, max(0.015, (end - frame) / FPS)))
            frame += (time.time() - began) * win.fps()
            if frame >= due:
                due += EVERY
                img = win.shot()
                shots.append(img[3])
                sheet.write_png(str(out / f"f{int(frame):06d}.png"), img[0], img[1], img[3])
            if proc.poll() is not None:
                sys.exit(f"melon.py: melonDS ended with {proc.returncode} at frame {int(frame)}")
        win.press(spec, False)
    return shots


def verdict(log, shots):
    """What stopped the game, or None."""
    abort = re.search(r"ARM9: (?:data|prefetch) abort \(\w+\)", log)
    if abort:
        return f"{abort[0]}: a console stops there"
    if len(shots) < STILL:
        return f"only {len(shots)} shots: the route is too short"
    if all(s == shots[-1] for s in shots[-STILL:]):
        return f"the last {STILL} shots are the same picture, no abort logged: a hang, or a screen the route doesn't get past"
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", type=Path)
    ap.add_argument("--route", required=True)
    ap.add_argument("--mash", type=int, default=60)
    ap.add_argument("--tail", type=int, default=3600)
    ap.add_argument("--out", type=Path, default=Path("work/melonds"))
    ap.add_argument("--confirm", action="store_true", help="OUT/look.png (12 shots of its last minute) was looked at and shows dialogue")
    a = ap.parse_args(argv)
    steps = emu.read_route(a.route) + [[6, "a"], [max(1, a.mash - 6), "-"]] * (a.tail // a.mash)
    odd = {b for _, spec in steps for b in spec.split("+")} - {"-", *KEYS}
    if any(not re.fullmatch(r"t\d+,\d+", b) for b in odd):
        sys.exit(f"melon.py: unknown buttons in {a.route}: {' '.join(sorted(odd))}")
    out = a.out.resolve()
    passed, clean = out / "passed.txt", out / "clean.txt"
    stamp = hashlib.sha1(a.rom.read_bytes() + repr(steps).encode()).hexdigest()
    if passed.is_file() and passed.read_text(encoding="utf-8") == stamp:
        print(f"melon.py: {a.rom.name} passed on this route ({passed})")
        return 0
    if clean.is_file() and clean.read_text(encoding="utf-8") == stamp:
        if a.confirm:
            clean.replace(passed)
            print(f"melon.py: ok, {a.rom.name} plays into the first dialogue")
            return 0
        print(f"melon.py: ran clean before; {LOOK.format(out / 'look.png')}")
        return 2
    if a.confirm:
        print("melon.py: nothing to confirm: no clean run of this build on this route yet")
        return 2
    clean.unlink(missing_ok=True)
    if os.name != "nt":
        print("melon.py: Windows only: play the opening by hand in melonDS with the JIT off")
        return 2
    exe = emu.find_emu("melonds")
    run = out / "run"
    shutil.rmtree(run, ignore_errors=True)
    run.mkdir(parents=True)
    for old in out.glob("f*.png"):
        old.unlink()
    shutil.copy2(exe, run / "melonDS.exe")            # portable: settings beside the exe, never the user's own
    shutil.copyfile(a.rom, run / "game.nds")
    (run / "melonDS.toml").write_text(CONFIG.format(
        fps=FPS, keys="\n".join(f"{name} = {qt}" for _, qt, name in KEYS.values())), encoding="utf-8")
    slot, began = emu.emu_slot(), time.time()
    try:
        log = emu.CappedLog(out / "log.txt")
        proc = subprocess.Popen([run / "melonDS.exe", "-b", "always", run / "game.nds"], cwd=run, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=emu.LOW_PRIORITY,
                                env=os.environ | NO_PADS)
        emu.kill_with_us(proc.pid)
        log.copy(proc.stdout)
        print(f"melonDS pid {proc.pid}", flush=True)
        try:
            win = Window(proc)
            if not win.hwnd:
                print(f"melon.py: melonDS opened no window (exit {proc.poll()}), see {out / 'log.txt'}")
                return 2
            shots = play(win, proc, steps, out)
            win.close()                               # a kill loses the end of its log, the abort line included
            proc.wait(20)
        except subprocess.TimeoutExpired:
            pass
        finally:
            proc.kill()
            proc.wait()
            log.close()
    finally:
        slot.close()
        shutil.rmtree(run, ignore_errors=True)
    saved = [sheet.read_png(str(p)) for p in sorted(out.glob("f*.png"))[::-5][:12]]  # the last shot alone was often a fade
    if saved:
        sheet.sheet(saved[::-1], 6, str(out / "look.png"))
    why = verdict((out / "log.txt").read_text(encoding="utf-8", errors="replace"), shots)
    print(f"melon.py: {'FAIL, ' + why if why else 'ran clean'}: {a.rom.name}, {sum(n for n, _ in steps)} frames in "
          f"{time.time() - began:.0f} s; {'see ' + str(out) if why else LOOK.format(out / 'look.png')}")
    if why:
        return 1
    clean.write_text(stamp, encoding="utf-8")
    return 2


if __name__ == "__main__":
    sys.exit(main())
