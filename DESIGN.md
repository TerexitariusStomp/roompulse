# Design

<!-- impeccable:design-schema 1 -->

world: booth-instrument-panel

## Intent

The operator UI is a low-light booth instrument panel, not a marketing page or generic SaaS dashboard. It privileges fast scanning, explicit control authority, and evidence that automation is guarded.

## Tokens

### Color

- `ink` `#070a0f` — page base
- `booth` `#0c1118` — recessed surface
- `panel` `#111923` — instrument surface
- `panel-strong` `#162230` — raised control surface
- `line` `#263445` — defined panel edge
- `text` `#edf4f7` — primary text
- `muted` `#9fb0bd` — secondary text
- `signal` `#43d7c8` — healthy/live signal
- `warn` `#e5a64f` — queued/attention state
- `risk` `#e5637a` — safety or integrity failure
- `violet` `#9b7ede` — secondary instrument accent
- `focus` `#f5d76e` — keyboard focus

### Typography

Operational sans-serif for interface copy; tabular monospace only for measurements, artifact IDs, event metadata, and audit details. Large headings use tight negative tracking without becoming display decoration.

### Shape and depth

Panels use defined 1px edges rather than diffuse card shadows. Controls use flat signal color. The circular room-state mark is the one expressive instrument; the rest of the interface stays quiet and rectangular.

## Layout

Desktop uses an asymmetric three-column control-room grid: room state/audit, control timeline, and operator action/catalog. Tablet collapses to two columns; mobile collapses to one. Copy and controls are left aligned.

## Behavior

One guarded simulation action is primary. Loading, disabled, error, empty, queued, validated, simulated, and revoked states use explicit copy. Motion is limited to meter width updates and is disabled under reduced-motion preferences.
