# Contributing to Cutline

Cutline is an independent project for design and Print & Cut on Silhouette
cutters. For installation and usage, see [README.md](README.md) and the
[docs](docs/README.md). Maintainers and automated tools can also refer to the
short checklist in [AGENTS.md](AGENTS.md).

## Ways to help

You do not need to write code to contribute.

- Report bugs with steps to reproduce, your OS, Cutline version, and whether you
  used the Qt or GTK frontend.
- Share hardware test results. So far, Cutline has been tested regularly only on
  a Cameo 4 (plus one reported registered cut on a Cameo 3). If you run a job
  on another model or over a different connection, note the cutter model,
  connection (USB or Bluetooth), material, settings used, and whether the cut
  succeeded or failed. See [docs/status.md](docs/status.md) for what is still
  untested.
- Improve documentation, tooltips, or [Help > Glossary](cutline/desktop_help.py)
  entries when a setting or workflow is unclear.
- Send code changes for bug fixes, file format support, UI improvements, or
  missing [Silhouette Studio parity](docs/studio-parity.md) features.

## Setting up a checkout

You need Python 3 and Rust (`cargo`). Cutline requires the compiled Rust core
at runtime, so you must build it before running from a source checkout.

```sh
./tools/build-native.sh
```

`tools/build-native.sh` compiles `rust/cutline_core` in release mode and copies
the shared library into `cutline/`. It works offline once Cargo has the crates
cached.

After building, run Cutline directly from the repository:

```sh
./bin/cutline status
./bin/cutline gui
```

The GUI automatically chooses GTK on GNOME and Qt elsewhere. To test a specific
frontend, install its bindings (PySide6 for Qt, or GTK 4 and libadwaita for
GTK) and pass `--frontend`:

```sh
./bin/cutline gui --frontend qt
./bin/cutline gui --frontend gtk
```

On Linux, USB access requires udev rules. You can run `./bin/cutline setup-usb`
or install them from the app under **Help > USB Access**.

## Repository layout

| Directory | Contents |
| --- | --- |
| `cutline/` | Python package: job builder (`job.py`), stream verification (`verify.py`), GP-GL encoding (`graphtec.py`), transports, geometry and file formats, shared UI text (`send_sections.py`, `desktop_help.py`, `starting_guide.py`), Qt frontend (`qt_*.py`), and GTK frontend (`gui.py`, `gtk_*.py`, `editor*.py`). |
| `rust/cutline_core/` | Native Rust library used by Cutline at runtime. Only `verify.py` keeps a Python fallback (`CUTLINE_DISABLE_NATIVE=1`). |
| `tests/` | Offline test suite. Cutter connections are simulated. |
| `docs/` | User manual, reference, file formats, hardware status, parity chart, and packaging notes. |
| `packaging/` | AppImage, Flatpak, RPM (`cutline.spec`), Arch (`aur/PKGBUILD`), and Windows installer scripts. |
| `tools/` | Developer scripts: `run-tests.sh`, `build-native.sh`, `audit_tests.py`, `capture_screenshots.py`, and `audit-gui.py`. |
| `notes/` | Git-ignored folder for local plans, raw captures, and research notes. |

## Guidelines for changes

### Keep every Silhouette Studio feature

Cutline aims for parity with Silhouette Studio across materials and workflows.
Leave settings available even when they do not apply to cutting cards (vinyl
weeding options, for example). To keep common workflows readable, place settings
that most users leave at their default inside a collapsed disclosure section:

- `More Layout Options` on the Layout page
- `More Sheet Options` on the Printed Sheet page
- `More Cut Options` on the Send page (also reachable from **View > More Cut Options**)
- `Test Options` in Dial In a Material
- `Advanced Transform` in the Design workspace
- `Diagnostic details` in the last cutter scan box

Settings needed to start a Print & Cut, avoid a ruined sheet or damaged mat, or
diagnose a failure stay visible at the top level. Keep blocked-job reasons,
warnings, scan results, and error messages outside collapsed sections. When a
setting is unclear, explain it in its tooltip and in Help > Glossary.

### Desktop UI and wording

Cutline ships two desktop frontends: Qt (`cutline/qt_gui.py`,
`cutline/qt_design.py`) and GTK (`cutline/gui.py`). When adding or changing a
desktop feature, update both frontends and use the same control names and
section titles in each. Keep shared text in `cutline/send_sections.py`,
`cutline/desktop_help.py`, and `cutline/starting_guide.py` so both apps stay in
sync.

A few UI conventions to follow:

- Derive surface colors from the system theme so light and dark modes both work.
  In Qt, use the palette tokens from `workspace_style()` in
  `cutline/qt_controls.py` (accent `#3d5599` light / `#4c64ad` dark, warnings
  `#c0392b` light / `#e05c54` dark); in GTK, use standard libadwaita classes.
- Keep text at 4.5:1 contrast or higher, disabled labels at 4.6:1 or higher, and
  control borders at 3:1 or higher. Set accessible names on icon-only buttons,
  toggles, and disclosure widgets.
- Use `UI_TOKENS` in `cutline/qt_controls.py` for Qt spacing (4, 8, 12, 16 px)
  and sizing. Separate workspace panes with flat surfaces and 1 px dividers,
  with 0 px radius on structural frames and 4 to 6 px on interactive controls.
- Protect numeric controls in scrolling panes from accidental wheel changes
  (`protect_settings_wheel()` in `cutline/gtk_controls.py` and the matching Qt
  helpers).
- Show status badges only for exceptional or active states (errors,
  disconnected cutter, or an operation in progress). Use whitespace and dividers
  instead of nested cards, and keep monospace text for code, terminal output, or
  serial numbers.
- Place controls that silence a warning (such as `Tested on this stock`) after
  action buttons.
- Use plain, literal American English everywhere: UI text, docs, comments,
  identifiers, test names, and commit messages (`center`, `color`, `behavior`,
  `gray`, `canceled`). Make button labels self-explanatory, and avoid marketing
  wording, emoji in controls, and internal jargon in user-facing labels.

If you change a window layout, regenerate and inspect the screenshots:

```sh
python3 tools/capture_screenshots.py
```

### Cutter safety and hardware results

- Route all cutter jobs (from Qt, GTK, and the CLI) through `cutline/job.py` so
  every job is built, decoded, and checked before sending. Refuse to send when
  `Job.blocked` is set.
- Keep `verify.liveness_failures` in every build, and add a probe for any new
  blocking check.
- Use sourced command bytes in `cutline/graphtec.py`. Mark any unexplained
  constant explicitly.
- Keep decoded geometry and physical cuts separate. Confirm real hardware
  outcomes before recording them in `docs/status.md` or `docs/studio-parity.md`.
  A cutting option stays partial until it has been used for a physical cut.
- Preserve preset provenance: derived presets must say "never cut," and
  measured presets need a dated cut and edge inspection.

### Public files and privacy

Commit Markdown only in `README.md`, `CONTRIBUTING.md`, `AGENTS.md`, and
`docs/`. Keep local plans, scratch notes, and raw captures in `notes/`, which
is git-ignored. Do not commit credentials, pairing keys, device identifiers,
personal file paths, or the names of external card-printing tools.

Silhouette Card Maker is credited for its layouts and guides. Community advice
belongs under Materials in `docs/how-it-works.md` with a date, and stays out of
presets.

## Running checks

Run these before opening a pull request:

```sh
./tools/run-tests.sh
./bin/cutline cut --dry-run
./bin/cutline status
```

`tools/run-tests.sh` rebuilds `rust/cutline_core` when needed and runs the test
suite offline under the assertion audit (which flags tests that pass without
asserting anything). You can pass `-k PATTERN` to run a subset of tests. Tests
that need Qt or GTK must skip cleanly when those toolkits are absent.

GitHub runs the Rust tests and this suite, with Qt and GTK installed, on every
pull request and every push to `main` (`.github/workflows/tests.yml`).

When writing tests:

- Test behavior that can break: a cut, a file format, a crash, or UI layout
  issues such as overlap, clipping, or unresponsive controls. Skip tests for
  which group a control sits in, its exact label, its tooltip, or help text.
- For a new guard, cover both passing and failing cases in
  `tests/test_discrimination.py`.
- For a new refusal or warning, add a firing case in `tests/test_guards.py` and
  confirm it fails if the guard is disabled.
- If you change the SVG or DXF writer, render the Letter portrait proof at
  150 dpi with `rsvg-convert` and confirm it is 1275 x 1650 pixels.
- If a feature changes status, update its row and score in
  `docs/studio-parity.md`.

## Submitting a pull request

1. Work on a branch off `main`.
2. Squash your changes into one commit per logical piece of work with a plain
   imperative subject line (no prefixes like `feat:`).
3. Make sure the checks above pass and include screenshots in the PR if you
   changed the UI.
4. Maintainers integrate changes by fast-forwarding `main` (`git merge
   --ff-only`), so keep your branch rebased on current `main` with no merge
   commits.

Read through any doc prose changes before opening the PR to keep the wording
plain and direct. For release packaging and maintainer procedures, see
[AGENTS.md](AGENTS.md).

## License

Contributions to Cutline are licensed under the [MIT License](LICENSE).
