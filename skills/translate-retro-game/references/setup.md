# Tool setup

Never download ROMs: the user supplies their own dump. Needs Python 3.10+ (run with `-X utf8`) and git.

**Emulators and tools: one release copy per project, in this repo.** Settings shared between projects (input maps, Lua permissions) and emulators in sibling repos broke past projects.
- `python -X utf8 $SKILL/scripts/fetch_emu.py <mesen|desmume|melonds|pcsx|pcsx2-headless|pcsx2|ppsspp|ppsspp-headless|asar|armips|flips|xdelta3|mkpsxiso|mkps2iso|gba-bios|psx-bios|ps2-bios>` from the repo root: picks the release for this OS/CPU, unpacks into `tools/<name>/` (gitignored) and writes `tools/<name>/SOURCE.txt` (version, URL) for the instructions file. `--dry-run` shows the pick; exit 1 names the manual download page. BIOS files come from retrobios, checked by SHA-1. `emu.py` searches this repo's `tools/**` only.
- Build an emulator from source only for a QA feature no release has (headless, a savestate or screenshot flag, a hook), and tell the user first: it needs a compiler toolchain.
- **Default settings must work for input and scripts** before any QA (emu.py writes the script side each run). Run `emu.py rom/<original> --out work/qa/selfcheck --selfcheck` once per new emulator: boot, a button changes the screen (Start at frame 900, then every confirm key up to 4,000), a Lua probe's log line lands. Then open the GUI from `tools/<emu>/` and check it takes keyboard input, so the user can play the build in the same instance; blank GUI controls → Settings → Input → reset to defaults. Commit the working settings file to `tools/emu-config/` so a fresh clone restores it.

## The dump

Put it in `rom/` (gitignored). Check its hash against No-Intro (cartridges) or Redump (discs); `setup_repo.py --rom rom/<file>` writes `rom.sha1`, which the build checks (a disc in several tracks: give the `.cue`, every track gets a line); put the hash in the README.

## Emulators (headless QA through `emu.py`)

| Platform | `fetch_emu.py` target → folder | Notes |
|---|---|---|
| SNES, GBA (also NES, GB, SMS, WonderSwan) | `mesen` → `tools/mesen/`: MesenCE QA fork (github.com/mtlgames/MesenCE, `agent-qa` branch, `QA-FORK.md`) | `tools/mesen/mesen-headless.exe` (fork releases from qa-3 on) runs every emu.py run: no .NET, window, audio or extra threads, ~40% less CPU and 11 MB instead of ~85 MB per run, same frames and states as `Mesen.exe --testRunner` (the fallback when it is missing). Upstream MesenCE also works, but under Lua holds ~52 bytes of RAM per ROM byte (1.1 GB for an 18 MB GBA ROM); the fork holds only what the game touches. **GBA needs `Firmware/gba_bios.bin`** (no built-in BIOS; games boot black): `fetch_emu.py gba-bios`. |
| NDS | `desmume` → `tools/desmume/`: DeSmuME QA fork (github.com/mtlgames/desmume, `agent-qa`, `QA-FORK.md`) | Adds `--headless`, `--ini`, `--lua`, path savestates, PNG shots, exec hooks under JIT; Lua DLLs included. `tools/desmume/desmume-headless.exe` (fork releases from qa-5 on) runs every emu.py run: no window, display, sound or GPU driver, and route runs draw only the frames they shoot or save; same frames and states as `DeSmuME.exe` (the fallback when it is missing), 3-6x faster in parallel, ~150 MB instead of ~275 MB per run. Stock DeSmuME still works through emu.py but needs a 64-bit `lua51.dll` beside the exe (rename `lua5.1.dll`) and opens a window. Before a release also `melonds` → `tools/melonds/` for `melon.py` (Windows, opens a window; no BIOS needed; `platform-nds.md` §Console-only freezes). |
| PS1 | `pcsx` → `tools/pcsx/`: PCSX-Redux QA fork on Windows x64 (github.com/mtlgames/pcsx-redux, `agent-qa`, `QA-FORK.md`), upstream's dev build on Linux | Runs with `-no-ui`. emu.py detects the fork (any upstream build still works, slower): `-headless` (no audio device, crash reporter or host gamepads, no speed limit; PNG shots written by the emulator; ~3x faster, ~50 MB instead of ~240 MB per emulator, same shots) and `--debugger` hooks under the dynarec (~8x faster than stock's interpreter). Its OpenBIOS is enough for a smoke test; for scene checks use a real BIOS: `fetch_emu.py psx-bios` (SCPH-5500, Japanese) → `tools/bios/`, picked up by emu.py; `--bios` or env `PSX_BIOS` override. |
| PS2 | `pcsx2-headless` → `tools/pcsx2-headless/`: PCSX2 QA fork (github.com/mtlgames/pcsx2, `agent-qa`, `QA-FORK.md`); `pcsx2` → `tools/pcsx2/` for the Qt debugger and to set the player's controls | Qt-free, windowless (`Surfaceless`), no audio (`--play` from qa-2: window and sound for `humanqa.py`), Software GS, unlimited speed, embedded Lua 5.4 with EE/IOP exec and read/write hooks under the dynarec, path `.p2s` states (compatible with standalone PCSX2), isolated 8 MB `memcard1.ps2`. Needs a real PS2 BIOS: `fetch_emu.py ps2-bios` (Japan v2.30) → `tools/bios/`, picked up by emu.py; `--bios` or env `PS2_BIOS` override. |
| PSP | `ppsspp-headless` (QA fork, github.com/mtlgames/ppsspp) → one shared install in `%LOCALAPPDATA%\translate-retro-game\ppsspp-headless\` (one firewall prompt); `ppsspp` (1.17+) → `tools/ppsspp/` for playing and the EBOOT dump | No BIOS. emu.py drives the headless exe over its WebSocket debugger. Image work (`typeset.py`, `gim.py` PNG export) wants Pillow (+ numpy for `inpaint`). |

The user may playtest in another emulator (bsnes, melonDS, DuckStation...): ask which, and test the release there too if it behaves differently.

## Assemblers and ROM tools

- `fetch_emu.py asar|armips|flips|xdelta3|mkpsxiso|mkps2iso` (Windows; flips, mkpsxiso and mkps2iso also Linux x64). asar: SNES. armips: GBA, NDS, PS1, PS2 (`.ps2`). mkpsxiso/dumpsxiso: PS1 & PS2 CD disc unpack + rebuild. mkps2iso/dumps2iso: PS2 DVD (ISO9660 + UDF 1.02) unpack + rebuild.
- `pip install capstone` (`disasm.py`, GBA/NDS/PS1), `ndspy` (NDS: NitroFS, NARC, LZ10; it has no LZ11, so write that codec yourself), `keystone-engine` (GBA/NDS alternative to armips).
- Voiced FMV and songs (`fmv_asr.py`; runs without an NVIDIA card, slowly): `pip install faster-whisper fireredvad==0.0.2 torch --extra-index-url https://download.pytorch.org/whl/cpu`.
- By hand: WLA-DX (github.com/vhelin/wla-dx, disassembly-based SNES builds), jPSXdec (github.com/m35/jpsxdec, PS1 STR/XA; Java), ffmpeg (subtitles, video).
- Patches: BPS with the included `bps.py` (SNES, GBA ≤16 MiB); xdelta3 for discs, NDS and >16 MiB; Flips for IPS.

## Done when

`emu.py ... --selfcheck` exits 0 on the **original** dump, the GUI in `tools/<emu>/` takes keyboard input, and `python -X utf8 $SKILL/scripts/doctor.py . --smoke "<smoke cmd>"` passes. That proves the emulator, input, Lua and paths before any edits exist.
