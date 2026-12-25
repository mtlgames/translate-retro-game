# PS2 Translation & Headless Agent QA Research

Research conducted on 2026-12-25 against primary sources (emulator source code, official releases, and live tests on `H:\translation\inbox\ps2\Black-Matrix II\Black-Matrix II (Japan).bin/.cue`, `SLPS-20187`) to determine how to add PlayStation 2 support to `translate-retro-game`.

## Executive Summary

**Implemented solution: PCSX2 QA fork (`pcsx2-headless`, branch `agent-qa` in `C:\Users\Nathan\Projects\pcsx2`), matching `mtlgames`'s existing QA forks (`MesenCE`, `desmume`, `pcsx-redux`, `ppsspp`).**

Using `PCSX2/pcsx2-windows-dependencies`'s prebuilt `172 MB` Windows dependency bundle avoided building Qt/FFmpeg from source: the Qt-free `pcsx2-headless.exe` (`9.9 MB`) compiled in ~3 minutes on Visual Studio 2026 (`v145` + Ninja) with only ~70 lines of surgical core diff (`Breakpoints.{h,cpp}`, `iR5900.cpp`, `iR3000A.cpp`, `GS.{h,cpp}`) and embedded Lua 5.4.7.

**Live results on `Black-Matrix II (Japan).cue` (`SLPS-20187`):**
- **True headless:** `WindowInfo::Type::Surfaceless`, no Qt, no window, `nullout` audio, Software GS renderer, unlimited speed, `.cue` auto-resolution.
- **Speed & parallelism:** Cold boot 900 frames + 4 PNG shots + `5.46 MB` `.p2s` savestate in **`7.77 s` (`115.8 fps`)**; **4 parallel instances simultaneously** (900 frames each) in **`13.08 s` wall time**, exit `[0, 0, 0, 0]`.
- **Standard `.p2s` savestates & `.ps2` memory cards:** Cross-process `.p2s` reload + 120 frames in **`3.06 s`** (`5.46 MB`, directly loadable in standalone PCSX2); isolated 8 MB `memcard1.ps2` per run.
- **Full Lua 5.4 + JIT debugger hooks:** Verified `pcsx2.on_exec(0x00100008)` and `pcsx2.on_write(0x00100000..0x0010000F)` firing under the EE dynarec with exact `(addr, size, pc)` and live register read/write, plus 32 MB EE RAM dump, 2 MB IOP RAM dump, and 4 MB GS VRAM dump.

*(Alternative evaluated: `pcsx2_libretro` / LRPS2 via Python `ctypes` also worked headless at ~147 fps / 326 MB RSS with zero fork, documented below, but lacks JIT breakpoints, CPU registers, GS VRAM dumps, and `.p2s` savestate parity with standalone PCSX2.)*

---

## 1. Emulator Evaluation (Primary Sources + Live Benchmarks)

### Comparison Matrix

| Criterion | **LRPS2 (`pcsx2_libretro.dll`) + Python `ctypes`** | **Stock PCSX2 v2.8.2 (`pcsx2-qt.exe`) + PINE** | **PCSX2 QA Fork (`pcsx2-headless` from `pcsx2-gsrunner`)** | **Play! (`jpd002/Play-`)** |
|---|---|---|---|---|
| Primary source | `libretro/parallel-ps2` (`libretro/main.c`, `pcsx2/PAD/PAD.c`) | `PCSX2/pcsx2` (`pcsx2/PINE.cpp`, `pcsx2-qt/QtHost.cpp`) | `PCSX2/pcsx2` (`pcsx2-gsrunner/Main.cpp`, `VMManager.h`, `Pad.h`, `Breakpoints.h`) | `jpd002/Play-` |
| Prebuilt binaries | Win64 / Linux x64 / macOS ARM64 (`buildbot.libretro.com`) | Win64 / Linux / macOS (`PCSX2/pcsx2` releases) | Must build & maintain C++20 fork in CI | Win64 / Linux / macOS |
| True headless (no window, no GPU) | **Yes** (`Software (SW)` / `GSDeviceSW`, verified) | **No** (`-nogui` still opens Win32 render window; `QT_QPA_PLATFORM=offscreen` crashes `0xC0000409`) | **Yes** (`WindowInfo::Type::Surfaceless` already in `pcsx2-gsrunner`) | No |
| Synchronous frame stepping | **Yes** (`retro_run()`) | **No** | **Yes** (`VMManager::FrameAdvance(1)`) | No |
| Scripted DualShock 2 input | **Yes** (`retro_input_state_t` bitmask + analog, verified) | **No** (PINE has no input opcodes; CLI has no movie/input flag) | **Yes** (`Pad::SetControllerState` / `PadData::OverrideActualController`) | No |
| Headless PNG screenshots | **Yes** (`retro_video_refresh_t`, verified) | **No** (no PINE/CLI screenshot API) | **Yes** (`GSQueueSnapshot` + `GSJoinSnapshotThreads`) | No |
| Path-based savestates | **Yes** (`retro_serialize` / `retro_unserialize`, `7.3 MB` zlib, `1.05 s` reload) | Partial (`-statefile` load on boot; PINE slots 0–9 only, async) | **Yes** (`VMManager::SaveState/LoadState(path)` + `WaitForSaveStateFlush`) | Slot only (`--state`) |
| EE RAM read/write | **Yes** (direct 32 MB pointer, zero IPC) | **Yes** (PINE `MsgRead/Write 8..64` over TCP) | **Yes** (`vtlb_ramRead/Write` / `eeMem->Main`) | No IPC |
| Exec/mem breakpoints & regs | **No** (libretro ABI limit; use debug-ELF RAM ring buffer) | GUI Qt debugger only (not in PINE) | **Yes** (`CBreakPoints` / `r5900Debug` / `r3000Debug`) | No |
| GS 4 MB VRAM dump | **No** | GUI GS debugger only | **Yes** (in-process GS memory access) | No |
| Memory card format | Standard 8 MB `.ps2` (PCSX2-compatible) | Standard 8 MB `.ps2` | Standard 8 MB `.ps2` | Custom |
| Compatibility | High (PCSX2-derived, 12,807 GameDB entries, active Dec 2026) | Highest (mainline PCSX2) | Highest (mainline PCSX2) | Low–moderate |
| Measured RAM (Black-Matrix II) | **326 MB** peak RSS (463 MB w/ 2 SW threads) | **837 MB** peak RSS | Est. ~300–450 MB (no Qt) | N/A |
| Parallelism (4× live test) | **Pass** (4× simultaneous, `7.04 s` wall, ~147 fps each) | Poor (windowed, TCP slot per instance, 837 MB each) | Good (no Qt/windows) | Poor |

---

### 1.1 LRPS2 (`libretro/parallel-ps2`) — Primary Source Analysis & Live Test Results

**Primary sources:**
- Repository: `https://github.com/libretro/parallel-ps2` (actively maintained; pushed `2026-12-24`).
- Prebuilt nightlies verified `200 OK` on `2026-12-25`:
  - Windows x64: `https://buildbot.libretro.com/nightly/windows/x86_64/latest/pcsx2_libretro.dll.zip` (`9,473,469` bytes, single `pcsx2_libretro.dll`)
  - Linux x64: `https://buildbot.libretro.com/nightly/linux/x86_64/latest/pcsx2_libretro.so.zip` (`5,099,475` bytes)
  - macOS ARM64: `https://buildbot.libretro.com/nightly/apple/osx/arm64/latest/pcsx2_libretro.dylib.zip` (`3,555,189` bytes)
- Pure-CPU headless renderer (`libretro/main.c` lines 660–661, 2542–2544):
  - Core option `pcsx2_renderer = "Software (SW)"` uses `GSDeviceSW`, the all-CPU path, requesting no Vulkan/D3D/OpenGL context and delivering raw `XRGB8888` pixels directly to `retro_video_refresh_t`.
- Memory access (`libretro/main.c` lines 4200–4215):
  - `retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM)` returns `eeMem->Main` (`33,554,432` bytes = 32 MB EE RAM; 128 MB in TOOL mode via `pcsx2_system_memory`).
  - No other `RETRO_MEMORY_*` regions are exposed (no IOP RAM, no GS VRAM).
- Controller mapping (`pcsx2/PAD/PAD.c` lines 269–286, 405–424, 438, 502):
  - **Gotcha discovered in source & live test:** DualShock 2 is registered as `RETRO_DEVICE_JOYPAD` (`1`), **not** `RETRO_DEVICE_ANALOG` (`5`). Calling `retro_set_controller_port_device(0, RETRO_DEVICE_ANALOG)` leaves the pad unresponsive; passing `RETRO_DEVICE_JOYPAD` makes all buttons work.
  - Polls `input_cb(port, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_MASK)` (bitmask `256`), plus `RETRO_DEVICE_ANALOG` for sticks and pressure-sensitive buttons (`process_button`, line 381; falls back to `0xFF` full pressure when analog returns `0` and the digital bit is set).
  - Button ID map: `cross=B(0)`, `square=Y(1)`, `select=2`, `start=3`, `up=4`, `down=5`, `left=6`, `right=7`, `circle=A(8)`, `triangle=X(9)`, `l1=L(10)`, `r1=R(11)`, `l2=L2(12)`, `r2=R2(13)`, `l3=L3(14)`, `r3=R3(15)`.
- Savestates (`libretro/main.c` lines 4019–4198):
  - `retro_serialize` / `retro_unserialize` serialize/restore the complete VM state to a caller buffer (~48.3 MB raw for Black-Matrix II; compresses to **7.3 MB** with stdlib `zlib.compress(data, 1)`).
  - **Gotcha:** GS opens lazily on the first `retro_run()` (`main.c` line 128), so loading a state in a fresh process must call `retro_run()` once before `retro_unserialize()`.
- Memory cards & isolation:
  - Setting `pcsx2_shared_memory_cards = "disabled"` and pointing `RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY` at `<out>/saves` and `RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY` at `<out>/system` isolates each run completely.
  - Creates a standard 8 MB raw PS2 memory card (`<rom stem>.ps2`, `8,650,752` bytes) compatible with standalone PCSX2.
- Aspect ratio / resolution gotcha:
  - `retro_get_system_av_info` reports `base=640x448, max=640x512, aspect=1.3333, fps=59.94`, while Black-Matrix II's 2D menus/screens render at raw `320x448` (interlaced/half-width non-square pixels) and its FMV (`RWSPLASH.PSS`) renders at `640x448`.
  - For readable Visual QA sheets, `ps2.py` should optionally normalize non-square frames (e.g. horizontal 2× nearest-neighbor pixel doubling when `w * 2 <= h`, turning `320x448` into crisp `640x448` 4:3 without blur), with a flag to dump raw pixels when measuring exact coordinates.

**Live empirical measurements (Windows 10/11, Ryzen 7 5800H 8C/16T, `Black-Matrix II (Japan).cue`, BIOS `ps2-0230j-20080220.bin`, `pcsx2_fastboot=enabled`, `pcsx2_renderer="Software (SW)"`):**

| Test | Result |
|---|---|
| Cold boot to frame 900 (`640×448` FMV) | `5.43 s` (`165.7 fps`) |
| Cold boot to frame 1,140 + savestate write | `7.55 s` (`150.9 fps`), `48.3 MB` raw / `7.3 MB` zlib |
| Fresh process `load_state` + 122 frames | **`1.05 s`** |
| Walk cold boot → Title → Name Entry (3,120 frames) | `20.93–34.47 s` (`90.5–149.1 fps`), peak RSS `463 MB` (`sw_threads=2`) |
| **4 parallel processes** × 900 frames (`sw_threads=1`) | `6.04 / 6.07 / 6.12 / 6.17 s` (`145.9–149.0 fps` each), **`7.04 s` wall**, **`326.2 MB` peak RSS each**, exit `[0, 0, 0, 0]` |
| Input selfcheck (idle vs `circle` on `BEGINNER/NORMAL`) | `sheet.diff = 0.627427` (entered Name Entry cleanly) |
| EE RAM read (`0x00100000`) & write/readback | Verified (`00000000000000002c00023c3900033c`; `b'PS2TEST!'` roundtrip) |

---

### 1.2 Stock PCSX2 v2.8.2 (`pcsx2-qt.exe`) + PINE IPC — Primary Source Analysis & Live Test Results

**Primary sources:**
- Release tested: `PCSX2/pcsx2` tag `v2.8.2` (`pcsx2-v2.8.2-windows-x64-Qt.7z`, `25.7 MB`).
- CLI parser: `pcsx2-qt/QtHost.cpp` lines 2144–2375.
  - Supported flags: `-batch`, `-nogui`, `-portable`, `-datapath <path>`, `-elf <file>`, `-gameargs`, `-gamecfg`, `-disc`, `-logfile`, `-bios`, `-fastboot`/`-slowboot`, `-state <idx>`, `-statefile <path>`, `-fullscreen`/`-nofullscreen`, `-debugger`, `-turbo`, `-unlimited`.
  - **No CLI flags exist for:** input playback (`.p2m2`), screenshots, frame count/stepping, or headless rendering.
- PINE IPC server: `pcsx2/PINE.h` and `pcsx2/PINE.cpp` (default TCP port `28011` on Windows; Unix socket on Linux/macOS; configured via `[EmuCore] EnablePINE = true` / `PINESlot = N` per `pcsx2/Pcsx2Config.cpp` lines 1988–2044).
  - Complete opcode set (`IPCCommand`, `pcsx2/PINE.cpp`): `MsgRead8/16/32/64` (`0x00–0x03`), `MsgWrite8/16/32/64` (`0x04–0x07`), `MsgVersion` (`0x08`), `MsgSaveState(slot)` (`0x09`), `MsgLoadState(slot)` (`0x0A`), `MsgTitle` (`0x0B`), `MsgID` (`0x0C`), `MsgUUID` (`0x0D`), `MsgGameVersion` (`0x0E`), `MsgStatus` (`0x0F`).
  - **Missing from stock PINE:** controller input injection, screenshot capture, frame counter / stepping / pause / resume, path-based savestates (slots 0–9 are queued asynchronously on the CPU thread with no completion wait), breakpoints/registers, IOP/VRAM access, and shutdown.

**Live test findings on `Black-Matrix II` (`pcsx2-v2.8.2-windows-x64-Qt`):**
1. `-datapath <dir>` appends `\PCSX2\` on Windows (`<dir>\PCSX2\inis\PCSX2.ini`, `<dir>\PCSX2\bios\`).
2. PCSX2 rejects `.cue` files on CLI (`Unable to identify the ISO image type for 'Black-Matrix II (Japan).cue'`); `.bin` must be passed directly.
3. With `.bin` + `[EmuCore] EnablePINE = true`, PINE connected in `1.03 s` and reported `version='PCSX2 v2.8.2'`, `id='SLPS-20187'`, `title='BLACK/MATRIX Ⅱ'` at `5.55 s`.
4. **Blocker for headless QA:** `-nogui -batch` still opens a real Win32 render window (`MainWindowHandle=1051318`, `Title=BLACK/MATRIX Ⅱ`), consumes **`837.2 MB` peak RSS** (2.6× LRPS2), and setting `QT_QPA_PLATFORM=offscreen` aborts immediately (`0xC0000409`) because `qoffscreen.dll` is not shipped in the release bundle.

**Conclusion:** Stock PCSX2 is **not suitable** as an unattended headless QA runner, but it remains essential as the **human playtest & interactive RE/debugging emulator** (Qt EE/IOP/VU debugger + GS frame debugger).

---

### 1.3 Optional Phase 2 Upgrade: PCSX2 QA Fork (`pcsx2-headless`)

If future PS2 projects hit games with LRPS2-only bugs or require native exec/read/write breakpoints (`L.on_exec` / `L.on_read` / `L.on_write`), GS VRAM dumps, or `.p2s` savestates shared with standalone PCSX2, `PCSX2/pcsx2` already contains the exact architectural blueprint:

- **`pcsx2-gsrunner/Main.cpp` & `CMakeLists.txt`** link only `PCSX2` (no Qt) into a standalone CLI executable (~900 lines).
- Already uses `WindowInfo::Type::Surfaceless` (`Main.cpp` Win32/macOS/Linux) for windowless execution.
- Already captures synchronous PNGs via `GSQueueSnapshot(path)` + `GSJoinSnapshotThreads()` (`Main.cpp` in `Host::BeginPresentFrame()`).
- Core APIs already exist in `libpcsx2` for every remaining `translate-retro-game` primitive:
  - Frame stepping: `VMManager::FrameAdvance(u32 num_frames = 1)` (`pcsx2/VMManager.h`)
  - Input injection: `Pad::SetControllerState(u32 controller, u32 bind, float value)` (`pcsx2/SIO/Pad/Pad.h`) and `PadData::OverrideActualController()` (`pcsx2/Recording/PadData.cpp`)
  - Path savestates: `VMManager::SaveState(const char* filename, ...)` / `VMManager::LoadState(const char* filename, ...)` + `VMManager::WaitForSaveStateFlush()` (`pcsx2/VMManager.h`)
  - Debugger hooks: `CBreakPoints` (`AddBreakPoint`, `MemCheck` read/write watchpoints in `pcsx2/DebugTools/Breakpoints.h`) and `r5900Debug`/`r3000Debug` (`pcsx2/DebugTools/DebugInterface.h`).

This mirrors `mtlgames`'s existing QA forks (`MesenCE`, `desmume`, `pcsx-redux`, `ppsspp`). However, maintaining a PCSX2 C++20 fork in CI is substantially heavier than shipping `ps2.py` + prebuilt `pcsx2_libretro.dll`, so starting with LRPS2 and reserving `pcsx2-headless` for Phase 2 is the pragmatic choice.

---

### 1.4 Play! (`jpd002/Play-`)

- Active (`pushed_at: 2026-12-19`), supports `--disc`, `--elf`, `--state` CLI flags.
- No headless/offscreen mode, no input/screenshot scripting API, and markedly lower commercial PS2 compatibility than PCSX2/LRPS2. Not recommended.

---

## 2. PS2 Translation Pipeline & Tooling Surface

### 2.1 BIOS (`fetch_emu.py`)

PS2 emulation requires a real 4 MB PS2 BIOS (no HLE BIOS like PCSX-Redux's OpenBIOS). `Abdess/retrobios` already hosts verified retail dumps under `bios/Sony/PlayStation 2/`:
- Recommended Japanese BIOS (`ps2-bios` target for `fetch_emu.py`):
  - `Sony/PlayStation%202/ps2-0230j-20080220.bin` (`4,194,304` bytes, SHA-1 `fbd54bfc020af34008b317dcb80b812dd29b3759`, Japan v02.30 2008-02-20, Slim SCPH-90000). Verified live on both LRPS2 and PCSX2 v2.8.2.
  - Note: Avoid `SCPH-10000.bin` (early v1.00 Japanese BIOS with known emulator/OSD quirks).

### 2.2 Disc Formats & Rebuilding (CD-ROM vs DVD-ROM)

PS2 games ship on **two distinct disc media types**—unlike PS1 (CD only) or PSP (2048-byte ISO9660 only):

1. **PS2 CD-ROM (blue-bottom discs, e.g. `Black-Matrix II`, ≤ ~700 MB):**
   - Raw 2352-byte **MODE2/2352** `.bin/.cue` (same physical sector framing as PS1, with EDC/ECC per sector).
   - Tool: **`Lameguy64/mkpsxiso` (`v2.30`, already in `fetch_emu.py`!)** — `dumpsxiso` + `mkpsxiso` support PS2 CD-ROM sector submodes (`ps2="true"` / `cdvd_style="true"`).
   - Just like PS1, `iso9660.py` refuses raw 2352-byte `.bin` images; identity-test a zero-edit `dumpsxiso` → `mkpsxiso` rebuild before patching.
2. **PS2 DVD-ROM (DVD-5 up to 4.7 GB, DVD-9 dual-layer up to 8.5 GB):**
   - 2048-byte `.iso` with **dual ISO9660 + UDF 1.02** filesystems (real PS2 hardware / BIOS / OPL read ISO9660 and/or UDF 1.02 depending on the game and file size; some games also hardcode sector LBA tables in the ELF).
   - Tool: **`N4gtan/mkps2iso`** (`https://github.com/N4gtan/mkps2iso`, latest `v1.1.1`, prebuilt Win64 / Linux / macOS zips on GitHub) — `dumps2iso` + `mkps2iso`, a modern cross-platform replacement for Sony's `CDVDGEN` that preserves LBA ordering and generates valid ISO9660 + UDF 1.02 structures (add as a `fetch_emu.py mkps2iso` target).
   - Note: `iso9660.py` can only patch ISO9660 records (not UDF 1.02 descriptors), so use `mkps2iso` for DVD rebuilds rather than `iso9660.py` unless the target game and hardware boot path are verified ISO9660-only.
3. **Auto-detecting PS2 vs PS1 vs PSP in `emu.py`:**
   - `.cue`/`.bin`/`.iso` are shared across PS1, PS2, and PSP.
   - Reliable signature: read `SYSTEM.CNF` from the ISO9660 root directory (at 2048-byte sectors for `.iso`, or offset +24 in 2352-byte sectors for `.bin`/`.cue`).
     - **`BOOT2 = cdrom0:\...`** → **PS2**
     - **`BOOT = cdrom:\...`** → **PS1**
     - **`PSP_GAME` directory** → **PSP**
   - For `.chd`, either inspect the CHD header/first sectors or allow `--system ps2`.

### 2.3 Executable, CPU Architecture, Assembler & Disassembler

- **Main executable:** Named in `SYSTEM.CNF` (`BOOT2 = cdrom0:\SLPS_201.87;1`). Unlike PSP's encrypted `~PSP` `EBOOT.BIN`, PS2 ELFs are **plain unencrypted 32-bit little-endian ELF** files (occasionally packed with `ps2-packer` or a game-specific stub).
- **CPU (Emotion Engine — MIPS R5900):**
  - 64-bit MIPS III core with 32-bit virtual/physical addressing (`0x00000000–0x01FFFFFF` = 32 MB main RAM; standard ELF load base `0x00100000`), plus 128-bit MMI SIMD extensions and COP2 (VU0 macro mode).
  - **No load delay slot** (unlike PS1 R3000A), **yes branch delay slot**, **instruction cache (`FlushCache(0)` / `FlushCache(2)`)** matters for self-modifying/dynamically loaded code on real hardware.
  - **IOP** (I/O Processor) is a PS1 R3000A (`2 MB` RAM) running `.IRX` drivers (`PADMAN.IRX`, `MCMAN.IRX`, `SIO2MAN.IRX`, etc.). Text/UI logic almost always lives on the EE.
- **Assembler:** **`Kingcom/armips`** (already in `fetch_emu.py`!) natively supports `.ps2` (R5900 EE MIPS, including MMI/VU0).
- **Disassembler (`scripts/disasm.py`):**
  - Currently uses `CS_MODE_MIPS32` and detects `e_machine == 8` as `mips` without parsing ELF `PT_LOAD` headers (`p_vaddr - p_offset`).
  - For PS2 ELFs, `disasm.py` should:
    1. Parse the first `PT_LOAD` program header to auto-compute `base = p_vaddr - p_offset` (e.g., `0x00100000 - 0x80 = 0x000FFF80` for `SLPS_201.87`).
    2. Add a `mips64` / `ps2` mode using `capstone.CS_MODE_MIPS64 + capstone.CS_MODE_LITTLE_ENDIAN` (decodes standard MIPS III/64 EE instructions like `ld`/`sd`/`daddu`; R5900-exclusive 128-bit MMI opcodes fall through via `skipdata = True`—for heavy MMI analysis, use Ghidra with `astrelsky/ghidra_MIPSR5900`).
    3. `xref_mips` (`ptr`, `jal`, `lui` + `addiu`/`ori`/load/store pairs) already works for PS2 EE 32-bit addresses with one addition: include `ld`/`sd`/`lq`/`sq` opcodes (`0x37`, `0x3F`, `0x1E`, `0x1F`) in `LOADSTORE`!

### 2.4 Text, Graphics, Video, and Release Patching

- **Text:** Predominantly Shift-JIS (`jp_left.py --sjis`) or custom 2-byte tables (`tbl.py`). Fixed-width 16×16/12×12 bitmap fonts or proportional/half-width fonts rendered via GS sprites (`TIM2` or raw 4bpp/8bpp sheets).
- **Graphics:** **TIM2 (`.tm2`, magic `TIM2`)** is the Sony PS2 SDK standard texture format (4/8/16/24/32bpp with swizzled or linear CLUTs, `CSM1` palette swizzling on 8bpp), alongside game-specific raw GS textures (like Black-Matrix II's `.DAT` packs). Adding a stdlib `scripts/tim2.py` (analogous to `scripts/gim.py` for PSP) would cover a large share of PS2 games.
- **FMV:** **`.PSS`** (MPEG-2 Program Stream, `00 00 01 BA`, e.g., `RWSPLASH.PSS` in Black-Matrix II) or CRI **`.SFD`** (Sofdec). `ffprobe`/`ffmpeg` read MPEG-2 `.PSS` directly.
- **Release format & Real Hardware rule:**
  - Ship **`xdelta3`** patch against the original `.bin` (CD) or `.iso` (DVD) — never PNACH cheats or PCSX2 texture packs as the release mechanism (same real-hardware principle as `references/platform-psp.md`).
  - Note on `xdelta3` buffer size: PS2 DVDs can reach 4.7–8.5 GB; `xdelta3` needs `-B` / source window sizing (or large-file handling) and `patchaudit.py` checks so moved files don't bloat patches.
  - Test final release on clean standalone **PCSX2** (no cheats, no texture replacements, no unsafe speedhacks) and, when available, real PS2 hardware (OPL / MechaPwn).

---

## 3. Sample ROM Recon: `Black-Matrix II (Japan)` (`SLPS-20187`)

Inspected directly at `H:\translation\inbox\ps2\Black-Matrix II\`:

- **Media:** PS2 CD-ROM (`MODE2/2352`), `675,703,728` bytes (`287,289` sectors), System ID `PLAYSTATION`.
- **`SYSTEM.CNF`:**
  ```text
  BOOT2 = cdrom0:\SLPS_201.87;1
  VER = 1.01
  VMODE = NTSC
  ```
- **PCSX2 `GameIndex.yaml`:** `SLPS-20187` ("BLACK/MATRIX Ⅱ" / "Black-Matrix II"), `region: NTSC-J`, **`compat: 5`** (Playable, zero special patches or game fixes required).
- **Executable (`SLPS_201.87`, LBA 24, `2,961,532` bytes):**
  - Unencrypted 32-bit LE MIPS III / R5900 ELF (`e_machine = 8`, `e_flags = 0x20924000`, `e_entry = 0x00100008`).
  - `PH[0]`: `PT_LOAD`, `p_offset = 0x80`, `p_vaddr = 0x00100000`, `p_filesz = 0x1C5F80`, `p_memsz = 0x28A100` (tail beyond `0x1C6000` is section/debug metadata).
- **Disc file layout:**
  - Standard Sony IOP modules: `IOPRP234.IMG`, `LIBSD.IRX`, `MCMAN.IRX`, `MCSERV.IRX`, `MODHSYN.IRX`, `MODMIDI.IRX`, `PADMAN.IRX`, `SDRDRV.IRX`, `SIO2MAN.IRX`, `SOUND.IRX`.
  - Game archives (all share a common sector-table header `<u16 count, u16 0x0001, u32 0x0000000B, ...>`):
    - `SCENARIO.DAT` (`6.5 MB`) — contains **plain uncompressed Shift-JIS** (7,821 runs ≥4 chars in the first 1 MB alone, e.g., `戦闘数`, `ユーザーランク`, `魔王城自由戦闘`, `ジーナローズ精神世界`).
    - `SYSTEM.DAT` (`37.0 MB`), `BATTLE.DAT` (`125.8 MB`), `EVENT.DAT` (`150.6 MB`), `SOUND.DAT` (`21.2 MB`), `PCM.DAT` (`39.3 MB`).
  - `RWSPLASH.PSS` (`2.8 MB`) — standard MPEG-2 PS (`00 00 01 BA`) RenderWare splash movie.
  - `DUMMY.DAT` (`201.3 MB`) — disc padding to push data toward outer CD tracks.

`Black-Matrix II` is an ideal reference title for bringing up PS2 support in `translate-retro-game`: it boots cleanly in software mode, requires no game hacks, has an unencrypted ELF, uses standard Sony IRX modules, and has readable uncompressed Shift-JIS text right in `SCENARIO.DAT`.

---

## 4. Recommended Implementation Blueprint for `translate-retro-game`

### Phase 1 — Headless LRPS2 Support (No Custom Fork Needed)

1. **`scripts/fetch_emu.py`**
   - Add `lrps2` target → `tools/lrps2/pcsx2_libretro.{dll,so,dylib}` from Libretro buildbot (`pcsx2_libretro.{dll,so,dylib}.zip`).
   - Add `pcsx2` target → `tools/pcsx2/` from `PCSX2/pcsx2` latest GitHub release (for human playtesting & interactive Qt debugging, analogous to `ppsspp` alongside `ppsspp-headless`).
   - Add `ps2-bios` target → `tools/bios/ps2-0230j-20080220.bin` from `Abdess/retrobios` (SHA-1 `fbd54bfc020af34008b317dcb80b812dd29b3759`).
   - Add `mkps2iso` target → `tools/mkps2iso/` from `N4gtan/mkps2iso` latest GitHub release (DVD rebuilds; `mkpsxiso` already covers CD rebuilds).

2. **`scripts/ps2.py` (modeled directly on `scripts/psp.py`, pure stdlib + `ctypes`)**
   - Loads `pcsx2_libretro.{dll,so,dylib}` via `ctypes.CDLL` in `"Software (SW)"` mode (`pcsx2_fastboot=enabled`, `pcsx2_shared_memory_cards=disabled`, configurable `pcsx2_sw_renderer_threads`).
   - Implements the full `emu.py` contract:
     - `--route` / `--route-str` / `--frames` / `--shots` / `--shot-every` / `--mash` / `--mash-key` / `--smoke` / `--sheet` / `--timeout`
     - `--state-in` / `--state-out` / `--state-every` (zlib-compressed `retro_serialize` blobs, stepping 1 frame before `retro_unserialize`)
     - `--sav` (copies a `.ps2` memory card fresh into `<out>/saves/<rom stem>.ps2`, never modifying the original; copies final card to `<out>/memcard1.ps2`)
     - `--bios` (override `tools/bios/ps2-*.bin` or env `PS2_BIOS`)
     - `--raw-aspect` (default: horizontally double frames where `w * 2 <= h` so `320×448` displays at true `640×448` 4:3; `--raw-aspect` keeps exact GS dimensions)
     - Optional Python hook callback (`--pyhook MODULE.py` or importing `ps2.Run` directly from `tools/debug/warp.py`): exposes `run.step(n)`, `run.read_ee(addr, n)`, `run.write_ee(addr, data)`, `run.set_buttons(keys)`, `run.shot(path)`, `run.save_state(path)`, `run.load_state(path)` — enabling Python-driven warps, `ramsearch.py` dumps (`--ram-dump`), GOD/FAST pokes, and reading debug-build ring-buffer logs (`drawlog`/`textcover`) at full speed!
   - Uses `emu.emu_slot()` and `LOW_PRIORITY` (and `ps2.py` runs in a subprocess invoked by `emu.py` so `kill_with_us` / `--timeout` cleanly terminate hung runs without affecting the parent).
   - Buttons: `cross circle square triangle l1 r1 l2 r2 l3 r3 start select up down left right` (plus optional `lx=<v>,ly=<v>,rx=<v>,ry=<v>` analog stick tokens).

3. **`scripts/emu.py` & `scripts/play.py`**
   - Add `is_ps2(path)` (`SYSTEM.CNF` `BOOT2 =` check for `.cue`, `.bin`, `.iso`) before routing to `psx` (`PCSX-Redux`), dispatching PS2 images to `ps2.py` (just as `is_psp` dispatches to `psp.py`).
   - Update `selfcheck()` to recognize PS2 as no-Lua (like PSP), passing when idle vs pressed differs and smoke succeeds.
   - Update `play.py` to support PS2 sessions (persistent per-session `.ps2` memory card + savestate chaining, just like PSP).

4. **`scripts/disasm.py`**
   - Add `ps2` / `mips64` mode (`CS_MODE_MIPS64`), auto-parse ELF `PT_LOAD` `p_vaddr - p_offset` as base address, and include `ld`/`sd`/`lq`/`sq` in `LOADSTORE` for `xref_mips`.

5. **References (`references/platform-ps2.md`, `references/setup.md`, `references/emulator-qa.md`)**
   - Document CD (`mkpsxiso`) vs DVD (`mkps2iso`) rebuilds, EE MIPS R5900 (`armips .ps2`), Shift-JIS/TIM2/PSS, LRPS2 headless driver quirks, debug-ELF RAM ring-buffer hooks for `textcover`/`drawlog`, and standalone PCSX2 playtest/debugger workflow.

### Phase 2 — Optional `pcsx2-headless` QA Fork (Only If Needed)

- Trigger: if a target PS2 game hits an LRPS2 compatibility gap, or a project requires dynamic JIT/interpreter exec/memory breakpoints without building a debug ELF, or needs `.p2s` savestates interchangeable with standalone PCSX2.
- Approach: Fork `PCSX2/pcsx2` (`agent-qa` branch), derive `pcsx2-headless` from `pcsx2-gsrunner/Main.cpp`, expose a JSON-over-stdio/socket protocol (mirroring `psp.py`) covering `FrameAdvance`, `Pad::SetControllerState`, `GSQueueSnapshot`, `VMManager::SaveState/LoadState(path)`, `vtlb_ramRead/Write`, `CBreakPoints`/`r5900Debug`, and GS VRAM dump. Swap behind `ps2.py` with zero changes to game-repo QA scripts.

---

## Primary Sources Cited

- `libretro/parallel-ps2` — `libretro/main.c` (`GSDeviceSW`, `retro_run`, `retro_serialize`, `retro_unserialize`, `retro_get_memory_data`), `libretro/libretro_core_options.h`, `pcsx2/PAD/PAD.c` (`RETRO_DEVICE_JOYPAD`, `RETRO_DEVICE_ID_JOYPAD_MASK`, `process_button`): `https://github.com/libretro/parallel-ps2`
- Libretro buildbot prebuilt cores (`pcsx2_libretro.{dll,so,dylib}.zip`): `https://buildbot.libretro.com/nightly/`
- `PCSX2/pcsx2` — `pcsx2/PINE.h`, `pcsx2/PINE.cpp`, `pcsx2-qt/QtHost.cpp`, `pcsx2/Pcsx2Config.cpp`, `pcsx2/VMManager.h`, `pcsx2/MTGS.h`, `pcsx2/SIO/Pad/Pad.h`, `pcsx2/Recording/InputRecordingFile.h`, `pcsx2/Recording/PadData.cpp`, `pcsx2/DebugTools/Breakpoints.h`, `pcsx2-gsrunner/Main.cpp`, `pcsx2-gsrunner/CMakeLists.txt`, `bin/resources/GameIndex.yaml`, release `v2.8.2`: `https://github.com/PCSX2/pcsx2`
- `Abdess/retrobios` — `bios/Sony/PlayStation 2/ps2-0230j-20080220.bin`: `https://github.com/Abdess/retrobios`
- `Lameguy64/mkpsxiso` (`v2.30`): `https://github.com/Lameguy64/mkpsxiso`
- `N4gtan/mkps2iso` (`v1.1.1`): `https://github.com/N4gtan/mkps2iso`
- `Kingcom/armips` (`.ps2` R5900 EE support): `https://github.com/Kingcom/armips`
- `jpd002/Play-`: `https://github.com/jpd002/Play-`
