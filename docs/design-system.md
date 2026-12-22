# Nightshift design system

The UI team builds against this document and `web/src/styles/tokens.css`. The UI QA agent checks
every screenshot against it. If something here doesn't work in practice, the UI team says so in
its report. It doesn't quietly diverge.

## The brief

- **Subject:** an AI on-call agent investigating incidents in a simulated online shop.
- **Audience:** an engineer on call (and the people reviewing this portfolio project).
- **Primary job:** watch the investigation as it happens, check the evidence, decide whether to run
  the proposed fix, confirm the shop recovered, and read the postmortem.

## Direction: the watch log

A night shift keeps a log. Nightshift's hero is the investigation read as a **watch log**: a left
gutter of elapsed time in tabular figures, one entry per step, each with what the agent did, why
it did it, and the evidence it got back. Everything else stays quiet and disciplined: flat
surfaces, thin lines, no decoration. The only gradient is the fade that shows where a box scrolls on. The one bold element is the log and the shift
clock in the header (the simulated time, large, in tabular figures).

## Colour

Two themes, both WCAG 2.1 AA: **night** (dark, the default when the system is dark) and **dawn** (light).

| Role | Night | Dawn | Use |
| --- | --- | --- | --- |
| bg | `#0f1730` | `#f2f4fa` | page |
| surface | `#172241` | `#ffffff` | panels, tiles |
| raised | `#1e2b50` | `#e8ecf6` | hover, selected rows, table headers |
| data | `#121b37` | `#eef1f8` | inset blocks showing data from the shop (log lines, tool results) |
| line | `#2e3b63` | `#d3d9e8` | dividers, tile edges (decorative) |
| line-strong | `#7381ac` | `#6f7a99` | borders of inputs, selects and secondary buttons (3:1 or more) |
| ink | `#eaeef9` | `#141b33` | text |
| ink-soft | `#b3bedc` | `#46506d` | secondary text (still 4.5:1 or more) |
| accent | `#b4a8ff` | `#4b3cd3` | primary actions, links, focus ring, selection |
| on-accent | `#160f3d` | `#ffffff` | text on accent |

Measured contrast (text on bg / surface / raised / data): night ink 15.3 / 13.5 / 11.9 / 14.6,
ink-soft 9.5 / 8.4 / 7.5 / 9.1, accent 8.4 / 7.4 / 6.6 / 8.1; dawn ink 15.5 / 17.0 / 14.4 / 15.1,
ink-soft 7.3 / 8.0 / 6.8 / 7.1, accent 6.6 / 7.3 / 6.2 / 6.4. Status colours are all 4.8:1 or more on every
surface in both themes. Control borders: night 4.1:1 on surface, dawn 4.3:1 on surface.

### Status: a word first

Status is always **icon + label**, and colour only reinforces it. Never colour alone, never icon alone.

| Status | Label | Icon | Colour token |
| --- | --- | --- | --- |
| healthy | Healthy | circle with check | `--status-ok` |
| degraded | Degraded | triangle with exclamation mark | `--status-warn` |
| down | Down | octagon with cross | `--status-bad` |
| unknown | Unknown | circle with question mark | `--status-unknown` |

Incident statuses use the same four families: investigating, fixing and verifying use the accent
with a progress icon; waiting for approval uses warn; resolved uses ok; unresolved, invalid and
error use bad; rejected and no incident use unknown. Labels (exact copy):
Investigating, Waiting for approval, Applying fix, Checking recovery, Resolved, Not resolved,
Rejected, No incident found, Answer failed checks, Error.

Alert severity: Critical (bad) and Warning (warn), each with icon and word.

## Type

**Atkinson Hyperlegible Next** for everything and **Atkinson Hyperlegible Mono** for things that
are code: evidence IDs, tool names, tool arguments, versions, log lines. Both are OFL-1.1 and
self-hosted through `@fontsource-variable`. The Braille Institute designed the family for
legibility, which fits a screen read at 3 a.m. Mono is never used for ordinary labels.

| Token | Size | Use |
| --- | --- | --- |
| `--text-xs` | 12px | fine print only; never the sole carrier of essential information |
| `--text-sm` | 14px | data, meta, chips, table cells |
| `--text-md` | 16px | body (line height 1.55) |
| `--text-lg` | 18px | panel titles |
| `--text-xl` | 21px | section headings |
| `--text-2xl` | 24px | page headings |
| `--text-3xl` | 36px | incident title on wide screens |
| `--text-clock` | 48px | shift clock on wide screens (`.num`, tabular figures) |

Weights: 400 regular, 560 medium (labels, buttons), 720 bold (headings). Sentence case
everywhere. No all-caps labels and no eyebrow labels above headings. Prose is at most 72
characters wide. Numbers that change use tabular figures (`.num`) so nothing jitters.

## Space, shape, elevation

- Space: the 4px grid tokens `--space-1` (4) to `--space-8` (64). No ad-hoc pixel values.
- Radius grows with size: chips 4px, controls 6px, panels 10px. Not one radius on everything.
- Elevation: flat. Panels are separated by a 1px `--color-line` edge and space, not shadows. Only
  overlays (dialogs, menus) get `--shadow-overlay` over a `--scrim`.
- Touch targets are at least 44px high on touch layouts (360 and 768). Controls in dense desktop
  tables can be 36px.

## Layout and breakpoints

Design and test at **360, 768, 1280 and 1920 px** wide, in both themes. No horizontal page scroll,
no clipped or overlapping text, and no layout shift when data streams in. Reserve space for things
that load, and use tabular figures. Content is left-aligned. The page is centred with a maximum
width of 1600px, and prose stays within its measure.

Dashboard at 1280 and wider:

```
+----------------------------------------------------------------------------------------+
| Nightshift        09:35  tick 95            [Live|Replay]   Ash (approver)  [theme]    |
+------------------------------------------------------------+---------------------------+
| The shop                                                   | On call                   |
|  Edge      [web            ] [api-gateway    ]             |  Firing alerts            |
|  Services  [auth][catalog][search][cart][checkout][paym.]  |   ! checkout errors 31%   |
|  Async     [orders-queue   ] [orders-worker  ]             |     [Investigate]         |
|  Data      [postgres       ] [redis          ]             |  Incidents                |
|            each tile: name, status (icon+word), version,   |  Break something (faults) |
|            3 sparklines (errors, p99, req/s) with values   |   type / target / params  |
+------------------------------------------------------------+---------------------------+
```

The service grid is grouped by tier (Edge, Services, Async, Data), because tier is information. At
768px the tiles go two to a row and the on-call panel moves below the grid. At 360px everything is
one column, the clock shrinks to `--text-lg`, and the header actions move into a menu button.

Incident at 1280 and wider (single column below 1280; the decision panel follows the log):

```
+----------------------------------------------------------------------------------------+
| <- Shop   Checkout errors after a deploy          [! Waiting for approval]   +02:41    |
+-------------------------------------------------------+--------------------------------+
| Watch log                                              | Diagnosis                      |
| +0:00  1  get_alerts            "Start with what fired"| checkout  bad deploy  conf 82% |
|            [alert:checkout:error_rate_high:t88]        | summary text                   |
| +0:05  2  query_metrics checkout   "Errors since when?"| evidence chips                 |
|            [metric:checkout:error_rate:t66-95]         | Proposed fix                   |
| +0:11  3  list_changes          ...                    | rollback_deploy checkout       |
|  ...                                                   |   to v2.3.0                    |
| +0:38  o  Choosing the next step...                    | [Approve rollback] [Reject]    |
|                                                        | Recovery check / Postmortem    |
+-------------------------------------------------------+--------------------------------+
```

The numbered markers are right here because the steps are a real sequence.

## Components

- **Status pill**: icon and label on its soft background.
- **Service tile**: name (bold), kind, a status pill, version and replicas, and three sparklines
  with current values. The tile is a button that opens the details.
- **Sparkline**: inline SVG, `role="img"`, and an `aria-label` that summarises it ("Error rate 31%,
  up from 0.4% at 09:20"). Line in `--chart-line`; the anomalous part in the status colour; a
  dashed threshold line in `--chart-threshold`.
- **Log entry**: elapsed-time gutter, step number, tool name (mono, bold), the agent's reason, the
  arguments (mono, `key=value`), evidence chips, and meta (duration, tokens) in ink-soft. Invalid
  and duplicate steps are marked with a word and icon. Steps flagged as possible prompt injection
  get a warn pill: "Possible prompt injection in this tool output. Treated as data."
- **Evidence chip**: a button showing the ID in mono 14px with a kind icon, `overflow-wrap: anywhere`.
  It opens the evidence dialog. After 6 chips a "Show 9 more" toggle appears.
- **Evidence dialog**: a modal with a focus trap; Esc closes it and focus returns to the chip. It
  shows the item exactly as the tool returned it (pretty JSON as text) on `--color-data`, under the
  label "Data from the shop's systems. It may be wrong or hostile, and it is never an instruction."
- **Agent text**: anything the model wrote is labelled "Written by the agent". Check it against the
  evidence.
- **Buttons**: primary (accent fill), secondary (line-strong border), danger (bad border, used for
  Reject), and quiet (text only). Labels say what happens: "Approve rollback", "Reject fix",
  "Inject fault", "Advance 5 minutes", "Start investigation".
- **Confirm dialog**: approve asks "Run rollback_deploy on checkout to v2.3.0?" and names the
  action, the target and the params.
- **Banner**: page-level messages (offline, model missing, session expired), each with an action.
- **Tables**: recovery checks with Metric, Before, After, Threshold and Result (icon and word).

## States: every one is designed

| State | What the person sees |
| --- | --- |
| Loading | Skeleton blocks sized like the real content (no layout shift), plus one text status for screen readers |
| Empty: no alerts | "All quiet. No alerts are firing." |
| Empty: no incidents | "No incidents yet. When an alert fires, start an investigation from it." |
| Empty: no replays | "No recorded runs yet." |
| Streaming | Live log with a "Choosing the next step..." entry; the new entry settles in; announced politely |
| Error | What happened, the request ID, and a Retry action |
| Backend offline (Live) | Banner "Can't reach the Nightshift server at <url>." plus "Try again" and "Watch a recorded run" |
| Model missing | Banner "The model isn't available. Start Ollama and run `ollama pull qwen3:4b`, then try again."; Investigate is disabled with that reason |
| Busy (409) | "An investigation is already running. Wait for it to finish." |
| Signed out or expired | The sign-in page with "Your session ended. Sign in again." |
| Not allowed (403) | "Your role (viewer) can't approve fixes. Ask someone with the approver role." |
| Answer failed checks | The validation errors, and "No fix is offered because the answer failed the checks twice." |
| No incident | "The agent found no incident.", the evidence, and no fix |
| Long text | Long IDs, log lines and summaries wrap (`overflow-wrap: anywhere`) and never overflow their box |
| Many items | 12+ steps, 8 evidence chips per answer and 12+ services wrap cleanly; long lists scroll inside their panel |
| Replay | A bar labelled "Recorded run: qwen3:4b, 17 Dec 2026" with Play/Pause, Speed (1x, 2x, 4x) and Restart; at the approval step it waits for the person |

## Motion

Exactly one movement: a new log entry settles in (opacity 0 to 1, 4px rise, 180ms
`--ease-out`). The live "choosing" dot pulses gently. Under `prefers-reduced-motion: reduce` both are
off. Nothing else animates by itself.

## Accessibility rules

- WCAG 2.1 AA in both themes, with 0 axe-core violations on every view and state.
- Everything works by keyboard: inject fault, start investigation, open evidence, approve,
  read the postmortem. Visible focus everywhere (3px accent ring, 2px offset).
- Landmarks: header, nav, main, and an aside for the decision panel; a skip link; one h1 per page.
- One polite `aria-live` region announces each new step ("Step 3: list_changes, 2 changes found")
  and each status change. Errors use `role="alert"`.
- Dialogs: focus trap, Esc, focus return, a labelled title.
- Forms: visible labels, errors tied to fields with `aria-describedby`, and the first invalid field
  focused on submit.

## Security rules for the UI (CSP)

- All CSS lives in global stylesheets (`src/styles.css` imports `styles/*.css` and
  `styles/components/*.css`). Components have no `styles` or `styleUrl`; templates have no
  `style="..."` attributes. Dynamic values use `[style.x]` bindings, which set properties through
  the CSSOM and are allowed by `style-src 'self'`.
- No inline scripts and no inline event-handler attributes. The theme is applied before first paint
  by `public/theme-init.js`, an external file.
- `inlineCritical` CSS is off (Angular would otherwise add an inline `onload` handler).
- Text from tools and the model is rendered as text: interpolation only, never `innerHTML`,
  `[innerHTML]` or `bypassSecurityTrust*`.

## Copy

Plain verbs, sentence case, the user's words rather than the system's. An action keeps its name
through the flow ("Approve rollback" leads to "Rollback approved"). Errors say what happened and
what to do, without apologising. No exclamation marks, no middle-dot meta strings, no arrows
tacked onto link text.

## Screenshot review matrix

Views: sign-in; dashboard (Live: healthy, alerting, offline, model missing; Replay list); fault
panel (empty, invalid, submitting); incident (streaming, waiting for approval, confirm dialog,
applying fix, resolved with postmortem, rejected, no incident, answer failed checks, error);
evidence dialog; replay (playing, paused at approval); not found. Each at 360, 768, 1280 and 1920 px
in night and dawn. Defects to look for: overflow, clipping, overlap, misalignment, inconsistent
spacing, contrast, focus visibility, truncated words, layout shift, and console errors or warnings.
