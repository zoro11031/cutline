# Contributing to Cutline

Cutline is an independent project for design and Print & Cut on Silhouette
cutters, aiming for parity with Silhouette Studio. Setup instructions are in
[README.md](README.md). Architecture, file formats, parity tracking, and
hardware findings are in [docs/](docs/README.md). See [AGENTS.md](AGENTS.md)
for the short engineering checklist and release procedure.

## Project structure

- `cutline/`: Python application package.
  - Core jobs and hardware: `job.py` (job building and refusal checks), `verify.py` (stream decoding and liveness probes), `graphtec.py` (GP-GL command bytes), `transport.py`, `ble.py`, `bluetooth.py`, `rfcomm.py`, `cutters.py`, `cli.py`.
  - Geometry, layout, and file formats: `geometry.py`, `regmarks.py`, `sheet.py`, `toolpath.py`, `pixscan.py`, `importer.py`, `template.py`, `studio3*.py`, `stencilcraft.py`, `twomf.py`, `kerf.py`, `perforation.py`, `transforms.py`, `config.py`, `presets.py`, `materials.py`.
  - Shared UI state and copy: `send_sections.py` (summaries and refusal messages for `Layout`, `Printed Sheet`, and `Cut Job`), `desktop_help.py`, `starting_guide.py`, `command_palette.py`, `canvas_hud.py`, `design_tools.py`, `sources.py`, `actions.py`.
  - Qt frontend: `qt_gui.py`, `qt_design.py`, `qt_controls.py`, `qt_canvas.py`, `qt_library.py`, `qt_glossary.py`, `qt_regmarks.py`, `qt_stencilcraft.py`, `qt_update.py`.
  - GTK frontend: `gui.py`, `editor.py`, `editor_model.py`, `editor_canvas.py`, `gtk_controls.py`, `gtk_library.py`, `gtk_glossary.py`, `gtk_regmarks.py`, `gtk_stencilcraft.py`.
  - Native bridge: `_native.py` loads the compiled `cutline_core` library.
- `rust/cutline_core/`: native Rust core required at runtime (`src/encode.rs`, `geometry.rs`, `graphtec.rs`, `nest.rs`, `pixscan.rs`, `preview.rs`, `raster.rs`, `sheet.rs`, `studio3_order.rs`, `studio3_scan.rs`, `svgpath.rs`, `toolpath.rs`, `trace.rs`, `verify_scan.rs`). Built with `tools/build-native.sh`. Only `verify.py` keeps a Python path (`CUTLINE_DISABLE_NATIVE=1`).
- `tests/`: offline test suite run with `tools/run-tests.sh`. Includes `test_discrimination.py` for guard checks and `test_guards.py` for refusal/warning firing cases.
- `docs/`: user manual, CLI/UI reference, file formats, packaging, hardware status, and `studio-parity.md`.
- `packaging/`: AppImage, Flatpak, RPM (`cutline.spec`), Arch (`aur/PKGBUILD`), and Windows installer scripts.
- `tools/`: `run-tests.sh`, `build-native.sh`, `audit_tests.py`, `capture_screenshots.py`, `audit-gui.py`.
- `notes/`: git-ignored directory for local plans, raw captures, and research notes.

## Keep every Studio feature

Keep every Silhouette Studio setting and feature, whatever material it is for.
Do not remove or hide a control because it does not apply to one workflow such
as cutting cards (for example, vinyl weeding settings stay available). When a
setting is unclear, explain it in its tooltip and in Help > Glossary.

## UI and UX guidelines

### Frontend parity

Desktop changes belong in both frontends:

- Qt: `cutline/qt_gui.py` and `cutline/qt_design.py`
- GTK: `cutline/gui.py`

Use the same control names and disclosure titles in both frontends. Keep shared
help in `cutline/desktop_help.py` and `cutline/starting_guide.py` in sync with
those names. Put Send section summaries and refusal wording in
`cutline/send_sections.py` so both frontends display identical text.

### Design language

- **Theme and colors**: derive surfaces from the system palette (`Window`,
  `Base`, `Button`, `WindowText`) so both light and dark themes work. In Qt,
  use the tokens produced by `workspace_style()` in `cutline/qt_controls.py`
  (`@chrome`, `@toolbar`, `@panel`, `@input_bg`, `@hover_surface`, `@hairline`,
  `@muted_text`). The accent color is slate-blue (`#3d5599` light, `#4c64ad`
  dark). Destructive and warning states use `#c0392b` (light) and `#e05c54`
  (dark). In GTK, use native libadwaita classes (for example,
  `suggested-action`) and follow the system theme.
- **Contrast and accessibility**: keep text at 4.5:1 or higher contrast
  (`_legible()`), disabled labels legible at 4.6:1 or higher against button
  backgrounds (`_dimmest_legible()`), and control borders at 3:1 or higher
  (`_control_edge()`). Set accessible names or descriptions on icon-only
  buttons, toggles, and disclosure widgets.
- **Spacing and sizing**: follow `UI_TOKENS` in `cutline/qt_controls.py`
  (logical pixels scaled by HiDPI and OS fonts):
  - Spacing scale: `4`, `8`, `12`, `16` px (`spacing_xs` to `spacing_lg`)
  - Tool rail: `48` px wide; panel rail: `46` px wide
  - Primary tool buttons: `38` px (`22` px icon); toolbar buttons: `34` px
    (`19` px icon); secondary buttons: `32` px (`17` px icon)
  - Inputs: `30` px (`min-height: 28px` in forms); object rows: `32` px
- **Surfaces and borders**: separate workspace panes with 1 px `@hairline`
  dividers and flat solid surfaces. Use `0` px border radius on structural
  bars and frames, and `4` to `6` px radius on interactive controls.
- **Scroll-wheel safety**: prevent accidental value changes when scrolling a
  settings pane (use `protect_settings_wheel()` in `cutline/gtk_controls.py`
  and the matching Qt form helpers).

### Controls and visual restraint

- Every border, icon, badge, and divider must orient the user, show state, or
  lead to an action. Remove elements that exist only for decoration.
- Use status badges only for exceptional or in-flight states such as an error,
  a disconnected cutter, or an active sync. Do not display perpetual
  normal-state badges such as `ACTIVE`, `READY`, or `SYNCED`, and do not
  animate a badge unless an operation is running.
- Use whitespace, dividers, and typographic hierarchy instead of nested cards
  or uniform card grids. Keep the primary workspace large and secondary
  controls compact.
- Avoid emoji in UI controls, navigation, and headings.
- Reserve monospace type for terminal output, code, or serial numbers.

### Copy and spelling

- Use American spelling everywhere: UI text, docs, comments, identifiers, test
  names, and commit messages (`center`, `color`, `behavior`, `gray`,
  `canceled`).
- Write plain, literal interface text. Avoid marketing phrasing and
  implementation jargon. Do not expose internal architecture, build tools,
  queue internals, or raw database/schema field names in labels, buttons, or
  dialogs.
- Make button labels self-explanatory. If a button needs helper text to explain
  what it does, rewrite the label and delete the helper sentence. Never use a
  disabled button's label as an instruction.

### Warnings and confirmations

- Place controls that silence a warning (for example, `Tested on this stock`)
  after the action buttons instead of mixing them into the value fields.
- Keep blocked-job reasons, safety warnings, scan results, and error messages
  visible outside collapsed sections.

### Screenshots

Whenever a window layout changes, regenerate and inspect screenshots with:

```sh
python3 tools/capture_screenshots.py
```

## What goes in advanced options

Cutline uses collapsed disclosure sections to keep common workflows short
without dropping any Studio setting.

### Keep at the top level

A control stays visible by default when it fits any of these criteria:

- Most users change it on most jobs (sheet size, orientation, card size,
  cutter model, material preset, core cut values).
- It is required to start or verify a basic Print & Cut (open print file,
  check PDF marks, scan for printed marks, test registration, corner test cut).
- It prevents a ruined sheet or damaged mat (safety warnings, blocked-job
  explanations, scan results, warning-dismissal checkboxes).
- It is the main entry point to diagnose a failure before cutting.

### Put in a collapsed disclosure section

A control belongs in a collapsed disclosure section when most users leave it at
its default or adjust it only for a specific material, machine, or troubleshooting
step.

Current disclosure sections:

| Section | Where it lives | What belongs here |
| --- | --- | --- |
| `More Layout Options` | Layout page | Layout engine, cut mode, corner radius, line color, registration mark pattern/insets/arm length/thickness, bleed, skip slots, template export |
| `More Sheet Options` | Printed Sheet page (shown after loading a print file) | PDF check measurement resolution |
| `More Cut Options` | Send page (also in View > More Cut Options) | Acceleration, blade diameter, kerf, per-blade kerf table and corner join/limit, overcut options, cut order sorting, feed and mat options, weed settings, manual Bluetooth connection method/identifier/channel |
| `Test Options` | Dial In a Material section | Non-default material test options |
| `Advanced Transform` | Design workspace | Move By, Rotate By, Scale, Shear |
| `Diagnostic details` | Last cutter scan box | Detailed diagnostic output from the last scan |

When adding a control to `More Cut Options`, include a short description line
under its row (or as its row subtitle in GTK) explaining what it does. When
moving an existing setting into or out of a disclosure section, keep its
tooltip and Help > Glossary entry accurate, and preserve any menu command that
reveals it.

## Cutter safety and data integrity

- Both desktop frontends and the CLI send jobs through `cutline/job.py`.
  Build, decode, and measure every job before sending, and refuse on
  `Job.blocked`.
- Keep `verify.liveness_failures` in every build, and add a probe for each new
  blocking check.
- Use sourced command bytes in `cutline/graphtec.py`. Label unexplained
  constants explicitly.
- Decoded geometry and physical cuts are separate results. Confirm physical
  outcomes with the operator before recording them in `docs/status.md` or
  `docs/studio-parity.md`. A cutting option stays partial until it has been
  used for a physical cut.
- Preserve preset provenance. Derived presets must state "never cut." Measured
  presets need a dated cut and edge inspection.

## Public files and privacy

- Commit Markdown only in `README.md`, `CONTRIBUTING.md`, `AGENTS.md`, and
  `docs/`. Keep local plans, raw captures, and research notes in `notes/`
  (git-ignored).
- Keep public files free of credentials, pairing keys, device identifiers,
  personal paths, and the names of external card-printing tools that produce
  sheets for Cutline.
- Silhouette Card Maker is credited for its layouts and guides. Attribute
  community advice with a date under Materials in `docs/how-it-works.md`, and
  keep it out of presets.

## Tests and checks

Run these before opening a pull request or committing code changes:

```sh
tools/run-tests.sh
cutline cut --dry-run
cutline status
```

`tools/run-tests.sh` builds the Rust core in `rust/cutline_core` first (it
needs `cargo`) and runs the test suite under the assertion audit offline,
without a cutter or VM. Toolkit tests must skip cleanly when Qt or GTK is
missing.

Test guidelines:

- Write a test only for something that can break: a cut, a file, a crash, or
  the interface itself (controls that overlap, misalign, get clipped, or stop
  responding).
- Do not test which group a control sits in, its label, its tooltip, or help
  text. When moving or renaming a control, fix the tests it breaks instead of
  adding new ones.
- For a new guard, test both answers in `tests/test_discrimination.py`.
- For a new refusal or warning, add a firing case in `tests/test_guards.py` and
  verify it fails when the guard is broken.
- For SVG or DXF writer changes, render the Letter portrait proof at 150 dpi
  with `rsvg-convert` and confirm it is 1275 x 1650 pixels.
- When a feature changes, update its row and score in `docs/studio-parity.md`.

## Branches and commits

- Work on a branch and squash to one commit per piece of work.
- Use a plain imperative commit subject with no type prefixes such as `feat:`.
- Fast-forward `main` (`git merge --ff-only`) and delete the branch. Do not
  create merge commits.
- Check prose changes in documentation before committing so wording stays
  plain, direct, and free of filler.

## License

Contributions to Cutline are licensed under the [MIT License](LICENSE).
