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

1. **The list first.** People open a page to pick something from it. What they pick from starts within about 300px of
   the top on a laptop and shares the first screen on a phone; headings, notes and chrome give way to it.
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
6. **Say it once.** Each fact is on a page once, and there's at most one sentence above a list. Longer help goes behind a
   link or in the docs.
7. **Readable everywhere.** Every text colour meets WCAG AA (4.5:1) on every surface it sits on, in both
   themes; no text is smaller than 12px.

## Rules for a page

- **A count is a filter.** A number above a list narrows the list to exactly those rows, or it isn't there. There is one
  row of filters, not tiles and then filters.
- **One line per row** on a laptop, two on a phone: the name, a sentence or its figures, then the number.
- **On a phone a row shows what's out of the ordinary.** `table.two-lines` leaves out cells marked `.usual` (a member, no
  forwarding, nothing shared). A value that's marked, or that couldn't be read, always stays. The row's page has the rest.
- **Danger goes first.** Nothing reassuring, optional or decorative sits above a danger, and setup that can wait is below
  the problems or in Settings.
- **What isn't rows goes under the list**: when the data is from, graphs, connection details. What stops the list being
  whole stays above it, as one `.unchecked` line each.
- **Actions sit in one place, in one order**: at the right of the page's title line, Email, Download, then the rest under a
  "…" button.
- **On a client's pages** the name, grade and tabs are one line. On a phone the bar names the client and its grade, and
  the tabs are one row that scrolls.
- **A Microsoft outage is one line** that opens, on Today, Helpdesk and a client's overview only.
- **Search is one press away** at every width.
- **Both layouts show the same things in the same places.** They differ in where the menu is, the size of the text and
  the height of a row. Never build a page twice.

## Where a rule goes

Compact and Modern load the same style files, in this order (`base.html`). There is never a second copy of a file for a
layout (`v2/tests/test_one_style_file.py` checks).

| File (`v2/officesentry/web/static/`) | What belongs in it |
|---|---|
| `tokens.css` | every colour, size and space, and the sizes the two layouts set differently |
| `themes.css` | the colour themes: the Accent and Sidebar tokens only |
| `app.css` | the basics (text, tables, forms, buttons, cards) and the parts most pages use |
| `shared.css` | parts added since, for staff and for the clients' own pages: report lists, rows to pick from, helpdesk |
| `menu.css` | the menu |
| `pages.css` | how a page is put together: a client's header, the bar above a list, a report's title line |
| `layouts.css` | staff only: the Clients comparison, the Appearance choices, tables that become cards |
| `graphs.css`, `settings.css`, `designer.css`, `setup-guide.css` | those pages |
| `report.css` | client reports, on the page and as PDFs, which load none of the others but `tokens.css` |

- **Look for the rule first.** Change the one that's there rather than add another further down that beats it.
- **A size that differs between the layouts is a token.** Modern's value goes under "The two layouts" in `tokens.css`,
  Compact's in the block below it, and one rule uses it. `/styleguide` lists them side by side.
- **A rule that differs names its layout**, `[data-design="compact"]` or `[data-design="modern"]`, right beside the
  rule it changes. In `app.css` put it in `:where()`, so it is as easy to override as the rule itself.
- **Most rules name no layout.** If a fix seems to need one, first ask whether both are wrong.
- **Say why in a comment.** They never reach the browser (`web/style_files.py`), so they cost nobody a slower page.
- The saved choice still says `previous` for Compact and `compare` for Modern, in accounts and browsers. Only
  `web/appearance.py` needs to know.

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

### What a report is printed on

A client report's PDF is a **Summary** or a **Detailed** one (`reports/styles.py`), and each is written for its reader.
Every report says what to put in them in a `Paper` (`reports/papers/<area>.py`): the headline, the story, what to suggest,
and the jobs. The figures come from the report itself, so both match the page.

- **Summary** is for a client's owner. Its headline says the finding, not the report's name ("Four computers aren't
  encrypted"). No jokes about people leaving or security. The story and *What we suggest* share a page when they fit.
  Magazine is the usual look; One number and Board paper are the others.
- **Detailed** is for whoever does the work: landscape, two columns, a job at a time, worst first. Pictures stay small,
  colour marks severity and headings, everything named links to it, and a job with a row or two gets a slim band. What's
  cut is counted, and the spreadsheet has it.
- No PDF ends on a page of only small print; `export.lay_out` tightens or loosens the pages until it doesn't.

Documents with one design (evidence, projects, renewals, checklists, consent packs) use `reports/_layout.html`.
`reports/stationery.py` holds the letter, the notices and the company details, and the shared parts draw them, so a report
template never does. The faces are for paper only: Newsreader for headlines, Plex Sans for text, Archivo for One number and
Plex Serif where a heading must be sturdier. All are bundled like the portal's own.

### Colour themes

Staff can pick a colour for their own screen on the My account page: Harbour (the default), Ink, bottle green, navy,
claret, graphite or plum (`web/appearance.py`, `static/themes.css`). Staff choose Compact
(menu at the side, smaller text, shorter rows) or Modern (menu at the top, larger text, more room) on the same Appearance card,
and how tall rows are: Tight, Standard (the layout's own) or Roomy. Every list and table takes its height from `--row-h`, so a
new one follows the choice by itself. Phones ignore it and keep rows a thumb can hit.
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

- **Source Sans 3** (`--font-ui` and `--font`) sets the staff portal and the report pages a client reads (PDFs have
  their own, above; emails use the reader's system font). Adobe's own files, unchanged, bundled beside the portal.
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
| `--fs-h2` | 20px | a section's title |
| `--fs-md` | 18px | lead answers and small headings |
| `--fs-lg` | 18px | a page's own title under tabs; client reports keep this size |
| `--fs-xl` | 24px | headline figures on phones |
| `--fs-h1-phone` | 24px | page titles on phones, in both layouts |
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
- Rows of a list, the Clients page and a report are `--row-h`: 36px in Modern and 32px in Compact, less or more where the
  person chose Tight or Roomy. Other tables are about 41px and 37px. Rows grow for what's in them.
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

- **The menu** (`base.html`, `menu.css`, `menu.js`): one list of places in one order, whatever the width or layout: search;
  Today, Planning, Clients and Reports; then Seats to bill and Email reports; then Settings; then what
  is theirs alone, with *Sign out* after a line.
  - Four places and *More* is the limit across the top, so the bar has room on a tablet held upright. A new page goes
    inside a place, not beside them.
  - A list of work belongs to Today when somebody has to act now, and to Planning when it's coming or goes to a client.
    Add its page to `PLACES` in `web/places.py` once, and the menu, the links between a place's pages and the shortcuts have it.
    What's looked at about once a month goes under *More*, in `base.html`.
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
- **Reports** (`web/all_reports.py`, `web/specific.py`, `_specific.html`, "Reports" in `pages.css` and "The report
  library" in `shared.css`): one page and one search. The main reports come first, always, and the detailed ones are
  behind them: a link under each group, and *In more detail* in a search. A detailed one is called that wherever it's
  beside a main one.
  - A group of detailed ones has a line for each page. What varies on one page is a row of buttons, so a long list
    of near-variations never shows.
  - A button has its number after it. It's orange only when some of its rows need somebody, and *Couldn't be read*
    or *Not available* replaces a number that can't be told. Never show 0 for not known.
  - A report has one home. Another topic can list it, in one row at that topic's end, by its full name.
  - A report opens with what it comes to in a sentence, then the buttons beside it, then the table.
  - *Worth a look* points at a few things, one from each category at most, so one bad table can't fill it.
  - The number of reports is the main ones. Never add the detailed ones to it.
- **Settings pages** (`web/settings_pages.py`, `settings_now.py`, `settings.css`): *Settings* opens with what needs
  attention, then every subject with how it's set now. To add a page, put it in `SETTINGS`, in a subject in `SUBJECTS`,
  and how it's set in `NOW`. Name the things inside it in `OPTIONS`, so the box finds them by what they do. The front
  page, the links beside each page and the jump box all read these.
  - A page has one `h1`. Under it, `scope_here()` (or `scope()` for one client or group) says who a change reaches and how
    it's set now, then come the choices.
  - Everyday choices stay in view. Rare ones go in a fold (`_fold.html`) whose line says what's inside or how it's set. A
    page stays under five phone screens before anything is opened.
  - Every settings form carries `data-changes` (`changes.js`): once something is edited, Save stays in view with a count
    and *Undo changes*, and leaving asks first.
  - A preview changes nothing and uses the made-up client Northwind Traders. A test that reaches somebody says whom, in
    a `sends()` line above its button.
  - A change to who sees what, or one that deletes history, asks first (`confirm_change`): before and after, who it
    touches and a way back to the field. Colours and wording don't ask.
  - What can't be undone sits last, apart from the routine settings.
- **The answer** (`.callout.lead-answer`, `.page-says`): the one sentence above a list, where the list doesn't say it by
  itself (Costs by client, Coming up, a client's overview, Today when nothing is new). `.lead-answer` is at `--fs-md` and
  600, with one icon in the tone of the worst thing it counts and a line of detail under it in `--muted`. It sits on the
  page itself, never boxed or tinted. Tinted notices (`.callout`, `.warn`, `.bad`) are for things that stop work, such as
  a worker that isn't running.
- **Rows to pick from** (`_list_row.html`): lists people pick from use `list_row`; one line on a laptop, name and figure
  over a sentence on a phone; orange only where somebody has to act. `row_head` is the line above one: its title, its
  count and one link.
- **A client's Reports tab** (`report_index.html`) lists every report as a row with what it says about that client. The menu
  of subjects beside it (a picker on a phone), *Needs somebody* and the search narrow the list in place. A row with nothing
  to say shows what the report is about, in italics. The figure is orange only when it is itself the problem and the
  report lists something serious. What repeats a report in the list (favourites, recently viewed) shows only when picked.
- **A client's header** (`tenant_header`): name, grade and tabs on one line, which stays in view. The name opens the list
  of clients, on the same page of each. When the data is from is under the name, and turns into a warning when it's old.
- **A client's overview** (`tenant.html`): a sentence, then *To fix*, worst first, beside the figures and what changed.
  A figure opens its report. The reports have their own tab.
- **The Clients page** (`clients_list.html`): a row per client with every figure in it, sorted by what needs somebody. The
  counts above it narrow it (`web/client_list.py`), and *Columns* hides what somebody doesn't read. A figure that opens
  something opens exactly the rows it counts.
- **Headline figures** (`.tiles`), for a page whose figures aren't in its list: one line of labels and numbers on the page
  itself, with a short note under each, and no box: they are read, not worked in. Put the figure that answers the page's
  question first; it is not set larger. Figures are in the text colour; one that needs someone has a dot in its status
  colour before its label (`tone-bad`, `tone-warn`). Words in a figure's place ("Not enough history") are set as text
  (`_figure.html`). Figures that count the rows of a list on the same page are its choices instead (below).
- **Choices** (`.strip` of `.pick-one`): which rows a list shows, in the list's own head beside its search, filters and
  download. *All* is first, then one for each figure that counts some of the rows, with how many. The one that's on is
  marked, and each is a link, so it can be sent to somebody. `list_choices` and `figure_choices` in `_summary.html` draw
  them. Tabs inside a page (`.subtabs`, `.jump-counts`) look the same. On a phone each is one line that moves sideways.
- **Tabs of a place** (`.places`: Today, My work, Old findings, What changed) are their pages' heading, with the open
  page's own controls at the end of the same line, or under it on a phone.
- **A long sentence in a row** (`.more.long`) is two lines until somebody opens it, so rows stay level.
- **Jobs** (`.jobs` of `.job`): a list where each row is something to do. The line is its severity, the problem in a
  sentence, who has it and how many. Opened, it says what to do, where in Microsoft, then the people or devices, with a
  link to the whole list. Used by a client's Findings, Checks and Recommended projects.
- **An account that may be stolen** (`.callout.stolen`) is the one tinted notice that may hold steps, above everything
  else on the person's page. It shows only when the signs say so (`reports/profile/stolen.py`).
- **What happened at a client** (`_changes_bar.html`): What changed, Day by day and Sign-in and admin logs share one menu
  of dates and one strip of choices, and a choice keeps the dates.
- **A table's tools** (columns, graph, notes, copy, CSV) beside a strip of choices are icons up to 1500px wide, each
  named in its tooltip and to a screen reader.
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
- **A row's details** (`_row.html`) answer in this order: what the row says, what it means or what to do, the sign-ins it counts,
  the report's other rows about the same thing, then the top of the page of who or what it's about. Each is short and says how
  many more there are. What only the team gets is added in `web/row_extras.py`, where each part takes the access its own page
  does. A part with nothing to say isn't there. The buttons are the same everywhere: the page in Office Sentry, *Copy for a
  ticket*, then Microsoft's.
- **A page about one person or device** (`_glance.html`): the answer in a sentence and the facts behind it, then what's
  wrong beside what they use and what changed lately. All of that has to fit a phone's first screen as far as the
  first problem, so nothing goes above it without something leaving. The rest is one card of folded parts (`.folds`), each
  line saying what's inside. A part that was read and is empty goes in the last line; one that couldn't be read never does.
  Each problem is said once, on the line of whatever says it best.
- **A page about one mailbox, group or site** follows the same pattern and shares `object_page.html` with a device's. Its
  first sentence says what people ring about: how full it is, who owns it, who outside can open it.
- **Today's list**: one card, a part for each reason to look (needs review, due, waiting for data), and one line per
  thing: its severity, the client, what happened, when, *Seen* and "…" for handing it on or snoozing it. The sentence
  is the link, over the whole line. What's known besides is cut short on the line and whole in its menu. My work and the
  ledger email keep the time on the left.
- **A page with nothing to show** leaves out its figures and filters, and says what to do in its empty
  state. Rows of zeros and a filter over nothing don't help anyone start.
- **Tabs** (`.tabs`, and the settings tabs): the current tab is underlined in `--accent` and set at 600; a
  count sits in a small grey pill. A second row (`.tab-pages`) is plain links, the current one tinted. Where a place's
  pages are the page's heading (`.page-bar`, Today), they're drawn as tabs with the page's controls at their end.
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
  states (Paused, Archived) are soft tags; New and Fixed are change tags. Tags have small corners (`--radius-xs`).
- **Downloads** (`downloads()`) are one *Download* menu at every width, which says what each format holds. A page with one
  format has a button that names it.
- **Buttons**: one primary action per area in `--accent`; the rest are outlined. Danger actions say so in
  `--bad` and ask before they act.
- **Icons**: one set, drawn on a 24px grid with round ends, in `_macros.html` (`icon()`). They sit beside a
  word, never alone without a label or a tooltip. A chevron opens something here, an arrow goes to another page,
  and `external` marks a link that leaves Office Sentry.
- **A report** (`data_report.html`): its name is the page's title and opens the menu of reports. Beside it are its actions,
  and under it one line says whose data it is and from when. Then one row (`web/report_strip.py`): a choice for each of its
  tables with how many rows each has. One table shows at a time, under its own search, filters and columns. The graph and
  the notes under rows are buttons there, off until somebody wants them and then kept that way in that browser. A client's
  own people see both from the start. What each figure counts is at the foot. Without a script every table shows.
  A client's reports with nothing to show are one closed line at the end of the menu (`.set-aside`); one that couldn't be
  read keeps its place, marked.
- **A table wider than its card** (`wide.js`): the first column stays put, and a line above the table says how
  many columns are out of sight and on which side, with a button each way, so nobody has to find the scrollbar
  under the last row. On a phone a row is a card: one with six or more fields shows four and *More details*.
  Empty fields are left out there. A search still finds what a card has folded away.
- **Compare and inspect**: connection health and every report across clients share one arrangement. From 1280px a short comparison sits beside the selected item in the same card, split by a line,
  and one item is always selected. Narrower than that, with a long list, or where the panel would leave the
  table too little room for its rows, nothing is open until someone picks a row; its details then open
  directly under it, and picking it again closes them. The selected row has an edge, the word *Selected*, a
  pressed button and a tint, so it never depends on colour, and forced colours keep the edge. The side panel
  pins only when it fits in the viewport. Selection is interface state and clears when a filter hides the row.
  - The details say what to do next and don't repeat the row's figures: the first rows to look at, links to the
    rows behind each gap, then one primary button. A client without data gets the reason, when it was last
    collected and where to put it right, and no action that needs data.
  - A figure is shown once. A detail report's comparison has every column, sorts, and links to the rows, so
    it has no second table.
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
