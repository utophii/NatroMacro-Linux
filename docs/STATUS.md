# Port status

Updated December 29, 2026. The full port is not yet complete.

| Component | Implementation | Confirmed checks |
| --- | --- | --- |
| Niri and capture | IPC, window selection, multiple capture methods, window position detection | Niri 26.04 window capture and full-screen region capture on DP-2 |
| Wayland input | Virtual keyboard and pointer, key and button release, connection monitoring | Both inventory clicks and five cursor positions passed visual review in each of two full-screen runs at 2560×1440, capture scale 1 |
| Routes and patterns | 91 routes and 12 patterns translated from AHK to Python | 2472 combinations of route, movement method, hive slot, and bee count completed without leaving keys held |
| Images | 248 original PNGs and embedded templates, 1050 names | All original PNGs match the pinned Git tree, all templates decode |
| Drift compensation | Checks NatroTeam's Beesmas flag once per run and adds the winter Supreme Saturator template only when active | Two live Pepper Patch cycles with compensation enabled and Beesmas active. Neither repeated the upper-left wall failure |
| Main cycle | Reset, hive detection, cannon, gathering, sprinklers, return, conversion | Two [reviewed Sober runs](#sober-validation) completed the Pepper Patch walking route, gathering, return to the owned hive and conversion to zero |
| Automatic rejoin | Disconnect and window closure detection, Sober launch, VIP and public servers, hive selection for the session | [Replay and offline checks](#automatic-rejoin). Live rejoin and hive claiming remain unverified |
| Items | Wealth Clock and six dispensers, hotbar slots | Routes and timers, receiving rewards in the game has not yet been verified |
| Memory Match | Five games, board recognition by card layout or title, pair selection, stable reveals and retries for unavailable machines | [Screenshot checks](#memory-match-recognition) and tests for both board sizes, failed clicks and disappearing pairs. A complete in-game run has not yet been verified |
| Planters | 17 field tables, 12 types, fixed fields and nectar-based selection, timers, placement, harvesting, tracking uncertain outcomes | Formulas, selection without duplicates, persistence across restarts, cancellation and rejected placement with simulated responses |
| Quests | Tables for 72 Polar Bear, Black Bear, Bucko Bee, and Riley Bee quests, reading visible titles and progress bars | Four quests and their objectives were recognized in the user's screenshot |
| Interface | Fields, general settings, items, planters, diagnostics, log. The Fields tab has a drift compensation toggle per field and warns that compensation requires the Supreme Saturator | Offscreen Qt launch, saving and restoring each field's compensation setting, and enabled defaults for older configurations |

## Remaining work

- Automatic quest completion and turn-in, quest log scrolling, Brown Bear, and Honey Bee.
- Enemies, Vicious Bee, night events, Mondo Chick, and seasonal events.
- Boosters and related gathering priority scenarios.
- Full Planters+ parity, reading growth bars, manual field rotations, glitter, Puffshroom mode, and importing existing planters.
- Verifying a complete rejoin in Sober, including VIP access, public fallback and claiming a different hive.
- Verifying interruption of long patterns when the backpack fills or game events occur during a pattern.
- Webhooks, charts, and full parity with the original statistics.
- Arch packaging, application menu integration, and validation of the installed build.

## Automatic rejoin

The handler uses the [Roblox deep link format](https://create.roblox.com/docs/production/promotion/deeplinks)
for the BSS place and private link codes. Server share invitations use the navigation URI
from the pinned NatroMacro source. They contain no place ID, so the macro waits for the
BSS HUD before enabling game input. It requires two seconds of consistent window size
and HUD offset with no loading or disconnect marker.

On replay, none of 177 saved Sober frames triggered a disconnect or Claim Hive match.
The reader detected all six sessions with a network disconnect record in 15 BSS sessions
from December 26. The other nine produced no disconnect signal. Niri's live window list
distinguished the open Sober window from an absent ID without changing focus.
Offline tests cover server selection, the loading screen, the bundled Claim Hive template
with an E prompt, all six spawn routes and cancellation. The saved frames contain no
positive example of the Claim Hive prompt.

The December 28 incident recorded an idle disconnect 20 minutes and 16 seconds after
the macro stopped. Sober wrote this as a NetworkClient event with reason
[278](https://robloxapi.github.io/ref/enum/ConnectionError.html). Replaying eight Sober
logs from December 27 and 28 detected all six idle disconnects and one network disconnect.
The reader ignores incomplete records and events preceding a later join.

On December 29 the macro stopped at 06:55:56 Moscow time after a conversion timeout.
Sober logged reason 278 at 07:11:12. The diagnostic frame showed the normal HUD without
a hive prompt. The previous E check matched the Honey counter, and the saved backpack
selection covered part of the world and reported 46.36% with only 1,671 of 112,096,886
pollen. The macro now checks both the corner and fill of E below the counters and
discards out-of-bounds selections for the session.

Replay of 177 frames found 14 E prompts, including two Make Honey prompts and 11 active
conversion banners. Both saved conversion sequences reached the empty instruction with
one E press each. The supplied disconnect screenshot was detected during loading and
conversion. All six idle events in three December 28 and 29 logs were detected.
An offline trace used the bundled respawn landmark for the missing camera angle.
It recovered from a lost prompt and a timeout. After a second failure the trace reached
the first VIP attempt with rejoin enabled and stopped with an error when disabled.
The trace ended before any window action.

On December 29 at 19:18:16 Moscow time, hive confirmation failed while the diagnostic
frame showed Stop Making Honey and zero pollen. Sober logged reason 278 at 19:38:30.
The hive check now verifies the E key, red banner and three-word layout before
accepting an active conversion. The Pollen reader recognises the leading `0/` at
three observed font sizes. Replay of 177 frames found 12 active conversions, two
Make Honey prompts and 68 empty instructions, with no disconnect matches. Both
disconnect screenshots were recognised, including the one with the pointer covering
the top of Reconnect.

An isolated Niri session displayed the saved frames in a Qt window and used the
native input helper and grim. The bundled landmark supplied the missing camera angle.
The window received no E press for the active or empty prompt and one for Make Honey.
Three failed resets with the BSS interface visible reached the first rejoin attempt.
An unrecognised screen blocked recovery. The check stopped before closing a window
or starting Sober.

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

## Memory Match recognition

The detector checks brown card backs and yellow gaps on the same 80-pixel grid used for clicks.
For replay, screenshots of a [partly solved board](https://pbs.twimg.com/media/ExV63DrWYAMY9ss.jpg),
a [Blue Extract reveal](https://dotesports.com/roblox/news/how-to-farm-blue-extract-in-bee-swarm-simulator)
and a [Winter board](https://sportsrant.indiatimes.com/gaming/how-to-access-winter-memory-match-in-bee-swarm-simulator/articleshow/126592265.html)
were centred and resampled to the game's original spacing.
All three were recognized as five-column boards. The previous detector missed two and
accepted the other as either width. Tests also cover four-column boards without a readable title.

Neither board size matched any of 177 saved Sober frames without an open game board.
These included a Normal machine with a red cooldown timer and no E prompt. Replaying that
frame produced no key presses and scheduled a retry in five minutes without recording a game.

On December 28, replaying 177 Sober frames with the E key corner and fill checks retained
14 visible prompts and rejected 63 matches on the Honey and Pollen bars. Restricting night
confirmation to exact ground colours in the lower centre reduced matches from 111 to 14.
The retained frames show snow at the hive at night. Grass at night remains unverified in game.

The saved Night failure frame shows the normal HUD without a board. The frame before
activation was unavailable, so the replay used an E prompt from another interaction
followed by the failure frame. The macro checked 25 frames over five seconds, sent no
mouse clicks and scheduled Night for retry after five minutes. A route trace using
the bundled respawn landmark and saved HUD frames continued to Extreme. Replaying
daylight after the reset skipped the Night route entirely. The route and recovery
still need a live check.

## Sober validation

On December 27, 2026 (Moscow time), two `validate-game` runs passed all five automatic checks
and screenshot review. Both used Sober full-screen on DP-2 at 2560×1440, capture scale 1,
Niri 26.04, hive slot 1, base speed 29 and dynamic speed. Each run reset once, walked to
Pepper Patch, placed a Supreme Saturator, gathered with `e_lol` and drift compensation enabled,
then walked back to the same hive without a fallback reset.

| Local report | Gathering | Pollen at the hive | Pollen during conversion | Final pollen |
| --- | ---: | ---: | ---: | ---: |
| `run-ilwdsear` | 68.029 s | 163,799,490 | 46,262,732 at 174.4 s | 0 |
| `run-qn81k7sr` | 60.425 s | 116,350,194 | 40,950,826 at 134.7 s | 0 |

Both runs started with zero pollen. The inventory opened and closed on click. The arrow tips
visually aligned with (384, 288), (2176, 288), (1280, 720), (384, 1152) and (2176, 1152).
Additional `review-*.png` screenshots taken during these runs show the character moving through
the flowers, the return past the red cannon and the falling pollen counter. Their filenames
give elapsed seconds from the start of each run. The final frames show the empty-backpack
instruction. The reports retain the command's `needs_review` status. This section records the
review outcome. The reports and screenshots stay under `~/.local/state/natro-linux/validation/`.

Validation used the standard Pollen reader. On replay, the saved custom backpack region
reported 81.46% for both the full and empty hive frames of `run-qn81k7sr`. The Pollen counters
above were read directly from the screenshots. At this size the saved region now falls
outside the Pollen counter, so normal runs use the standard reader.

The fifth run, `run-kuu0qgy2`, stopped near the red cannon on return when the buff sample
exceeded two seconds. Six captures per method on the same full-screen window gave median
times of 965 ms with Niri window screenshots and 71 ms with `grim -g`. When Niri omits the
tile position, a focused, non-floating window whose tile and client exactly fill the output
with zero offset now uses the output origin. The two-second safety limit stays in effect.

The sixth run, `run-mvrbicnu`, stopped at the inventory check. Absolute pointer moves left
the cursor stationary until a relative move restored positioning. The cause remains unknown.
The next two full-screen runs passed. A later windowed attempt, `run-okju6hn3`, lost focus
before the pointer checks. A full windowed cycle and other display scales remain unverified.

The December captures showed wider buff labels at 1440p. Several visible haste multipliers
read as ×1. If the upstream templates miss, the reader now checks the foreground pixel counts
across twelve rows of the complete multiplier. The second successful run recorded ×2 through
×9. One animated ×9 in `buffs-021.png` briefly read as ×1 at the bottom of the capture strip.
The one-pixel adjustment for that case was verified by replaying the saved strips after the
live run. The two cycles verify gathering during Beesmas. The screenshots do not establish
which template controlled each individual correction.

### Earlier validation and diagnostics

Initial BSS recognition no longer depends on an open menu.
It passes on the provided frames with the quest log both open and closed.
A screenshot from another game is rejected. Automated tests cover rejection
before creating an input device, retrying capture after focusing the window, and saving diagnostics
after releasing keys and buttons.

On November 24, direct Niri and Wayland access was checked again and rejected by the sandbox
with `Operation not permitted`. No live cycle or pointer validation is claimed from that check.
Pointer calibration now refreshes window geometry before moving the cursor and rejects focus,
output, or size changes during calibration. Synthetic tests cover scaling, negative monitor
origins, stale geometry, cancellation, and evidence reporting.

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
did not agree on the window position. Niri 26.04 omitted tile coordinates for this smaller window,
so patch matching was the only position source. The seven sample tiles were pixel-identical across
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
strips, so the next run records what the sampler saw. All 104 automated tests passed at that point.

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
placement, and nothing in the buff bar. One search took about 6 ms on the saved frames.
Slow capture can still cause overshoot because each axis key is released at the box edge.
