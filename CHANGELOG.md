# Changelog

All notable changes to `foremka-cad-mcp` are recorded here.

## Unreleased

Documentation and packaging cleanup; no behaviour changes.

### Added

- `FOREMKA_LAUNCH_LOG` in the README environment table with its real default
  (`$XDG_STATE_HOME/foremka-cad-mcp/foremka.log`, i.e. `foremka.log` next to the
  checkpoint store) and meaning: it receives Foremka's stdout/stderr, and its last lines
  (token redacted) come back in launch and file-open error results.
- `Programming Language :: Python :: 3.13` classifier, because CI tests Python 3.13,
  and `authors = [{ name = "Eszetael" }]` (GitHub handle only, no email).
- The `foremka://guide/pl` resource mentions `foremka_connection` (diagnostics),
  `foremka_launch` (starts Foremka, closes the welcome screen, anti-throttling
  switches), `foremka_open_file`, and `foremka_camera` (fit/standard views; zoom and
  fit margin need the optional `FOREMKA_CDP_PORT`).

### Changed

- Release workflow publishes only to GitHub Releases: the `publish` job for PyPI is
  gone, the build job still runs on `v*` tags, and a release job attaches the wheel
  and sdist to the tag's GitHub release (creating it with notes from the matching
  CHANGELOG section, or `gh release upload --clobber` over an existing one).
  `workflow_dispatch` with a `tag` input can attach files to an existing release.
- Docs: README language switch, intro block with the `uvx` one-liner and section
  links, merged gallery layout, trademark note, and corrected data-directory claim
  (only `mcp-local.json` is read; the single write is the restored
  `window-state.json`). GitHub repository topics added.

### Fixed

- CHANGELOG: the 0.2.0 entry was dated 2026-12-01 but the release was published on
  2026-12-12.

## 0.2.1 - 2026-12-12

Fixes found during live testing against Foremka CAD 0.4.35.

### Added

- `foremka_camera`: fit the model (optional margin), jump to a standard view or reset
  the view through Foremka's own `ui` commands, with a warning when the camera did not
  change. Zoom by a factor and fit margin use an opt-in DevTools mouse-wheel event
  (`FOREMKA_CDP_PORT`); no debugging port is required for normal use.
- `docs/KNOWN_ISSUES.md` documenting upstream 0.4.35 behaviour and the server-side
  workarounds.
- Windows and macOS classifiers in `pyproject.toml` (CI already covers both).

### Fixed

- `foremka_launch` now adds `--disable-renderer-backgrounding`,
  `--disable-backgrounding-occluded-windows` and
  `--disable-background-timer-throttling` by default, merged with
  `FOREMKA_EXTRA_ARGS`. `FOREMKA_BACKGROUND_FLAGS=0` turns the switches off.
- `viewport` results are checked for a stale frame: identical image bytes with changed
  camera metadata add `staleFrame` and `staleFrameWarning`.
- `foremka_launch` dismisses the "Witaj w Foremce" welcome screen and the first-run
  layout chooser once the editor is ready. On by default; `dismiss_welcome=false` or
  `FOREMKA_DISMISS_WELCOME=0` disables it.
- `foremka_shutdown(force=true)` discards an unsaved project through Foremka's own
  `File > New` command before sending SIGTERM, so the process exits cleanly in about
  0.1 s and keeps its window geometry. If a hard kill is still needed, the server
  snapshots and restores `window-state.json`; the result reports which path was used.
- A forced shutdown now kills every process left in the launch session, not only the
  process group, so no Foremka helper processes are left behind.
- `simulation` results that fail with a negative-volume element now carry
  `meshPercentHint` with coarser/finer mesh advice and point to
  `docs/KNOWN_ISSUES.md`.
- Rename/material-only scripts are no longer misattributed to the server: the
  `sameBoundingBox` warning originates in Foremka and is documented as upstream.

### Changed

- Version bumped to 0.2.1.

## 0.2.0 - 2026-12-12

Initial public release.

- stdio MCP proxy for Foremka's built-in local server (24 upstream tools).
- Lifecycle tools: connection diagnostics, launch, shutdown and file opening.
- Checkpoints, offline `.fmk` diff and mesh extraction.
- Release packs, variant families and deterministic 3D-print design checks.
- 6 resources plus a template, 8 Polish workflow prompts, completions, elicitation,
  structured output and long-call (`stillRunning`) handling.
- Linux support verified; Windows and macOS paths implemented and covered by CI.
