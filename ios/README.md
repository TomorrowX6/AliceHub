# AliceHub iOS development

For the release IPA, sideloading, and game import, see the [quick start](../README.en.md#download-and-quick-start).

## Native libraries

Prerequisites: macOS, Xcode with iOS SDKs, and Homebrew `cmake ninja autoconf
automake libtool bison flex pkgconf`. The app build also needs `xcodegen`.
CI uses Xcode 26, which is needed to compile support for continued background
processing on iOS 26. Run the commands below from the repository root.

```
ios/build-native.sh iphonesimulator
ios/build-native.sh iphoneos
```

Both builds target arm64, iOS 15.0+, and install separate static archives and
headers in `ios/build/<sdk>/stage/{lib,include}`. Do not combine device and
simulator archives into one fat archive: both use arm64 but different platforms.
Zlib is taken from the selected SDK. FreeType is 2.15.0, newer than the Android
fallback in `cmake/FindFreetype.cmake`, because iOS 26 and later ship PingFang in
Apple's HVF outline format. FreeType enables HVF when the SDK has `libhvf`, and
`build-app.sh` then weak-links it so the app still launches on older iOS; cglm 0.9.2 is fetched by the engine's CMake project.
Other dependency versions and hashes match the root Android superbuild.
Archive imports use static libarchive 3.8.11 and xz 5.8.4 with SDK zlib.

Host-side library and extraction checks (no simulator required):

```
brew install libarchive xz cmake ninja xcodegen autoconf automake libtool bison flex
bash ios/Tests/run-library-checks.sh
```

The script compiles the C bridge and Swift sources with host `swiftc`, linking
Homebrew libarchive rather than macOS's older system library. Fixtures are created
at runtime and removed afterward: raw Shift-JIS ZIP, traversal ZIP, empty/corrupt
archives, 7z/tar/tar.gz via Homebrew bsdtar, Joliet ISO via `hdiutil makehybrid`,
and synthetic raw-sector MDF images. End-to-end library checks cover archive-root,
subfolder and nested-disc imports, duplicates, invalid games and temporary cleanup.
libffi 3.4.6 has no configure switch to disable AArch64 closures, so the iOS-only
patch disables them in its target header. Static executable trampolines are
disabled in configure. CFI directives are disabled for that dependency because
Xcode's assembler rejects its AArch64 CFI expressions. Exceptions must not unwind
through libffi calls.

## Isolated engines

The native build stages SDL2_mixer 2.8.1 (minimp3 and Vorbisfile; xsystem35
handles MIDI separately via TinySoundFont). The launcher labels each game's
engine. System 4 markers take precedence over System 3.5–3.9 markers
(`*SA.ALD`, `ADISK.ALD`, `System39.ini`, `System39.ain`). If neither matches,
the legacy System 1–3 engine is selected for `ADISK.DAT` with a recognized
graphics archive such as `ACG.DAT`. Only regular root files count.

`libxsystem4_engine.a` contains one prelinked object combining xsystem4, sys4
and cglm; `libxsystem35_engine.a` similarly combines xsystem35, src_lib and
modules. `libsystem3_engine.a` contains the legacy system3-sdl2 runtime. The
iOS linker localizes private symbols, keeping entry points and the required
platform and app bridge functions public. Shared dependencies remain undefined
until the app link. Do not link the raw engine archives alongside the isolated
archives.

`EnginePlatform.m` stays inside the System 4 object so its audio/save lifecycle
hooks resolve to the isolated System 4 implementations by default. System 3
registers its own audio/render-flush/message-skip hook before attaching its
window; the SDL UIKit event pump suspends either engine while inactive.
The app force-loads all three isolated archives.
After building both SDKs, validate the staged
exports with `python3 ios/Tests/test_engine_isolation.py`.

## App shell

`ios/build-app.sh sim` generates the Xcode project and builds an unsigned
simulator app in `ios/build/app-iphonesimulator/Build/Products/Debug-iphonesimulator/`.
`ios/build-app.sh ipa` builds Release for devices without signing and packages
`ios/build/AliceHub.ipa` for signing by a sideloading tool. The generated Xcode
project is ignored; edit `project.yml` instead. Each app build runs the incremental
native build so edits to engine sources, headers and platform code are linked.

The SwiftUI launcher discovers `Documents/Games`, imports security-scoped
folders, multi-disc sets and archives/disc images with coordinated reads, and
confirms deletion without removing saves. The archive picker opens files in place;
extraction goes directly into hidden `Games/.import-<UUID>/stage0`, with up to three
further stages for nested archives or game-containing ISO/MDF images. The shallowest game root
wins (path-sorted ties). Its folder name is preserved, or the outer archive's
basename is used for a stage-root game. Duplicate names are rejected, temporary
stages are always cleaned, and the overlay shows extracted MB and the current
entry. Supported archive documents opened from Files can also be imported.
Each launch writes
`Documents/Logs/engine.log` (stdout/stderr) and `crash.log`; logs are replaced on
the next launch. The app delegate forwards scene lifecycle notifications to SDL.
Games with an INI launch by directory; AIN-only folders launch the first root AIN
in filename order when multiple AINs exist.

## Online game downloads

Enable **Online Installation** in Settings and accept the terms to show
downloadable entries in the game library. A game's download screen fetches the
source's `manifest.json`, shows the download size and file count, and asks for
confirmation before starting.
Files are streamed to `Games/.online-game-<id>/cache` with HTTP Range continuation,
size limits and SHA-256 verification. Manifest paths, duplicate/case-colliding
names, prefix conflicts and integer overflow are rejected before installation.
Archives marked `extract` use the existing safe archive extractor; hidden runtime
configuration such as `.xsys35rc` is retained.

Every attempt rebuilds a separate staging tree from verified cached downloads.
Loose files use APFS copy-on-write clones, avoiding a second game's worth of
storage or a redundant free-space check while keeping independent file identities
even for entries with the same hash. If cloning is unavailable, the installer
checks capacity before a regular copy. Archive overlays cannot modify the cached
originals. The installer
then moves it into `Games/<baseName>` only after game detection succeeds. Existing
game directories and saves are never replaced. Cancellation/failure keeps reusable
downloads but removes incomplete staging. Success removes the download cache.
On iOS 26 and later the installer can use a continued processing task with
system progress UI. Execution time is still controlled by iOS. On older iOS
versions the installer uses the short background grace period and pauses if it
runs out, resuming when the app returns to the foreground.

`python3 ios/Tests/test_online_games.py` runs a local HTTP fixture covering catalog
parity with Android, manifest validation, Range resume, cancellation/retry,
checksummed archive extraction, UTF-8 filenames, hidden/empty files, symlink
rejection and existing-install preservation. It requires Homebrew `libarchive`.

## App launch contract

### System 1–3 and System 3.5–3.9

Legacy DAT games run via `system3_main` and use the engine's native touch
controls rather than the virtual gamepad.

The launcher calls `xsystem35_main` with `-gamedir <root> -savedir <saveDir>`
and adds `-saveformat system39` for System39 INI/AIN markers. The game directory
is the working directory. Engine output and crash reports use `Documents/Logs`.
Bundled `MTLc3m.ttf`/`mincho.ttf` paths are supplied via
`XSYSTEM35_FONT_GOTHIC`/`XSYSTEM35_FONT_MINCHO` as defaults before loading
`.xsys35rc`; profile and CLI font overrides take precedence. Relative profile
font paths resolve against the game directory.

SDL's renderer handles Retina scaling and aspect-preserving letterboxing.
The native System 3.5–3.9 touch handler supports one-finger left click,
two-finger or black-border right click, and a three-finger engine menu.
The app also provides an optional virtual gamepad.

MIDI BGM uses TinySoundFont with the bundled GPLv2 TimGM6mb GM soundfont.
The launcher supplies its path through `XSYSTEM35_SOUNDFONT`; a missing or invalid
soundfont logs a warning and disables MIDI without disabling recorded audio.
MIDI is mixed alongside recorded music and PCM, supports finite/infinite loops,
volume and fades, and pauses with the scene without advancing its position.
Recorded MP3/OGG/WAV BGM and PCM remain supported;
CD tracks require the game's `playlist.txt` (or `_inmm.ini`) and audio files.

### System 4

* Include `xsystem4_main.h` and call `xsystem4_main(argc, argv)` with an argv[0]
  such as `xsystem4`, followed by `--save-folder`, an absolute writable sandbox
  directory, `--save-format=rsm`, and the absolute game directory (or INI/AIN).
  This matches `XSystem4Activity.getArguments()` for System 4 games. argv must
  be writable and NULL-terminated as for a normal C main.
* Package `xsystem4/shaders/` and `xsystem4/fonts/` in the bundle, preserving
  those directory names. Set cwd to that resource root before launch. Shader
  loading tries relative `shaders/...` first; the compiled desktop fallback
  `/usr/local/share/xsystem4` is not usable on iOS. Default fonts similarly try
  relative `fonts/...`; explicit absolute `--font-mincho` and `--font-gothic`
  paths are also supported. Unlike Android's SDL asset reader, FreeType on iOS
  reads actual filesystem paths. The engine does not change cwd itself.
* The launcher sets `XSYSTEM4_FONT_GOTHIC`/`XSYSTEM4_FONT_MINCHO` to the system
  Hiragino Sans W3 and `XSYSTEM4_FONT_GOTHIC_SC`/`XSYSTEM4_FONT_MINCHO_SC` (used
  for Chinese releases) to PingFang SC Medium, resolved through CoreText as
  `<file>#<PostScript name>` so the right face is picked from the `.ttc`. These
  rank below `.xsys4rc` and CLI fonts and above the bundled fonts, which remain
  the fallback when a system font is missing or unreadable. Individual glyphs
  missing from a system font (such as kana in PingFang SC) fall back to the
  bundled HanaMinA. PingFang SC Medium is used because iOS ships Regular only
  as a variable-font instance with a private name that FreeType cannot select
  by PostScript name.
* Supply an absolute game path so the resource cwd and game directory remain
  independent. Import/extract game files into an accessible sandbox directory
  before launch; document-provider access is the app's responsibility.
* Set `XSYSTEM4_HOME` to writable Application Support storage for engine config
  and default save location (otherwise XDG_DATA_HOME, HOME/.xsystem4, then cwd).
  The explicit save-folder is preferred. Optionally set
  `XSYSTEM4_CRASH_LOG_PATH` to an absolute writable log path. No Android audio
  environment variables or JNI modifier/gamepad initialization apply on iOS.
* Integrate SDL's UIKit lifecycle and call `SDL_SetMainReady()` before entering
  the engine; the engine uses `SDL_MAIN_HANDLED` and exports no main/SDL_main.
  Link the isolated engine archives and shared dependencies, SDK zlib/iconv and
  SDL's required Apple frameworks; do not link SDL2main as an app entry point.
  Static compilation alone does not validate final app linking or lifecycle.
* A normal iOS session exit returns to the launcher. iOS crash reports omit
  the Linux-only register dump. Error dialogs use the scene-aware SDL UIKit
  alert window.

## Standalone checks

`python3 ios/Tests/test_save_manager.py` compiles the Foundation-only save manager
with `swiftc -import-objc-header ios/Tests/SaveChecks-Bridging-Header.h
ios/App/SaveZip.swift ios/App/SaveManager.swift ios/Tests/SaveManagerChecks.swift
-lz -o <checks>`, runs save-operation checks, and verifies ZIP interoperability
with Python and `unzip`. The Python driver supplies the fixture directory argument
to the executable. No simulator or game data is required.

The game detail screen offers save management. Saves remain under
`Documents/Saves/<game>`; automatic backups retain five ZIPs under Application
Support `save_backups/<game>`. Import merges files; restoring a backup replaces
visible saves while retaining hidden settings. PC export uses the engine's native
X4SS converter and does not modify the original saves.

Settings → 存档同步 keeps saves in a folder the user picks in Files, typically
in iCloud Drive, so no iCloud entitlement or paid signing is needed. The folder
is stored as a security-scoped bookmark and mirrors `Documents/Saves` as
`<folder>/<game>/...`. Before launch it syncs in both directions; manual sync,
backgrounding and exit only upload. If both copies changed, neither is
overwritten. To resolve a conflict, keep the desired version on both sides.
Local files are backed up before replacement and deletions are not propagated.
`python3 ios/Tests/test_save_sync.py` runs its Foundation-only checks.

## Game runtime

The iOS platform bridge attaches SDL's UIKit window to the active SwiftUI scene
and requests landscape orientation. Rendering binds SDL's actual EAGL drawable
framebuffer instead of framebuffer zero. The viewport remains in window points
for mouse/touch mapping and is scaled to drawable pixels only for `glViewport`.
SDL converts single-finger touches to mouse events. Android's window, GL and
input paths are unchanged.
For System 4 games, the opt-in "长按快进（按住 Ctrl）" setting (off by default)
makes a one-finger press held still for one second act as a held Ctrl key for
message skip until the finger lifts. Moving the finger, a second finger, a
PartsEngine drag or movie playback cancels it, and the left click of that
press is dropped once Ctrl engages.
Use **Settings → Gamepad Settings** to edit the global layout and controller
mappings, or use a supported game's detail screen to configure an override.
The layout editor supports dragging, per-control size, opacity and visibility,
key combinations, and Visual Novel, RPG and empty presets. In System 3.5–3.9
and System 4 games, the gamepad menu also offers quick toggles and in-game
layout editing. Touches outside the controls still go to the game.
Bluetooth and MFi controllers use SDL's GameController support and the same
default mappings as Android. Enable physical controls in the gamepad settings;
virtual controls can be toggled manually from the in-game menu or a mapped button.
Before a scene deactivates, the bridge finishes pending GPU work, pauses audio,
and flushes tracked saves. SDL's event pump runs UIKit without returning to the
engine while the app is inactive, resuming only once it becomes active again.

Debug builds accept `-autolaunch <folder>` to launch a discovered game after the
scene becomes active, for example:

```
xcrun simctl launch booted io.github.alicehub -autolaunch dohnadohna
python3 ios/Tests/test_viewport.py
python3 ios/Tests/test_launch_runloop.py
bash ios/Tests/run-library-checks.sh
```

Dohna Dohna's title screen and first Chinese message have been exercised on the
iPhone 17 simulator. Game files belong outside the repository, then under the
app container's `Documents/Games/<folder>`; no game data is bundled. The test
host originally had no audio output devices, producing AudioQueue error -66680
(`kAudioQueueErr_InvalidDevice`). System 4 opens/reopens output on a worker so
CoreAudio cannot block the engine or foreground hook. A software mixer clock
discards output when callbacks are unavailable, allowing sound completion and
fades to progress even without a device. Both clocks respect scene/focus pause;
device-added and foreground events request another asynchronous open attempt.
System 4 output and System 3 MIDI have also been captured through BlackHole on
the iPhone 17 simulator. Physical-device interruptions/routes remain unverified.

## In-game modifier

The shared native modifier (`xsystem4/src/modifier.c`) is reached from Swift through
`xsystem4/include/modifier_api.h`; Android's JNI exports call the same functions.

- **In game:** a draggable wand button on the engine window opens the modifier panel: MOD cheat-code
  entry with the Android presets (Rance X), live locks (Rance X, Dohna Dohna, Evenicle), one-tap common
  cheats (Dohna Dohna, Evenicle) and the live value readout. Locks persist in
  `Application Support/modifier_config.json`.
- **Launcher:** open a Rance X game's detail screen and choose the save editor to edit the writable fields of its `LocalSaveN.asd` files.
  Each write first copies the file to `<save>.mod.bak`.

Checks: `swiftc -parse-as-library ios/App/ModifierBridge.swift ios/App/ModifierGamePanels.swift ios/Tests/ModifierChecks.swift -o /tmp/modchecks && /tmp/modchecks`.
