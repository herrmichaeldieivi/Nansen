# Nansen — Landing Page Brief v2

*Architecture for the builder. This is not a build. Hand this file to whoever builds it — human or model — and they should not need to ask a question.*

Supersedes v1 (the long-form prompt). §14 explains every change and why. Nothing from v1 was dropped; several things were merged, corrected, or made buildable.

---

## 0. The one conclusion

The visitor leaves thinking:

> **"These people understand how complicated this journey actually is, and I would trust them with mine."**

The page earns that in this order, and only this order:

| # | Visitor thinks | Room |
|---|---|---|
| 1 | *This looks beautiful — and I already know what it is.* | Hero |
| 2 | *Oh. Nice concept.* | 01 Not one application |
| 3 | *Ohhh. So that's what actually happens.* | 02 The reveal |
| 4 | *They understand this.* | 03 The deadline |
| 5 | *They show their work.* | 04 The system + evidence |
| 6 | *I stay in control.* | 05 Human control |
| 7 | *They understand me, not just the system.* | 06 Your route (profile → product) |
| 8 | *That's the idea.* | 07 The idea |
| 9 | *Not just Germany.* | 08 Corridors |
| 10 | *There's a reason for the name.* | 09 1922 |
| 11 | *I need this.* | 10 Know what comes next |

Everything else in this brief serves that table. When two rules conflict, the table wins.

---

## 1. Non-negotiables

1. **Clarity before cleverness.** The hero passes the 3-second test (§13) or the page does not ship.
2. **Nothing false.** No fake metrics, testimonials, logos, probabilities, corridors, UI panels, or workflow states the product lacks. Every number on the page traces to a **primary** source a human opened ≤ 30 days before launch (§9).
3. **Uncertainty is a state, never a percentage.** `VERIFIED · LAST CHECKED 2026-09-06`, `NEEDS A HUMAN LOOK`, `CHANGED SINCE YOU APPROVED`. Never "97% accurate", never a confidence score.
4. **Raspberry is an event.** At most one raspberry object per viewport, only for: the destination node, the active state, the CTA, one system transition.
5. **Motion means progress through a system.** Max **4 pinned rooms on desktop, 2 on mobile**. Nothing bounces, springs, spins, floats, or scales beyond 2%. `prefers-reduced-motion` gets the finished state of every room.
6. **One idea per room.** One artwork. One label. ≤ 40 words on the wall.
7. **One typeface.** Manrope, self-hosted. No serif anywhere on the page, including the archival room.
8. **Mobile is the primary exhibition**, not a compressed one. Instagram is the door.
9. **Banned words:** AI-powered · smart / smarter · seamless · effortless · revolutionary · the future of · empower · unlock · 10x · leverage · all-in-one · next-gen · "students already joined".
10. **Banned objects:** gradients of any kind · glassmorphism · 3D anything · floating dashboards · SaaS feature cards · `rounded-2xl` containers · pill buttons (≥ 999px radius) · stock photography · graduation caps · airplanes · map pins · globes as hero objects · passports as logo · carousels · counters · countdown timers · confetti · serif type.

---

## 2. Hero — the first three seconds

**Purpose:** what Nansen is, who it is for, what it solves — before the thumb moves.

### Hierarchy (top to bottom, left-offset, cols 1–8)

```
// CROSS-BORDER EDUCATION INFRASTRUCTURE            ← kicker, 12px, tracking .12em

Every step between you                              ← headline, clamp(44px, 8vw, 140px)
and your first lecture.

Nansen maps the documents, routes, deadlines and    ← support, clamp(18px, 1.6vw, 22px), ≤ 60ch
dependencies between where you are and where you
want to study.

[ Start your journey ]   See how Nansen works →      ← primary (raspberry) / secondary (text link)
```

### Headline decision

| Option | Line | Verdict |
|---|---|---|
| **A (recommended)** | *Every step between you and your first lecture.* | Literal, warm, survives translation in the reader's head. Says *student*, says *many steps*, says *destination*. |
| B (v1) | *Study abroad without losing the plot.* | British idiom. Primary audience reads English as a second or third language (Damascus, Delhi, Lahore, Shanghai). Fails "clarity before cleverness" — v1's own rule. Keep as an A/B variant only. |
| C | *Studying abroad is not one application. See all of them, in order.* | Strong, but it's Room 01's idea. Reserve. |

Ship A. If the 3-second test (§13) scores < 80%, try C before touching the layout.

### The route (the only visual object)

- Inline SVG. Enters from **outside the left edge** (path starts at x = −40px), travels right in orthogonal steps — a system diagram, not a curve — through three hollow nodes `○` (1.5px ink ring, 10px) to a filled destination `◉` (raspberry, 14px) at roughly col 11, vertically aligned with the headline's second line.
- Labels `ORIGIN` and `DESTINATION` in micro type under the first and last nodes. No other text on the route.
- **Load choreography:** 300ms after first paint, stroke draws over 1400ms (`stroke-dashoffset`, ease §4.5). Nodes fill as the line reaches them. On completion the destination pulses **once**: a 1px ring expands 14→28px while fading 0.6→0 over 900ms. Then nothing moves again until scroll.
- **Mobile (≤ 768px):** the route runs **vertically** down the right margin (col 12), from above the viewport to the destination beside the CTA. Same draw, same single pulse.
- **Reduced motion:** route rendered complete, no pulse.
- The route must not compete with the headline for LCP: the headline block is the LCP element; the SVG is < 4KB inline and paints after text.

### Must not

No screenshot, device, card, gradient, blob, photo, globe, or second visual. The wall is ivory and type.

---

## 3. The rooms

**Room contract.** Every room = wall (breathing room) → artwork (one object) → label (kicker + ≤ 40 words) → wall → next room. Vertical rhythm: `padding-block: clamp(120px, 24vh, 320px)` desktop, `clamp(96px, 18vh, 200px)` mobile. Pinned rooms use `100svh` (never `100vh`).

| Room | Pinned (desktop / mobile) | Artwork | Raspberry event |
|---|---|---|---|
| 01 | no / no | 8 labels → connected | none |
| 02 | **yes 260vh / yes 220vh** | vertical route constructing | ARRIVAL node |
| 03 | **yes 300vh / yes 240vh** | 15 JAN dependency graph | the numeral |
| 04 | no / no | SOURCE→…→YOU chain + evidence card | `VERIFIED` tag |
| 05 | **yes 220vh / no** | five states + one interrupt | active state |
| 06 | **yes 280vh / no** | profile → product view | `NEXT` action |
| 07 | no / no | typography only | none |
| 08 | no / no | route board | live corridor node |
| 09 | no / no | archival object | none |
| 10 | no / no | typography + CTA | CTA |

---

### Room 01 — Not one application
*"Oh. Nice concept."*

- **Grid:** artwork cols 1–7, copy cols 9–12 (mobile: artwork full, copy below).
- **Headline:** **Studying abroad isn't one application.**
- **Artwork:** eight micro-labels placed on the grid in muted ink, deliberately disconnected: `UNIVERSITY` `APPLICATION PORTAL` `DOCUMENTS` `RECOGNITION` `TRANSLATIONS` `FINANCES` `VISA` `ARRIVAL`. As the room enters the viewport (IntersectionObserver, 30% threshold), 1px lines draw between them in dependency order (700ms each, 80ms stagger). Final state: one connected system; the labels darken from muted to ink.
- **Copy (label):** *The complexity already exists. Nansen didn't invent it. Nansen makes it legible.*
- **Note:** v1 used `VPD` here. It's Germany-specific jargon that needs a footnote; a room aimed at "nice concept" cannot carry a footnote. `RECOGNITION` covers VPD, APS and anabin generically. VPD reappears in Room 03 where its duration is the point.
- **Reduced motion:** final connected state.

### Room 02 — The reveal
*"Ohhh. So that's what actually happens."*

- **Grid:** vertical spine at cols 3–4; node labels cols 5–9; captions cols 5–10. Mobile: spine at the left margin, labels right of it.
- **Artwork:** a vertical route that constructs itself under scroll (scrub-tied). Ten nodes, top to bottom. Each node arrives with a **one-line caption**; the previous caption fades as the next segment begins drawing, so exactly one explanation is ever visible.

| Node | Caption (≤ 8 words) |
|---|---|
| YOUR PROFILE | where you are, what you hold |
| QUALIFICATION | is your certificate recognised — and how |
| PROGRAMME | what you can actually apply to |
| APPLICATION ROUTE | direct, portal, or via a clearing house |
| DOCUMENTS | what to gather, translate, certify |
| VERIFICATION | who checks what, and how long it takes |
| DEADLINES | the real ones, and what feeds them |
| ADMISSION | the letter — and what it does not mean |
| VISA | proof of funds, appointment, dossier |
| ARRIVAL | registration, permit, enrolment, first lecture |

- **Final beat (last 15% of pin):** all nodes remain; ARRIVAL fills raspberry; the payoff fades in at cols 5–10: **Nansen isn't helping you find a university. It maps the journey around it.**
- **Data:** the ten nodes mirror the product's lifecycle phases (`nansen/core/lifecycle.py`). Page and product must agree; if the lifecycle changes, this room changes.
- **Must not:** show durations, probabilities, outcomes, or two captions at once.
- **Reduced motion:** full route drawn; captions rendered as a static ordered list.

### Room 03 — The deadline
*"They understand this."*

This is the strongest visual moment on the page. Build it first; everything else is easier.

- **Grid:** numeral cols 7–12 (right, vertically centred, pinned); dependency blocks grow **leftward** from col 7 toward col 1 on a horizontal time axis. Mobile: numeral pinned top-right at 40% scale; blocks stack **upward** beneath it (time runs up).
- **Artwork, beat 1 — predecessors (0–60% of pin):** `15 JAN` in `clamp(96px, 16vw, 240px)`, raspberry. Blocks appear one at a time, each carrying a **sourced** duration and a computed date:

| Block (right → left) | Duration shown | Source |
|---|---|---|
| APPLICATION SUBMITTED | ≥ 8 weeks before the deadline → **~20 NOV** | uni-assist guidance |
| PRE-CHECK RESULT (VPD) | processing 4–6 weeks → apply by **~early OCT** | uni-assist |
| CERTIFIED TRANSLATIONS | before the pre-check | — (no duration claimed) |
| DOCUMENTS GATHERED | before translation | — |

- **Beat 2 — successors (60–85%):** the axis extends briefly to the right of the numeral, unlabelled durations: `ADMISSION → PROOF OF FUNDS → VISA APPOINTMENT → ARRIVAL`. The deadline is revealed to be a node **in the middle** of a graph, not the end of one.
- **Beat 3 — the line (85–100%):** **Deadlines are not dates. They are dependency graphs.** Below it, smaller: *For a uni-assist route with a pre-check, 15 January begins in early October — before you have translated a single page.*
- **Assumption label (micro, always visible in beats 1–3):** `ILLUSTRATIVE · UNI-ASSIST ROUTE · PRE-CHECK REQUIRED · SOURCES: UNI-ASSIST.DE · LAST CHECKED 2026-09-06`
- **Correction from v1:** v1 placed `FINANCIAL REQUIREMENTS` and `VISA` *behind* the deadline. They are successors of admission, not predecessors of the deadline. Showing them backward would be exactly the kind of error the room accuses everyone else of making.
- **Reduced motion:** the full graph rendered; the numeral static.

### Room 04 — The system, and the evidence
*"They show their work."* (v1 Rooms 04 + 05, merged: the evidence **is** the first node of the architecture.)

- **Grid:** chain cols 2–5 (vertical); evidence card cols 6–11. Mobile: chain, then card.
- **Artwork, beat 1 — the chain** (viewport-triggered, staged 80ms):

```
SOURCE          official university, government, or application system
   ↓
NANSEN          normalises the information, dates it, versions it
   ↓
YOUR PROFILE    applies it to your specific route
   ↓
YOUR WORKFLOW   turns requirements into actions
   ↓
YOU             review · approve · decide
```

- **Beat 2 — the SOURCE node opens** into one evidence card, rendered **from the product's own policy file** (`nansen/data/money_facts.json`) at build time, so the page cannot disagree with the product:

```
REQUIREMENT     Proof of funds — blocked account
AMOUNT          €11,904 per year · €992 per month
APPLIES TO      National visa for study · Germany
SOURCE          Auswärtiges Amt — Federal Foreign Office  ↗  (visible URL, not a tooltip)
LAST CHECKED    2026-09-06
STATUS          VERIFIED · policy v2026.09.1 · changes annually — re-verify before relying
```

- **Beat 3 — the second state** (same card, 1.2s later, no scroll needed): the `STATUS` line alone changes to `CHANGED SINCE YOU APPROVED · €320 → €358` in raspberry. That is a real correction from the product's own audit (semester fee, Sept 2026). It seeds Room 05.
- **Copy (label):** **Nansen does not replace you. It makes you harder to mislead.** Then, micro: *Verify before relying — Nansen shows you where.*
- **Pre-launch dependency:** the product's spot-check used secondary sources. The landing page may display only facts re-verified against **primary** sources (§9). Three facts, one afternoon.
- **Must not:** logos, percentages, "trusted by", tooltips hiding sources.

### Room 05 — Human control
*"I stay in control."*

- **Grid:** states run horizontally across cols 1–12; copy at cols 8–12 beneath. Mobile: states stack vertically, no pin, staged reveals.
- **Artwork, beat 1 (0–55%):** five states in a single line, each activating in turn — hollow → ink → **raspberry while active** → ink when passed:

`RETRIEVED  →  DRAFTED  →  REVIEWED  →  APPROVED  →  SENT`

- **Beat 2 — the interrupt (55–80%):** between APPROVED and SENT the connecting line breaks. A micro-label rises: `A FACT CHANGED AFTER YOU APPROVED`. The APPROVED state turns hollow again with `VOID` beside it; the delta `€320 → €358` appears; the line re-routes back to REVIEWED. **This is the product's actual behaviour** (approvals bind to facts and policy versions; drift invalidates them with a visible delta). No competitor shows this. It is the single most trust-building 4 seconds on the page.
- **Beat 3 (80–100%):** three lines, staged: **You approve every action.** / **You inspect every source.** / **You choose what happens next.** Then one quiet line in muted ink: *Where a model reads a document, its reading is marked as a reading — not a fact — until you confirm it.*
- **Dependency:** `REVIEWED` as a state distinct from `APPROVED` is product follow-up **F-7**, not yet surfaced. Either ship F-7 before launch or show four states. **Do not show a state the product does not have.**
- **Reduced motion:** all five states in ink, the interrupt rendered as a static annotation.

### Room 06 — Your route
*"They understand me, not just the system."* (v1 Rooms 07 + 09, merged: the profile zooms continuously into the product; no detour through an abstract room in between.)

- **Grid:** profile fields cols 1–4; product view cols 4–12, bleeding right. Mobile: profile fields, then the product view at full width, cropped to one region at a time with a horizontal pan **only** in this room.
- **Beat 1 — a profile becomes a map (0–35%):** fields populate one per 8% of scroll:

```
ORIGIN               Damascus
QUALIFICATION        Thanawiyya · scientific · 82%
DESTINATION          Berlin
PROGRAMME            BSc Computer Science
INTAKE               Winter 2027
DOCUMENT STATUS      5 of 6 on file · 1 held
APPLICATION ROUTE    uni-assist · pre-check required
NEXT DEPENDENCY      re-scan certificate, page 2
```

- **Beat 2 — the workspace (35–100%):** the fields slide into their places inside **one** large product view. As scroll continues, three regions are highlighted in turn (dim everything else to 40% opacity, no zoom):
  1. **What do I need to do next?** → `NEXT: re-scan certificate, page 2` (the held document)
  2. **Why?** → `page 2 missing → pre-check blocked → application blocked → 15 JAN`
  3. **Says who?** → the source line on the requirement
- **Data:** the view is rendered at build time from a **real case export** of the product's demo journey (`ApplicationCase` JSON). Panels that do not exist in the product do not exist on the page. Persona is fictional and labelled once, micro: `ILLUSTRATIVE JOURNEY · FICTIONAL STUDENT · REAL RULES`.
- **Must not:** six feature cards; "Feature 1–4"; a CRM table; invented modules (chat, marketplace, scholarships).
- **Reduced motion:** the composed workspace with the three regions annotated statically.

### Room 07 — The idea
*"That's the idea."*

- **Grid:** cols 2–9, vertically centred in a `100svh` wall. Nothing else in the viewport.
- **Kicker:** `// THE IDEA`
- **Copy:** **A passport says where you're allowed to go.** / **Nansen handles everything the passport doesn't tell you.**
- **Motion:** a single 800ms opacity fade on enter. Nothing else. This room's job is silence after the product.

### Room 08 — Corridors
*"Not just Germany."*

- **Grid:** route board cols 2–11. Mobile: full width, rows.
- **Artwork — a typographic route board**, one row per corridor, each row a thin line from origin to destination with a node at the end:

```
DAMASCUS  ─────────────────────── ◉  BERLIN        LIVE CORRIDOR
DELHI     ─────────────────────── ○  MUNICH        MAPPING
LAHORE    ─────────────────────── ○  ROTTERDAM     MAPPING
SHANGHAI  ─────────────────────── ○  PARIS         MAPPING
ACCRA     ─────────────────────── ○  LISBON        MAPPING
```

- Rows draw in sequence (700ms, 120ms stagger). Only the live corridor's node is raspberry.
- **Copy:** **Different countries. Different rules. Same underlying problem.** / *Nansen is building the infrastructure underneath it.*
- **Honesty rule:** `LIVE CORRIDOR` only where a rule set is verified in the product. Everything else says `MAPPING` or is not listed. Germany is a demonstrated corridor, not the identity — but the page may not imply corridors that do not exist.
- **Globe:** removed by default (weight on mobile networks; §1 banned objects; honesty). Permitted **only** as a ≤ 40vh, monochrome, dotted, pin-free variant if the board tests weaker. Default is no globe.

### Room 09 — 1922
*"There's a reason for the name."*

- **Grid:** object cols 2–6; text cols 8–11. Mobile: object, then text.
- **Artwork:** one archival image of a Nansen passport, presented behind glass: a 1px ink frame, 24px ivory mount, no shadow, no tilt. Lazy-loaded, AVIF ≤ 120KB, LQIP placeholder, `aspect-ratio` reserved (zero CLS).
- **Copy, exactly two sentences:** `1922` (micro) — **A document that let stateless people cross borders that would otherwise have refused them.** / *We took the name because the problem hasn't gone away.*
- **Rights:** source the image from a rights-cleared archive (Wikimedia Commons with license verified, UNHCR archive, Nasjonalbiblioteket). If no cleared image exists at launch, use a typographic reconstruction of the document's printed header — never a fabricated photograph.
- **Sensitivity:** Nansen passports were refugee documents. Some visitors are refugees. Do not glamorise, do not imply Nansen is a humanitarian organisation, do not extend this room. Two sentences.

### Room 10 — Know what comes next
*"I need this."*

- **Grid:** cols 3–10, centred, `100svh` wall.
- **Kicker:** `// YOUR JOURNEY`
- **Headline:** **Know what comes next.**
- **Support:** *Build your route with Nansen.*
- **CTAs:** `[ Start your journey ]` (raspberry) · `Request early access` (text link).
- **Trust line (micro):** *Source-linked. Human-controlled. Built for the complexity between borders.*
- **Footer (below, quiet):** wordmark · Product · How it works · About · Privacy · Imprint · a one-line company address. Nothing else.
- **Must not:** pricing, countdown, scarcity, social proof, "join 10,000 students".

---

## 4. Visual system

### 4.1 Type — Manrope only
| Role | Size | Weight | Leading | Tracking | Notes |
|---|---|---|---|---|---|
| Hero | `clamp(44px, 8vw, 140px)` | 700 | 0.95 | −0.02em | v1's 64px floor breaks at 360px wide; 44px holds 3–4 lines |
| Numeral (15 JAN) | `clamp(96px, 16vw, 240px)` | 700 | 0.9 | −0.03em | tabular figures |
| Statement | `clamp(36px, 6vw, 96px)` | 700 | 1.0 | −0.02em | one per room |
| Supporting | `clamp(24px, 3vw, 40px)` | 600 | 1.15 | −0.01em | |
| Body | 17–19px | 400 | 1.5 | 0 | ≤ 60ch |
| Micro | **12px** (never 11) | 600 | 1.2 | +0.12em | uppercase; v1's 11px is illegible on mobile and fails contrast in muted |

Hierarchy through scale, weight, spacing, indentation, whitespace — never a second family, never italics as a device.

**Loading:** self-host `Manrope` 400/600/700 as woff2, subset `latin + latin-ext` (~20KB each). `font-display: swap` with a `size-adjust`ed system-ui fallback so the swap causes no layout shift. Preload 700 only.

### 4.2 Colour
| Token | Hex | Use |
|---|---|---|
| canvas | `#F7F1EA` | the wall |
| ink | `#211D1E` | type, lines, nodes |
| primary | `#A8324F` | the event (§1.4) |
| primary-dark | `#6F1F36` | hover/pressed on primary |
| primary-soft | `#D98C9B` | the single pulse ring, delta highlights |
| accent | `#B58A62` | archival mount, `MAPPING` tags only |
| muted | `#827779` | **large text and rules only — see below** |
| surface | `#FFFDFC` | evidence card, product view background |

**Contrast, measured:** `muted` on `canvas` = **3.6 : 1**. That passes AA only for text ≥ 24px (or ≥ 18.7px bold). It **fails** for body and micro text. Rule: micro labels and body in secondary emphasis use `ink` at 64% opacity (≈ 5.2 : 1), never `muted`. `primary` on `canvas` = 5.8 : 1 (pass); white on `primary` = 6.5 : 1 (pass).

### 4.3 Grid and asymmetry
- 12 columns. Outer margins: 24px (≤ 480), 40px (≤ 1024), 80px (≤ 1440), 120px (> 1440). Gutters 24px / 32px (≥ 1024). Max content width 1440px + margins.
- Asymmetry is prescribed per room (see each room's *Grid* line) and alternates: hero left-heavy → 01 left artwork → 02 left spine → 03 right numeral → 04 left chain → 05 full-width → 06 right bleed → 07 centred → 08 centred wide → 09 left object → 10 centred. **Never two consecutive rooms with the same alignment.**

### 4.4 Spacing tokens
`--room-pad: clamp(120px, 24vh, 320px)` (mobile `clamp(96px, 18vh, 200px)`) · `--label-gap: 32px` between artwork and label · `--wall-min: 100svh` for Rooms 07 and 10.

### 4.5 Motion tokens
| Token | Value |
|---|---|
| `--ease-enter` | `cubic-bezier(0.2, 0.6, 0.2, 1)` — decelerates, never overshoots |
| scrub | linear, tied to scroll position (pinned rooms) |
| micro (hover, state) | 200ms |
| reveal | 700ms |
| route draw | 1400ms (hero) · 700ms per segment (rooms) |
| pulse | 900ms, once |
| stagger | 80ms (max 120ms) |
| translate on reveal | ≤ 24px, upward only |
| scale on reveal | 0.98 → 1.0, opacity 0 → 1 |
| simultaneous animated elements | ≤ 3 per viewport |

Only `transform` and `opacity` animate (plus `stroke-dashoffset` on SVG). No layout properties. `will-change` applied at pin start and removed at pin end. Pinned rooms use GSAP ScrollTrigger (or equivalent); flowing rooms use IntersectionObserver + CSS transitions.

**Reduced motion:** `@media (prefers-reduced-motion: reduce)` → no pins, no scrub, no draws; each room renders its final state; reveals become a 150ms opacity fade; smooth-scroll anchors become instant.

### 4.6 Micro-interactions
Buttons: background `primary → primary-dark`, 200ms. Links: 1px underline offset 4px → offset 2px on hover. Route nodes: ring → fill, 200ms. Sources: URL reveals beside the source name on hover/focus (also visible by default on touch). Cards: no shadow, 1px ink at 12% border. Not every element is interactive — the visitor must always know where to look.

---

## 5. Navigation

`NANSEN` (wordmark, left) · `Product` `How it works` `About` (centre-right) · `[ Start your journey ]` (right).

- Anchors: Product → Room 06 · How it works → Room 02 · About → Room 09. **`For advisors` appears only when that page exists.** Links to nothing are a broken promise.
- Height 72px → 56px after 80px of scroll (200ms). Background: opaque `canvas`. Border-bottom: 1px `ink` at 12%. No blur, no pill, no shadow, no rounded container.
- Mobile: wordmark + CTA only; the three links live in the footer. No hamburger — there is nothing to hide.

---

## 6. Responsive contract

Breakpoints: 360 · 480 · 768 · 1024 · 1440 · 1920. Test at **320, 360, 390, 430** (Instagram in-app browser), 768, 1280, 1440, 1920.

- **No horizontal overflow at any width** (the only permitted horizontal motion is Room 06's pan, contained in an `overflow: hidden` frame).
- One dominant object per viewport on mobile. If a diagram would fall below 12px labels, it is restacked, not shrunk.
- Pins on mobile: Rooms 02 and 03 only. Rooms 05 and 06 become staged sequential reveals.
- `100svh` / `100dvh` everywhere a viewport height is used; never `100vh` (iOS address bar).
- CTAs within thumb reach: the primary CTA sits in the lower half of the hero on mobile; tap targets ≥ 44px.
- Type does not go below the §4.1 floors. Copy does not get cut on mobile — walls get shorter, not emptier.
- Instagram in-app browser: no `position: fixed` bottom bars, no `100vh`, test with the real app on iOS and Android before launch.

---

## 7. Performance budget (hard numbers)

| Metric | Budget |
|---|---|
| LCP (mobile, simulated 4G) | ≤ 2.0s |
| CLS | ≤ 0.05 |
| TBT | ≤ 150ms |
| JS, gzipped, total | ≤ 90KB (GSAP core + ScrollTrigger ≈ 36KB; the rest is yours) |
| CSS, gzipped | ≤ 30KB |
| Fonts | ≤ 70KB (3 weights, subset) |
| Images | one archival image ≤ 120KB AVIF (+ WebP fallback), LQIP inline |
| First-load page weight | ≤ 600KB |
| Frame rate during pins | 60fps on a mid-range Android (test: Pixel 6a / Galaxy A54) |

Everything diagrammatic is inline SVG (≤ 15KB each). No video. No WebGL. No canvas. `content-visibility: auto` on rooms below the fold. `loading="lazy"` on the archival image. Lighthouse mobile: Performance ≥ 95, Accessibility 100, Best Practices 100.

---

## 8. Accessibility

- Every diagram has a visually-hidden text equivalent (ordered lists for routes; a definition list for the evidence card).
- Full keyboard navigation; visible focus ring (2px `ink`, offset 4px). Skip link to Room 10's CTA.
- Contrast per §4.2. No information carried by raspberry alone — state names are always written.
- Reduced motion per §4.5. Also honour `prefers-contrast: more` by dropping `muted` entirely.
- Language: `lang="en"`; copy at CEFR B1–B2 reading level (the audience reads English as a second language).

---

## 9. Truth and sources

1. **Every number** on the page comes from the product's versioned policy data (`nansen/data/*.json`) and is rendered at build time from that data, never typed into the page.
2. **Pre-launch verification (blocking):** re-verify the three displayed facts against **primary** sources and record the URL + date in the data file:
   - blocked account €11,904 / €992 — Auswärtiges Amt or BAMF
   - uni-assist fee €75 / €30 and VPD 4–6 weeks + "apply ≥ 8 weeks before" — uni-assist.de
   - semester fee €358 (the Room 04/05 delta) — TU Berlin
3. **Every UI** shown exists in the product; the Room 06 view is rendered from a real `ApplicationCase` export.
4. **Every state** shown exists in the product (Room 05 → F-7 dependency).
5. **Corridors** are `LIVE` only with a verified rule set in the product; otherwise `MAPPING`.
6. **Personas** are fictional and labelled once.
7. **Dates** on the page (`LAST CHECKED`) are real and regenerate on each build from the data file. A stale date is displayed as stale — that is the point.

---

## 10. CTA destinations and measurement

- **Start your journey** → `/start`: four fields — *where you studied · what you hold · where you want to go · when*. On submit, create a case (`POST /cases`), show the visitor **their** route map (the Room 02 spine, instantiated), then ask for an email to continue. If the corridor is not live: *"We're mapping this corridor. Leave your email and we'll open it with you."* No dashboard theatre.
- **See how Nansen works** → anchor to Room 02 (smooth; instant under reduced motion).
- **Request early access** → email only, one field, one sentence of confirmation.
- **Measurement (cookieless, EU-hosted — Plausible or self-hosted Umami; no consent banner needed):** `room_enter{room}`, `room_complete{room}` (pinned rooms), `cta_click{which, room}`, `hero_dwell_3s`, `reduced_motion{bool}`, `viewport_class`. The funnel to watch is `hero_dwell_3s → room_complete{02} → room_complete{03} → cta_click`. Rooms with < 40% completion get shortened, not decorated.
- **Social:** OG image 1200×630 — the hero on ivory, route included. A 1080×1920 story asset with the same system for Instagram link stickers. Both generated from the same SVG.

---

## 11. Technical architecture (recommendation)

- **Framework:** Astro (static output, zero JS by default; islands only for `/start` and the pinned rooms). Next.js static export is acceptable if the team is React-first; the budget in §7 still applies.
- **Motion:** GSAP + ScrollTrigger for the four pinned rooms behind a single `motion.ts` orchestrator that checks `prefers-reduced-motion` once and either registers scenes or applies final-state classes. IntersectionObserver + CSS for everything else. No Lottie, no Framer Motion springs.
- **Diagrams:** hand-authored inline SVG components; route lines as single `<path>` elements animated via `stroke-dasharray/offset`.
- **Data pipeline:** a build step reads `nansen/data/money_facts.json` (Room 04 card, Room 05 delta) and a checked-in `landing/case.json` (Room 06 view) exported from the product demo. If the data changes, the page changes on next build; nothing is hand-typed.
- **Fonts:** self-hosted woff2 in `/fonts`, preloaded weight 700, `size-adjust` fallback.
- **Hosting:** static, edge-cached (Cloudflare Pages / Vercel / Netlify). Brotli. Immutable asset hashing. HTTP/2 or 3.
- **Repo shape:** `landing/` alongside the product: `src/rooms/{00-hero … 10-cta}.astro`, `src/motion/`, `src/svg/`, `src/data/`, `public/fonts`, `public/archive`.

---

## 12. Deliverables and acceptance

Deliverables: the page · `/start` · OG + story assets · `landing/README.md` (how data flows in, how to add a corridor, how to update a source date).

"Done" means all of the following are true:

- [ ] 3-second test ≥ 80% (§13)
- [ ] Lighthouse mobile: Perf ≥ 95 · A11y 100 · BP 100; budgets in §7 met
- [ ] Zero horizontal overflow at 320/360/390/430/768/1280/1440/1920
- [ ] Reduced-motion pass: every room readable and complete with motion off
- [ ] Keyboard pass: every interactive element reachable, focus visible
- [ ] Truth audit signed: every number → primary source ≤ 30 days; every UI/state exists; corridors tagged correctly; F-7 shipped or REVIEWED removed
- [ ] Copy audit: no banned words (§1.9); ≤ 40 words per room label; B1–B2 readability
- [ ] Motion audit: no element translates > 24px; no spring/bounce; pins ≤ 4 desktop, ≤ 2 mobile; 60fps on the reference Android
- [ ] Tested in the Instagram in-app browser on iOS and Android
- [ ] Contrast audit: no `muted` text below 24px

---

## 13. The 3-second test (protocol)

1. Show the hero — a static screenshot at 390×844 — to **8 people** from the audience (international students or recent applicants; English as a second language), for exactly 3 seconds.
2. Ask, in writing: *What is it? Who is it for? What problem does it solve?*
3. Pass = ≥ 80% answer all three recognisably. Failing headline → swap to Option C, retest. Failing layout → the visual is competing with the text; remove, retest.
4. Repeat once with the real page on a phone, scrolling freely for 20 seconds, then ask: *What would you do next?* If fewer than 6 of 8 say some version of "start / see my route", the CTA is too quiet, not the page too loud.

---

## 14. Revision notes — v1 → v2

| # | Change | Why |
|---|---|---|
| 1 | **12 rooms → 10 (+ hero).** 04+05 merged (evidence is the first node of the system). 07+09 merged (profile zooms straight into product). Promise moved after the product. Mapping: 01→01, 02→02, 03→03, 04+05→04, 06→05, 07+09→06, 08→07, 10→08, 11→09, 12→10. | Fewer pins = less fatigue for Instagram-mobile; removes the individual→abstract→individual zigzag; evidence inside the architecture reads as fact, a separate "trust room" reads as a claim. Nothing dropped. |
| 2 | Hero headline: idiom flagged; Option A recommended; A/B path defined. | "Losing the plot" is British idiom for an ESL audience — v1's own first rule. |
| 3 | Room 03 graph corrected: finance/visa moved from predecessors to successors; durations now sourced; assumptions labelled; "in the middle" coda added. | The room's argument is *we understand dependencies*. It must not contain a dependency error. |
| 4 | Evidence rendered from the product's policy file; primary-source re-verification made a launch blocker; uncertainty shown as states. | The product's own audit was secondary-source. The page cannot claim more than the product knows. |
| 5 | Room 05 gained the **invalidation interrupt** and the model-reading line; F-7 flagged as a dependency. | The interrupt is true, unique, and the best 4 seconds on the page. Showing `REVIEWED` before it exists would violate §1.2. |
| 6 | Room 06 rendered from a real case export; no invented panels; persona labelled. | The only way a product view can never lie. |
| 7 | Corridors: `LIVE` vs `MAPPING`; globe off by default. | Honesty, mobile weight, and v1's own banned list. |
| 8 | Room 09: rights + sensitivity rules; two sentences hard cap. | Refugee documents deserve precision, not decoration. |
| 9 | Type: hero floor 64→44px; micro 11→12px; `muted` restricted to ≥ 24px (measured 3.6:1). | v1 values broke at 360px and failed AA. |
| 10 | Motion tokens, pin budget, mobile pin limit, `svh`, ≤ 24px translate, ≤ 3 simultaneous. | "Calm and institutional" needs numbers or every builder ships their own idea of calm. |
| 11 | Added §10–13: CTA destinations, measurement, tech architecture, acceptance, 3-second protocol. | v1 described a feeling; a builder needs a finish line. |
| 12 | Room 01: `VPD` → `RECOGNITION`. Nav: link only to pages that exist; no hamburger. | Each room must pass its own 3-second test; dead links break trust before the product can build it. |
