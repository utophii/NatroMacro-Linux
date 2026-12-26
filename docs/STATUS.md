# Port status

Updated December 26, 2026. The full port is not yet complete.

| Component | Implementation | Confirmed checks |
| --- | --- | --- |
| Niri and capture | IPC, window selection, multiple capture methods, window position detection | The user captured Sober on Niri 26.04 using `screenshot-window` |
| Wayland input | Virtual keyboard and pointer, key and button release, connection monitoring | November 24 live run opened and closed inventory by clicking. Five cursor screenshots visually agree with their targets at capture scale 1 on DP-2. Other layouts remain unverified |
| Routes and patterns | 91 routes and 12 patterns translated from AHK to Python | 2472 combinations of route, movement method, hive slot, and bee count completed without leaving keys held |
| Images | 248 original PNGs and embedded templates, 1050 names | All original PNGs match the pinned Git tree, all templates decode |
| Drift compensation | Checks NatroTeam's Beesmas flag once per run and adds the winter Supreme Saturator template only when active | Live flag request, offline fallback, both templates and 24 saved frames. Live winter gathering remains unverified |
| Main cycle | Reset, hive detection, cannon, gathering, sprinklers, return, conversion | November 24 live run reached the owned hive after reset but failed prompt recognition. Fixed recognition against the saved frame. The November 29 runs recognized the hive prompt live. The fourth run reached Pepper Patch, placed the sprinkler, and collected pollen, but drift compensation walked the character into the field's upper-left wall. A complete in-game cycle still needs a new run |
| Items | Wealth Clock and six dispensers, hotbar slots | Routes and timers, receiving rewards in the game has not yet been verified |
| Memory Match | Five games, memory of revealed cards, pair selection, waiting for stable reveals, handling disappearing pairs | The window and 16 closed cards were recognized in the user's screenshot. Failed clicks and disappearing pairs were tested. A complete in-game run has not yet been verified |
| Planters | 17 field tables, 12 types, fixed fields and nectar-based selection, timers, placement, harvesting, tracking uncertain outcomes | Formulas, selection without duplicates, persistence across restarts, cancellation and rejected placement with simulated responses |
| Quests | Tables for 72 Polar Bear, Black Bear, Bucko Bee, and Riley Bee quests, reading visible titles and progress bars | Four quests and their objectives were recognized in the user's screenshot |
| Interface | Fields, general settings, items, planters, diagnostics, log. The Fields tab has a drift compensation toggle per field and warns that compensation requires the Supreme Saturator | Offscreen Qt launch, saving and restoring each field's compensation setting, and enabled defaults for older configurations |

## Remaining work

- Complete in-game validation of the main cycle and mouse positioning in Sober.
  The `validate-game` command now records one cycle, five cursor positions, inventory clicks,
  and screenshots for review. Pointer checks passed visual review in the first live run.
  The main cycle still needs a complete run. The fourth live run reached the field and
  gathered, then drift compensation steered into a wall, see below.
- Automatic quest completion and turn-in, quest log scrolling, Brown Bear, and Honey Bee.
- Enemies, Vicious Bee, night events, Mondo Chick, and seasonal events.
- Boosters and related gathering priority scenarios.
- Full Planters+ parity, reading growth bars, manual field rotations, glitter, Puffshroom mode, and importing existing planters.
- Fixing and validating reconnection in the game. The current preliminary implementation is disabled by default.
- Verifying interruption of long patterns when the backpack fills or game events occur during a pattern.
- Webhooks, charts, and full parity with the original statistics.
- Arch packaging, application menu integration, and validation of the installed build.

## Image search audit

Inventory labels now use upstream direction 5, selecting the top match in the leftmost column
regardless of scroll direction. Dialogs and No buttons use direction 3, selecting the rightmost
match on the bottom row. Yes uses direction 2, selecting the leftmost match on that row.
The searches use upstream's dialog and confirmation regions. Presence checks that only need
a yes or no answer can stop at any match.

Upstream also uses direction 2 to locate the bottom of the inventory and directions 5 and 8
to measure planter growth bars. The port currently scans the available inventory height
and schedules harvests with timers. These two measurements remain unported.

Tests with competing copies of the original templates verify the selection order. All 17 item
positions found in three saved inventory captures were unchanged. None of the 24 saved phase
frames produced a dialog or confirmation match. Live button selection remains unverified.

The Beesmas check read `1` from NatroTeam's `beesmas.txt`. With DNS blocked, the engine logged
one failure and kept the standard template. Replaying all 24 saved phase frames in both modes
found the placed saturator at (1315, 739) in Pepper Patch. The winter template also matched
seven connection or menu frames, where drift compensation does not run. These captures do
not show a winter saturator. Tests use the bundled winter image to check the HUD cutoff and
selection between competing templates.

## Validation limitations

The development sandbox cannot connect to Niri or Wayland session sockets.
The user ran capture and device creation checks from a regular terminal.
The BSS screenshot was checked locally without sending game input. This confirms recognition
of that specific frame, not successful route execution, planter placement, or quest completion in the game.

The user's saved screenshots are not included in the project source or test fixtures.

Initial BSS recognition no longer depends on an open menu.
It passes on the provided frames with the quest log both open and closed.
A screenshot from another game is rejected. Automated tests cover rejection
before creating an input device, retrying capture after focusing the window, and saving diagnostics
after releasing keys and buttons.

On November 24, direct Niri and Wayland access was checked again and rejected by the sandbox
with `Operation not permitted`. No live cycle or pointer validation is claimed from that check.
Pointer calibration now refreshes window geometry before moving the cursor and rejects focus,
output, or size changes during calibration. Synthetic tests cover scaling, negative monitor
origins, stale geometry, cancellation, and evidence reporting. These tests do not substitute for
the pending complete cycle.

The first live report, `run-xdbwg0kj`, stopped before travelling to Pepper. Its final frame
shows the owned hive and the empty-backpack instruction beneath Roblox's translucent performance
statistics overlay. The overlay dimmed white glyphs to grey, which the previous detector rejected.
The detector now accepts neutral grey strokes while still requiring both template shapes, their
relative positions, and the blue banner. It accepts that failure frame and rejects all four earlier
frames in the report where the instruction is absent. All 96 automated tests pass.

Turn off Roblox Performance Stats before validating movement. The overlay also covers movement
buff icons, so zero detected buffs with that overlay visible is not evidence of unbuffed speed.
The five cursor screenshots were reviewed visually, not by an independent cursor-coordinate API.

The second live report, `run-biumwrku` on November 29, recognized BSS and the empty-hive
instruction in its first frames, with Performance Stats off and two haste buffs detected.
It stopped 7 seconds in, before the first inventory click, because the window and output captures
did not agree on the window position. Niri 26.04 reports no tile coordinates for any window here,
so patch matching is the only position source. The seven sample tiles were pixel-identical across
the run's window captures, so game animation did not cause the mismatch. The output capture was
not saved, so the cause is unknown. A fresh capture pair of the same window a few minutes later
gave six of seven tiles agreeing on offset (0, 50), the position found in the first run.
Pointer positioning now retries the match up to three times with fresh captures and a cancellable
0.3 second wait, still requiring two agreeing tiles each time. When all attempts fail, it saves
`locate-window.png`, `locate-output.png`, and `locate.json` with per-tile matches next to the
other diagnostics. Three consecutive live calls of the updated matcher, without game input, returned
the expected geometry. All 100 automated tests pass. The retry has not yet been exercised in a live run.

The third live report, `run-z3k88v14` on November 29, passed both inventory clicks, reset to the
owned hive, recognized the empty-hive instruction, skipped conversion with an empty backpack, and
started the Pepper route. The character got stuck during the ascent and never reached the field.
The run ended about 95 seconds in when Sober lost focus. The visible haste icon showed x10 at the
hive and x3 to x4 near the end, but the detector reported one haste plus coconut haste, speed 42.9,
and for 18 seconds of the ascent no buffs at all, speed 29. Upstream finds the one-pixel haste strip
with Gdip_ImageSearch direction 6, leftmost column then bottom-most row. The port used the
row-major first match. On Sober the strip matched four rows of one icon. The top row gave a wrong
icon size, so the next search found the same icon again as coconut haste and the stack digit box
missed the digit. With the upstream direction, all 18 frames of the three reports now read as their
visible icons show, x10, x3, x4, x6, or no haste when the performance overlay hid the icons.
No coconut haste is reported. The 18 seconds without detected buffs are not explained by these
frames, because nothing was captured during that interval. Validation now saves the 30-pixel buff
strip as `buffs-NNN.png` and a line in `buffs.jsonl` whenever the sampled buffs change, up to 300
strips, so the next run records what the sampler saw. All 104 automated tests pass. The corrected
route speed has not yet been exercised in a live run.

The fourth live report, `run-iel5zdja` on November 29, reached Pepper Patch after the haste fix,
placed the Supreme Saturator, and raised Pollen to about 1.7 million in 54 seconds of gathering.
The character then walked to the upper-left corner and gathered against the wall until the user
stopped the run. The port's drift compensation searched the whole frame for the saturator at
tolerance 30 and kept the first 25 row-major matches. In every frame of the run all 25 were in the
buff bar at the top left, so compensation held W and A for up to six seconds after each pattern.
Upstream `nm_LocateSprinkler` captures from 75 pixels below the HUD offset, uses variation 50,
searches outwards from the centre, and adds the winter template only during Beesmas.
`nm_fieldDriftCompensation` releases each axis key once that axis enters the centre box, stops
after about six seconds, and waits half a second for a lost saturator to reappear. Upstream skips it
for the Stationary pattern. The port now follows all of this, with the nearest match to the centre
of the captured area standing in for the pinwheel order. On the saved frames of all four reports,
the new search finds only the placed saturator, at (1315, 739) inside the centre box right after
placement, and nothing in the buff bar. One search takes about 6 ms. Window capture latency
during compensation was not measured, because Sober was closed. A slow frame can only make the
character overshoot the centre box, since keys are released at the box edge and never reversed.
All 112 automated tests pass. Compensation has not yet been exercised in a live run.
