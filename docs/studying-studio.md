# How Silhouette Studio was studied

Silhouette publishes none of its cutters' protocol, file formats or material
data. Everything Cutline knows about them was recovered, and this page covers
how that was done and what was found in Studio itself.

## Rules

- **Nothing is a lookalike.** A command byte, file field or constant enters
  Cutline only with a source: a capture of Studio's traffic, Studio's own
  files, or a published project that recovered it. A value whose meaning is
  unknown is sent as Studio sends it and labeled unknown.
- **Byte claims and hardware claims are different claims.** "The stream
  decodes correctly" is checked by decoding it; "the cutter cuts in the right
  place" only by a cutter cutting. [Status](status.md) keeps them apart.
- **Change one thing at a time.** To learn what a setting does, capture
  Studio before and after changing only that, and repeat the unchanged run as
  a control.
- **Record what failed**, and date every finding with how it was made.
- **Studio's files stay Studio's.** Findings record sizes, hashes and decoded
  values, not copies. The one bundled vendor file, `condition.csv`, is only
  ever replaced whole.

The same discipline applies to Cutline's own checks. A verifier that always
passes prints the same table as one that works. A guard has to be tested in
both directions. Two computations that agree may just share an assumption.

## Sources

| Source | What it supplied |
|---|---|
| [inkscape-silhouette](https://github.com/fablabnbg/inkscape-silhouette) | The Graphtec command set, device IDs, tool codes, the LE transport, mark conventions. |
| Silhouette Card Maker ([guide](https://alan-cha.github.io/silhouette-card-maker/tutorial/guide/)) | The layout algorithm and table, DXF corners, `.studio3` templates, tuning advice. |
| [studio3svg](https://github.com/zaydmulani09/studio3svg) | An independent `.studio3` format description. |
| [Sillinux](https://github.com/racxusdev/Sillinux) | A Linux RFCOMM transport on channel 1. |
| [Cuthulhu](https://github.com/vcolombo/cuthulhu) | Cameo 5 Alpha hardware notes. |
| Silhouette Studio 5.0.556.1 | Its files, its symbols, and captures of its traffic. |

## The Windows guest

Studio runs only on Windows and macOS, so it was installed in a Windows VM on
the Linux host using WinBoat. Its files were read straight off the guest's
disk image. Studio exposes nothing to UI automation, so it was driven with
screenshots and clicks through an RDP session, by a script that read commands
from a shared folder.

Traffic was captured on the host, beneath the VM. With the cutter passed
through to the guest, the kernel's `usbmon` records everything Studio sends
over USB (2026-11-17). For Bluetooth, the host's adapter was passed to the
guest instead, so the same capture holds every packet Windows exchanged with
the radio, decoded down to RFCOMM (2026-11-21). These captures can include
other devices on the bus and pairing keys, so they are filtered at once and
kept private.

## What Studio does

All of this concerns Studio 5.0.556.1 (`Silhouette Studio.exe` SHA-256
`4871EDB7…14A47B`). Other versions may differ.

**It is a Xojo application that ships its full symbol table**, so methods have
readable names and can be disassembled by name. A name alone is never treated
as evidence of behavior.

**Registering and cutting** (USB capture, Cameo 4 firmware 1.20, 2026-11-17).
Studio sends the mark settings and the search, waits about 14 s for "found",
and only then sends the cut area, tool settings and cuts. On that sheet it
failed twice before succeeding, with an identical command each time. This is
the sequence Cutline now uses; see [the cut stream](how-it-works.md#the-cut-stream).

**Bluetooth** (binaries, then a live capture, 2026-11-21). A helper program
loads Silhouette's `BluetoothIO.dll`, which uses only Winsock and Windows'
classic Bluetooth API, with no LE anywhere. It searches with a 12.8 s classic
inquiry, repeated about every 22 s, and connects RFCOMM, letting Windows find
channel 1 through SDP. After connecting it only sends queries, then polls
status and tools about once a second on the same connection, never sending
initialization.

**Files.** Material settings live in a plain CSV, alongside a second, encoded
materials resource that Studio was seen opening. Its free edition refuses SVG.
A Cutline DXF imported about 2.84% too large (2026-11-08). See
[Files](how-it-works.md#files) and [Materials](how-it-works.md#materials-and-presets).

**PixScan** (read from the code, 2026-11-20; nothing run). The four mats'
bar patterns were decoded from Studio's specification code and cross-checked
against the copy in its DLL. Which mat each one belongs to, and where its
frame sits relative to the cutter, are still unknown.

**Calibration and Distance Adjustment** (USB capture of Studio 5.0.556.1 on a
Cameo 4, firmware 1.20, 2026-11-29; no paper loaded, nothing cut). The cutter
was passed through to the guest with QEMU recording its traffic. Opening
Send → right-click the machine → Calibration showed the `calibration_c` page.
Each change was made alone and the traffic was read after it:

| Change in Studio | Sent |
|---|---|
| Calibration X ruler to +0.50 mm | `TB72,0,10` |
| then Y ruler to −0.30 mm | `TB72,-6,10` |
| Distance A–B (horizontal) to 201.0 mm, shown as −0.49% | `FB0,-50` |
| then 1–2 (vertical) to 198.5 mm, shown as 0.75% | `FB76,-50` |
| Restore Original Settings | `FB0,0` |
| rulers back to 0 | `TB72,-6,0`, then `TB72,0,0` |

So Studio writes both corrections into the cutter as soon as a ruler moves,
in (y, x) order like the cut coordinates. `TB72` is the offset in 0.05 mm
steps, signed the same way as Studio's rulers. `FB` is the stretch in
0.01% steps: the value matches `round((200 / measured − 1) × 10000)`, and
Studio truncates it for display. Neither write gets a reply of its own; the
status polls just afterward briefly reported busy.

They read back. With `TB72,0,10` and `FB0,-50` set, Cutline on Linux read
`TB71` as `0, 10` and `FA` as `0, -50`. When the cutter was handed back,
Studio read the same queries on connecting and showed −0.50%, so it treats
the cutter as the record. Studio's preference files were byte-identical
before and after, and nothing was sent when the screen was closed. Studio
also reads `TC` on connecting (`0, 0` here). The cutter started at
`0, 0` / `0, 0` and was returned to that, confirmed by reading it again.

The test pages (`calibration.studio3`, `_c`, `_d` for Letter, `_e`) carry
eight crosshair targets (four on Letter), each with a square in its upper-left
quadrant, plus Distance Adjustment ticks: A and B 200 mm apart across the
sheet, and 1 and 2 200 mm apart along it (180 mm on `_e`, 100 mm on `_d`).

**Physical check of `TB72` X sign** (Cameo 4, firmware 1.20, 2026-12-04):
storing `X -0.50 mm` (`TB72,0,-10`) shifted cut borders further to the left on
paper. So positive `TB72` X shifts cuts right and negative shifts cuts left —
the value is the desired cut shift, not the error before correction. Y (the
first `TB72` argument) and Distance Adjustment (`FB`) have not been tested on
paper yet.

**Windows USB I/O** (read from Studio 5.0.556.1 binaries and `GITKUSBP.DLL`,
2026-12-08; static inspection, nothing run on Windows hardware). Studio
enumerates USB devices via SetupAPI (`GUID_DEVINTERFACE_USB_DEVICE`,
`{a5dcbf10-6530-11d2-901f-00c04fb951ed}`), keeps separate asynchronous read and
write handles (`usbwin_read` / `usbwin_write`) using `FILE_FLAG_OVERLAPPED` and
`GetOverlappedResult`, and pairs that with `winusb_interface` for WinUSB
devices. `GITKUSBP.DLL` likewise uses SetupAPI enumeration with
`GUID_DEVINTERFACE_USB_DEVICE` (and legacy Graphtec GUID
`{4801e3b2-66a1-4785-8d5c-dedc47d54049}`). Combined with
`inkscape-silhouette`'s Windows USBPRINT observations (`GUID_DEVINTERFACE_USBPRINT`,
exclusive `CreateFileW`, persistent background overlapped `ReadFile` that is
not canceled on short read timeouts) and Zadig `libusb-win32` (`libusb0`)
support, Cutline supports WinUSB (`libusb1`), `libusb-win32` (`libusb0`), and
native `usbprint.sys` on Windows without replacing the user's driver.

**The path encoding** (read from Studio 5.0.556.1, 2026-12-10). Studio does not
send `D` coordinates for a cut. After a pen-up `M y,x` it sends `BE1`, `BE2` or
`BE3` followed by packed relative moves, each a pen-down segment in the same
(y, x) order and 0.05 mm units. The encoders are
`PCode_helpers.make_2_byte_xy`, `make_3_byte_xy` and `make_5_byte_xy`, called
from `make_bd_relative_sequence`; `BD` is the absolute form.

| Prefix | Bytes per move | Range per axis | Packing |
|---|---|---|---|
| `BE1` | 2 | −112 to 111 | each value + 0x90 |
| `BE2` | 3 | −1676 to 1675 | v = (dy + 0x68C) + (dx + 0x68C) × 0xD18, three base-224 digits, least significant first, each + 0x20 |
| `BE3` | 5 | −375482 to 375481 | v = (dy + 0x5BABA) + (dx + 0x5BABA) × 0xB7574, five base-224 digits, the same way |

The `BE2` form was checked against the capture below: a 30 mm square decodes
to four moves of exactly 600 units. The `BE3` form was read from the code only.
Cutline still sends `D` commands; the decoder is kept in the ignored
`guest-staging/studio-binary/bedecode.py`.

**Cut options** (USB capture of Studio 5.0.556.1 on a Cameo 4, firmware 1.20,
2026-12-10; plain paper on the 12 × 12 in mat, Cardstock, Plain, force 20,
speed 4; a design of 30 mm squares and a 40 × 30 mm rectangle written by
Cutline's `.studio3` exporter). Each job changed one setting from the
previous one; the first job is the control.

| Change in Studio | What changed in the stream |
|---|---|
| none (control) | Each closed path starts 2 units before its first corner along its first edge and ends 2 units past it along its last: `M400,418`, `BE1 (0,+2)`, the square, `BE1 (−2,0)`. Studio sends `FF1,1,1` for every group. |
| Send → Line Segment Overcut on | `FE0,1` became `FE1,1` for that material. `FF1,1,1` and the path geometry did not change. |
| Preferences → Advanced → Software Overcut off | The 2-unit lead-in and lead-out disappeared. Nothing else changed. |
| Cut by Line Color → outline (Cut Edge) on the blue row | The two overlapping blue squares became one 8-vertex outline of their union. A second job with a ring (a 30 mm square with a 10 mm square hole) cut both rings, the hole first. |
| Add Pause after the red row | Studio sent the group, then only status polls (`ESC 5`, replies `0`) while showing "Job Paused, Resume or Cancel Job". On Resume it sent `TG1`, `L0`, and the next group's tool setup. No pause command exists in the stream. |
| Line Style → a dashed style | Each dash became its own pen-down segment, with a pen-up move across each gap, and the dashes were sorted with the other paths. Measured patterns: 1/1 mm, 2.5/2.5 mm, 5/5 mm, 3/1 mm (cut/gap) and a dash dot of 5, 1.5, 1.5, 1.5 mm. On a 31 mm square the pattern ran on around the corners without restarting. Open dashes got no software overcut. |

Studio also started each closed path at the vertex nearest the head and kept
its direction, which is its default Cut Order Sorting (Minimize Roller
Movement). Its Send by Line Color table carried a "Punch" row for holder 2
that, when on, lowered the tool at two fixed points with zero-length moves;
it was turned off for the later jobs.

Cutline follows these findings for perforation, Cut Edge, the pause and
Software Overcut (on by default, as in Studio). Studio's factory default was
checked on 2026-12-10 in Studio 5.0.556.1: `Preferences_Default.software_overcut`
returns True in the disassembly, and Preferences → Advanced shows a checked box
labelled "Software Overcut". Silhouette's Studio 5 user guide (silhcdn.com
Studio5.pdf, checked 2026-12-10) leaves the option out of its Preferences →
Advanced list. Its settings take Studio's names: Line
Segment Overcut sends `FE`, as Studio's checkbox does, and Point Overcut with
Start and End Point Overcut (the names of Studio's material columns) sends
`FF`. Line Segment Overcut is off by default, as in Studio, and sits in Cut
Settings beside the blade values, where Studio's Modify Settings has it. An
imported Studio material sets it from its Line Segment Overcut column. One
difference remains: Cutline sends `FF0,0` when Point Overcut is off, where
Studio always sends `FF1,1`. The physical effect of `FF` alone has not been
measured.

**Text warp** (read from the code, 2026-12-10; nothing run). Studio's Warp
panel has two kinds. `InternalShape_warp` holds a `WarpField`: a grid of rows
and columns whose control points the user drags, with linear, quadratic or
cubic cells (`WarpField.!generator_linear`, `_quadratic`, `_cubic`).
`InternalShape_warp_conical` maps a shape onto the flat net of a cone set by
its top and base radius and height (`ConeInfo`), for tumbler wraps.

**Developer tools** (read from the code, 2026-12-10). Studio holds a hidden
Developer Mode window (`developer_sa`, `developer_srt`) with a fake cutter
driver and a GPGL debug output. `Condition_root.!dev_mode` is true when a
string preference is set. `Cutter_mod.output_debug_gpgl` passes the stream to
`Streams.!SendDebug` only from the real driver's `CheckWrite`, so it does not
replace a capture. The mode was not switched on.

**Not captured yet:** the Calibrate cut and the Cut Test Lines job. Both need a
blade in Tool 1 and a printed page on the mat.

## Compared with inkscape-silhouette

Compared at commit [`e782d59`](https://github.com/fablabnbg/inkscape-silhouette/tree/e782d599b799861b8e2aaacc49bb2ccc7ec78633),
Cutline covers the same ground for USB, Bluetooth, device queries,
registration, tools and media, path ordering and SVG import. It adds the
captured Cameo 4 registration sequence, a held Bluetooth Classic link, and
`.studio3` and PixScan support. It still lacks the extension's support for
older cutters (Craft Robo, Silhouette SD), clipping at
the boundary (Cutline refuses jobs outside the sheet instead), and some path
pre-processing. To compare a job, run the extension with `--dry_run` and diff
the command transcripts one variable at a time.
