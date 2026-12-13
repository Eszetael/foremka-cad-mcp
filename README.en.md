# foremka-cad-mcp

[Polski](README.md) · **English**

**Drive Foremka CAD from any AI agent** — over MCP (Model Context Protocol), with checkpoints, `.fmk` file diffing in git, release packs and 3D-print design checks.

![Helical planetary gearbox generated via foremka-cad-mcp in Foremka CAD](docs/assets/przekladnia-render.jpg)

An independent stdio MCP server: it forwards Foremka's 24 built-in tools unchanged, adds 14 local tools of its own (application lifecycle, files, checkpoints, offline diffing and mesh extraction from `.fmk`, release packs, parameter variants, 3D-print checks), and exposes 6 resources + a template and 8 Polish prompts. Linux is verified; Windows and macOS are experimental. It does not replace Foremka's built-in MCP server and does not change its installation.

```bash
uvx --from git+https://github.com/Eszetael/foremka-cad-mcp foremka-cad-mcp
```

More: [How it works](README.md#jak-to-działa) · [Quick start](README.md#szybki-start).

## Examples generated live through MCP

Every model, 3D visualisation and drawing sheet below was built and verified end to end by an AI agent using `foremka-cad-mcp` (with `measure`/`inspect_body` checks, collision checks and exports):

| Challenging 3D geometry (twisted loft + ribs + M42 thread) | WL-608 bearing bracket (from a technical drawing, 0.00 mm) | ISO 7200 technical drawing sheet (A4, PL) |
|---|---|---|
| ![Turbine diffuser — 6 views](docs/assets/dyfuzor-views.png) | ![WL-608 bearing bracket — 6 views](docs/assets/wspornik-views.png) | ![WL-608 bearing bracket — A4 technical drawing](docs/assets/wspornik-rysunek.jpg) |

| Closed-loop FEM for FDM 3D printing (`fdm-pla`) | Bent sheet metal (`unfold → cut through the bend → refold + flat pattern`) | Generative `voronoi_2d` lattice + 3D `emboss` lettering on a cylinder |
|---|---|---|
| ![Anisotropic FEM for FDM PLA — von Mises stress map](docs/assets/fem-stress.jpg) | ![Bent sheet metal with a cut through the bend line and a 2D flat pattern](docs/assets/sheet-metal.jpg) | ![Voronoi panel and wrapped 3D lettering on a cylindrical surface](docs/assets/voronoi-emboss.jpg) |

| Robotics: two-disc cycloidal drive 11:1 (22 bodies) | 3D welded structure (SHS 40×40×3 + gussets + welds) | CNC CAM: `dogbone` reliefs + 3D toolpaths + Fanuc G-code |
|---|---|---|
| ![Two-disc cycloidal drive 11:1](docs/assets/cykloidalna-render.jpg) | ![3D welded frame with fillet welds and a cut list](docs/assets/rama-spawana.jpg) | ![2.5D CNC toolpaths in an aluminium blank](docs/assets/cam-cnc.jpg) |

| 3D electronics: two-sided PCB from a SPICE netlist (17 3D bodies, 0 ERC/DRC errors) | Parametric L-kitchen + island (90% nesting, PLN costing) |
|---|---|
| ![Two-sided PCB in 3D view: FR4 laminate, copper, holes, capacitor, LED and resistors](docs/assets/eda-pcb-3d.jpg) | ![L-shaped kitchen run with an island, appliance towers and oak worktops](docs/assets/kuchnia-meble-3d.jpg) |

| 1.6 m UAV sailplane — VLM aerodynamics (`L/D 19.91`) | Centrifugal pump impeller + hydraulics (`η 56.2%`) | Progressive FDM PLA fracture (`86.28 N`) |
|---|---|---|
| ![1.6 m UAV sailplane — 3D lift distribution and wake](docs/assets/uav-aero-vlm.jpg) | ![Centrifugal pump impeller — 6 B-spline blades and hydraulics](docs/assets/wirnik-rotor.jpg) | ![Progressive fracture of a notched FDM PLA bracket — fracture surface](docs/assets/pekanie-fracture.jpg) |

| Exploded differential (8 bodies) | BIM architecture — two-storey house (PN-ISO 9836) | 1:50 ground-floor plan + A1 documentation |
|---|---|---|
| ![Bevel gear differential in an exploded view](docs/assets/dyferencjal-render.jpg) | ![Two-storey house in 3D — plot, terrace, balcony, 32° roof](docs/assets/budynek-bim-3d.jpg) | ![1:50 ground-floor plan with a PN-ISO 9836 area schedule](docs/assets/budynek-rzut.jpg) |

| 10×4.5 NACA 4412 propeller — BEMT (`T 11.15 N`) | S235 tuning fork — modal FEM (`440.4 Hz`) | 5-element 145 MHz Yagi — NEC-2 (`SWR 1.000`) |
|---|---|---|
| ![10×4.5 NACA 4412 propeller — 2 blades, BEMT in hover and in flight](docs/assets/propeller-bemt.jpg) | ![Steel S235 tuning fork — A4 mode at 440.4 Hz and solver validation](docs/assets/modal-fem-3d.jpg) | ![5-element 145 MHz Yagi antenna above ground — NEC-2](docs/assets/yagi-rf-3d.jpg) |

<details>
<summary>Details and numbers for all 19 examples</summary>

- **Planetary gearbox (above):** 6 meshing bodies with 15° helical teeth (`planetary_gear` + `color` + `move`), backlash verified with `measure(interference=…)` = `0.0666 mm` with no collisions.
- **Turbine diffuser (80 operations):** 3-section twisted `loft` (square → octagon → circle, `twist: 20°`), 4 ribs in a polar pattern, 4 counterbored M6 holes, 6 flange holes and a modelled external thread **M42 × 4.5**; `foremka_fmk_extract_mesh` extraction without launching Foremka → binary STL (10,120 triangles).
- **WL-608 bearing bracket (15 `param()` parameters):** 608 bearing seat (`Ø22.00 × 7.00 mm`), through hole `Ø12.00`, lubrication channel `Ø4.00`, `4× Ø6.60` on a `76×28 mm` pattern, `foremka_check_design` (`passed: true`), `foremka_export_variants` (`L=100/120` with parameter restore) and an automatic A4 ISO 7200 sheet (`drawing`).
- **Closed-loop FDM FEM optimization (`simulation`):** anisotropic `fdm-pla` (25% `gyroid`, 3 perimeters, 0.2 mm layers, `150 N` load): iteration 1 (`arm_t=4 mm`, `rib_t=3 mm`) → `Safety Factor = 0.546` (failure force `81.9 N`, it breaks); after `foremka_checkpoint` and `set_parameter` (`8 mm / 8 mm`) → `Safety Factor = 1.76`, failure force **`264.6 N`**, stress `28.34 MPa`, deflection `1.43 mm` in 0.6 s per solve!
- **Bent sheet metal with K-factor 0.44:** two 90° bends (`flange`) → `unfold` → a hole cut straight through the bend line → `refold` + flat `flat_pattern` (`202.19 × 2 × 70 mm`) with bend lines for the laser.
- **`voronoi_2d` lattice + wrapped `emboss` on a cylinder:** a 24-cell generative panel with a constant 2.8 mm rib width and raised 3D lettering wrapped around a curved sleeve.
- **Cycloidal drive 11:1 (`cycloidal_drive`):** a complete 22-body assembly (2 cycloidal discs, the eccentric, 12 housing rollers, 6 output pins and the housing).
- **3D welded structure (`structure_member` + `gusset` + `end_cap` + `weld`):** a frame of `SHS 40x40x3` profiles cut at 45°, 4 `BL 6×90×90` gussets, 4 `BL 8×90×90` base plates, automatic `a=4 mm` fillet welds and a `cut_list()` with masses.
- **Full CAD → CNC CAM path (`dogbone` + `cam`):** an aluminium body with automatic `dogbone` corner reliefs for a 3-flute Ø6 cutter → `face` + `pocket2d` planning → cutting simulation (`collisions: none`, `gougeMm: 0`, time `120 s`) → **Fanuc ISO post-processor (382 lines of ready G-code `O1001`)**.
- **3D PCB from a SPICE netlist (`electronics`):** schematic from a SPICE netlist → ERC 0 errors → `ngspice` simulation (`op` + `tran`) → automatic two-layer PCB routing (17 traces, 0 unrouted) → DRC 0 errors → `board_to_cad` 17 3D bodies: FR4 laminate, copper, holes, capacitor, LED, resistors.
- **VLM aerodynamics (`simulation` `aero`, `NeuralFoil`):** a 1.6 m UAV sailplane (`CadQuery`: loft and spline profiles), balanced with a 260 g 4S LiPo pack for a stable static margin of **+11.6% MAC** (`SC` ahead of `PN`), **`L/D = 19.91`** at `α = 4.5° / 15 m/s` (`CL = 0.607`, lift `20.51 N`, `V_stall = 7.04 m/s`), with a 3D lift distribution and wake.
- **Centrifugal pump impeller + hydraulics (`rotor`):** 6 smooth curved B-spline blades + a conical hub with a keyway (`D2 = 109 mm`) + an automatic Wiesner/Gülich hydraulic solver at 2900 RPM in water (`Q = 2.11 m³/h`, head `H = 13.36 m`, `Δp = 130.8 kPa`, efficiency `η = 56.2%`, `NPSHr = 1.08 m`).
- **Progressive fracture simulation (`simulation` `fracture`):** a notched `fdm-pla` bracket loaded step by step through **25 steps** until it physically tears into two parts (`separated: true`, peak fracture force `86.28 N`) with a visible 3D fracture surface.
- **Exploded differential (`differential`):** 8 bodies in bevel mesh (40T crown wheel, 12T pinion, two 16T side gears, two 10T planet gears, a two-part carrier offset in the exploded view).
- **BIM architecture (`building`, PN-ISO 9836):** a two-storey house with a plot, driveway, terrace, glass balcony balustrade, 32° gable roof, 6 sheets of A1 construction documentation (1:50 ground-floor plan) and a net/usable floor area schedule per PN-ISO 9836.
- **Parametric kitchen with an island (`furniture`):** L-shaped run + island, appliance towers, sink under the window, induction hob, oak worktops, guillotine nesting (**90% yield on 18 mm board**, 6 sheets), a full hardware list and a PLN costing (`PLN 13,014.90 net / PLN 16,008.33 gross`).
- **10×4.5 NACA 4412 propeller (BEMT, `simulation` `rotor` axial):** 2 blades, `D = 252 mm`, carbon; at 8500 rpm in hover (`static`): thrust `T = 11.15 N`, torque `Q = 0.160 N·m`, power `P = 142 W`, `CT = 0.112`, `CP = 0.040`, `FM = 0.75`; at 12 m/s: `T = 5.89 N`, `η = 61.3%`; best efficiency `64.7%` at 13.8 m/s (manual check: `T = CT·ρ·n²·D⁴`, `P = CP·ρ·n³·D⁵`).
- **Steel S235 tuning fork — modal FEM (`simulation`):** `6×8 mm` tines, in-plane antiphase mode at `f = 440.4 Hz` (A4, +1.5 cents) after tuning the tine length `106.7 → 95.2 mm`; the solver was validated on a clamped cantilever against Euler-Bernoulli: `440.85 Hz` versus `440.3 Hz` (+0.12%).
- **5-element 145 MHz Yagi — NEC-2 + `antenna_optimize`:** `10 m` above real ground, impedance `46.6 + j0.2 Ω` (SWR 1.07) → `50.0 + j0.01 Ω` (SWR `1.000`) in 46 evaluations; gain `15.4 dBi` over ground, `F/B = 19.8 dB`, `SWR ≤ 1.31` across 143–147 MHz (`1.26` / `1.30` at the band edges).

</details>

## What this gives you

1. **All 24 Foremka tools** (`run_script`, `measure`, `views`, `save_project`, `history`, `cam`, `ui`, …) over stdio MCP, with autostart, token rotation and port switching.
2. **Things outside the editor:** `.fmk` checkpoints, file diffing and mesh extraction without launching Foremka, a STEP/3MF/STL package + report, a family of parameter variants with guaranteed restore, and 3D-print checks.
3. **The full MCP protocol:** 6 resources + a template, 8 Polish prompts, completions, elicitation, structured output, logging and long-call handling (`stillRunning`).

## Client configuration

**Claude Desktop** (`claude_desktop_config.json`):

```json
{"mcpServers": {"foremka-cad": {
  "command": "uvx",
  "args": ["--from", "git+https://github.com/Eszetael/foremka-cad-mcp", "foremka-cad-mcp"]
}}}
```

**Claude Code:**

```bash
claude mcp add foremka-cad -- uvx --from git+https://github.com/Eszetael/foremka-cad-mcp foremka-cad-mcp
```

**Cursor** (`~/.cursor/mcp.json`):

```json
{"mcpServers": {"foremka-cad": {"command": "uvx", "args": ["--from", "git+https://github.com/Eszetael/foremka-cad-mcp", "foremka-cad-mcp"]}}}
```

**OpenCode** (`opencode.json`):

```json
{"mcp": {"foremka-cad": {"type": "local", "command": ["uvx", "--from", "git+https://github.com/Eszetael/foremka-cad-mcp", "foremka-cad-mcp"], "enabled": true}}}
```

**Orca** (from the repository directory):

```bash
orca bot tools add "uv --directory $PWD run --frozen foremka-cad-mcp" --name foremka-cad
```

## Local tools (14)

| Tool | What it does |
|---|---|
| `foremka_connection` | Connection, version, project and tool-catalogue diagnostics (no token). |
| `foremka_launch` | Starts the application and waits for the editor; optionally opens a file; by default it closes the welcome screen and adds switches that prevent background throttling. |
| `foremka_shutdown` | Closes only a Foremka started by this server; `force` first discards changes via `File > New`, then cleans up with SIGTERM (window state preserved). |
| `foremka_camera` | Fits the model (with a margin), standard views and zoom; zoom/margin require the optional DevTools port. |
| `foremka_open_file` | Opens a `.fmk` or imports STEP/IGES through the "Insert model" panel. |
| `foremka_inspect_fmk` | Reads `.fmk` without launching Foremka: operations, bodies, parameters, binary data, SHA-256. |
| `foremka_checkpoint` | `.fmk` copy with a label, SHA-256 and pruning of old history. |
| `foremka_checkpoints` | Lists checkpoints (without launching Foremka). |
| `foremka_restore` | Restores a checkpoint with a copy under `restored/` and a safety checkpoint. |
| `foremka_diff_fmk` | Compares two `.fmk` files: operations, bodies, parameters, materials, binary data. |
| `foremka_fmk_extract_mesh` | STL/GLB from the glTF cache inside `.fmk` (experimental, without launching Foremka). |
| `foremka_release_pack` | STEP/3MF/STL/FMK + `views.png` + `raport.md` + `manifest.json`. |
| `foremka_export_variants` | A family of variants; parameters are always restored in `finally`. |
| `foremka_check_design` | Deterministic checks: bodies, dimensions, build volume, mass, interference, filament. |

### Foremka tools (24, forwarded unchanged)

`status`, `reference`, `run_script`, `read_model`, `views`, `viewport`, `measure`, `inspect_body`, `get_selection`, `set_parameter`, `delete_parameter`, `save_project`, `open_project`, `undo_last_script`, `stop_script`, `workspace`, `cam`, `electronics`, `simulation`, `drawing`, `furniture`, `building`, `history`, `ui`.

## Git for CAD

`.gitattributes` (already in the repo):

```gitattributes
*.fmk diff=foremka
```

One-time setup:

```bash
git config diff.foremka.textconv "foremka-cad-mcp fmk textconv"
```

From then on `git diff` on `.fmk` shows readable lines (operations, bodies, parameters). Previews:

```bash
foremka-cad-mcp fmk info <file.fmk>
foremka-cad-mcp fmk diff <a.fmk> <b.fmk>
foremka-cad-mcp fmk mesh <file.fmk> <out.stl>
```

## Safety

- **Checkpoints** are plain `.fmk` copies; they change neither the document nor the save target. The `checkpoints/` directory has mode `0700`, files `0600`.
- **Restore** always copies the checkpoint to `restored/` and takes a safety checkpoint first; with unsaved changes it asks the human (elicitation), and without client support it requires `discard=true`.
- **Autostart** launches only the official launcher; `foremka_shutdown` closes only a process started by this server.
- **The `fml_…` token** never reaches logs, results or commits (redacted even in nested errors and stack traces).
- The server never writes `.fmk` files on its own, and uses neither CDP nor the internal REST API.

## Notes on Foremka, data and releases

- The server does not change Foremka's installation. From the user data directory (`~/.config/Foremka`) it reads only `mcp-local.json` (port and token); the only write is `window-state.json`, restored from a copy taken just before a forced hard shutdown (`foremka_shutdown(force=true)`) so the window geometry survives.
- No vendor text is bundled: the 24-tool catalogue is fetched from the running Foremka and cached in the user cache (mode `0600`).
- **Foremka 0.4.35 workarounds:** `foremka_launch` adds Chromium's anti-backgrounding switches (`FOREMKA_BACKGROUND_FLAGS=0` disables them) so `viewport` is not delayed in the background, and closes the "Welcome to Foremka"/layout screen by default; `force` shutdown discards changes through `File > New` before SIGTERM so the window state survives. Camera zoom and fit margin are opt-in via `FOREMKA_CDP_PORT`.
- Foremka 0.4.35 has a known issue passing files to an already-running instance (`second-instance`): the file is queued, but the editor may not open it. A file passed at application start opens reliably, which is why `foremka_launch(file=…)` and autostart pass it as a launch argument.
- Upstream limitations are listed in [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) (stale frames, view commands ignored in some workspaces, modal-mesher negative-volume errors, `sameBoundingBox`).
- Releases are GitHub Releases with the wheel and the source archive (sdist; `dist/*.whl`, `dist/*.tar.gz`) attached to the tag; the package is not published to PyPI. The CHANGELOG and the release notes taken from it are in Polish.

## Platforms

- **Linux** — verified (Wayland/X11, launcher and AppImage).
- **Windows** — experimental: `%APPDATA%\Foremka`, `%LOCALAPPDATA%\Programs\Foremka\Foremka.exe`, portable build (`portable.txt` → `data`, port 47626). Please report problems.
- **macOS** — experimental: `~/Library/Application Support/Foremka`, `/Applications/Foremka.app`.

CI runs the tests without Foremka (against a stub of its server) on all three systems; live tests against a running Foremka run locally.

## Development

```bash
uv sync
uv run ruff check src tests scripts
uv run pytest -q                         # fully offline (upstream stub)
FOREMKA_LIVE=1 uv run pytest tests/live -v
uv run python scripts/smoke_stdio.py
uv build
```

`scripts/snapshot_upstream.py` refreshes only the local cache (`0600`); `--out` writes a local JSON file on explicit request, and it should not be committed without Foremka's author's consent.

The full documentation — environment variables, resources, prompts, FAQ and the built-in-server comparison — is in Polish in [`README.md`](README.md), which is the primary source.

## Licence

MIT (see `LICENSE`). "Foremka" and "Foremka CAD" are names of the program owned by its author; this project is independent and not affiliated with the author, and uses the names only to say what it works with. If you are Foremka's author and want to change how the integration works, open an issue in the repository.
