# Office Sentry design

How Office Sentry looks, and why: the colours, type, shapes and the rules the shared components follow.
Read it before you change how a page looks. The values live in
[`v2/officesentry/web/static/tokens.css`](v2/officesentry/web/static/tokens.css), and `/styleguide` in a
running portal shows every token and component in light and dark. Where this file and the tokens disagree,
the tokens win and this file is out of date.

## The idea: a working console

Office Sentry is where an MSP's engineers check dozens of clients' Microsoft 365 between other jobs. They
already live in admin centres, PSA and RMM tools, so the portal looks and behaves like one of those: dense,
plain and predictable. Many rows on a screen, figures that line up, a toolbar above every table, and nothing
on a page that is there to look nice.

Layout, navigation and controls stay predictable: one menu, a client's tabs, tables
with sortable headings, ordinary buttons and forms. Staff compare clients, then inspect one without
losing the list. The look comes from a tight type scale, one sturdy sans, cool grey surfaces and colour
kept for what needs someone.

## Principles

1. **Data first.** Tables and figures get the room; headings, notes and chrome are small. A laptop shows
   the page's figures and the top of its table without scrolling.
2. **One family, small steps.** Every portal page is set in one sans, every client report in another.
   Titles are a few pixels larger and heavier than the text around them, never a display face.
3. **One canvas, one working surface.** The page is a quiet grey canvas with the table or form on a white
   surface with a 1px border. Headline figures, introductions and links between sections sit on the canvas
   itself. A box inside a box is a line or a space instead. Only what drops over the page (a menu, a notice, a
   side sheet) has a shadow.
4. **Colour means something.** Red, orange, amber and grey are severity; green, amber and red are status;
   the accent is for links, the primary button, focus and the current tab. Colour is never decoration and
   never the only signal: a severity always carries its word, a check square its letter.
5. **Plain labels.** Labels (column headings, figure names, menu groups) are short, sentence case and
   grey. No small capitals, no shouted capitals.
6. **Say less.** A title and a one-line note are enough; longer help goes behind a link or in the docs.
7. **Readable everywhere.** Every text colour meets WCAG AA (4.5:1) on every surface it sits on, in both
   themes; no text is smaller than 12px.

## Colour

All colours are tokens; `app.css` and `report.css` define none of their own (`v2/tests/test_styleguide.py`
checks). The values below are light / dark.

| Role | Tokens | Light / dark |
|---|---|---|
| Surfaces | `--bg`, `--surface`, `--surface-2`, `--sunken` | canvas `#f3f6f8` and white / deep navy `#0b1a26`, `#10283a` |
| Text | `--text`, `--text-2`, `--muted`, `--faint` | `#12283b` to `#506577` / `#f1f6fa` to `#b1c6d4` |
| Lines | `--border`, `--border-strong`, `--decor` | plain greys; `--border-strong` under column headings; `--decor` is for lines and icons only, never text |
| Accent | `--accent`, `--accent-hover`, `--accent-soft`, `--accent-text` | Harbour teal `#006963` with white text / mint `#66e2ca` with dark text |
| Menu | `--sidebar*`, `--logo-from`, `--logo-to` | white with a line under it / `#08141e`; the mark's tile is teal `#006963` |
| Status | `--ok`, `--warn`, `--bad`, `--info` (and `-soft`) | for states: collected, failing, paused; `--bad` is `#a0332c` / `#ff9b92` |
| Severity | `--sev-critical`, `--sev-high`, `--sev-medium`, `--sev-low` (and `-soft`, `-fill`) | for findings only |
| Charts | `--chart-series`, `--chart-2`, `--chart-3`, `--chart-grid`, `--chart-track` | three series at most, in that order |

Rules:

- Use the role, not the colour: a link is `--accent`, a muted note `--muted`, a finding's level `--sev-*`.
- Severity text (`--sev-*`) is for words, on the surfaces or its own `-soft`; `--sev-*-fill` is for bars,
  dots and chart segments.
- Every text colour meets 4.5:1 on `--bg`, `--surface`, `--surface-2` and `--sunken` in both themes
  (`v2/tests/test_ux_fixes.py` measures them). A new text colour gets measured the same way.
- Dark mode follows the device unless the person chose Light or Dark on their My account page
  (`data-theme` on `<html>`). PDFs and print pages always set `<html data-theme="light">`.
- `reports/charts.py` writes the light chart and severity colours into the SVG for PDFs; change both
  together (`test_styleguide.py` checks they match).

### Client reports keep the MSP's colours

Client-facing output (report pages, PDFs, emails, the client's own pages) uses the same tokens for surfaces,
text, lines and severity, but its accent is the MSP's brand (`--brand`, `--brand-ink`, ... from
`/brand.css`, inline in PDFs). A client report never shows Office Sentry's ink where the MSP has set its
own colour; an MSP that hasn't set one gets the ink (`DEFAULT_ACCENT` in `reports/branding.py`). Client
reports have their own type sizes and layout in `report.css`, which uses only `--fs-2xs`, `--fs-xs`,
`--fs-lg` and `--fs-3xl` from the scale below.

### Colour themes

Staff can pick a colour for their own screen on the My account page: Harbour (the default), Ink, bottle green, navy,
claret, graphite or plum (`web/appearance.py`, `static/themes.css`). Staff choose Compact
(menu at the side, more rows, tighter spacing) or Modern (menu at the top, a client's details as you compare) on the same Appearance card.
The saved layout follows the person across devices. Until they save, an existing browser choice still works.
The public demo opens in Compact and uses a browser cookie for its layout, leaving the shared account alone.
Its first page offers three short tours (`web/demo_tours.py`, `static/demo-tour.css`): a few words above each page, and a
bar at the foot of the window to go on, go back or leave.
Bottle green was the default in 2.4.0; a
stored `green` reads as today's default, Harbour, so nobody's saved choice points at a missing theme. Ink remains a choice. A theme changes
only the Accent and Menu tokens; surfaces, text, lines, status and severity stay the same, so a finding reads
the same in every theme. Each theme meets the same contrast rules in light and dark
(`v2/tests/test_appearance.py` measures them). A theme is never loaded by `report.css`, so it never reaches a
client report, a PDF or an email, and client accounts only choose light or dark.

To add a theme: a block per mode in `themes.css` (light, dark when the device is dark, dark when the person
chose it), an entry in `appearance.THEMES`, and a look at the menu, a primary button and a selected tab in
both modes.

## Type

Two families, one for each kind of page, both bundled in `v2/officesentry/web/static/fonts/` with their
licences (SIL Open Font License), so nothing is fetched from elsewhere:

- **Source Sans 3** (`--font-ui` and `--font`) sets the staff portal and what a client reads: report pages
  and PDFs (emails use the reader's system font). Adobe's own files, unchanged, bundled beside the portal.
  A client document keeps the MSP's branding, so a staff colour theme never reaches it.

Modern and Compact share the family; Compact sets the same steps a little smaller. The website uses the
same family; its build copies the font files from the same folder.

| Token | Size | For |
|---|---|---|
| `--fs-2xs` | 12px | tags, severity, counts, menu group labels, the menu's version line |
| `--fs-xs` | 13px | small notes, footnotes under figures |
| `--fs-sm` | 14px | secondary text, column headings, form labels, figure labels |
| `--fs-table` | 15px | table cells (Compact: 14px) |
| `--fs-base` | 16px | body text, form fields, buttons |
| `--fs-md` | 18px | lead answers and small headings |
| `--fs-lg` | 18px | a page's own title under tabs; client reports keep this size |
| `--fs-xl` | 24px | page titles and headline figures on phones |
| `--fs-2xl` | 28px | page titles |
| `--fs-figure` | 28px | headline figures |
| `--fs-3xl` | 32px | client reports' cover figures only |

Rules:

- Nothing under 12px, anywhere a person reads it. The one exception is a chart's words on a phone, about 11px.
- Figures in tables and headline figures are tabular (`font-variant-numeric: tabular-nums`), so columns of
  numbers line up.
- Labels are sentence case at 600 in `--muted`; never `text-transform: uppercase` or small capitals. A
  stored lowercase word (a severity) is capitalised in the template (`|capitalize`).
- Prose under a table or a form (`.footnote`) keeps to 70 characters a line.
- Monospace (`--mono`) is for things people copy exactly: commands, IDs, thumbprints, codes. A domain or an
  address is text, not code.
- Weights: 400 for text, 500 for menu items, tabs and buttons, 600 for titles, labels and emphasis, 700 for
  the odd word that must stand out (a count in a severity square, a grade's letter).

## Space and shape

- Spacing is a 4px grid (`--space-1` is 4px, `--space-4` 16px), with half steps for tight controls.
- The page has 24px sides (16px on phones); cards are 16px top and bottom and 20px to the sides. Steps say how
  close things are: 4px between a label and its note, 8px in a group of controls, 16px between related rows,
  24px between sections (16px in Compact) and 32px for a change of subject.
- Table rows: about 41px in Modern and 37px in Compact; a comparison's rows are about 48px in Modern, since
  they are pressed as well as read. Rows grow for what's in them.
- Controls come in two heights: 32px for a page's own actions (buttons, fields, selects, the group picker)
  and 28px for toolbars above a table and `.sm` buttons. Controls side by side are the same height. On phones
  anything pressed is at least 44px tall.
- Corners are the same in both layouts: `--radius` 8px for what holds things (cards, panels, menus),
  `--radius-sm` 6px for what a person presses or fills in, `--radius-xs` 4px for tags and severity.
  `--radius-pill` is for counts in tabs, states and filters that can be removed. A client's report keeps
  squarer ones (4px and 3px, set in `report.css`).
- Cards have a border and no shadow (`--shadow` is `none`). Menus that drop over the
  page use `--shadow-menu`, floating notices `--shadow-lg`.
- What a person types or picks in (fields, selects, the group picker) is outlined in `--control-edge`, which
  keeps 3:1 against every surface. Cards and rows keep the quieter `--border`.
- A selected segment, a pinned header or a current tab is marked with a line or a tint, not a shadow. A bar
  down one side marks the chosen row of a list: a comparison (below) or a list of places in the menu.

## Components

`/styleguide` shows each one; `v2/officesentry/web/templates/_macros.html` builds most of them.

- **The menu** (`base.html`, `menu.css`, `menu.js`): one list of places in one order, whatever the width or layout: search,
  the three places work is listed (Today, Coming up, Plans and reviews), Clients, Reports and Report library; then Seats to bill,
  Distributors' bills and Email reports; then Settings; then what is theirs alone, with *Sign out* after a line.
  - A list of work belongs to one of the three places, by when somebody has to act. Add its page to `PLACES` in
    `web/places.py` once, and the menu, the links between a place's pages and the shortcuts have it. Anything else goes
    in `base.html`. Don't give a list of work an entry of its own.
  - A place's pages are linked in one row at the top of each (`.places`), with how many are waiting where that's quick
    to work out. The number is the one the page gives itself, or there isn't one. On a phone the row stays on one line
    and scrolls sideways.
  - Up to 640px it is *Menu*, which opens over the page. The page behind can't be reached or scrolled until it closes. On a
    client's pages the bar names the client.
  - From 641px it is labels across the top. The second group is under *More*, each with a few words on what it's for.
    Below 960px search is its icon, and *Settings* joins *More*.
  - In Compact from 961px it is down the side, and folds to icons. A folded entry shows its name beside it on hover and
    on keyboard focus.
  - Where you are is a line (under a label, or beside an entry in a list) with the name at 600. What is open is a fill, so
    *More* can show both. One menu is open at a time, and Escape closes it and goes back to what opened it.
  - Entries are ordinary links, not a command menu: Tab moves between them. Use a page's menu name in its heading,
    browser title and back links.
- **A client's Reports tab** (`report_index.html`): what you'd take to a client meeting is in rectangles, then every report
  is a name in its group, with what to start on beside it.
  - What a report shows is said above the list, never over it, for the one under the pointer or the keyboard. *Show
    descriptions* puts it beside every name, for touch screens and anybody who'd rather read them all.
  - A library report listed among the others says *Library*.
- **The report library** (`web/specific.py`, `_specific.html`, "The report library" in `shared.css`): category, topic, then
  a line for each page. What varies on one page is a row of buttons, so a long list of near-variations never shows.
  - A button has its number after it. It's orange only when some of its rows need somebody, and *Couldn't be read* or
    *Not available* replaces a number that can't be told. Never show 0 for not known.
  - A report has one home. Another topic can list it, in one row at that topic's end, by its full name.
  - A report opens with what it comes to in a sentence, then the buttons beside it, then the table.
  - The front page points at a few things to look at, one from each category at most, so one bad table can't fill it.
- **Settings pages** (`web/settings_pages.py`, `settings.css`): *Settings* opens one list of every page, each with the
  question it answers and who a change there reaches. Add a page to `SETTINGS` once: the list, the links beside each
  page and the jump box all read it.
  - Under its title a page says who a change reaches (`scope_here()`, or `scope()` for one client or group). It then
    shows how things stand now, before the form.
  - A long form carries `data-changes` (`changes.js`): once something is edited, its own Save stays in view with a
    count and *Undo changes*. A short form keeps its ordinary button.
  - A preview changes nothing and uses the made-up client Northwind Traders. A test that reaches somebody says whom, in
    a `sends()` line above its button.
  - A change to who sees what, or one that deletes history, asks first (`confirm_change`): before and after, who it
    touches and a way back to the field. Colours and wording don't ask.
  - What can't be undone sits last, apart from the routine settings.
- **The answer** (`.callout.lead-answer`): the sentence a page leads with (Today, Costs by client, Coming up) is at
  `--fs-md` and 600, with one icon in the tone of the worst thing it counts and a line of detail under it in
  `--muted`. It sits on the page itself, never boxed or tinted. The figures under it carry the numbers, so it doesn't repeat them in
  colour. Tinted notices (`.callout`, `.warn`, `.bad`) are for things that stop
  work, such as a worker that isn't running.
- **Headline figures** (`.tiles`): a row on the page itself, split by thin lines, with no box: they are read,
  not worked in. The first lines up with the page's edge. Each has a label, the figure at `--fs-figure` and a
  short note or the change since last time. Put the figure that
  answers the page's question first; it is not set larger. Figures are in the text colour; one that needs
  someone has a dot in its status colour before its label (`tone-bad`, `tone-warn`). A unit after a figure
  ("+2.5 points") is smaller and quieter, and words in a figure's place ("Not enough history") are set as
  text (`_figure.html`). On a phone the figures are 24px in both layouts, and an odd number of them
  gives the first the whole line. Inside a card, a few figures (`.mini-stats`) are one row split by lines, never
  boxes in a box.
- **Cards** (`.card`): a white box with a border and a 15px title. A card that holds a table is `.flush`:
  its title row, toolbar (search, filter, columns, copy, download) and table run edge to edge.
- **Tables**: headings small, grey and sentence case on the card itself, with a
  `--border-strong` line under them and no line above; compact rows; tabular figures; the row under the pointer tints. A
  sortable heading shows its arrow only when its column is sorted, or under the pointer or the keyboard. A
  flagged row carries its severity tag beside its first value. A figure that opens its rows looks like the
  figures around it until the pointer is on it. The row the keyboard is on (`j` and `k`) is tinted
  `--accent-soft` and edged in `--accent`.
- **What a row opens** (`reports/rows.py`): what the row is about. A row about a person or thing opens its
  page, any other its details in a panel, and a row with nothing more to say opens nothing and doesn't tint under
  the pointer. Its first value is the link, so it's there for the keyboard and without a script; a name elsewhere
  in the row keeps its own link. Never send someone to a person's page when they selected something that
  happened to that person. A key figure and a line under *Needs attention* go to the part of the page they
  count.
- **A page about one person or device** (`_glance.html`): the answer in a sentence and the facts behind it, then what's
  wrong beside what they use and what changed lately. All of that has to fit a phone's first screen as far as the
  first problem, so nothing goes above it without something leaving. The rest is one card of folded parts (`.folds`), each
  line saying what's inside. A part that was read and is empty goes in the last line; one that couldn't be read never does.
  Each problem is said once, on the line of whatever says it best.
- **A page about one mailbox, group or site** follows the same pattern and shares `object_page.html` with a device's. Its
  first sentence says what people ring about: how full it is, who owns it, who outside can open it.
- **Lists of what happened** (Today's ledger): one line per thing, its time in a narrow column on the left,
  shown once for a run of lines at the same time, so the column reads as a timeline rather than repeating.
- **A page with nothing to show** leaves out its figures and filters, and says what to do in its empty
  state. Rows of zeros and a filter over nothing don't help anyone start.
- **Tabs** (`.tabs`, and the settings tabs): the current tab is underlined in `--accent` and set at 600; a
  count sits in a small grey pill. A second row (`.tab-pages`), and the links to a
  report's tables (`.jump`), are plain links, the current one tinted.
- **Severity**: one shape everywhere, a small tag in the level's soft colour holding a square key and its
  word (Critical, High, Medium, Low) in the level's text colour. Counts by severity (`.sev`) are squares in
  the same soft colour with a hairline edge, holding the number in the level's text colour, in a fixed order:
  critical, high, medium, low; their key (`.sw`) uses the level's fill. Status words in the same shape
  (Failed, Due today, Fixed) take the status colours.
- **Small charts**: only where a shape says more than the figure alone. A headline figure with 90 days of
  history carries a sparkline beside it (a muted line, the latest point in the accent; never coloured good
  or bad). How a client's findings split by severity is one thin bar in the levels' fill colours, with
  the counts in words under it (`sev_split()`). Staff open a sparkline into a graph under the figures (`_graph.html`,
  `charts.history`): from zero, at most two lines, each named at its end and not in a key, with a ring on each day the
  rows behind it changed. A stretch nothing was read in is dotted, and a day without data is a dash, never an empty bar.
  Every day that can be selected is also a link in the list under the graph. No pies, no gauges, nothing drawn for decoration.
  A Conditional Access policy's last 12 months is a strip 8px high (`svg.in-place`, `reports/story.py`): on is the series
  colour, report-only the same at 35%, off is empty and a day not read is grey. The same is always in words under it.
- **Grades**: a bold letter in a tinted square in the colour of what holds it there (A and B green, C
  medium, D high, E critical); a client without one gets a dashed square.
- **Pills and tags**: each has one job and one look. Counts are plain tabular figures beside their label;
  states (Paused, Archived) are soft tags; New and Fixed are change tags; downloads (PDF, XLSX) are one
  joined control (`downloads()`), not pills, and on a phone one *Download* menu that says what each format holds. Tags have
  small corners (`--radius-xs`).
- **Buttons**: one primary action per area in `--accent`; the rest are outlined. Danger actions say so in
  `--bad` and ask before they act.
- **Icons**: one set, drawn on a 24px grid with round ends, in `_macros.html` (`icon()`). They sit beside a
  word, never alone without a label or a tooltip. A chevron opens something here, an arrow goes to another page,
  and `external` marks a link that leaves Office Sentry.
- **A report's heading**: the report's name is the page's title, under a small line saying where it sits
  (Clients / Sign-in and MFA). Below it, one line in `--text-2` says whose data it is, from which date and
  how the rows are ordered; say "worst first" only where that is the order. *Change report* opens the menu
  of reports, so the name is still on the page with the menu closed. A client's reports with nothing to show are one
  closed line at the end of it (`.set-aside`); one that couldn't be read keeps its place, marked. On one client's report the client is a
  line above the tabs with its switcher (`tenant_header(slim=true)`), so the page has one large title. The
  date and the actions sit to the right of the name; on a phone they go under it, and what is used less often
  (*Favourite*, the comparison, the monthly review) is behind *More*.
- **A table wider than its card** (`wide.js`): the first column stays put, and a line above the table says how
  many columns are out of sight and on which side, with a button each way, so nobody has to find the scrollbar
  under the last row. On a phone a row is a card: one with six or more fields shows four and *More details*.
  Empty fields are left out there. A search still finds what a card has folded away.
- **Compare and inspect**: Clients, connection health, Today and every report across clients share one
  arrangement. From 1280px a short comparison sits beside the selected item in the same card, split by a line,
  and one item is always selected. Narrower than that, with a long list, or where the panel would leave the
  table too little room for its rows, nothing is open until someone picks a row; its details then open
  directly under it, and picking it again closes them. The selected row has an edge, the word *Selected*, a
  pressed button and a tint, so it never depends on colour, and forced colours keep the edge. The side panel
  pins only when it fits in the viewport. Selection is interface state and clears when a filter hides the row.
  - The details say what to do next and don't repeat the row's figures: the first rows to look at, links to the
    rows behind each gap, then one primary button. A client without data gets the reason, when it was last
    collected and where to put it right, and no action that needs data.
  - A figure is shown once. A detail report's comparison has every column, sorts, and links to the rows, so
    it has no second table; the Clients page keeps *Full comparison* for the columns the first one leaves out.
  - One client has nothing to be compared with: its figures lead as headline figures, then what to do next.
  - *Download* is the whole comparison; *Review PDF* and *Open findings* belong to the named client.
- **Tables that become cards** (`table.cards` in a `fit-` box): a comparison turns into a card per row when its
  own box is too narrow to keep each heading's words whole, wherever that falls, rather than at one window
  width. A heading breaks between words, never inside one.
  Compact's text is smaller, so its tables need less room (`layouts.css`), and the widest scroll sideways under
  the line that counts the columns out of sight: a window half a screen wide still has a row for each client. On a
  comparison's card come the name, the
  first two figures and *Inspect*; *All figures* opens the rest.
- **Charts on a phone** are drawn at the same shape and shrink to fit, so their words are set larger there
  (`shared.css`): they come out at about 11px on the screen, and the last value sits over the line's
  end. The day picker under a line takes the arrow keys, Home and End.
- **Colours a person's own settings replace** (forced colours): what only a tint marks, such as the current page or
  choice, gets an outline, and severity squares and dots keep their own colours.
- **Motion**: short and only to explain a change. Hover takes 120ms, a menu 160ms, changing the
  chosen client 120ms, and nothing takes over 200ms or moves under the pointer. With reduced motion there is none: busy
  marks stand still and say so in words.
- **The mark**: a flat-topped shield in solid white with its tick cut out, on a teal tile with rounded
  corners (`--logo-from`, `--logo-to`, `--logo-text`; one flat colour, no gradient). It sits in the menu, the
  browser tab (`v2/officesentry/web/static/favicon.svg`, also the sign-in page's logo when the MSP has none)
  and the website (`website/assets/`: `favicon.svg`, `favicon.ico`, `apple-touch-icon.png` and the link
  preview `social-card.png`). Change them together. An MSP's own logo replaces it in the portal, never on the
  website; it sits straight on the white menu, and on a white plate on a dark one (dark mode, or a colour theme with a
  dark menu), since most logos are drawn for white.

## Checking a change

- `/styleguide` and `/styleguide/report` (and its PDF) in light and dark.
- `pytest tests/test_styleguide.py tests/test_ux_fixes.py` (tokens and contrast), from `v2/`.
- The browser tests and layout checks (`v2/tests/browser/README.md`, `v2/tests/layout/README.md`) on any
  pull request that touches templates or CSS; add the `refresh-baselines` label when a screenshot or an
  example PDF changes because you meant it to, and look at the new images.
