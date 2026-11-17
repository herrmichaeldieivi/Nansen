# Landing mockup (Build 6.2)

The one-page mockup of the marketing site, built from `docs/landing/BRIEF_v2.md` and served by the
product at **`/landing`** (route reads `landing/index.html` per request — rebuild and refresh).

It is a **mockup**, not the production build: one self-contained HTML file (inline CSS/SVG/JS,
Manrope embedded as base64 woff2 latin subsets ≈ 42 KB decoded), no framework, no build toolchain.
The production step (Astro islands, `/start`, analytics, OG/story assets, Lighthouse/Instagram
acceptance list) remains deferred — see `FOLLOW_UP.md` F-24.

## How data flows in (brief §9.1)

`index.html` is **generated**, never hand-edited:

```
python3 landing/build.py
```

The build reads `nansen/data/money_facts.json` and injects, verbatim:

| Token | Source | Room |
|---|---|---|
| `€11,904 / €992` | `BLOCKED_ACCOUNT_STUDY` (2026 fact) | 04 evidence card |
| source line + `LAST CHECKED` | same fact's `source` / `source_date` | 04, 03 micro |
| `policy v2026.09.1` | the file's `version` | 04 status line |
| `€320 → €358` delta | the file's own F-4 correction note (semester fee) | 04 beat 3, 05 interrupt |

If the data file changes, the page changes on the next build. **Source dates are updated by editing
the data file only** (standing rule: data corrections in versioned policy files, never code), then
rebuilding.

## How to add or promote a corridor (Room 08)

Edit the `#r08` rows in `template.html`. A row may say `LIVE CORRIDOR` **only** when a verified rule
set for it exists in the product's policy files; everything else says `MAPPING`. Raspberry is
reserved for the live row's node.

## Honesty kept from the brief

- Room 05 shows four states (`REVIEWED` is F-7, not shipped) with a micro-line saying so.
- Room 06 persona is labelled `ILLUSTRATIVE JOURNEY · FICTIONAL STUDENT · REAL RULES`; panels mirror
  the product's stop-card vocabulary (NEXT / WHY / SOURCE) and nothing else.
- Room 09 uses the brief's permitted typographic reconstruction of the Nansen passport header — no
  photograph, no rights exposure.
- No banned words/objects; uncertainty shown as states, never percentages.

## Verified here

- Zero horizontal overflow at 320/360/390/430/768/1280/1440/1920 (Playwright).
- Pinned rooms 02/03 (desktop + mobile) and desktop-only 05/06 scrub correctly; one caption at a
  time; interrupt, void + delta and region highlights asserted programmatically.
- `prefers-reduced-motion`: pins collapse, every room renders its finished state.
- Keyboard: skip link to Room 10 CTA; visible focus ring; every diagram has a screen-reader list.

## Not here yet (→ F-24)

`/start` four-field flow · OG/story assets · cookieless analytics · primary-source **URLs** inside
the data file (the card shows the source text the file holds; URLs must be added to the file before
launch) · 3-second test with 8 audience readers · Lighthouse + Instagram in-app browser passes.
