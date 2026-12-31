"""Download an emulator or tool release that matches this machine's OS and CPU into the repo's own tools/<name>/.

    python fetch_emu.py mesen|desmume|pcsx|ppsspp|ppsspp-headless|gba-bios|psx-bios [--dest tools] [--force] [--dry-run] [--os windows|linux|macos] [--arch x64|arm64] [--version V]
    python fetch_emu.py asar|armips|flips|xdelta3|mkpsxiso [...]

--version pins a build: a GitHub release tag (v0.11.0), or for pcsx on Linux the nightly number (32338) that SOURCE.txt
and the instructions file record; distrib.app keeps about the last 100 nightlies. Without it, the newest build.
After unpacking it writes tools/<name>/SOURCE.txt (name, release version, download URL) for the instructions file.
asar, armips and xdelta3 publish Windows builds only; flips and mkpsxiso also Linux x64.

gba-bios / psx-bios fetch a console BIOS (github.com/Abdess/retrobios) to tools/mesen/Firmware/gba_bios.bin
and tools/bios/scph5500.bin (Japanese PS1), checked against the known SHA-1 of the dump.
Stdlib only. Asset names come from each project's release page (GitHub API; set GITHUB_TOKEN if rate-limited).
Windows on ARM falls back to the x64 build (Windows emulates it) except where an ARM64 build exists.
Exit 1 when no build exists for the OS/CPU or the archive can't be unpacked here, with the page to download from by hand.
"""
import argparse, hashlib, json, os, platform, re, shutil, ssl, subprocess, sys, tempfile, urllib.error, urllib.request, zipfile

import nostdin

GH = "https://api.github.com/repos/%s/releases/latest"
DISTRIB = "https://distrib.app"
# name -> (github repo, {(os, arch): asset regex | (other repo | None, asset regex | distrib.app channel)}, manual page)
TARGETS = {
    # QA fork: debugger RAM follows what the game touches, not ROM size (upstream: ~52 B per ROM byte under Lua).
    # It ships no macOS build (CI signing needs upstream's secrets): macOS takes upstream's.
    "mesen": ("mtlgames/MesenCE", {
        ("windows", "x64"): r"_Windows\.zip$", ("windows", "arm64"): r"_Windows\.zip$",
        ("linux", "x64"): r"_Linux_x64\.zip$", ("linux", "arm64"): r"_Linux_ARM64\.zip$",
        ("macos", "x64"): ("nesdev-org/MesenCE", r"_macOS_x64_Intel\.zip$"),
        ("macos", "arm64"): ("nesdev-org/MesenCE", r"_macOS_ARM64_AppleSilicon\.zip$")},
     "github.com/mtlgames/MesenCE/releases (QA fork, `agent-qa`, QA-FORK.md; upstream github.com/nesdev-org/MesenCE)"),
    "desmume": ("mtlgames/desmume", {("windows", "x64"): r"-win64\.zip$", ("windows", "arm64"): r"-win64\.zip$"},
                "github.com/mtlgames/desmume/releases (the QA fork is Windows x64 only; elsewhere build `agent-qa`, see QA-FORK.md)"),
    # QA fork on Windows (-headless, PNG shots, hooks under the dynarec); Linux takes upstream's nightly
    "pcsx": ("mtlgames/pcsx-redux", {("windows", "x64"): r"-win64\.zip$", ("windows", "arm64"): r"-win64\.zip$",
                                     ("linux", "x64"): (None, "dev-linux-x64")},
             "github.com/mtlgames/pcsx-redux/releases (QA fork, `agent-qa`, QA-FORK.md; upstream "
             "github.com/grumpycoders/pcsx-redux, no macOS or ARM build)"),
    "pcsx2-headless": ("mtlgames/pcsx2", {("windows", "x64"): r"-win64\.zip$", ("windows", "arm64"): r"-win64\.zip$"},
                       "github.com/mtlgames/pcsx2/releases (QA fork, `agent-qa`, QA-FORK.md)"),
    "pcsx2": ("PCSX2/pcsx2", {
        ("windows", "x64"): r"-windows-x64-Qt\.7z$", ("windows", "arm64"): r"-windows-x64-Qt\.7z$",
        ("linux", "x64"): r"-linux-appimage-x64-Qt\.AppImage$"},
              "github.com/PCSX2/pcsx2/releases"),
    "ppsspp": ("hrydgard/ppsspp", {
        ("windows", "x64"): r"-Windows-x64\.zip$", ("windows", "arm64"): r"-Windows-ARM64\.zip$",
        ("linux", "x64"): r"-anylinux-x86_64\.AppImage$", ("linux", "arm64"): r"-anylinux-aarch64\.AppImage$",
        ("macos", "x64"): r"PPSSPPSDL-macOS-.*\.zip$", ("macos", "arm64"): r"PPSSPPSDL-macOS-.*\.zip$"},
     "ppsspp.org/downloads.html"),
    # what melon.py drives (Windows); elsewhere for playing the opening by hand
    "melonds": ("melonDS-emu/melonDS", {
        ("windows", "x64"): r"-windows-x86_64\.zip$", ("windows", "arm64"): r"-windows-x86_64\.zip$",
        ("linux", "x64"): r"-appimage-x86_64\.zip$", ("linux", "arm64"): r"-appimage-aarch64\.zip$",
        ("macos", "x64"): r"-macOS-universal\.zip$", ("macos", "arm64"): r"-macOS-universal\.zip$"},
                "github.com/melonDS-emu/melonDS/releases"),
    # what psp.py drives (no window, states by path, stepping by emulated time); one install per machine, see psp.SHARED
    "ppsspp-headless": ("mtlgames/ppsspp", {("windows", "x64"): r"-win64\.zip$", ("windows", "arm64"): r"-win64\.zip$"},
                        "github.com/mtlgames/ppsspp/releases (the QA fork is Windows x64 only; elsewhere build `agent-qa`, see QA-FORK.md)"),
    # assemblers and patchers (setup.md); Windows on ARM runs the x86/x64 builds
    "asar": ("RPGHacker/asar", {("windows", "x64"): r"^asar\d+\.zip$", ("windows", "arm64"): r"^asar\d+\.zip$"},
             "github.com/RPGHacker/asar/releases (Windows build only; elsewhere build from source)"),
    "armips": ("Kingcom/armips", {("windows", "x64"): r"-windows-x86\.7z$", ("windows", "arm64"): r"-windows-x86\.7z$"},
               "github.com/Kingcom/armips/releases (Windows build only; elsewhere build from source)"),
    "flips": ("Alcaro/Flips", {("windows", "x64"): r"flips-windows\.zip$", ("windows", "arm64"): r"flips-windows\.zip$",
                               ("linux", "x64"): r"flips-linux\.zip$"}, "github.com/Alcaro/Flips/releases"),
    "xdelta3": ("jmacd/xdelta-gpl", {("windows", "x64"): r"-x86_64\.exe\.zip$", ("windows", "arm64"): r"-x86_64\.exe\.zip$"},
                "github.com/jmacd/xdelta-gpl/releases (Windows build only; Linux/macOS: the package manager's xdelta3)"),
    "mkpsxiso": ("Lameguy64/mkpsxiso", {("windows", "x64"): r"-win64\.zip$", ("windows", "arm64"): r"-win64\.zip$",
                                        ("linux", "x64"): r"-Linux\.zip$"}, "github.com/Lameguy64/mkpsxiso/releases"),
    "mkps2iso": ("N4gtan/mkps2iso", {("windows", "x64"): r"-win64\.zip$", ("windows", "arm64"): r"-win64\.zip$",
                                     ("linux", "x64"): r"-Linux\.zip$"}, "github.com/N4gtan/mkps2iso/releases"),
}


RETROBIOS = "https://raw.githubusercontent.com/Abdess/retrobios/main/bios/"
# name -> (path in retrobios, destination under --dest, sha1)
BIOS = {"gba-bios": ("Nintendo/Game%20Boy%20Advance/GBA_bios.rom", "mesen/Firmware/gba_bios.bin",
                     "300c20df6731a33952ded8c436f7f186d25d3492"),
        "psx-bios": ("Sony/PlayStation/scph5500.bin", "bios/scph5500.bin", "b05def971d8ec59f346f2d9ac21fb742e3eb6917"),
        "ps2-bios": ("Sony/PlayStation%202/ps2-0230j-20080220.bin", "bios/ps2-0230j-20080220.bin",
                     "fbd54bfc020af34008b317dcb80b812dd29b3759")}


def fetch_bios(name, dest_root, force):
    src, rel, sha1 = BIOS[name]
    dest = os.path.join(dest_root, rel)
    if os.path.exists(dest) and not force:
        sys.exit(f"{dest} exists: pass --force to replace it")
    data = get(RETROBIOS + src)
    got = hashlib.sha1(data).hexdigest()
    if got != sha1:
        sys.exit(f"{name}: downloaded SHA-1 {got} is not the expected {sha1}; not saved")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(data)
    print(f"{name}: saved {os.path.abspath(dest)} (SHA-1 verified)")


def host():
    os_ = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(platform.system(), platform.system().lower())
    m = platform.machine().lower()
    return os_, "arm64" if m in ("arm64", "aarch64") else "x64" if m in ("amd64", "x86_64", "x64") else m


def get(url, as_json=False):
    req = urllib.request.Request(url, headers={"User-Agent": "translate-retro-game"})
    if os.environ.get("GITHUB_TOKEN") and "github.com" in url:
        req.add_header("Authorization", "Bearer " + os.environ["GITHUB_TOKEN"])
    try:
        import certifi
    except ImportError:
        cafile = None
    else:
        cafile = certifi.where()
    context = ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or cafile)
    try:
        with urllib.request.urlopen(req, timeout=60, context=context) as r:
            return json.load(r) if as_json else r.read()
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLCertVerificationError):
            sys.exit("TLS certificate verification failed: install certifi or set SSL_CERT_FILE to a trusted CA bundle")
        raise


def pcsx_build(base, want):
    """Build id whose version starts with WANT (a nightly number): ids and versions rise together, so bisect."""
    ids = sorted(b["id"] for b in get(base + "/manifest.json", True)["builds"])
    num = lambda i: int(get(f"{base}/manifest-{i}.json", True)["manifest"]["version"].split(".")[0])
    lo, hi, w = 0, len(ids) - 1, int(want.split(".")[0])
    while lo <= hi:
        mid = (lo + hi) // 2
        n = num(ids[mid])
        if n == w:
            return ids[mid]
        lo, hi = (mid + 1, hi) if n < w else (lo, mid - 1)
    sys.exit(f"pcsx nightly {want} is not on distrib.app any more (it keeps ~100): use a kept zip, or the newest "
             "build and update the instructions file after --selfcheck and a smoke run")


def pick(name, os_, arch, version=None):
    repo, table, page = TARGETS[name]
    key = (os_, arch)
    if key not in table:
        sys.exit(f"no {name} build for {os_}/{arch}: download by hand from {page}")
    pattern = table[key]
    if isinstance(pattern, tuple):  # (other repo, regex): this OS/CPU comes from elsewhere
        repo, pattern = pattern
    if repo is None:  # upstream PCSX-Redux: distrib.app channel -> newest build's zip
        base = f"{DISTRIB}/storage/manifests/pcsx-redux/{pattern}"
        bid = pcsx_build(base, version) if version else get(base + "/manifest.json", True)["builds"][0]["id"]
        path = get(f"{base}/manifest-{bid}.json", True)["path"]
        return os.path.basename(path), DISTRIB + path, f"build {bid}"
    try:
        rel = get(GH.replace("latest", "tags/" + version) % repo if version else GH % repo, True)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        sys.exit(f"{name}: {repo} has no release {version or 'yet'}: see {page}")
    hits = [a for a in rel["assets"] if re.search(pattern, a["name"])]
    if not hits:
        sys.exit(f"{name} {rel['tag_name']} has no asset matching {pattern} for {os_}/{arch}: see {page}")
    return hits[0]["name"], hits[0]["browser_download_url"], rel["tag_name"]


def empty_exes(dest):
    """himiko-den: a failed 7z unpack left a 0-byte armips.exe that broke only at build time."""
    return [os.path.join(r, f) for r, _, fs in os.walk(dest) for f in fs
            if f.lower().endswith((".exe", ".dll")) and os.path.getsize(os.path.join(r, f)) == 0]


def unpack(archive, name, dest):
    low = name.lower()
    if low.endswith(".zip"):
        zipfile.ZipFile(archive).extractall(dest)
    elif low.endswith(".7z"):  # no stdlib reader: 7-Zip, or bsdtar (Windows 10+ tar.exe, macOS tar) which reads 7z
        for cmd in (["7z", "x", "-y", "-o" + dest, archive], ["7za", "x", "-y", "-o" + dest, archive], ["tar", "-xf", archive, "-C", dest]):
            if shutil.which(cmd[0]) and subprocess.run(cmd, capture_output=True).returncode == 0 and not empty_exes(dest):
                return
        sys.exit(f"can't unpack {name}: install 7-Zip (7z on PATH) and rerun")
    elif low.endswith(".appimage"):
        shutil.copy(archive, os.path.join(dest, name))
        os.chmod(os.path.join(dest, name), 0o755)
    else:
        sys.exit(f"don't know how to unpack {name}")


def install(new, dest):
    """Copy new over dest, or change nothing: a running emulator locks some of its files, and half an update doesn't start."""
    for folder, _, files in os.walk(new):
        for f in files:
            old = os.path.join(dest, os.path.relpath(folder, new), f)
            if os.path.exists(old):
                try:
                    open(old, "r+b").close()
                except OSError as e:
                    sys.exit(f"can't replace {os.path.normpath(old)} ({e.strerror}): nothing was changed. Wait until no "
                             f"emulator runs from {dest}, then rerun")
    shutil.copytree(new, dest, dirs_exist_ok=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("emulator", choices=[*TARGETS, *BIOS], help="emulator, BIOS or tool")
    ap.add_argument("--dest", default="tools", help="parent folder; the emulator goes in <dest>/<name>/")
    ap.add_argument("--force", action="store_true", help="unpack over a non-empty folder")
    ap.add_argument("--dry-run", action="store_true", help="print the chosen asset and stop")
    ap.add_argument("--os", dest="os_", choices=["windows", "linux", "macos"])
    ap.add_argument("--arch", choices=["x64", "arm64"])
    ap.add_argument("--version", help="pin a build: release tag, or pcsx nightly number on Linux (default: newest)")
    a = ap.parse_args()
    if a.emulator in BIOS:
        return fetch_bios(a.emulator, a.dest, a.force)
    h_os, h_arch = host()
    os_, arch = a.os_ or h_os, a.arch or h_arch
    name, url, version = pick(a.emulator, os_, arch, a.version)
    print(f"{a.emulator} {version}: {os_}/{arch} -> {name}\n  {url}")
    if a.dry_run:
        return
    dest = os.path.join(a.dest, a.emulator)
    if a.emulator == "ppsspp-headless" and a.dest == "tools":  # shared by every repo: one firewall prompt, not one per repo
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from psp import SHARED as dest
    if os.path.isdir(dest) and os.listdir(dest) and not a.force:
        sys.exit(f"{dest} is not empty: pass --force to unpack over it (settings and saves there are kept)")
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, name)
        with open(archive, "wb") as f:
            f.write(get(url))
        new = os.path.join(tmp, "new")
        os.makedirs(new)
        unpack(archive, name, new)
        install(new, dest)
    with open(os.path.join(dest, "SOURCE.txt"), "w", encoding="utf-8") as f:
        f.write(f"{a.emulator} {version}\n{url}\n")
    print(f"unpacked to {os.path.abspath(dest)} (version and URL in SOURCE.txt)")


if __name__ == "__main__":
    main()
