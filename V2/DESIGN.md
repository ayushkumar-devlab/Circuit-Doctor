---
version: alpha
name: Circuit Doc
description: Circuit Trouble? Call Circuit Doc. Your intelligent companion for understanding, diagnosing and solving technical problems. Dark bench theme, oscilloscope phosphor accent, restrained pixel/chamfer detail.
colors:
  bg: "#0A0F0D"
  surface: "#111916"
  surface-raised: "#18221E"
  border: "#2A3A33"
  text: "#E6EFEA"
  text-muted: "#8FA69B"
  primary: "#4ADE80"      # phosphor green: actions, verified
  info: "#38BDF8"         # probe cyan: tests, instruments
  warning: "#FBBF24"      # amber: uncertain, needs data
  danger: "#F87171"       # red: fault supported, unsafe
  neutral: "#64748B"      # eliminated / inactive
typography:
  display: { fontFamily: "Silkscreen, monospace", fontSize: "14px", usage: "tiny section labels ONLY" }
  heading: { fontFamily: "Inter, system-ui, sans-serif", fontWeight: 600 }
  body: { fontFamily: "Inter, system-ui, sans-serif", fontSize: "15px", lineHeight: 1.6 }
  data: { fontFamily: "JetBrains Mono, monospace", fontSize: "14px", usage: "all measurements, pins, units, values" }
rounded: { none: "0px", sm: "2px", md: "4px" }
spacing: { base: "4px", scale: [4, 8, 12, 16, 24, 32, 48] }
---

# Circuit Doc V2: Design System

## 1. Visual theme and atmosphere

The product is a **bench instrument**, not a game and not a chatbot. Think oscilloscope
screen plus lab notebook: dark, calm, dense with useful data, and trustworthy.
A small pixel/chamfer detail gives it identity and a nod to retro block-style UIs, but
it is an accent only. Readability of numbers and evidence always wins over style.

Mood: focused, precise, honest about uncertainty.
Density: medium-high on the Debugging Lab, spacious on Dashboard and Report.

## 2. Color roles

| Token | Hex | Meaning (use consistently) |
|---|---|---|
| bg | #0A0F0D | App background |
| surface | #111916 | Panels and cards |
| surface-raised | #18221E | Inputs, hovered rows, modals |
| border | #2A3A33 | All outlines, 1px (2px on primary panels) |
| text | #E6EFEA | Primary text |
| text-muted | #8FA69B | Labels, helper text |
| primary | #4ADE80 | Primary buttons, VERIFIED state, scope trace |
| info | #38BDF8 | Diagnostic tests, probe/instrument references |
| warning | #FBBF24 | Uncertain, missing information, assumptions |
| danger | #F87171 | Supported fault, safety warning |
| neutral | #64748B | Eliminated hypotheses, disabled |

Rules:
- Color is never the only signal. Every status also has an icon and a text label.
- Body text on any surface must meet WCAG AA (4.5:1). Do not put text-muted on surface-raised for essential info.
- No gradients, no glassmorphism, no neon glows except a subtle 1px glow on the scope trace.

## 3. Typography

- Inter for headings and body.
- JetBrains Mono for **every** measurement, pin number, component value, unit and formula.
- Silkscreen (pixel font) only for tiny uppercase section labels such as "HYPOTHESES" or "TEST 03". Never for sentences, buttons or data. Never below 12px.
- Numbers use tabular figures. Always show units ("4.98 V", "1.2 kHz").

## 4. Shape, depth, spacing

- Corners: chamfered via clip-path (4px notch) on panels and primary buttons; 2px radius on inputs. No large rounded corners, no pills except status badges.
- Depth comes from border and surface tone, not shadows.
- Spacing scale: 4, 8, 12, 16, 24, 32, 48. Panels use 16 padding, page gutters 24.
- Max content width 1280px. Debugging Lab is a 3-column layout (see 6).

## 5. Components

**Panel**: surface background, 1px border, chamfered corner, Silkscreen label top-left.

**Hypothesis chip/row**: title, one-line evidence summary, status badge.
Status mapping (must match backend enum):
- open: warning, "?" icon, "OPEN"
- supported: danger, filled dot, "SUPPORTED"
- weakened: info, down-arrow, "WEAKENED"
- eliminated: neutral, strikethrough title, "ELIMINATED"
Eliminated rows are collapsed by default but never deleted.

**Fact vs assumption tag**: every claim from the AI carries one tag.
OBSERVED (primary outline) or ASSUMED (warning outline). Unknowns are listed under a "Missing information" block.

**Test card**: info-colored left border. Fields in fixed order: Objective, Instrument, Test point, Procedure (numbered), Expected result (mono, shows "Unknown" if no reference), Safety (danger icon), Investigates (hypothesis chips).

**Measurement form**: value input (mono) + unit select (V, mA, Hz, HIGH, LOW), notes textarea, optional screenshot drop zone. Validate numeric ranges client-side; show errors inline in danger color with text.

**Verdict banner** (after submitting a measurement): shows MATCH / MISMATCH / INCONCLUSIVE with the computed expected value, the measured value and the tolerance, so the student sees the deterministic comparison, not just AI prose.

**Session status badge**: Investigating (info), Partially verified (warning), Resolved (primary), Unresolved (danger). Resolved can only appear when the backend says so.

**Scope trace** (only where useful): Recharts line, primary color, 1px, faint grid in border color. No animation beyond initial draw.

**Buttons**: primary = primary fill, bg-colored text, chamfered. Secondary = 1px border, transparent. Destructive = danger outline. Focus ring: 2px info outline, 2px offset.

**Stepper**: OBSERVE, INVESTIGATE, TEST, ANALYSE, ADAPT, VERIFY along the top of the Lab, current step highlighted.

## 6. Layout (Debugging Lab)

- Left (280px): Circuit image with confirmed component list and session stepper.
- Center (flex): Current test card, measurement form, verdict banner, then conversation/explanations.
- Right (320px): Hypothesis ledger plus session status.
- Below 1024px: stack to one column in the order test card, form, hypotheses, circuit.

Dashboard: upload card, recent sessions list, one "Start diagnostic" call to action.
Report page: single column, print-friendly (light-on-dark inverted via @media print).

## 7. Motion and feedback

- Durations 120-200ms, ease-out. Hypothesis status changes briefly flash their badge once.
- Respect prefers-reduced-motion: disable all non-essential animation.
- Loading states for AI calls use a skeleton plus the text "Analysing evidence..." Never a spinner alone.

## 8. Content and tone

- Plain, precise, supportive. Teach the reason ("Pin 4 low holds the output low because...").
- Never state an electrical fact as certain unless it came from the reference pack or a student measurement. Use "likely", "not yet verified".
- Safety text is short, specific and visible before the procedure.

## 9. Do and don't

Do:
- Keep data in mono, labels in Inter, pixel font tiny.
- Show expected vs measured side by side.
- Keep one primary action per screen.

Don't:
- Use block textures, dirt/stone backgrounds, bevelled 3D buttons or heavy pixel fonts. They hurt readability and make the product look like a toy.
- Use more than one accent color per component.
- Hide uncertainty or mark anything verified without a backend verdict.

## 10. Implementation notes (Tailwind + React)

Define the tokens above in `tailwind.config.js` under `theme.extend.colors`, load Inter, JetBrains Mono and Silkscreen from Google Fonts (or self-host), and implement the chamfer as a reusable class:

```css
.chamfer { clip-path: polygon(4px 0, calc(100% - 4px) 0, 100% 4px, 100% calc(100% - 4px),
  calc(100% - 4px) 100%, 4px 100%, 0 calc(100% - 4px), 0 4px); }
```

Because clip-path hides borders at the notches, render panel borders with a wrapper using the border color as background and 1px padding.

