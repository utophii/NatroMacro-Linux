# Natro Linux

A native port of NatroMacro for Arch Linux, Wayland, Niri, and Sober Flatpak.
Built with Python, Qt/PySide6, and small C modules for Wayland and image matching.

**This is a development build. Full feature parity with NatroMacro has not yet been achieved.**
See [docs/STATUS.md](docs/STATUS.md) for the current implementation and verification status.

## Running from this directory

```bash
cd ~/NatroMacro-Linux
make -C native
python -m natro_linux ui
```

Requires Python 3.11+, PySide6, NumPy, Niri, grim, and Sober Flatpak.
Building the C modules requires a compiler, make, wayland-scanner, and the Wayland and xkbcommon headers.
AutoHotkey, Wine, X11/XTest, and OpenCV are not used.

Before running the macro in the game, enter your actual hive slot, bee count, and base movement speed.
Choose a field, pattern, and duration in the field settings tab. The defaults are examples.
Use the save settings button to store your configuration separately from the source files.

The macro focuses Sober. Execution stops if the game loses focus.
After resuming from a pause, the cycle restarts from the hive. The native helper releases held keys
and buttons when the connection closes or the executor sends no messages for two seconds.

If any field uses drift compensation with a moving pattern, the macro checks
[NatroTeam's Beesmas flag](https://raw.githubusercontent.com/NatroTeam/.github/main/data/beesmas.txt)
once per run in the background. During Beesmas, it looks for both the standard and winter
Supreme Saturator and selects the match nearest the centre of the search area.
If the check fails or is still pending when gathering starts, the macro logs the failure
and uses only the standard template for that run.

Movement buffs are read in a separate thread, so Niri capture does not block key release at the end
of a movement step. If the data is more than two seconds old, movement stops with an error.
For wider haste labels seen in Sober at 2560×1440, the reader checks the foreground pixel counts
of all twelve text rows when the upstream digit templates miss.
Speed entries in the log show the calculated value and changes in detected buffs, not a measurement
of actual movement. The distance calculation includes the initial 0.125 studs from the original `Walk()`.

Control commands for use from another terminal:

```bash
python -m natro_linux status
python -m natro_linux pause
python -m natro_linux resume
python -m natro_linux stop
```

You can bind these commands to keyboard shortcuts in your Niri configuration.
The application does not modify the compositor configuration automatically.

## Automatic rejoin

Start the macro in BSS with your hive already claimed. Under **Настройки → Автоперезаход**,
choose **Публичный сервер** or **VIP-сервер**. The default is **Выключен**.
For VIP, paste a Roblox server invitation into **Ссылка на VIP**. The macro accepts
`https://www.roblox.com/share?code=…&type=Server` and BSS game URLs with
`?privateServerLinkCode=…`. Both codes must contain 32 letters or digits.
The link is stored in the local configuration file. Keep that file private.
For CLI runs set `reconnect` to `true` and use an empty `server_url` for public servers.

If Sober closes or Roblox disconnects, the macro releases input, closes the tracked
window if it is still open, then starts Sober through Flatpak. It checks the disconnect
dialog and watches for new network and idle disconnects in Sober's local log when available.
Switching focus away from an open game still stops the macro. Keep only one Sober
window open. To leave the game intentionally, stop the macro first.

Each attempt allows up to two minutes for BSS to load. After three failed VIP attempts
the macro tries public servers up to three times. Public mode goes straight to those
three attempts. After the BSS interface stabilizes, the macro checks your preferred
hive first and looks for a free one if necessary. It resumes the interrupted field
from the confirmed hive. The slot used for routes changes only for the current game
session. The next rejoin starts with the saved server and hive preference.

After a reset the macro aligns the camera and checks the hive prompt. If it sees
**Stop Making Honey**, it follows the conversion already in progress without pressing E.
The standard Pollen reader checks for a leading `0/` when the bar has no readable fill
colour. Three consecutive low readings can finish the backpack check even if the bees
are still converting a balloon.

If the hive prompt disappears for three consecutive checks, Make Honey never starts,
or conversion times out, the macro checks that the BSS interface is still visible.
It then resets to the hive and retries conversion once. Three unsuccessful resets
or a failed conversion retry can trigger the server sequence above. Both failures
share a limit of one automatic rejoin per completed gathering cycle. The macro stops
if rejoin is off, the BSS interface cannot be verified or the limit has been reached.
An actual disconnect is handled separately, even after this limit has been reached.

Automatic rejoin is experimental. The full disconnect, launch and hive claim sequence
has not yet been verified in a live game.

## Checking image recognition

```bash
python -m natro_linux doctor --check-input
python -m natro_linux snapshot /tmp/natro-bss.png --focus
python -m natro_linux inspect /tmp/natro-bss.png
```

`doctor --check-input` creates and closes virtual devices without sending game input.
`snapshot --focus` focuses the window and saves a screenshot.
`inspect` reads a saved PNG and reports BSS recognition, the disconnect dialog, the hive
prompt (`make`, `active`, `empty` or `null`), Pollen, buffs, nectar and visible quests.
It does not connect to Wayland or send input.

BSS recognition does not require an open game menu. It checks the Pollen label and the layout
of both top panels, Honey and Pollen. After focusing the window, recognition is attempted up to
three times without sending game input.

Failed initial recognition saves `unrecognized-bss.png` in the state directory.
Subsequent errors save the most recent available frame as `last-error.png` and an error report
as `last-error.json`. The log includes the frame path and age. Saving these diagnostics does not
capture a new frame or change focus. The default state directory is `~/.local/state/natro-linux`.

Niri 26.04 can omit tiled window coordinates. If the focused Sober window and its tile both
fill the output with no offset, capture uses the output's logical origin and `grim -g`.
For smaller windows without coordinates, capture uses `grim -T`, falling back to
`niri msg action screenshot-window` when necessary. The latter replaces the clipboard contents
with the screenshot. In this case mouse positioning matches patches between the window and
monitor screenshots. The `snapshot` command reports which capture method was used.

The current templates expect the original game UI size. Start with a capture scale of 1.
Restart the macro after resizing the window or moving it to another monitor.

## In-game validation

Close the macro UI, open BSS in Sober, turn off Roblox Performance Stats so the movement buff
icons remain visible, and run this from your regular Wayland terminal:

```bash
python -m natro_linux validate-game
```

This sends real game input. It opens and closes the inventory, records the cursor at five
positions, resets to the owned hive, follows the first configured field route, places the
configured sprinklers, gathers for approximately 60 seconds, walks back, and converts.
The duration is checked between patterns, so a long pattern can extend gathering.
The saved hive slot, speed, buffs setting, field, and pattern are used. Validation uses the
standard Pollen reader and disables collections, Memory Match, planters, and timed hotbar items.
It leaves the saved configuration and normal statistics unchanged.

`inspect` and normal runs use a saved backpack region only when it fits inside the Pollen
counter at the current window size. Otherwise the macro logs the fallback to the standard
reader and `inspect` reports `backpack_region_ignored`. The selection stays saved for other
window sizes. To use the standard reader for every window,
choose **Калибровка → Убрать область рюкзака** and save the settings.

Keep Sober focused while it runs. `Ctrl+C` or `python -m natro_linux stop` stops the test.
The default overall timeout is 900 seconds. Optional arguments are `--seconds 60`,
`--timeout 900`, and `--output /tmp/new-validation-directory`. An output directory must be new.

The command prints the path to `report.json`. By default, each run gets a separate directory
under `~/.local/state/natro-linux/validation`. It contains the effective settings, JSONL events,
phase screenshots, cursor screenshots with expected hotspot coordinates in the report,
the buff icon strip each time the detected movement buffs change, in `buffs.jsonl` and
`buffs-NNN.png`, and failure diagnostics. Screenshots can show player names and chat. Niri screenshots replace
clipboard contents. Cursor screenshots use native output resolution, with target coordinates
converted to that resolution for review.

`needs_review` means the controller finished and its automatic checks passed. It does not
mean the in-game validation passed. Review the cursor positions, actual field arrival,
Pollen increase during gathering, walking return to the owned hive, and conversion to zero.
A fallback reset during the walking return is a failed check even if conversion later succeeds.
Exit code 0 means evidence is ready for review, exit code 1 means failure, cancellation, or timeout.

## Memory Match

For Night Memory Match the macro checks the ground colour below the centre of the
screen and confirms that it is still night before leaving the hive.
At each machine, the macro checks for an open board or the E key below the Honey and
Pollen counters. The solver checks the grid of 16 or 20 cards as well as the window title
so it can recognize the board when Sober renders the title in a different font.

If neither the board nor the E prompt appears within five seconds, the macro skips that
game. After pressing E, it waits 1.5 seconds and checks for the board for up to five
seconds. If it still sees the normal game HUD with no cards, it skips the game.
Either skip lets the cycle continue and schedules a retry after five minutes without
recording a completion. If the screen is unrecognized or cards are visible but the
board cannot be confirmed after E, the macro stops before clicking any cards.

If a card does not reveal or its item cannot be read, the solver continues with other cards.
Unread cards are not stored as items and can be revisited after the others. A failed read does
not count as a matched pair or end the last chance prematurely. Retries remain bounded for a
completely unresponsive game window.

## Planters

The planter settings tab supports fixed fields and selection based on nectar.
In fixed-field mode, each of the three slots repeats its selected planter and field after harvesting.
In nectar mode, select the planters you own, the allowed fields, and your nectar priorities.
Planter selection uses NatroMacro's field bonus tables. Harvest timing is calculated from nectar
levels, full growth time, or a specified interval in hours.

Planters already placed manually are not imported automatically.
Glitter, field rotations within a single manual slot, and Puffshroom mode have not yet been ported.
The placement and harvesting cycle has only been tested with simulated recognition results.

State is saved before placement and harvesting. If execution stops during an unconfirmed action,
the slot is marked `uncertain` and remains occupied. To reconcile it, first check the planter
in the game, then close the application and use one of these commands:

```bash
python -m natro_linux planters
python -m natro_linux planter-reconcile 1 --remaining-hours 2
python -m natro_linux planter-reconcile 1 --collected
```

`--remaining-hours` sets the time remaining until harvest. `--collected` removes the record of a
planter that has already been harvested. These commands only update local records and do not
interact with the game. They cannot run while the application is open.

## Data and reproducibility

The upstream source is pinned to NatroMacro commit `094f9c7b97e27f05e23f04beebecb7396bff5fd9`.

```bash
python tools/fetch_assets.py
python tools/extract_assets.py
python tools/extract_game_data.py
python tools/port_routes.py
python -m unittest discover -s tests -v
```

The downloader verifies each original PNG against its Git blob SHA-1, resumes missing downloads,
reports progress, and enforces a deadline for each request process, including DNS resolution.
Existing source files with mismatched checksums are not overwritten.

The index contains 1050 template names. When building the working copy of `BLove.PNG`, the extractor
removes a malformed `sBIT` metadata chunk. This chunk must contain four values for RGBA, but the
original contains three. Other chunks, including the compressed pixel data, remain unchanged.
See the [PNG specification](https://www.w3.org/TR/png/#11sBIT).

Configuration: `$XDG_CONFIG_HOME/natro-linux/config.json`, defaulting to `~/.config/natro-linux/config.json`.
State: `$XDG_STATE_HOME/natro-linux/state.json`, defaulting to `~/.local/state/natro-linux/state.json`.
Both files are written atomically. IPC files are located in `$XDG_RUNTIME_DIR/natro-linux`.

## Attribution

Routes, patterns, images, and game tables are derived from
[NatroTeam/NatroMacro](https://github.com/NatroTeam/NatroMacro), licensed under GPL-3.0.
The `upstream` directory preserves the source files, and manifests record the origin of the data.
[Macro-Nation](https://github.com/IAmRobloxScripter-code/Macro-Nation) was reviewed as a reference
project. Its code is not included in this port. Wayland protocol license notices are preserved in the XML files.
