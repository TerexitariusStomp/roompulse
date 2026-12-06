---
name: RoomPulse Operator
description: Low-light booth instrument panel for privacy-preserving venue control supervision.
world: booth-instrument-panel
colors:
  ink: "#070a0f"
  booth: "#0c1118"
  panel: "#111923"
  panel-strong: "#162230"
  line: "#263445"
  text: "#edf4f7"
  muted: "#9fb0bd"
  signal: "#43d7c8"
  signal-dim: "#1c756f"
  signal-hover: "#65e5d8"
  warn: "#e5a64f"
  risk: "#e5637a"
  risk-strong: "#9f2f45"
  risk-hover: "#bd3c54"
  violet: "#9b7ede"
  focus: "#f5d76e"
  control-ink: "#06100f"
  emergency-text: "#fff4f6"
typography:
  display:
    fontFamily: "Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(2rem, 5vw, 4.8rem)"
    fontWeight: 760
    lineHeight: 0.92
    letterSpacing: "-0.035em"
  state:
    fontFamily: "Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(1.7rem, 4vw, 2.9rem)"
    fontWeight: 760
    lineHeight: 1
    letterSpacing: "-0.03em"
  title:
    fontFamily: "Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.05rem"
    fontWeight: 700
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  compact:
    fontFamily: "iA Writer Duospace, SFMono-Regular, Consolas, monospace"
    fontSize: "0.82rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  secondary:
    fontFamily: "Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.88rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  footer:
    fontFamily: "Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.85rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  audit:
    fontFamily: "Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.35rem"
    fontWeight: 650
    lineHeight: 1.5
    letterSpacing: "-0.02em"
  label:
    fontFamily: "iA Writer Duospace, SFMono-Regular, Consolas, monospace"
    fontSize: "0.78rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
rounded:
  none: "0"
  round: "50%"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "18px"
  xl: "24px"
components:
  button-primary:
    backgroundColor: "{colors.signal}"
    textColor: "{colors.control-ink}"
    rounded: "{rounded.none}"
    padding: "13px 16px"
  button-primary-hover:
    backgroundColor: "{colors.signal-hover}"
    textColor: "{colors.control-ink}"
    rounded: "{rounded.none}"
    padding: "13px 16px"
  button-emergency:
    backgroundColor: "{colors.risk-strong}"
    textColor: "{colors.emergency-text}"
    rounded: "{rounded.none}"
    padding: "10px 12px"
  button-emergency-hover:
    backgroundColor: "{colors.risk-hover}"
    textColor: "{colors.emergency-text}"
    rounded: "{rounded.none}"
    padding: "10px 12px"
  panel-instrument:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.none}"
    padding: "14px 18px 18px"
  status-pill:
    backgroundColor: "{colors.booth}"
    textColor: "{colors.signal}"
    rounded: "{rounded.none}"
    padding: "9px 12px"
---

# Design System: RoomPulse Operator

## Overview

**Creative North Star: "The Booth Instrument Panel"**

RoomPulse's operator surface is a low-light control-room instrument, not a marketing dashboard or generic SaaS console. It exists for a DJ, venue operator, or technical steward who may be standing in a loud, dark booth and needs to know within seconds what the room is doing, what the control plane intends, whether automation is blocked, and whether local evidence remains intact.

The system is dense but quiet. Rectangular panels, exact edges, tabular measurements, and restrained signal color create a supervisory instrument rather than a decorative analytics page. Automation never visually masquerades as human control: simulated, guarded, queued, revoked, and emergency-stopped states are labeled in direct operational language.

**Key Characteristics:**

- Dark low-light surfaces with one primary live-signal accent.
- Rectangular instrument panels with defined 1px edges.
- Expressive circular room-state instrument balanced by otherwise quiet rectangular controls.
- Explicit safety, empty, loading, disabled, error, and interlock states.
- Monospace only for measurements, identifiers, metadata, and audit evidence.

## Colors

The palette is a dark booth surface punctuated by a narrow teal live-signal accent, amber attention states, and a red safety family reserved for risk and emergency authority.

### Primary

- **Live Signal** (`signal`): healthy state, validated evidence, primary control action, meter fill, and the strict-serverless status lamp. It is bright enough to scan in low light but reserved for active meaning.
- **Live Signal Hover** (`signal-hover`): hover fill for the primary simulation action.
- **Dim Signal** (`signal-dim`): border and low-intensity signal trace for status pills and the room-state instrument.

### Secondary

- **Violet Instrument Accent** (`violet`): secondary instrument shading inside the circular room-state mark. It is not a general action color.

### Tertiary

- **Warning Amber** (`warn`): queued, uncertain, or attention-required states.
- **Safety Red** (`risk`): revoked, error, high-risk, and emergency-boundary states.
- **Emergency Deep Red** (`risk-strong`): default emergency-stop action surface.
- **Emergency Hover Red** (`risk-hover`): hover state for the emergency-stop action.

### Neutral

- **Ink** (`ink`): page base and deepest background.
- **Booth** (`booth`): recessed interior surface and status-pill ground.
- **Panel** (`panel`): base instrument surface.
- **Raised Panel** (`panel-strong`): raised control surface and disabled control background.
- **Instrument Line** (`line`): panel edge, separators, and structural definition.
- **Primary Text** (`text`): primary operational copy and measurements.
- **Muted Text** (`muted`): secondary notes, labels, metadata, and empty-state copy.
- **Control Ink** (`control-ink`): text on the bright primary control.
- **Emergency Text** (`emergency-text`): text on deep red emergency controls.
- **Focus Gold** (`focus`): keyboard focus ring only.

**The Meaning-Before-Color Rule.** Color never carries state by itself: validated, queued, revoked, simulated, guarded, and emergency-stopped states also use explicit text.

**The Red Boundary Rule.** Red is reserved for safety, failure, or emergency authority. It must not be used for decoration, branding emphasis, or ordinary errors that do not affect control safety or evidence integrity.

## Typography

**Display Font:** Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif
**Body Font:** Adwaita Sans, Inter, ui-sans-serif, system-ui, sans-serif
**Label/Mono Font:** iA Writer Duospace, SFMono-Regular, Consolas, monospace

**Character:** A single operational sans keeps the surface familiar and task-first. Tight, weighty headings provide instrument hierarchy; monospace is reserved for numbers, identifiers, audit evidence, and compact metadata rather than used as a generic “technical” costume.

### Hierarchy

- **Display** (760 weight, clamped 2rem–4.8rem, 0.92 line-height): the operator product title in the dashboard header.
- **State** (760 weight, clamped 1.7rem–2.9rem, 1 line-height): the current room classification.
- **Title** (700 weight, 1.05rem): panel titles.
- **Body** (400 weight, 16px, 1.5 line-height): operational copy, notes, controls, and empty states.
- **Compact** (400 weight, 0.82rem monospace): node posture, panel counts, grouped section labels, and compact status text.
- **Secondary** (400 weight, 0.88rem sans): meter labels, explanatory notes, and emergency consequence copy.
- **Footer** (400 weight, 0.85rem sans): persistent privacy posture footnote.
- **Audit** (650 weight, 1.35rem): audit-chain verification outcome.
- **Label** (400 weight, 0.75–0.78rem monospace): measurements, artifact IDs, timestamps, and audit metadata.

**The Sans-for-Controls Rule.** Buttons, headings, labels, and operational copy use the operational sans. Monospace appears only where tabular alignment or evidence-like precision is the point.

## Layout

The shell is a wide control-room workspace capped at 1480px with 32px outer allowance. Desktop uses an asymmetric three-column grid: room state and audit integrity, a wider control-event timeline, then operator action and catalog/queue supervision. Columns are sized by task importance rather than equal card symmetry.

At 1120px the surface collapses to two columns and moves the control column across the full width. At 760px it becomes a single column, the emergency control stacks vertically, and the emergency action spans the full width. Panels separate by 18px; internal instrument groups use tighter 4–16px rhythm.

## Elevation & Depth

Depth is structural, not decorative. Panels use tonal layering and exact 1px borders rather than diffuse card shadows. The page background carries a restrained radial signal glow and linear booth gradient; individual panels remain flat and rectangular so state color and edge definition stay legible in low light.

**The Flat-Instrument Rule.** Do not add soft SaaS card shadows to operator panels. If a surface needs separation, use a tonal shift or a 1px instrument line.

## Shapes

The default form language is rectangular with zero radius: panels, buttons, tracks, alerts, and empty states all share squared instrument edges. The circular room-state mark is the deliberate exception, functioning as the one analog-style instrument. It uses a ring, radial glow, conic signal shading, and recessed circular center.

Focus is never shaped by the control itself: keyboard focus uses a 2px gold outline with 3px offset so rectangular and circular controls remain visibly operable.

## Components

### Buttons

- **Shape:** squared instrument edges (0 radius).
- **Primary:** bright live-signal fill with dark control ink, full width inside the control panel, compact vertical padding (13px 16px), and heavy operational weight.
- **Emergency:** deep red fill with pale red-white text and a 1px red boundary (10px 12px). In released state it becomes a quieter raised-panel control so the inactive interlock does not compete with the primary simulation action.
- **Hover / Focus:** primary brightens; emergency deepens. Keyboard focus always uses the gold outline.
- **Disabled/Loading:** raised-panel background, muted text, wait cursor, and explicit in-progress button copy.

### Panels / Containers

- **Corner Style:** rectangular (0 radius).
- **Background:** dark blue-gray tonal gradient over the panel base.
- **Shadow Strategy:** none; separation comes from tonal layering and borders.
- **Border:** 1px instrument line.
- **Internal Padding:** 16–18px outer padding with tighter internal groups.

### Emergency Interlock

- **Style:** a red-bordered inline control region above the primary action, with strong textual state, explanatory consequence copy, and a paired action button.
- **State:** engaged state intensifies the red boundary/background and announces through a polite live region.
- **Mobile:** stacks vertically and makes the action full width.

### Meters

- **Style:** compact grid rows combining a muted text label, squared dark track, signal-colored fill, and monospace percentage output.
- **State:** warning and risk fills switch to amber/red while retaining text labels and numeric values.

### Timeline and Artifact Lists

- **Style:** borderless list items separated by 1px instrument lines.
- **Content:** action or artifact type on the left, explicit textual status on the right, and monospace metadata underneath.
- **Overflow:** long identifiers wrap in metadata while row titles ellipsize rather than breaking layout.

### Empty and Error States

- **Empty:** dashed instrument boundary, recessed ink background, strong explanatory first line, and a clear next action.
- **Error:** red-tinted banner with direct problem and recovery language. It appears above the dashboard and does not use a modal.

### Status Pill

- **Style:** small rectangular monospace node posture indicator with a live signal dot, dim signal border, and recessed booth background.
- **Use:** strict-serverless/local-node posture only; not a generic badge system.

## Do's and Don'ts

### Do:

- **Do** keep the surface dark, rectangular, and scan-first for low-light booth use.
- **Do** label automation outcomes explicitly: simulated, applied, guarded, queued, validated, revoked, emergency stopped.
- **Do** use monospace for measurements, artifact IDs, audit evidence, and compact operational metadata.
- **Do** preserve full-width primary and emergency actions in narrow layouts.
- **Do** keep emergency consequence copy next to the emergency control.

### Don't:

- **Don't** turn the dashboard into a marketing page, hero-metrics page, or generic SaaS card grid.
- **Don't** use red decoratively or make emergency authority visually ambiguous.
- **Don't** rely on color alone for state, safety, validation, or audit integrity.
- **Don't** introduce modals for routine operator feedback; use inline banners and panel states.
- **Don't** add decorative shadows, glassmorphism, emoji icons, or monospace labels where operational sans is clearer.
