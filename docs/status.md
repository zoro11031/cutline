# Status and open questions

Where every claim stands, as of 2026-12-02. **Verified** means measured, or
checked against a published reference or a capture of Studio. **Untested**
means the bytes are checked but no cutter has done it yet. Details are in
[How Cutline works](how-it-works.md) and
[How Silhouette Studio was studied](studying-studio.md).

## Verified

**On paper or against a published reference**

- Layouts match Silhouette Card Maker's published table exactly, in eight
  combinations.
- The Letter proof renders at exactly Letter size in an outside renderer
  (1275 × 1650 px at 150 dpi).
- Built streams decode back to cards within 0.031 mm in size and 0.023 mm in
  position.
- The marks on a real print measured within 0.03 mm of their template
  positions at 200 dpi.

**On a Cameo 4**

- USB status and firmware queries, on firmware 1.05 and 1.20.
- Tool detection: ` 2, 0` with an AutoBlade in holder 1, over USB.
- A registration-only run from Linux found the marks on a printed sheet in
  14.51 s, using Studio's captured sequence (2026-11-17).
- Cutting: Cutline has cut several registered Print & Cut sheets over USB,
  scanning the marks and cutting around the print (reported by the operator,
  2026-11-24). The cuts landed slightly off-center; the offset was seen, not
  measured. Jobs using both tool holders register and cut as well (same
  report).
- Perforated lines, Cut Edge, Pause after cutting, and Software Overcut
  (Cameo 4, AutoBlade depth 3, force 20, plain paper, 2026-12-10, sent with
  `cutline cut` from a packaged Design): the operator saw one outline for two
  overlapping squares, separate 2.5 mm dashes and dash-dot cuts with uncut
  gaps, a stop of about a minute after the first layer until Enter resumed
  it, and a square with Software Overcut that dropped out cleanly. The same
  job at Print Paper's depth 2 and force 15 cut nothing on this paper.
- Track Enhancing, Pause Cut, and Cancel Cut: tested on the cutter and
  working (reported by the operator, 2026-11-25).
- Bluetooth cutting: tested on a Cameo 4 and working (reported by the
  operator, 2026-11-25).
- Bluetooth Classic: firmware, status and tool queries; a link held open
  across actions; recovery from stalled and orphaned sessions; five
  consecutive status checks succeeding (2026-11-21).
- Pairing from Linux, starting from an unpaired cutter: found by a Classic
  inquiry, paired by Just Works through BlueZ, then read, from both windows
  and the command line (2026-11-22). Windows and macOS still need the
  system's Bluetooth settings.
- Machine calibration storage and X-offset direction: Cutline wrote an offset
  and a distance adjustment with `TB72` and `FB`, read the same values back
  with `TB71` and `FA`, then set both to zero and read zero back (USB,
  firmware 1.20, 2026-11-29). On paper (Cameo 4, 2026-12-04), storing
  `X -0.50 mm` (`TB72,0,-10`) shifted cut borders further to the left,
  confirming that positive `TB72` X shifts cuts right and negative shifts cuts
  left. Calibration is also offered on the Cameo 4 Plus and Pro, Cameo 5 and
  5 Plus, and Cameo 5 Alpha and Alpha Plus, as in Studio; those models have
  not been captured, and each write is refused unless the cutter reads the
  same values back.

**In Studio's own traffic or files**

- Calibration and Distance Adjustment: Studio writes `TB72,<y>,<x>` in
  0.05 mm steps and `FB<y>,<x>` in 0.01 % steps into the cutter as the
  rulers move, and keeps nothing on the computer (USB capture, 2026-11-29).

- The registration sequence and its replies (USB capture).
- The Bluetooth search and connection: classic inquiry, RFCOMM on channel 1,
  the queries sent and their replies (static reading and a live capture).
- The material table, and two protocol values it confirms (`FC` 18 for
  blades and 0 for the pen; depth × 10 as the AutoBlade index).
- The PixScan mat geometry, cross-checked three ways.

**On a Cameo 3**

- Registered Print & Cut over USB: a user reported on 2026-12-10 that Cutline
  scanned the marks and cut a printed sheet. The Cutline version, firmware and
  cut settings were not reported, and the accuracy of the cut was not measured.

**On a Cameo 5 Alpha**

- Scan start offset (2026-12-13, operator's report): with
  an electrostatic mat and the Cameo 12 x 12 in mat selected, the scan started
  too far left and never found the first mark. With Scan start offset right
  set to 7 mm, in the 0.6.0 Windows build from `3041501`, it worked. One value,
  one cutter, one mat: the firmware, what was cut after the scan and its
  accuracy were not reported, and Scan start offset down was not used.
- Lighter first passes with a Light blade depth (2026-12-16, operator's
  report; AutoBlade in holder 1, Bluetooth LE, the 0.6.2 Windows build from
  `50225dd`): Light blade depth 3 and Blade depth 5 cut through. On
  2026-12-14 the same settings in the same build left the full passes
  scraping the surface. Cutting came back after the operator turned the
  cutter off and on, re-seated the blade and set Light blade depth to Same as
  Depth, all three together, so which of them mattered is not known and that
  failure is unexplained. The stock, the forces and the firmware were not
  reported.
- An AutoBlade depth changed during a job (2026-12-15 and 2026-12-16,
  operator's report; same cutter and build, `cutline testcut
  --transport ble`, 15 mm squares on one stock, speed 25, one pass, one run
  of each):

  | Depths sent, in order | Force | What each square did |
  |---|---|---|
  | 3, 5 | 25 | shallow, cut through |
  | 5, 3 | 25 | cut through, cut through |
  | 3, 5, 3 | 15 | none cut through |
  | 3, 5, 3 | 25 | shallow, cut through, shallow |

  So the cutter acted on a depth sent between groups, deeper and shallower,
  in the first and last runs, and in the second run a change from 5 to 3 did
  not show. Why is not known. The force 15 run separates nothing. Nothing
  reports the depth back, so a job cannot tell whether a change took.
- Unregistered cuts start too high (2026-12-15, operator's report): the
  3, 5 test above, at the default 15 mm margin, began off the top of the
  page, and its second square came out as a sliver. The operator reports
  that the calibration cuts start too high as well. The runs at a 40 mm
  margin cut whole squares. How far off, and why, has not been looked into.
  Cut start offset and Minimum start height (under Untested) were added for
  this on 2026-12-16 and have not been cut.

## Untested

These are built from recovered protocol or community documentation, and the
bytes are checked, but no cutter has done them yet:


- **Cut placement** has not been measured. Registered cuts over USB landed
  slightly off-center, and how far, and whether calibration corrects it, is
  open.
- **Software Overcut on registered card sheets**: on by default since
  2026-12-10, as in Studio. It has been cut on a plain-paper square only.
  The registered card sheets listed above were all cut without it.
- **Every preset except Silhouette's own** has not been cut. The speed scale
  is disputed (Silhouette's table never exceeds 10; the Card Maker guide uses
  25 on a Cameo 5).
- **Nine-up portrait at the 3.5 mm inset** (the Standard portrait preset and
  Card Maker's borderless templates): the layout, marks and scan command are
  stream-verified (2026-12-02). No sheet with marks this close to the edge
  has been scanned, so whether the Cameo's sensor finds them, and where the
  blade lands, is open. Try it on plain paper first.
- **Tiled Print & Cut sheets** (added 2026-12-24, never cut-tested): each sheet
  has the same marks and scan command as an ordinary Print & Cut page, and its
  printed page and command stream were checked offline. Open: whether every
  sheet of a set registers, and how closely the cuts and the print of
  neighboring sheets line up when they are joined. The corner brackets that
  `cutline tile` draws are a guide for the eye. They have no filled square and
  their lines are 0.2 mm, under the 0.5 mm Cutline uses for printed marks, so
  do not register on them.
- **Nest Job** and **Interlock shapes** (added 2026-12-24, never cut-tested):
  about 35,000 random layouts were checked for overlaps, spacing, and the edge
  of the area with a separate geometry library. No nested sheet has been cut.
- **Matrix Copy** (added 2026-12-24, never cut-tested): every copy is decoded
  and measured like any other path. No sheet of copies has been cut, and the
  prompt between sheets has been run only with a simulated cutter.
- **Staged Passes**: checked by decoding the settings on each cut. Sequences
  of three or more stages and per-stage blade depth changes behind **Allow
  different blade depths (advanced)** have not been hardware-verified. The
  earlier two-stage sequence was stream-verified; the benefit on laminated,
  core, and foil stock is users' reports.
- **The test sheet and the calibration offset**: stream-verified only. On
  2026-12-17, the verifier rejected unregistered Portrait 3 and 4 samples with
  Track Enhancing off because it read two identical setup blocks as conflicting
  Point Overcut settings. Offline tests now accept the repeated setup and
  reject a changed pair in either block. No Portrait cut was made.
- **Machine calibration on paper**: `TB72` X sign was confirmed on paper on
  2026-12-04 (`-0.50 mm` shifted cuts further left), but Y offset, the
  calibration squares sheet, and Distance Adjustment (`FB`) have not been
  tested on paper yet. Studio's own calibration cut and test-line job were not
  captured; Cutline cuts its own sheets instead. Both calibration cuts end
  with Return to Origin whatever Send's Feed Options say (2026-12-13,
  stream-verified only). With Feed, a Cameo 5 Alpha over Bluetooth LE was
  reported to leave the sheet fed through after the distance lines, parked
  below line 2; Return to Origin has not been run on that cutter yet.
- **Tool codes other than 0, 1, 2, 4 and 255** are names from
  inkscape-silhouette's table, not replies seen here.
- **DXF bulge corners** are SCM's finding, taken on trust.
- **Rewritten `.studio3` files** have not been opened in Studio.
- **Scan start offset** (2026-12-13): Scan start offset right and down in
  Send, and `cut --scan-offset`, are added to the search start sent in `TB123` and
  `TB124` (their last two arguments, down then right), and the verifier checks
  that start. Method: streams built, decoded and verified offline for the
  Cameo 4's captured Letter scan and for the Cameo 5 Alpha's three-mark and
  four-mark scans. One run on a cutter is under Verified: 7 mm right on a
  Cameo 5 Alpha. Open: Scan start offset down, values below 0, and any other
  cutter, the Cameo 4's captured Letter scan included (the argument order is
  inkscape-silhouette's, and Studio's one captured scan sent 5.9, 5.9); and
  what Studio sends to set an electrostatic mat up, which has not been
  captured, so Cutline still sets up the mats it knows. Try Test Registration
  on scrap first.
- **Cut start offset and Minimum start height** (2026-12-16): for a cut that
  scans no marks, Cut start offset right and down in Send, and `--start-offset`
  on `cut` and `testcut`, are added to every cut coordinate and to the feed
  after the cut, on top of the calibration offset; Minimum start height, and
  `--min-start-y`, move the whole job further down until its topmost outline
  is that far from the top. The offset is taken to say where the sheet lies,
  so the verifier's sheet, the feed limit and the older cutters' cut window
  move with it; what the minimum adds is not, so a job it pushes past the end
  of the sheet is refused, as is one moved above or left of the cutter's
  corner or past the far edge of the mat or the cutter. A numbered test spot
  is not moved by the minimum, a corner test is moved exactly as its job was,
  and either is refused above it.
  Method: streams built, decoded and verified offline for card layouts, test
  squares and spots, the corner test, the calibration distance lines and the
  starting guide's sample; a registered job's stream is byte for byte the one
  built without them. Never cut. Open: any run on a cutter; how far off the
  top the Cameo 5 Alpha's unregistered cuts start, which is the value to
  enter; the cut window sent to a Portrait, Portrait 2, Cameo or Cameo 2
  (`Z`, the sheet's far corner plus the offset), which is this change's own
  reasoning and not a captured sequence. On 2026-12-17, offline checks
  compared the shifted sheet preview in Qt and GTK with decoded cuts,
  checked Dial In spot selection against the minimum, and exercised the
  end-of-sheet refusal before rounding to cutter units. These checks do
  not establish where the blade lands.
- **Separate registration-mark insets** (2026-12-08): the marks, the scan window
  and the verifier follow each side's inset in decoded jobs and proofs, but no
  sheet with separate insets has been printed, scanned or cut.
- **Scan start offset** (partial): one run on a cutter is listed under Verified
  (7 mm right on a Cameo 5 Alpha). Open: Scan start offset down, values below
  0, and any other cutter, including the Cameo 4's captured Letter scan (the
  argument order comes from inkscape-silhouette, and Studio's one captured scan
  sent 5.9, 5.9); and what Studio sends to configure an electrostatic mat,
  which has not been captured, so Cutline configures only the mats it knows.
  Try Test Registration on scrap first.
- **Written `.studio3` documents** open in Studio 5.0.414 and survive its re-save
  (2026-12-03; with a line color's cut switched off, 2026-12-05), but none has been
  cut, and only that Studio version was used. Export Studio3 File from Design
  (2026-12-08) goes through the same writer, but no exported design has been
  opened in Studio yet. That includes Score lines (2026-12-24), saved with
  cutting off in a line color of their own: Studio has not been seen listing
  that color in Send, and how it stores a scoring action is not known. It also
  includes placed images (2026-12-24): their records match Studio 5.0.556.1's
  own, but Studio has not opened a file with an image Cutline wrote.
- **Registration marks in exported `.studio3` files** (2026-12-11): written
  into all three page-setup copies at the offsets read from ten Studio
  5.0.556.1 saves, and read back by Cutline's own reader. Studio has not yet
  opened a file with marks Cutline wrote.
- **Sketch and stipple fills and edges** (2026-12-24): the lines and dots, with
  and without the outline, are checked in decoded jobs. None has been drawn or cut.
- **Rhinestones** (2026-12-24): the number, diameter and spacing of the holes,
  with one size and with a pattern of sizes, are checked in decoded jobs. No template has been cut, and no hole size has
  been tried with real stones.
- **Emboss and Score & Emboss** (2026-12-24): the lines, the tool holders, and
  scoring before pressing are checked in decoded jobs. The embossing tool is
  sent the same commands as a pen. Nothing has been pressed, and no force or
  speed for an embossing tool has been tried.
- **Kerf** (2026-12-10): compensated outlines are checked in decoded jobs and,
  for StencilCraft documents, against StencilCraft's own outlines (within
  0.009 mm on straight-sided shapes). No compensated cut has been measured.
- **Layers that cut with their own settings** (2026-12-09): Send groups, cut
  order, materials and overrides per layer are checked in decoded jobs,
  including Score lines sent as their own group and objects naming no layer
  cutting with the first layer. No layered design has been cut.
- **PixScan** has not seen a real photograph, and which mat each key
  describes is unknown.
- **Bluetooth LE** has not carried a reply from a Cameo 4 on Linux.
- **Cameo 3 and other Cameo/Portrait models** (offline stream-verified,
  2026-12-08; physical hardware verification open): reported 2026-12-07 that a
  Cameo 3 was detected on Linux and Windows but failed with "operation not
  supported" when sending commands, while working with `inkscape-silhouette`.
  Cross-checking `inkscape-silhouette` (including its Cameo 3 USB capture and
  Windows USBPRINT notes) and Silhouette Studio 5.0.556.1 binaries led to:
  multi-backend PyUSB (`libusb1` → Windows `libusb0` for Zadig `libusb-win32`),
  a persistent background overlapped reader in `WinUsbPrintTransport`,
  non-redundant `set_configuration()` and `NotImplementedError` handling in
  `PyUsbTransport`, BLE characteristic-property handling, automatic mat
  selection across all Cameo 3+ and Portrait 3/4 models (`TG1`/`TG2`/`TG3`/
  `TG8`/`TG9`/`TG11`), Cameo 3 pen-mode `FC` parity, and updated `length_mm`
  specs for Portrait 3, Portrait 4, and Cameo Pro MK-II. Every model in
  `graphtec.DEVICES` builds and passes `verify.expectations_met` and
  `verify.liveness_failures` offline. A Cameo 3 has since cut a registered
  sheet over USB (see Verified); Bluetooth on a Cameo 3 and every other model
  apart from the Cameo 4 are still untested.
- **Cards near a mark**: the 5 mm masking threshold and the stricter
  collision rule are judgment calls a cutter has not tested.
- **StencilCraft's print-and-cut marks and the wider mark limits** (added
  2026-12-10, never cut-tested): inset from 0 mm, lines up to 1.5 mm, a 6 mm
  square and L marks placed by their outer edge, so that a StencilCraft sheet
  (6 mm marks with 1.5 mm lines at the page corners) can be registered. Method:
  command streams built, decoded and verified offline, and compared with
  StencilCraft's own `print-cut` sheet and `cut --regmarks` dry run (nightly,
  2026-12-10). Open: whether the sensor finds marks at the paper edge; whether
  the mark distances in `TB123` are meant to the L's center lines (Cutline,
  123.25 x 173.25 mm on a 124 x 174 mm sheet) or its outer edge (StencilCraft,
  124 x 174 mm); whether the 6 mm square matters, since no command tells the
  cutter its size; and on models other than the Cameo 4 the cutter is sent the
  reference 20 mm arm and 0.5 mm line, not the printed 6 mm and 1.5 mm. Cutline
  warns wherever such a job is described. StencilCraft's own printed sheet draws
  its corner marks as filled blocks, not L's; print from Cutline instead. Try
  Test Registration on scrap first.

## Open experiments

Each needs Studio driven against a real cutter with its traffic captured, one
setting changed at a time and an unchanged repeat as a control.

| Question | Experiment |
|---|---|
| AutoBlade | Capture Studio at depths 1, 2, 7 and 10 with everything else fixed. Does Studio send only `TF`, or more? Then two line colors at two depths in one job: what does Studio send between them? Cutline's own `TF` between groups took effect on a Cameo 5 Alpha in two runs of three (see Verified). |
| Registration | Do the replies ever carry coordinates? Is correction done in the cutter or in Studio? Why did identical searches fail twice and then succeed? |
| Overcut | Captured 2026-12-10 (see [How Studio was studied](studying-studio.md)): Studio's Line Segment Overcut is `FE1`, and its Software Overcut is 0.1 mm of path geometry. Still open: what `FF` start and end values do on their own, cut on card with each changed alone. |
| Second tool | Capture a compatible tool in each holder; holder selection (`J`) alone does not prove Kraft or Rotary support. |
| DXF import | Repeat a known 100 mm square, one import preference at a time, to explain the 2.84%. |
| `.studio3` | Controlled saves with one style setting changed (line color, fill, cut action) to decode styling; probes for the partly-inside pre-cut rule, ties and nesting (the cut-order weights are measured, cutline#5); opening a file from the Card Maker rewriter. |
| Material resource | How `SPEC_CUTTER/materials` is encoded, and whether Studio still reads `condition.csv`. |
| PixScan | Which physical mat each key is, and where each frame sits on the cutting mat. |
| Unknown queries | What `ESC 0x16`, `TI` and `TO` report. |

Never infer a Cameo 5 Alpha result from a Cameo 4.
