"use strict";

// The page only edits the stack and draws results. All stack math is done by
// the Python engine behind /api/analyze.

const $ = (id) => document.getElementById(id);

let stack = null;     // what is on screen, as typed
let original = null;  // copy of the stack as loaded
let before = null;    // results for the loaded stack
let now = null;       // results for the current stack
let order = [];       // row order: contributor indexes, ranked on load
let sequence = 0;
let timer = 0;

const copy = (x) => JSON.parse(JSON.stringify(x));
const fix = (v, d = 3) => (v === null || v === undefined ? "n/a" : v.toFixed(d));
const whole = (v) => (v === null || v === undefined ? "n/a" : Math.round(v).toLocaleString("en-US"));

async function post(url, body) {
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The program is not running. Start it again, then reload this page.");
  }
  if (!response.ok) {
    const info = await response.json().catch(() => ({}));
    throw new Error(typeof info.detail === "string" ? info.detail : `Request failed (${response.status})`);
  }
  return response;
}

function showError(message) {
  $("error").textContent = message || "";
  $("error").hidden = !message;
}

// ---------- loading ----------

async function load(next) {
  const result = await (await post("/api/analyze", next)).json();
  sequence++;
  clearTimeout(timer);
  stack = next;
  original = copy(next);
  before = now = result;
  rank();
  fillForm();
  showError("");
  $("results").classList.remove("stale");
  render();
}

function rank() {
  const share = Object.fromEntries(now.contributions.map((c) => [c.name, c.variance_percent]));
  order = stack.contributors
    .map((_, i) => i)
    .sort((a, b) => (share[stack.contributors[b].name] ?? -1) - (share[stack.contributors[a].name] ?? -1));
}

async function loadExample() {
  try {
    const response = await fetch("/api/example");
    if (!response.ok) throw new Error("The example could not be loaded.");
    await load(await response.json());
  } catch (e) {
    showError(e.message);
  }
}

$("example").addEventListener("click", loadExample);
$("open").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", async () => {
  const file = $("file").files[0];
  if (!file) return;
  try {
    const response = await post("/api/parse", { filename: file.name, text: await file.text() });
    await load(await response.json());
  } catch (e) {
    showError(`Could not open ${file.name}: ${e.message}`);
  }
  $("file").value = "";
});

$("save").addEventListener("click", async () => {
  try {
    const text = await (await post("/api/export", stack)).text();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "application/yaml" }));
    link.download = `${stack.name.replace(/[^\w-]+/g, "_").slice(0, 60) || "stack"}.yaml`;
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (e) {
    showError(`Could not save: ${e.message}`);
  }
});

// ---------- editing ----------

function changed() {
  const dirty = JSON.stringify(stack) !== JSON.stringify(original);
  $("changed").hidden = !dirty;
  $("revert").disabled = !dirty;
  $("results").classList.add("stale");
  clearTimeout(timer);
  timer = setTimeout(update, 250);
}

async function update() {
  const mine = ++sequence;
  try {
    const result = await (await post("/api/analyze", stack)).json();
    if (mine !== sequence) return;
    now = result;
    showError("");
    $("results").classList.remove("stale");
    render();
  } catch (e) {
    if (mine !== sequence) return;
    showError(`Results are from before your last edit: ${e.message}`);
  }
}

$("name").addEventListener("input", (e) => { stack.name = e.target.value; changed(); });
$("units").addEventListener("input", (e) => { stack.units = e.target.value; changed(); });
for (const side of ["lower", "upper"]) {
  $(side).addEventListener("input", (e) => {
    stack.spec[side] = e.target.value === "" ? null : Number(e.target.value);
    changed();
  });
}

$("measured").addEventListener("input", (e) => {
  const words = e.target.value.split(/[\s,;]+/).filter(Boolean);
  const bad = words.find((w) => !Number.isFinite(Number(w)));
  if (bad !== undefined) {
    clearTimeout(timer);
    sequence++;
    $("results").classList.add("stale");
    showError(`Measured parts: "${bad}" is not a number.`);
    return;
  }
  stack.measured = words.map(Number);
  changed();
});

$("add").addEventListener("click", () => {
  let n = stack.contributors.length + 1;
  while (stack.contributors.some((c) => c.name === `Contributor ${n}`)) n++;
  stack.contributors.push({
    name: `Contributor ${n}`, nominal: 0, tol_plus: 0.1, tol_minus: 0.1,
    sensitivity: 1, distribution: "normal", sigma_level: 3, note: "",
  });
  order.push(stack.contributors.length - 1);
  buildRows();
  changed();
  $("rows").lastElementChild.querySelector("input").select();
});

$("rank").addEventListener("click", () => { rank(); buildRows(); renderShares(); });

$("revert").addEventListener("click", () => {
  stack = copy(original);
  now = before;
  sequence++;
  clearTimeout(timer);
  rank();
  fillForm();
  showError("");
  $("results").classList.remove("stale");
  render();
});

function fillForm() {
  $("name").value = stack.name;
  $("units").value = stack.units;
  $("lower").value = stack.spec.lower ?? "";
  $("upper").value = stack.spec.upper ?? "";
  $("datakind").textContent = stack.synthetic ? "Synthetic" : "From file";
  $("description").textContent = stack.description;
  $("measured").value = stack.measured.join(", ");
  $("changed").hidden = true;
  $("revert").disabled = true;
  buildRows();
}

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

function buildRows() {
  $("rows").replaceChildren(...order.map((index) => {
    const c = stack.contributors[index];
    const row = el("tr", { "data-index": index });

    const input = (field, type, label) => {
      const box = el("input", { type, "aria-label": label });
      if (type === "number") box.step = "any";
      box.value = c[field];
      box.addEventListener("input", () => {
        // An empty number box is sent as "", so the engine can say what is missing.
        c[field] = type === "number" && box.value !== "" ? Number(box.value) : box.value;
        changed();
      });
      return box;
    };

    const select = el("select", { "aria-label": "Distribution" },
      el("option", { value: "normal" }, "Normal"),
      el("option", { value: "uniform" }, "Uniform"));
    select.value = c.distribution;
    select.addEventListener("change", () => { c.distribution = select.value; changed(); });

    const remove = el("button", { type: "button", "aria-label": `Remove ${c.name}`, title: "Remove" }, "✕");
    remove.disabled = stack.contributors.length === 1;
    remove.addEventListener("click", () => {
      stack.contributors.splice(index, 1);
      order = order.filter((i) => i !== index).map((i) => (i > index ? i - 1 : i));
      buildRows();
      changed();
    });

    row.append(
      el("td", {}, input("name", "text", "Contributor name")),
      el("td", { class: "num" }, input("nominal", "number", "Nominal")),
      el("td", { class: "num" }, input("tol_plus", "number", "Plus tolerance")),
      el("td", { class: "num" }, input("tol_minus", "number", "Minus tolerance")),
      el("td", { class: "num" }, input("sensitivity", "number", "Sensitivity")),
      el("td", { class: "dist" }, select),
      el("td", { class: "num" }, input("sigma_level", "number", "Sigma level")),
      el("td", { class: "share" },
        el("div", { class: "meter" },
          el("div", { class: "track" }, el("div", { class: "fill" })),
          el("span"))),
      el("td", {}, remove),
    );
    return row;
  }));
  renderShares();
}

// ---------- results ----------

const MARKS = {
  good: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm-1.2 14.4-4-4 1.7-1.7 2.3 2.3 4.7-4.7 1.7 1.7Z",
  warning: "M12 2 1 21h22Zm-1.2 7h2.4v6h-2.4Zm0 7.4h2.4v2.3h-2.4Z",
  critical: "M7.9 2h8.2L22 7.9v8.2L16.1 22H7.9L2 16.1V7.9Zm2.9 4.5v7h2.4v-7Zm0 8.6v2.4h2.4v-2.4Z",
  none: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20ZM7 10.8h10v2.4H7Z",
};

function render() {
  $("call").dataset.level = now.verdict.level;
  $("mark").setAttribute("d", MARKS[now.verdict.level]);
  $("headline").textContent = now.verdict.headline;
  $("detail").textContent = now.verdict.detail;
  $("findings").replaceChildren(...now.findings.map((t) => el("li", {}, t)));
  renderFigures();
  renderShares();
  renderMethods();
  renderMeasured();
  drawChart();
}

function renderFigures() {
  const figures = [
    ["Predicted Cpk", (r) => fix(r.rss.cpk, 2)],
    ["Out of spec, ppm", (r) => whole(r.monte_carlo.ppm_out_of_spec)],
    [`Worst case, ${now.units}`, (r) => `${fix(r.worst_case.minimum, 2)} to ${fix(r.worst_case.maximum, 2)}`],
    [`Measured mean shift, ${now.units}`, (r) => {
      if (!r.measured) return "n/a";
      return (r.measured.mean_shift > 0 ? "+" : "") + fix(r.measured.mean_shift);
    }],
  ];
  $("figures").replaceChildren(...figures.map(([label, value]) => {
    const block = el("div", {}, el("dt", {}, label), el("dd", {}, value(now)));
    if (value(now) !== value(before)) block.append(el("dd", { class: "was" }, `was ${value(before)}`));
    return block;
  }));
}

function renderShares() {
  const share = Object.fromEntries(now.contributions.map((c) => [c.name, c.variance_percent]));
  const largest = Math.max(1, ...Object.values(share));
  for (const row of $("rows").children) {
    const value = share[stack.contributors[row.dataset.index].name];
    row.querySelector(".fill").style.width = value === undefined ? "0" : `${(100 * value) / largest}%`;
    row.querySelector(".meter span").textContent = value === undefined ? "" : `${value.toFixed(1)}%`;
  }
}

function renderMethods() {
  const { worst_case: wc, rss, monte_carlo: mc } = now;
  const lines = [
    ["", "Worst case", "RSS, ±3 sigma", "Monte Carlo"],
    ["Low", fix(wc.minimum), fix(rss.minimum), fix(mc.p0_135)],
    ["Centre", fix(wc.nominal), fix(rss.mean), fix(mc.mean)],
    ["High", fix(wc.maximum), fix(rss.maximum), fix(mc.p99_865)],
    ["Sigma", "", fix(rss.sigma, 4), fix(mc.sigma, 4)],
    ["Cp", "", fix(rss.cp, 2), ""],
    ["Cpk", "", fix(rss.cpk, 2), ""],
    ["Out of spec, ppm", "", "", whole(mc.ppm_out_of_spec)],
  ];
  $("methods").replaceChildren(...lines.map((cells, i) =>
    el("tr", {}, ...cells.map((text, j) => el(i === 0 || j === 0 ? "th" : "td", {}, text)))));
}

function renderMeasured() {
  const m = now.measured;
  if (!m) {
    $("measured-summary").textContent = "No measured parts yet. Add readings to compare build data with the prediction.";
    return;
  }
  const parts = [`${m.count} parts`, `mean ${fix(m.measured_mean)} ${now.units}`];
  if (m.measured_sigma !== null) parts.push(`sigma ${fix(m.measured_sigma, 4)}`);
  if (m.measured_cpk !== null) parts.push(`measured Cpk ${fix(m.measured_cpk, 2)}`);
  if (m.out_of_spec !== null) parts.push(`${m.out_of_spec} outside spec`);
  $("measured-summary").textContent = parts.join(", ") + ".";
}

// ---------- chart ----------

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

function tooltip(node, text) {
  const tip = $("tip");
  const place = (x, y) => {
    tip.textContent = text;
    tip.hidden = false;
    tip.style.left = `${Math.min(x + 14, innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${Math.max(8, y - tip.offsetHeight - 10)}px`;
  };
  node.addEventListener("pointermove", (e) => place(e.clientX, e.clientY));
  node.addEventListener("pointerleave", () => { tip.hidden = true; });
  node.addEventListener("focus", () => {
    const box = node.getBoundingClientRect();
    place(box.left + box.width / 2, box.top);
  });
  node.addEventListener("blur", () => { tip.hidden = true; });
}

function ticks(low, high, count) {
  const rough = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough);
  const digits = Math.max(0, -Math.floor(Math.log10(step) + 1e-9)) + (step / power === 2.5 ? 1 : 0);
  const out = [];
  for (let i = Math.ceil(low / step); i * step <= high; i++) out.push([i * step, (i * step).toFixed(digits)]);
  return out;
}

function drawChart() {
  const host = $("chart");
  const width = Math.max(720, host.clientWidth);
  const { worst_case: wc, rss, monte_carlo: mc, histogram, measured, units } = now;
  const { lower_spec: lsl, upper_spec: usl } = wc.spec;
  const edited = now !== before && JSON.stringify(before.histogram) !== JSON.stringify(histogram);
  $("legend-was").hidden = !edited;
  $("legend-outside").hidden = $("legend-zone").hidden = lsl === null && usl === null;
  $("legend-part").hidden = !measured;

  const values = [wc.minimum, wc.maximum, histogram.edges[0], histogram.edges.at(-1), lsl, usl,
    ...(measured ? measured.values : []),
    ...(edited ? [before.histogram.edges[0], before.histogram.edges.at(-1)] : [])]
    .filter((v) => v !== null);
  let low = Math.min(...values);
  let high = Math.max(...values);
  const pad = (high - low) * 0.02 || 0.5;
  low -= pad;
  high += pad;

  const left = 130;
  const x0 = left + 56;
  const x1 = width - 62;
  const x = (v) => x0 + ((v - low) / (high - low)) * (x1 - x0);

  const top = 26;
  const base = top + 170;
  const rows = [
    ["Worst case", wc.minimum, wc.nominal, wc.maximum],
    ["RSS, ±3 sigma", rss.minimum, rss.mean, rss.maximum],
    ["Monte Carlo, 99.73%", mc.p0_135, mc.mean, mc.p99_865],
  ];
  const rowTop = base + 14;
  const rowHeight = 34;
  const measuredTop = rowTop + rows.length * rowHeight;
  const bottom = measuredTop + (measured ? 92 : 8);
  const height = bottom + 40;

  const root = svg("svg", {
    viewBox: `0 0 ${width} ${height}`, height, role: "group",
    "aria-label": "Predicted distribution, stack ranges and measured parts against the spec limits. The same figures are in the Numbers by method table.",
  });
  const add = (...nodes) => root.append(...nodes);
  const line = (ax, ay, bx, by, stroke, w = 1, extra = {}) =>
    svg("line", { x1: ax, y1: ay, x2: bx, y2: by, stroke, "stroke-width": w, ...extra });
  const text = (tx, ty, content, extra = {}) => svg("text", { x: tx, y: ty, ...extra }, content);

  // spec zone, grid, spec limits
  const zoneLeft = lsl === null ? x(low) : x(lsl);
  const zoneRight = usl === null ? x(high) : x(usl);
  if (lsl !== null || usl !== null) {
    add(svg("rect", { x: zoneLeft, y: top, width: Math.max(0, zoneRight - zoneLeft), height: bottom - top, fill: "var(--zone)" }));
  }
  for (const [value, label] of ticks(low, high, 10)) {
    add(line(x(value), top, x(value), bottom, "var(--grid)"),
      text(x(value), bottom + 18, label, { "text-anchor": "middle", class: "muted" }));
  }
  add(text(x1 + 30, bottom + 18, units, { class: "muted" }));

  // predicted histogram, red where it falls outside spec
  const tallest = Math.max(...histogram.counts, ...(edited ? before.histogram.counts : []));
  const barY = (count) => base - (count / tallest) * (base - top - 14);
  const clip = svg("clipPath", { id: "inside-spec" },
    svg("rect", { x: zoneLeft, y: 0, width: Math.max(0, zoneRight - zoneLeft), height }));
  add(svg("defs", {}, clip));
  const hasSpec = lsl !== null || usl !== null;
  const bars = (fill) => histogram.counts.map((count, i) => {
    const a = x(histogram.edges[i]);
    const b = x(histogram.edges[i + 1]);
    return svg("rect", { x: a, y: barY(count), width: Math.max(0.5, b - a - 1), height: base - barY(count), fill });
  });
  if (hasSpec) {
    add(...bars("var(--critical)"), svg("g", { "clip-path": "url(#inside-spec)" }, ...bars("var(--predicted)")));
  } else {
    add(...bars("var(--predicted)"));
  }

  if (edited) {
    const h = before.histogram;
    let path = `M${x(h.edges[0])} ${base}`;
    h.counts.forEach((count, i) => { path += ` V${barY(count)} H${x(h.edges[i + 1])}`; });
    add(svg("path", { d: path + ` V${base}`, fill: "none", stroke: "var(--ink-2)", "stroke-width": 1.5, "stroke-dasharray": "4 3" }));
  }

  add(line(x0 - 40, base, x1 + 40, base, "var(--frame)"),
    text(0, top + 14, "Predicted spread"),
    text(0, top + 31, `${mc.samples.toLocaleString("en-US")} samples`, { class: "muted" }));

  histogram.counts.forEach((count, i) => {
    const a = x(histogram.edges[i]);
    const b = x(histogram.edges[i + 1]);
    const hit = svg("rect", { class: "hit", x: a, y: top, width: b - a, height: base - top });
    tooltip(hit, `${fix(histogram.edges[i])} to ${fix(histogram.edges[i + 1])} ${units}\n` +
      `${count.toLocaleString("en-US")} samples (${((100 * count) / mc.samples).toFixed(2)}%)`);
    add(hit);
  });

  // spec limit lines and labels
  for (const [value, label, anchor, nudge] of [[lsl, "Lower spec", "end", -6], [usl, "Upper spec", "start", 6]]) {
    if (value === null) continue;
    add(line(x(value), 6, x(value), bottom, "var(--frame)", 1.5),
      text(x(value) + nudge, 16, `${label} ${value}`, { "text-anchor": anchor }));
  }

  // stack ranges drawn as dimension lines
  const arrow = (tip, y, direction, fill) =>
    svg("path", { d: `M${tip} ${y} l${direction * 9} -3.6 v7.2 Z`, fill });
  rows.forEach(([label, a, centre, b], i) => {
    const y = rowTop + i * rowHeight + rowHeight / 2;
    const xa = x(a);
    const xb = x(b);
    const lowOut = lsl !== null && a < lsl;
    const highOut = usl !== null && b > usl;
    add(text(0, y + 4, label), line(xa, y, xb, y, "var(--ink)", 1.25));
    if (lowOut) add(line(xa, y, Math.min(xb, x(lsl)), y, "var(--critical)", 3));
    if (highOut) add(line(Math.max(xa, x(usl)), y, xb, y, "var(--critical)", 3));
    add(line(xa, y - 9, xa, y + 9, "var(--ink)"), line(xb, y - 9, xb, y + 9, "var(--ink)"),
      arrow(xa, y, 1, lowOut ? "var(--critical)" : "var(--ink)"),
      arrow(xb, y, -1, highOut ? "var(--critical)" : "var(--ink)"),
      svg("circle", { cx: x(centre), cy: y, r: 4, fill: "var(--ink)", stroke: "var(--sheet)", "stroke-width": 2 }),
      text(xa - 7, y + 4, fix(a), { "text-anchor": "end" }),
      text(xb + 7, y + 4, fix(b)));
    const hit = svg("rect", { class: "hit", x: 0, y: y - rowHeight / 2, width, height: rowHeight, tabindex: 0 });
    const detail = `${label}\nLow ${fix(a)} ${units}\nCentre ${fix(centre)} ${units}\nHigh ${fix(b)} ${units}`;
    hit.setAttribute("aria-label", detail);
    tooltip(hit, detail);
    add(hit);
  });

  // measured parts, stacked dots, and the shift from the predicted mean
  if (measured) {
    const dotTop = measuredTop + 6;
    const floor = dotTop + 50;
    add(line(x0 - 40, measuredTop, x1 + 40, measuredTop, "var(--rule)"),
      text(0, dotTop + 22, "Measured parts"),
      text(0, dotTop + 39, `${measured.count.toLocaleString("en-US")} readings`, { class: "muted" }));

    const columns = new Map();
    const placed = measured.values.map((v, i) => {
      const column = Math.round(x(v) / 9);
      const level = columns.get(column) || 0;
      columns.set(column, level + 1);
      return { v, i, column, level };
    });
    const deepest = Math.max(...columns.values());
    const rise = Math.min(9, 44 / deepest);
    for (const p of placed) {
      const outside = (lsl !== null && p.v < lsl) || (usl !== null && p.v > usl);
      const dot = svg("circle", {
        cx: p.column * 9, cy: floor - p.level * rise, r: 4,
        fill: outside ? "var(--critical)" : "var(--ink)", stroke: "var(--sheet)", "stroke-width": 1,
      });
      tooltip(dot, `Part ${p.i + 1}: ${p.v} ${units}${outside ? "\nOutside spec" : ""}`);
      add(dot);
    }

    const from = x(measured.predicted_mean);
    const to = x(measured.measured_mean);
    const y = floor + 20;
    const shift = `${measured.mean_shift > 0 ? "+" : ""}${fix(measured.mean_shift)} ${units}`;
    add(line(from, rowTop + rowHeight * 1.5, from, y + 7, "var(--predicted)", 1.25),
      line(to, floor + 8, to, y + 7, "var(--ink)", 1.25),
      line(from, y, to, y, "var(--ink)", 1.25));
    if (Math.abs(to - from) > 20) add(arrow(to, y, to > from ? -1 : 1, "var(--ink)"));
    // Label whichever side of the arrow has more room before a spec line.
    const limits = [lsl, usl].filter((v) => v !== null).map(x);
    const start = Math.min(from, to);
    const end = Math.max(from, to);
    const roomRight = Math.min(x1 + 60, ...limits.filter((v) => v >= end)) - end;
    const roomLeft = start - Math.max(left, ...limits.filter((v) => v <= start));
    const rightSide = roomRight >= 135 || roomRight >= roomLeft;
    add(text(rightSide ? end + 8 : start - 8, y + 4, `Mean shift ${shift}`,
      { "text-anchor": rightSide ? "start" : "end" }));
  }

  const focused = document.activeElement?.getAttribute?.("aria-label");
  host.replaceChildren(root);
  $("tip").hidden = true;
  if (focused) root.querySelector(`[aria-label="${CSS.escape(focused)}"]`)?.focus();
}

let width = 0;
new ResizeObserver(([entry]) => {
  if (now && Math.abs(entry.contentRect.width - width) > 2) {
    width = entry.contentRect.width;
    drawChart();
  }
}).observe($("chart"));

loadExample();
