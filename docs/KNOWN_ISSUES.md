# Known upstream issues in Foremka CAD 0.4.35

This page records behaviour observed in Foremka CAD 0.4.35 that is not caused by
`foremka-cad-mcp`. The server works around what it safely can; the rest is documented
so that callers can interpret the results. The items may change in later Foremka
builds, and the workarounds are intentionally narrow.

## 1. SIGTERM on an unsaved project opens a native beforeunload prompt

Sending SIGTERM to a Foremka window with unsaved changes raises the native
"Projekt ma niezapisane zmiany" prompt. The main process then waits for a human,
so a scripted shutdown escalates to SIGKILL after the grace period and the saved
window geometry can be lost.

Workaround in `foremka_shutdown(force=true)`: the server first discards the changed
document through Foremka's own `ui run file.new` command and its primary
"Utwórz nowy" button, waits until `status.unsavedChanges` is false, and only then
sends SIGTERM. The result reports
`"discarded_unsaved_changes": "file.new (Utwórz nowy)"` and
`"shutdown_path": "discard_then_sigterm"`. If that path is unavailable, the server
snapshots `<userData>/window-state.json` before the kill and restores it afterwards
(`"window_state_restored": true`).

`open_project(new, discard)` is not used for this: in 0.4.35 it blocks the local MCP
bridge behind the same confirmation prompt, so subsequent calls time out.

## 2. viewport can return a stale frame while the window is unfocused

Chromium throttles renderer and timer work in unfocused or occluded windows. The
`viewport` tool can then return the previous image even though the model or camera
changed. This is most visible when an agent works while the Foremka window is in the
background.

Workaround: `foremka_launch` adds these Chromium switches by default:

    --disable-renderer-backgrounding
    --disable-backgrounding-occluded-windows
    --disable-background-timer-throttling

They are merged with `FOREMKA_EXTRA_ARGS` and can be turned off with
`FOREMKA_BACKGROUND_FLAGS=0`. In addition, when a `viewport` call returns the same
image bytes as the previous call but its camera metadata changed, the server adds
`"staleFrame": true` and `"staleFrameWarning"` to the result.

## 3. No camera zoom API; view commands are ignored in some workspaces

`viewport` has no camera arguments, and `view.fit` frames the model loosely. The
`ui run view.face.*` and `ui run view.fit` commands have no effect in the simulation
workspace (the workspace keeps its own view), even though they work in the solid
workspace. There is no MCP or script function that accepts a zoom factor; only a
mouse-wheel input event can produce an arbitrary zoom.

Workaround: the local `foremka_camera` tool uses Foremka's `ui` commands for
`fit`, `home` and the standard faces. It compares camera metadata before and after
the command and returns a warning when nothing changed. Zoom by a factor and fit
with a margin use a mouse-wheel event over the editor page, which requires the
optional DevTools port (`FOREMKA_CDP_PORT`, disabled by default); without it the
tool returns `cdp_not_enabled` with an explanation.

## 4. The start screen covers the workspace after launch

On a fresh profile, Foremka shows the layout chooser and then the "Witaj w Foremce"
welcome screen. The welcome screen has no Escape shortcut; only its close button
removes it. While it is open, the editor is present but partly covered.

Workaround: after the editor is ready, `foremka_launch` dismisses the layout chooser
with Escape and clicks the welcome screen's close button. The option is on by
default and can be disabled per call (`"dismiss_welcome": false`) or with
`FOREMKA_DISMISS_WELCOME=0`. Other dialogs (save changes, delete, import options)
are never closed by this routine.

## 5. false `sameBoundingBox` warning after rename or material-only scripts

Some `run_script` calls that only rename a body or set its material still produce a
`sameBoundingBox` warning. The warning does not come from `foremka-cad-mcp`; the
server has no code path that emits it. It is informational in Foremka 0.4.35: the
geometry is unchanged and the returned model is correct. The server leaves the
warning in the upstream output and does not rewrite it.

## 6. Modal mesher reports a negative-volume element on some unions

A modal (FEM) study can fail meshing with "negative volume element" (sometimes
localised as "ujemna objętość elementu") on a union that is geometrically valid.
The failure depends on element size, so a body that meshes at one `meshPercent`
can fail at another.

Minimal reproduction observed in 0.4.35: build a sphere, a cylinder and a U-shaped
arc profile, union them into one body, create a modal study and solve with
`meshPercent: 2.5`. The mesher reports a negative-volume element. Replacing the
U-arc with a square stem makes the same study mesh successfully. Re-running the
solve with a coarser mesh (about `5`-`10`) or a finer one (about `1.5`-`2`) can
avoid the failing element size.

Workaround: when a `simulation` result contains this error, the server appends
`"meshPercentHint"` (and `"upstreamIssue": "negative-volume-element"`) with the
coarser/finer retry advice. The geometry is not modified by the server.
