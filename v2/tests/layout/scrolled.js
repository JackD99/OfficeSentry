// What a table's fixed columns and headings do once it has scrolled sideways, and how date boxes are drawn: run in the
// page by test_tablets.py. Returns problems shaped like audit.js's. Each table is moved along and put back.
//
//   stray-edge      a cell that doesn't stay put draws an edge or shadow hung on some other box, over the text
//   lost-heading    a group's heading slides out of sight with the columns
//   ragged-columns  the cells of a fixed column don't line up under one another
//   no-room         the fixed columns take most of the box, so little is left to scroll
//   date-box        a date or time box keeps the look Safari on an iPad resizes, so it runs over its neighbours
//   broken-title    a page's title is squeezed until its words break in the middle
() => {
  const problems = [];
  const clean = (t) => (t || "").replace(/\s+/g, " ").trim().slice(0, 50);
  const say = (kind, el, text, box) => {
    if (problems.some((p) => p.kind === kind && p.where === box)) return;
    el.dataset.layoutProblem = kind;
    problems.push({ kind, text, where: box, top: Math.round(el.getBoundingClientRect().top + scrollY), count: 1 });
  };
  const drawn = (el) => el.getClientRects().length > 0;
  const unseen = (el) => el && (el.getBoundingClientRect().width < 4 || (el.parentElement && el.parentElement.tagName !== "MAIN" && unseen(el.parentElement)));

  for (const box of document.querySelectorAll(".table-scroll")) {
    if (!drawn(box) || box.scrollWidth <= box.clientWidth + 2 || getComputedStyle(box).overflowX === "visible") continue;
    const table = box.querySelector("table");
    const name = `table ${table && table.id ? "#" + table.id : clean(table && table.textContent)}`;
    const before = box.scrollLeft;
    box.scrollLeft = Math.min(120, box.scrollWidth - box.clientWidth);
    box.dispatchEvent(new Event("scroll")); // tables.js marks the box; the browser's own event comes a frame later
    const frame = box.getBoundingClientRect();
    const cells = [...box.querySelectorAll("tr > *")].filter(drawn);
    for (const cell of cells) {
      for (const part of ["::before", "::after"]) {
        const s = getComputedStyle(cell, part);
        if (s.content === "none" || s.content === "normal" || s.position !== "absolute") continue;
        if (getComputedStyle(cell).position === "static") say("stray-edge", cell, `"${clean(cell.textContent)}" isn't positioned but draws an edge`, name);
      }
    }
    for (const head of box.querySelectorAll("tr.group-head > th")) {
      const text = head.querySelector(".group-label") || head;
      if (!drawn(text)) continue;
      const range = document.createRange();
      range.selectNodeContents(text);
      const r = range.getBoundingClientRect();
      if (r.left < frame.left - 1 || r.right > frame.right + 1) say("lost-heading", head, `The heading "${clean(text.textContent)}" isn't all in view`, name);
    }
    const fixed = new Map(); // where each fixed cell's column starts, by its place in the row
    let taken = 0;
    for (const cell of cells) {
      const s = getComputedStyle(cell);
      if (s.position !== "sticky" || s.left === "auto" || cell.colSpan > 1) continue;
      const r = cell.getBoundingClientRect();
      taken = Math.max(taken, r.right - frame.left);
      if (!fixed.has(cell.cellIndex)) fixed.set(cell.cellIndex, r.left);
      else if (Math.abs(fixed.get(cell.cellIndex) - r.left) > 1) say("ragged-columns", cell, `"${clean(cell.textContent)}" isn't under its heading`, name);
    }
    if (taken > frame.width / 2) say("no-room", box, `The fixed columns take ${Math.round(taken)}px of ${Math.round(frame.width)}px`, name);
    box.scrollLeft = before;
    box.dispatchEvent(new Event("scroll"));
  }

  for (const input of document.querySelectorAll("input:is([type=date], [type=time], [type=month], [type=week], [type=datetime-local])")) {
    if (getComputedStyle(input).appearance !== "none") say("date-box", input, "A date box Safari on an iPad draws its own size", input.name);
  }

  for (const title of document.querySelectorAll("main h1")) {
    if (!drawn(title) || unseen(title)) continue; // some are there for screen readers only
    const range = document.createRange();
    range.selectNodeContents(title);
    let lines = 0;
    let foot = -Infinity;
    for (const r of [...range.getClientRects()].filter((r) => r.width > 1).sort((a, b) => a.top - b.top)) {
      if (r.top >= foot - 4) lines += 1; // an icon or a small count in the title is on its line, not under it
      foot = Math.max(foot, r.bottom);
    }
    if (lines > Math.max(1, clean(title.textContent).split(/[\s-]/).length)) say("broken-title", title, `"${clean(title.textContent)}" is squeezed onto ${lines} lines`, "h1");
  }
  return problems;
}
