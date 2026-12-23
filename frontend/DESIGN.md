# IndoFlow frontend design rules

This file records the frontend's product-specific visual and interaction rules. It complements `AGENTS.md`; it does not replace the API contract or the acceptance checklist.

The visual review also uses ideas from [Taste](https://github.com/Leonxlnx/taste-skill) and [Unslop](https://github.com/heydamir/unslop): clear hierarchy, readable density, and purposeful details. These are design references, not product specifications; IndoFlow's manufacturing contract, accessibility needs, and data truth take priority.

## Product direction

- Product: planning workbench for small manufacturing teams.
- Character: precise, grounded, steady.
- Environment: production planning board, not a generic SaaS control panel.
- Signature: a thin teal route line through the process flow.
- Keep labels and claims tied to API responses. Call seeded fixtures synthetic example data.

## Color and meaning

- Deep green marks primary actions and selected navigation.
- Neutral gray marks structure, labels, and unavailable information.
- Stage colors distinguish manufacturing stages and must always have text labels.
- Late status uses a dashed outline and a text label as well as color.
- Never use green or red alone to imply success, failure, or schedule status.
- In a comparison, show a lower figure as a gain only when the search supports it. Two searches that are not both proven best can differ by chance.
- On the timeline, the route of a selected order is solid and its due hour is dashed.

## Type and density

- DM Sans Variable ships with the app (`@fontsource-variable/dm-sans`, OFL-1.1). Do not load fonts from a CDN.
- Use the scale in `src/styles.css`: compact 13px (the floor: labels, tables, chart text), secondary 15px (body), title 17px (panel headings), verdict 24px (the sentence that answers the page's question), page 28px, figure 32px. Nothing on screen goes below compact, except phone navigation labels.
- One verdict per page, at most. Panel headings are always larger than their descriptions.
- Use the shared spacing and border-radius tokens for recurring control and panel shapes. Keep chart geometry and touch target sizes tied to their interaction requirements.
- Preserve manufacturing units (hours, orders, percent) beside their values. Format hours with `src/format.ts`: quarter hours stay exact, averages get one decimal.
- Show unknown or absent metrics as an em dash; do not render unknown as zero.

## Shared parts

- `src/ui.tsx` holds the shared parts: `Tile` (one figure, or a change between two plans), `Chip` (a state in words), `SolveProgress` (elapsed seconds, never an invented percentage). `src/ui.css` also styles `.data-table`, `.disclosure`, `.fact-list` (label and value pairs) and `.tile-extra` (what a figure counts, under its note).
- `src/format.ts` holds one name for each plan and measure. Every page and the report use those names.
- Each page has its own stylesheet; `src/styles.css` is only for tokens, controls and panels that several pages share.
- Pages stay mounted once visited, so results survive navigation. One plan search runs at a time: use `solving` to disable every other search button.

## Words

- Write for a planner or a plant manager. Do not show "API", "snapshot", "payload", solver status codes or internal ids in the main reading path; technical detail goes in a disclosure.
- Name the two plans "FIFO reference" and "Proposed plan". Say "furnace load", not "batch" or "cycle".
- The synthetic label in the top bar is always visible and keeps its last confirmed value if a refresh fails.

## Components and behavior

- Keep the Gantt domain-specific. Show all API-returned operations; scroll the chart when needed.
- Each operation is a keyboard-focusable control with order, SKU, stage, resource, time range, and late status in its accessible name. Selecting it reveals the same facts as text.
- Keep tables and result lists complete. Bound their height with scrolling, not row truncation.
- Explain how to add factory work orders and refresh. Show the synthetic-data action only when demo seeding is enabled. Confirm before a database seed or reset.
- Use visible field labels, explain accepted ranges, and distinguish current input from submitted scenario output.
- Every interactive element needs a visible focus ring and touch targets near 44px.
- Honor reduced-motion preferences.

## Responsive rules

- Desktop and tablet retain labeled workspace navigation.
- Phones use labeled bottom navigation; do not leave a narrow icon-only rail beside the page.
- Allow horizontal timeline scrolling with resource names visible. Do not hide essential schedule facts to fit a phone.
- At 320px and browser zoom, page content reflows without losing access to controls or data.

## Data truth

- Separate reference, optimized, and scenario outputs by name.
- Never infer savings or promise solver behavior beyond the backend contract.
- Identify the exact input snapshot and scenario inputs for comparisons.
- Represent unavailable optional metrics as unavailable, not zero.
