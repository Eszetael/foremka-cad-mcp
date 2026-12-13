# foremka-cad-mcp (English summary)

[Polski](README.md) · **English**

![Helical planetary gearbox generated via foremka-cad-mcp in Foremka CAD](docs/assets/przekladnia-render.jpg)

An independent stdio MCP server that forwards Foremka CAD's 24 built-in tools unchanged and adds 14 local tools of its own (lifecycle, files, checkpoints, offline `.fmk` diff/mesh, release packs, parameter variants, 3D-print checks). It never replaces Foremka's built-in MCP server or changes its installation.

```bash
uvx --from git+https://github.com/Eszetael/foremka-cad-mcp foremka-cad-mcp
```

More: [How it works](README.md#jak-to-działa) · [Quick start](README.md#szybki-start) (Polish, primary documentation).

![3D PCB rendered from a SPICE netlist: 17 copper traces, 0 ERC/DRC errors, 17 solid bodies](docs/assets/eda-pcb-3d.jpg)

![1.6 m UAV sailplane VLM analysis: L/D 19.91, CL 0.607, 3D lift distribution and wake](docs/assets/uav-aero-vlm.jpg)

![Exploded bevel gear differential: 8 meshing bodies, 40T crown wheel, 12T pinion](docs/assets/dyferencjal-render.jpg)

![10x4.5 NACA 4412 propeller BEMT: 11.15 N static thrust, 64.7% peak efficiency](docs/assets/propeller-bemt.jpg)

![Steel S235 tuning fork modal FEM: 440.4 Hz A4 mode validated against Euler-Bernoulli](docs/assets/modal-fem-3d.jpg)

![5-element 145 MHz Yagi over real ground: SWR 1.000 after NEC-2 optimization, 15.4 dBi](docs/assets/yagi-rf-3d.jpg)

An MCP server for **Foremka CAD** on Linux (Windows/macOS experimental). It proxies
Foremka's built-in local MCP server unchanged (24 tools) and adds 14 local tools for
lifecycle, files, checkpoints, offline `.fmk` diff/mesh, release packs, parameter
variants, deterministic 3D-print checks and camera framing/zoom. It also exposes 6
resources + 1 template, 8 Polish workflow prompts, completions, elicitation, structured
output and logging.

- Install: `uvx --from git+https://github.com/Eszetael/foremka-cad-mcp foremka-cad-mcp`, or `uv sync && uv run foremka-cad-mcp`.
- Orca: `orca bot tools add "uv --directory <path/to/foremka-cad-mcp> run --frozen foremka-cad-mcp" --name foremka-cad`.
- Git for CAD: `.gitattributes` maps `*.fmk diff=foremka`; configure
  `git config diff.foremka.textconv "foremka-cad-mcp fmk textconv"`.
- Safety: checkpoints are plain `.fmk` copies; restore asks before discarding unsaved
  work and opens a copy under `restored/`; shutdown only stops a Foremka this server
  started; tokens are always redacted.
- The server never changes Foremka's installation: it only reads `mcp-local.json`, and
  after a forced hard kill it restores `window-state.json` from a snapshot taken just
  before, so the window geometry survives.
- Foremka 0.4.35 workarounds: launch adds Chromium's anti-backgrounding switches
  (`FOREMKA_BACKGROUND_FLAGS=0` disables), closes the welcome/layout screen by default,
  and `force` shutdown discards through File > New before SIGTERM so the window state
  survives. Camera zoom and fit margin are opt-in via `FOREMKA_CDP_PORT`.
- Upstream limitations are listed in `docs/KNOWN_ISSUES.md` (stale frames, view commands
  ignored in some workspaces, modal-mesher negative-volume errors, sameBoundingBox).
- No vendor text is bundled: the tool catalogue is fetched live and cached at runtime
  with mode 0600.
- Live-verified engineering domains: VLM aerodynamics (UAV L/D 19.91, stability +11.6% MAC),
  centrifugal rotor hydraulics (Wiesner/Gülich, 56.2% efficiency), progressive FDM PLA
  fracture (25 steps, 86.28 N peak), exploded bevel differential (8 bodies), BIM house with
  PN-ISO 9836 areas, parametric L-kitchen with island (90% nesting, PLN costing), propeller
  BEMT (10x4.5 NACA 4412: 11.15 N static thrust, 64.7% peak efficiency), steel S235
  tuning-fork modal FEM (440.4 Hz A4, solver validated within 0.12%), and RF Yagi NEC-2
  optimization (SWR 1.000, 15.4 dBi over ground, F/B 19.8 dB).
- Releases are GitHub Releases: the wheel and sdist are attached to the tag, and nothing
  is published to PyPI. The CHANGELOG and the release notes taken from it are in Polish.
- This is an independent project, not a product of Foremka's author.

The full documentation (Polish, primary) is in [`README.md`](README.md). Licensing
questions: open an issue in the repository.

Licence: MIT. "Foremka" and "Foremka CAD" are names of the program owned by its author;
this project is independent, not affiliated with the author, and uses the names only to
say what it works with.
