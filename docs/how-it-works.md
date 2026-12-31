# How Cutline works

Cutline turns a design into a Graphtec command stream, decodes that stream
back and measures it, and only then sends it to a cutter. Every route to the
cutter, from either window or the command line, goes through the same builder
and the same checks.

```
artwork or layout ──▶ job.build ──▶ verified Job ──▶ transport ──▶ cutter
                        │  lay out the sheet, place the marks
                        │  build the byte stream
                        │  decode it and measure it
                        └─ prove the checks can fail
```

A job that fails a check is refused, with the check named. No check is
downgraded to a warning to let a job through.

The Qt and GTK windows are two front ends over one engine. Anything that
decides what is sent (job building, verification, connections, tool labels)
lives in shared modules, so behavior that differs between the windows is a
bug. `cutline cut --dry-run` builds and verifies a real job without opening a
connection, and `tools/run-tests.sh` runs entirely offline.

| Area | Modules |
|---|---|
| Layout and marks | `geometry.py`, `regmarks.py`, `sheet.py` |
| Files | `importer.py`, `template.py`, `studio3.py`, `studio3_document.py`, `studio3_derived.py`, `pixscan.py` |
| The cut stream | `graphtec.py`, `job.py`, `actions.py` |
| Verification | `verify.py` |
| Materials and tests | `presets.py`, `materials.py`, `testcut.py`, `starting_guide.py` |
| Connections | `transport.py`, `rfcomm.py`, `ble.py`, `cutters.py` |
| Front ends | `cli.py`, `qt_gui.py`, `qt_design.py`, `gui.py`, `editor.py` |

## Sheets, layouts and registration marks

**Layouts match Silhouette Card Maker exactly.** `geometry.py` reimplements
Card Maker's layout algorithm, including its rounding to whole pixels at
300 ppi. All eight published combinations of sheet, card and orientation match,
grid and mark arm length, to two decimals (checked 2026-11-07, held by a
test). Computing in floats instead moves the arms in the third decimal.

The default is Letter or A4, eight up, landscape. At the standard 10 mm mark
inset, nine-up fits only with a 3.5 mm inset, or on Legal portrait.
`cutline layouts` prints the whole table.

**Standard portrait (9 cards)** is the second card layout preset, beside the
landscape default. It is Card Maker's borderless standard sheet: 3×3, portrait,
marks at the 3.5 mm inset, 3 mm corners. The layout engine places the cards
within 0.04 mm of the bundled borderless templates on Letter and A4 (checked
2026-12-02, held by a test). The automatic arm search gives 7.25 mm on Letter,
but Card Maker prints 7.45 mm (10.5 mm on A4), and the arm is part of the scan
command, so a standard portrait sheet at 3.5 mm takes the arm from the bundled
template, as the landscape sheets do. Studio refuses a mark inset under 10 mm,
so Card Maker's borderless guide declares the media 13 mm larger and places
the sheet 6.5 mm in from the mat grid. Cutline sends the scan itself and does
not need that. Whether the Cameo finds marks 3.5 mm from the paper edge is
untested; see [status](status.md).

**Marks follow Card Maker's code, not its prose.** The specification puts the
square's center at the inset; the code, which its published templates were cut
against, puts the corner there. Cutline follows the code.

**The arm length is part of the scan command**, so it has to match what was
printed. Printed-sheet presets pin it: 8.0264 mm on Letter. Rounding that to
8 mm once selected a different registration sequence from the one Studio was
captured sending (2026-11-18).

**Mark limits** live in one place, `regmarks.py`, which Page Setup and Send in
both windows, the command line, the job builder, the print export and the
project reader all read. Until 2026-12-10 they were Card Maker's: inset 2 to
40 mm, a fixed 5 mm square, lines 0.5 to 1.0 mm, arms 5 to 20 mm, L marks
placed by their center lines. They now also take an inset of 0, lines up to
1.5 mm, a 6 mm square and L marks placed by their outer edge, which is
StencilCraft's print-and-cut sheet ([StencilCraft documents](file-formats.md#stencilcraft-documents)).
Those values are **never cut-tested** (2026-12-10; checked only by decoding
the stream and comparing with StencilCraft's own output). They are allowed,
and every place a job is described (the command line summary, Send in both
windows, Page Setup) warns: the sensor may not find the marks, run Test
Registration on scrap first. The command line's `--mark-inset` and
`--mark-insets` go further, to the 86.36 mm the job builder takes, as they did
before 2026-12-10; past 40 mm they carry the same warning, and a dry run with a
warning ends by saying so, not with "everything checks out". The warning also says what the cutter is not
told: no command carries the square's size, models other than the Cameo 4
are sent the reference 20 mm arm and 0.5 mm line, and the inset is told only
as where to start searching. An L placed by its outer edge is measured, in
`TB123`, to its center lines, as every sheet Cutline has cut is; whether the
cutter expects that or the outer edge (0.75 mm apart for a 1.5 mm line) is
the open question a test cut must answer. Values inside the old limits build
byte for byte the same streams as before (checked on twelve jobs, 2026-12-10).

**Cards near a mark.** Every full Letter and A4 layout puts three cards within
about 1.2 mm of a mark (measured 2026-11-07). Only the one by the bottom-left
mark needs covering: the Card Maker guide covers that card alone, and in use
the other two scan fine almost every time (operator's report, 2026-11-24). So
the preview labels just the bottom-left card "Cover during scan", and the
others are listed only when a scan fails, as places to look. This is a hint,
not a refusal. A stricter rule still refuses any card inside a mark's own
zone. That rule rejects some of Card Maker's own layouts, but loosening it
was tried and reverted (2026-11-15), because nobody here has measured where
the sensor's limit actually is.

**Printed sheets.** `sheet.py` measures the marks on a printed PDF. On a real
print all three were within 0.03 mm of their template positions (2026-11-17).
On double-sided sheets the marks go on the front only, and a front/back
offset is a printing fault the cut cannot fix. Silhouette Card Maker's
[alignment guide](https://alan-cha.github.io/silhouette-card-maker/docs/offset/)
covers correcting it at the printer.

## The cut stream

Silhouette cutters speak Graphtec's GP-GL, which the vendor does not publish.
Every command byte in `graphtec.py` comes either from
[inkscape-silhouette](https://github.com/fablabnbg/inkscape-silhouette)
(recovered from Studio's USB traffic) or from a capture of Studio made here,
and each one cites its source. Values whose meaning is unknown (`TB99`,
`TB55,1`, the force command sent twice) are sent exactly as Studio sends them
and labeled unknown. Force and speed are unitless indices.

The essentials: one unit is 0.05 mm; commands end with `ETX`; moves and draws
take **y, x**; and after a successful scan, (0, 0) is the top-left mark.

**Registration** uses the sequence Studio sent to a Cameo 4 (firmware 1.20),
captured on 2026-11-17, sent verbatim for that geometry. It differs from the
earlier sequence in several ways at once, including registering *before*
sending blade settings. With it, a registration run from Linux found the marks
on a printed sheet in 14.5 s. Which change made the difference is not known.
The capture is kept as
[`tests/fixtures/usb/cameo4-studio-registration-2026-11-17.tsv`](../tests/fixtures/usb/cameo4-studio-registration-2026-11-17.tsv),
and a test compares Cutline's setup against it. Studio's own scan failed twice
on that sheet before succeeding, with an identical command each time.

**Tools.** Cutline reads which tool sits in each holder once per connection
and on Check Status, never during a job. Blade depth is an AutoBlade command,
so it is switched off when holder 1 reports another tool, and the transport
refuses a job that still carries it. The Cameo 4's tool detection can flicker
between readings; Studio's polling shows the same.

**Cut options taken from Studio's stream** (captured 2026-12-10; see
[How Studio was studied](studying-studio.md)). None of these adds a command
byte. A dashed line style cuts as separate open dashes with Studio's lengths,
the pattern running on around corners from the path's start. Cut Edge, a
layer option, sends the outline of the union of the layer's solid Cut objects
of each line color, holes included. Pause after cutting, also per layer, adds
a pause step after the layer's group: the sender waits for the cutter to
finish, then stops until Resume (Enter on the command line), and a sender
without Pause and Resume refuses the job before writing anything. Software
Overcut starts each closed contour 0.1 mm early along its first edge and ends
it 0.1 mm late along its last. It is on by default, as in Studio. The verifier
takes those two leads off before it checks that each contour closes and has
the right size, so neither check is lost. A preset
saved before the option existed has no setting for it, so it gets the default,
and the job warns about it until the preset is saved again or the option is
turned off.

**Staged Passes** run each group over the same paths in ordered stages
(`Stage 1`, `Stage 2`, ...), using no new command bytes (2026-11-20). Each
stage becomes one settings block in the grouped Send stream, so a sheet is
registered once and any pause after a design layer occurs after its final
stage. Path order and direction options apply within each stage. **Passes**
stays the total count: earlier stages store their own pass counts and the
final stage uses the remaining passes. Ordinary force, speed, and depth overrides
apply to the final stage. Older two-stage presets expand to two stages.
Per-stage AutoBlade depth is off by default behind **Allow different blade
depths (advanced)**; when enabled, each stage can send its own depth only if
the final stage sends an AutoBlade depth (never with Manual depth, holder 2,
or a non-AutoBlade tool).

**Calibration.** Two corrections, as in Studio. The machine's own, under
Machine Calibration or `cutline calibrate`, lives in the cutter: an offset
written with `TB72` and a distance adjustment written with `FB`, each read
back with `TB71` or `FA` before Cutline reports success. A calibration sheet
with eight crosses, saved as a one-page PDF at the paper's exact size by a
standard-library writer, is scanned by its registration marks and cut with a
square in each cross's corner. Each cross carries two rulers, ticked every
0.5 mm within 3 mm of the center and every 1 mm out to 5 mm: the X scale
hangs below the horizontal arm, where the square's right edge meets it, and
the Y scale points right of the vertical arm. Positive X moves cuts right and
negative moves them left (confirmed on paper on a Cameo 4, 2026-12-04; Y and
distance stretch are not yet confirmed on paper). The distance lines are cut
200 mm apart across and along the mat on an unregistered sheet. An offset
entered with one already stored is added to it, or replaces it with the
exact-total switch. In the windows the two distances are ruler readings as
Studio's are, 200 mm meaning no adjustment, and replace what is stored; lines
cut again with an adjustment stored are measured through it, so that adjusted
measurement has its own section and is added. On the command line
`calibrate distance` adds unless `--absolute` is given. Both sheets go
through the usual job checks and are cut with no Cutline offset applied.

Cutline's own offset is the older, separate correction: a fixed shift added
to every job on this computer. The verifier subtracts it again before
measuring, and tests check that it shifts the whole sheet uniformly without
scaling it.

**Kerf** (2026-12-10) is a cut setting in Send: Kerf (mm) under Blade in Cut
Settings, for each tool holder, and in More Cut Options a kerf saved for each
kind of blade
(`blade_kerf_mm` in the settings file). Every kerf is 0 until set, so a cut
follows the drawn lines as Silhouette Studio's does: Studio's material
settings (the bundled `condition.csv` snapshot) have no kerf field. When the job is built, each object's
closed contours are offset by half the kerf, outlines outward and holes
inward, with Miter, Round or Bevel corners. Score lines, open lines and the
generated card layout are never moved. Only imported files and Design's
objects are. The verifier checks the moved paths like any others. No
compensated cut has been measured on a cutter yet. How the offset follows
StencilCraft's own kerf is in [File formats](file-formats.md#kerf).

## Verification

Before a job is sent, `verify.py` decodes the stream and checks the blade
settings at every cut, every card's position and size on every pass, closed
loops, path counts, cuts inside the registered area, and the registration
preamble. On the Letter 3×3 job the decoded cards were within 0.031 mm in size
and 0.023 mm in position, against a 0.12 mm tolerance (2026-11-07).

**The checks prove themselves on every build.** `verify.liveness_failures`
breaks the real stream in several ways, one per check: wrong force, card
moved, path deleted, preamble removed and so on. Each broken copy must be
caught by the check it targets, or the job is refused. An unmodified copy must
pass before and after the probes. These rules came from real holes: a probe
caught by the wrong check, a second force command the decoder ignored, and
later passes that were never measured.

The tests hold the guards to the same standard. Every guard is fired, each is
forced to always refuse and then always allow to show its tests notice, and
the suite fails on any test that asserts nothing.

**The Tool Path view** (2026-12-09) is the same decoded stream, drawn. Tool
Path in the sheet preview of either frontend reads the job's bytes into
moves: each cut in the order it is made, the tool-up travel from the origin,
between cuts and to the end position, and the holder, force and speed each
cut is made with. Play runs the cut at 0.25× to 16×, and the scrubber goes to
any point in it. Cuts are colored by order, by pass (how many times the
blade has been along that exact stretch) or by tool and settings. The key on
the sheet names each path beside a box that hides it or shows it again: a
pass, a tool and its settings, the cuts, or the travel. The key also shows
the tool marker's two shapes: a pink crosshair while the blade is down and a
violet triangle pointing up while the tool travels lifted. The view draws
the stream, so a calibration offset moves the picture as it moves the blade.

Point Overcut is the one thing in the view that is not a move in the
stream (2026-12-10). The stream carries it as a setting (`FF start,end,holder`,
in tenths of a millimeter) and the cutter makes the extra cuts itself. The view
draws them as Cutline reads the setting: at a corner the blade runs on past it
by the end extension, lifts, and comes down short of it by the start extension
on the line of the next segment. It draws both extensions at every vertex where
a cut turns 30° or more, the corner a closed cut starts and ends on included,
but not where a cut turns straight back on itself (a second pass of an open
cut), each as the tool reaches its corner. They are tenths of a millimeter
long, so each corner is also ringed, the same size at any zoom. The key has a
row for them that says so, and its eye hides them. Neither the placement nor
which vertices the cutter takes for corners is documented or measured on a
cutter: curves arrive as chords a few degrees apart, so 30°
(`toolpath_preview.OVERCUT_CORNER_DEGREES`) and the placement are Cutline's
reading.
Playback is by distance, 100 mm of tool movement a second at 1× for every
move. The speed scale is disputed (see Materials and presets), so the view
gives distances and no time. What the cutter does between commands, such as
lifting at corners or slowing into a turn, is not in the stream and is not
drawn.

One check is independent of Cutline's own arithmetic: `rsvg-convert` renders
the Letter proof at exactly Letter size. The SVG and DXF writers agreeing with
each other is not a scale check, because both are built from the same numbers.

## Files

What Cutline reads and writes (SVG, DXF, PixScan photos, `.2mf` packages,
Silhouette Studio and StencilCraft documents) is in
[File formats](file-formats.md).

## Materials and presets

**Silhouette's material table** is a plain CSV inside Studio 5.0.556.1
(`condition.csv`). A copy is bundled so the material library works without
Studio; it is replaced only as a whole, never edited. It confirms two values
recovered from traffic: a tool offset of 18 for blades and 0 for the pen, and
depth × 10 as the AutoBlade index. Studio also ships a second, encoded
materials file, and which of the two it actually reads is open.

**Every preset says where its numbers come from**: `silhouette` (verbatim from
the table, test-checked), `guide` (community, measured on someone else's
machine), `recovered` (from inkscape-silhouette), `derived` (worked out here
and never cut), or `measured` (cut here and examined, with a date). No preset
is `measured` yet.

For heavy stock, passes beat force. One very hard pass embosses the back and
drags the sheet, while several moderate passes cut cleaner. The tuning order
is passes, then force, then speed, then depth.

**The speed scale is disputed.** Silhouette's table never goes above 10
(cardstock 1–4); the Card Maker guide uses 25 on a Cameo 5. Presets were once
rescaled to the guide's numbers, which was reverted when the table
contradicted it. Each preset follows its own source, and the question stays
open until a cut settles it.

**Rhinestone hole sizes** (published advice, read 2026-12-24; not cut here).
The stone diameters are the upper end of the ranges in
[the rhinestonesu.com chart](https://rhinestonesu.com/blog/rhinestone-size-chart-ss-mm-inches/).
[JenniferMaker's template guide](https://jennifermaker.com/rhinestone-templates-with-cricut)
gives holes of 0.102, 0.13, 0.177 and 0.21 in for SS6, SS10, SS16 and SS20,
which are 2.6, 3.3, 4.5 and 5.3 mm. Those are 0.4 to 0.5 mm wider than the
stones, so the other sizes add 0.5 mm. Silhouette Studio's own hole sizes have
not been read.

**Embossing** (Silhouette Studio manuals, read 2026-12-24; not tried here).
The [Studio 5.0 manual](https://www.silhcdn.com/m/d/software-guides/ss-en.pdf)
(chapter 12) gives the tips as 1 mm (Fine) and 3 mm (Wide), the fills as None,
Line, Concentric, Cross hatched and Spiral, and Score & Emboss as an AutoBlade
in holder 1 and the embossing tool in holder 2. An older V4 manual adds that
Fine presses closer to the scored line than Wide, that a higher Passes number
adds emboss lines inside it, and that Emboss mirrors the whole page for a sheet
loaded face down, while Deboss does not. The distances are not published, so
Cutline's are its own: the first line is half a tip inside the scored edge and
each further line is half a tip farther in. Studio's material table has no
embossing entry, so Cutline has no preset for one. Print & Emboss cuts out the
registration marks, turns the sheet over, and scans the marks through the
holes. Studio offers it on Curio models only, and the marks it scans on the
turned sheet have not been captured, so Cutline leaves it out.

**Coated, core and foil stock** (community report, 2026-11-20; not cut here).
The printed coating is weaker than the core, so a few light passes should come
first and fewer full passes finish the cut. One example: 4 passes at force 10,
then 3 at force 25. Foil needs more light passes at lower force. Fibers left
on the back mean one more full pass. Speed mattered little to either user.
The help and material-test advice draw on this. None of it is a preset.

## Connecting to a cutter

All of this was observed on one Cameo 4, firmware 1.05 and then 1.20.

**USB** goes through PyUSB, trying bundled/default `libusb1` and (on Windows)
`libusb0` (`libusb-win32`, the Zadig driver recommended by
`inkscape-silhouette`), before falling back to the kernel's `usblp` driver on
Linux or Windows' built-in USB Printing Support (`usbprint.sys`) on Windows.
`PyUsbTransport` reuses an already active USB configuration before attempting
`set_configuration()`, and wraps `LIBUSB_ERROR_NOT_SUPPORTED`
(`NotImplementedError`) as a `TransportError` so multi-backend and automatic
fallback proceed to the next backend. `WinUsbPrintTransport` opens the `usbprint.sys` device
exclusively with `FILE_FLAG_OVERLAPPED` and keeps a single overlapped
`ReadFile` pending on a background thread so short read timeouts never cancel
an in-flight USB IN transfer (following the Windows USBPRINT observations in
`inkscape-silhouette` and Silhouette Studio's overlapped read/write design).
Status codes outside `0`/`1`/`2` (such as `3` and `4`, seen after pause/cancel
on Cameo 3 and Cameo 4) are preserved verbatim to stop movement and are not
treated as ready.

**Bluetooth Classic** is how Studio talks to a Cameo 4: RFCOMM on channel 1,
not Bluetooth LE (established 2026-11-21 from Studio's binaries and a live
capture). Cutline does the same with the kernel's RFCOMM sockets, no driver
needed. The cutter's Bluetooth is slow and sometimes stalls, and the transport
is built around that (measured 2026-11-21 to 23):

- It waits up to 40 s for a first connection; one took 18 s.
- A session that stalls with no reply within 5 s is dropped and reopened, and
  orphaned kernel sessions are cleared.
- A cutter that never answers is reported as not detected, in about 13 s.
- A link busy with another connection is waited for, never reset.

**One link stays open between actions**, as in Studio. Status checks went
from 3–55 s to about 0.1 s. The link is checked before each use, closed after
5 minutes idle so Studio can reach the cutter, and only dropped by a failure
if it has stopped answering.

**Finding and pairing** (measured 2026-11-22 with BlueZ 5.88). An unpaired
cutter is found by a 13 s Classic inquiry, as in Studio, which runs on Scan
for Cutters or Refresh Cutters, or once when an unknown cutter shows up over
LE. Choosing it pairs it by Just Works, with no PIN, in about 5 s. Pairing has
to come before connecting, or BlueZ keeps no key and forgets the cutter. On
Windows and macOS, pair it in the system settings first.

**Bluetooth LE** uses the vendor GATT service that inkscape-silhouette uses.
On a Cameo 4 under Linux it has never carried a reply: BlueZ finds the service
but does not expose it. Studio doesn't use LE for this cutter, so it was not
pursued further. For cutters that expose the GATT service, Cutline inspects
characteristic properties before writing initialization bytes or selecting
write-with-response vs write-without-response, so notify-only control/read
characteristics do not fail with `NotSupported`.

**Troubleshooting logs and debug builds.** Transport, discovery, and send
events are captured in an in-memory ring buffer so **Help → Save Debug Log…**
(or `cutline debug-log`) can save a snapshot without restarting. Passing
`--debug`, setting `CUTLINE_DEBUG=1`, or running a `--debug` package build
streams verbose logs to `cutline-debug.log` in Cutline's config folder.
