"use strict";
/* UK MCQ Studio front end. Everything the model wrote is inserted with textContent, never as HTML. */
const $main = document.getElementById("main");
let CAT = null, AGENTS = null, TEAMS = null, poll = null;
const view = { filter: "all", answers: false, tab: "ready" };
const TRUST = { ai_verified: ["AI-verified", "✓"], approved: ["Approved", "✓"], unverified: ["Unverified", "!"], failed: ["Failed the checks", "✕"], reported: ["Reported as wrong", "⚑"] };
const isReady = q => q.trust === "ai_verified" || q.trust === "approved";
function reportQ(q, after) {
  const why = h("textarea", { id: "rep-why", rows: "4", maxlength: "500", placeholder: "For example: the answer should be B, because\u2026" });
  const err = h("p", { class: "rep-err", role: "alert" });
  const send = h("button", { class: "btn danger-solid", type: "submit" }, "Send report");
  const dlg = h("dialog", { class: "rep", "aria-labelledby": "rep-title" },
    h("form", { method: "dialog" },
      h("h2", { id: "rep-title" }, "Report a wrong answer"),
      h("p", { class: "rep-q" }, q.question || q.stem || ""),
      h("p", { class: "hint" }, "The question leaves the ready list straight away and is never reused. What you write is saved with the report."),
      h("label", { for: "rep-why" }, "What is wrong? ", h("span", { class: "hint" }, "(optional)")), why, err,
      h("div", { class: "actions tight" }, send, h("button", { class: "btn ghost", type: "button", onclick: () => dlg.close() }, "Cancel"))));
  dlg.addEventListener("close", () => dlg.remove());
  dlg.querySelector("form").addEventListener("submit", async ev => {
    ev.preventDefault(); send.disabled = true; send.textContent = "Sending\u2026"; err.textContent = "";
    try { await api(`/api/questions/${q.row_id}/report`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: why.value.trim() }) });
      q.review_status = "reported"; q.trust = "reported"; dlg.close(); after(); toast("Reported. It is out of the ready list.");
    } catch (e) { err.textContent = "Not sent: " + e.message + ". Try again."; send.disabled = false; send.textContent = "Send report"; }
  });
  document.body.append(dlg); dlg.showModal(); why.focus();
}
/* one shared error view, so a failed page always offers a way back */
function errorView(title, msg, back) {
  return [h("div", { class: "errview", role: "alert" }, h("h1", null, title), h("p", { class: "lede" }, msg),
    h("div", { class: "actions" }, (back || [["#/library", "Open the library"], ["#/new", "Create questions"]]).map(([href, t], i) => h("a", { class: "btn" + (i ? " ghost" : ""), href }, t))))];
}
function levelTabs(j) {
  if (!j.levels || j.levels.length < 2) return null;
  return h("nav", { class: "levels", "aria-label": "Difficulty levels" }, j.levels.map(l => h("a", { class: "lvl" + (l.id === j.id ? " on" : ""), href: "#/job/" + l.id }, l.difficulty,
    h("small", null, l.status === "done" ? l.n_have + " questions" : l.status === "error" ? "stopped" : "in progress"))));
}

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (["value", "checked", "disabled", "selected"].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) { if (kid == null || kid === false) continue; el.append(kid.nodeType ? kid : document.createTextNode(String(kid))); }
  return el;
}
async function api(path, opts) {
  const r = await fetch(path, opts);
  let body = null; try { body = await r.json(); } catch (_) {}
  if (!r.ok) throw new Error((body && body.detail) ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : `Request failed (${r.status})`);
  return body;
}
function toast(msg) { const t = document.getElementById("toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("on"), 3200); }
const fmt = n => Number(n || 0).toLocaleString("en-GB");
const DECISION = { machine_verified: ["Machine verified", "✓"], needs_human_review: ["Needs human review", "!"], rejected: ["Rejected by checks", "✕"] };

/* ---------- chrome: status dot, theme, menu ---------- */
async function refreshSidebar() {
  try {
    const [s, hl] = await Promise.all([api("/api/stats"), api("/api/health")]);
    window.STATS = s; window.HEALTH = hl;
    const ps = hl.providers || [], ready = ps.filter(p => p.key_configured && !p.blocked_until), configured = ps.filter(p => p.key_configured);
    const dot = document.getElementById("sdot"), txt = document.getElementById("stext");
    if (!configured.length) { dot.className = "sdot bad"; txt.textContent = "No model key"; }
    else if (!ready.length) { dot.className = "sdot warn"; txt.textContent = "Providers paused"; }
    else if (ready.length === 1 && configured.length > 1) { dot.className = "sdot warn"; txt.textContent = `${ready[0].label} only · others paused`; txt.title = "Questions cannot be checked by a second, different AI until another provider is back."; }
    else { dot.className = "sdot ok"; txt.textContent = ready.length > 2 ? `${ready.length} AIs ready` : ready.map(p => p.label).join(" + ") + " ready"; txt.title = ready.map(p => p.label).join(", ") + " ready"; }
  } catch (_) {}
}
function initChrome() {
  const tb = document.getElementById("themebtn");
  const paint = () => { const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    tb.replaceChildren(svg(dark ? "M12 4V2m0 20v-2M4 12H2m20 0h-2M5.6 5.6 4.2 4.2m15.6 15.6-1.4-1.4M18.4 5.6l1.4-1.4M4.2 19.8l1.4-1.4M12 8a4 4 0 100 8 4 4 0 000-8z" : "M21 13.5A9 9 0 1110.5 3a7 7 0 0010.5 10.5z", 18)); };
  tb.addEventListener("click", () => { const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    const next = dark ? "light" : "dark"; document.documentElement.dataset.theme = next; try { localStorage.setItem("theme", next); } catch (_) {} paint(); });
  paint();
  const mb = document.getElementById("menubtn"), nav = document.getElementById("mainnav");
  mb.addEventListener("click", () => { const o = nav.classList.toggle("open"); mb.setAttribute("aria-expanded", String(o)); });
  nav.addEventListener("click", () => { nav.classList.remove("open"); mb.setAttribute("aria-expanded", "false"); });
}
function svg(d, size = 18, stroke = 1.9) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", size); s.setAttribute("height", size); s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", d); p.setAttribute("fill", "none"); p.setAttribute("stroke", "currentColor"); p.setAttribute("stroke-width", stroke); p.setAttribute("stroke-linecap", "round"); p.setAttribute("stroke-linejoin", "round"); s.append(p); return s;
}
const TICK = "M5 13l4 4L19 7";
function setNav(name) { document.querySelectorAll("[data-nav]").forEach(a => { if (a.dataset.nav === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); }); }

/* ---------- new questions ---------- */
const MODES = [
  ["pdf", "Upload a PDF", "Questions come only from your document, such as a textbook chapter or notes."],
  ["field", "Choose a field or book", "Any subject and level, from beginner to postgraduate."],
  ["uk", "UK school curriculum", "National Curriculum for England, Year 1 to 13. Maths is checked word for word against GOV.UK and recomputed by code."],
];
function field(label, control, hint, full) { const id = control.id || ""; return h("div", { class: "field" + (full ? " full" : "") }, h("label", { for: id }, label), control, hint ? h("p", { class: "hint" }, hint) : null); }
function sel(id, name, groups, value) {
  const s = h("select", { id, name });
  for (const g of groups) {
    if (g.items) s.append(h("optgroup", { label: g.label }, g.items.map(i => h("option", { value: i, selected: i === value }, i))));
    else s.append(h("option", { value: g, selected: g === value }, g));
  }
  return s;
}
function seg(name, items, value) { return h("div", { class: "seg", role: "radiogroup" }, items.map(i => h("label", null, h("input", { type: "radio", name, value: i, checked: i === value }), h("span", null, i === "All" ? "All three levels" : i)))); }
const yearGroups = () => CAT.years.map(y => ({ label: y.label, items: y.years }));

const EXAMPLES = ["10 Year 6 fraction questions", "GCSE biology photosynthesis, 8 hard questions", "Year 9 history on the Industrial Revolution", "A level chemistry organic chemistry"];
const ICON = {
  send: () => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", "20"); s.setAttribute("height", "20"); s.setAttribute("aria-hidden", "true");
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", "M4 12l16-8-6 16-3-7-7-1z"); p.setAttribute("fill", "currentColor"); s.append(p); return s; },
  clip: () => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", "20"); s.setAttribute("height", "20"); s.setAttribute("aria-hidden", "true");
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", "M16.5 6.5l-8 8a2.5 2.5 0 003.5 3.5l8-8a4.5 4.5 0 00-6.4-6.4l-8 8a6.5 6.5 0 009.2 9.2l6-6"); p.setAttribute("fill", "none"); p.setAttribute("stroke", "currentColor"); p.setAttribute("stroke-width", "1.8"); p.setAttribute("stroke-linecap", "round"); s.append(p); return s; },
};
async function createJob(p, file) {
  const fd = new FormData();
  for (const k of ["mode", "subject", "year_group", "topic", "difficulty", "n_questions", "purpose", "book", "pages"]) if (p[k] != null && p[k] !== "") fd.set(k, p[k]);
  if (p.mode === "pdf") { if (!file) throw new Error("Choose a PDF file first."); fd.set("file", file, file.name); }
  const r = await api("/api/jobs", { method: "POST", body: fd });
  if (r.reused) sessionStorage.setItem("reused:" + r.job_id, JSON.stringify({ saved: r.tokens_saved, match: r.match }));
  location.hash = "#/job/" + r.job_id;
}

function chatPanel(onEdit) {
  let chatFile = null, pending = "", busy = false;
  const log = h("div", { class: "chat-log", "aria-live": "polite" });
  const input = h("textarea", { class: "chat-input", rows: "1", placeholder: "Describe the questions you need, for example: 10 hard Year 9 science questions on cells", "aria-label": "Describe the questions you need" });
  const fileInput = h("input", { type: "file", accept: "application/pdf,.pdf", hidden: true });
  const chip = h("span", { class: "file-chip", hidden: true });
  const clip = h("button", { class: "icon-btn", type: "button", title: "Attach a PDF", "aria-label": "Attach a PDF", onclick: () => fileInput.click() }, ICON.clip());
  const send = h("button", { class: "send-btn", type: "submit", "aria-label": "Send" }, ICON.send());
  fileInput.addEventListener("change", () => { chatFile = fileInput.files[0] || null; chip.hidden = !chatFile; chip.textContent = chatFile ? "PDF: " + chatFile.name : ""; });
  input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px"; });
  input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); composer.requestSubmit(); } });
  const composer = h("form", { class: "composer" }, chip, input, h("div", { class: "composer-bar" }, clip, h("span", { class: "composer-hint" }, "Enter to send. No tokens are used to understand your request."), send), fileInput);
  const examples = h("div", { class: "examples" }, EXAMPLES.map(x => h("button", { type: "button", class: "ex", onclick: () => { input.value = x; composer.requestSubmit(); } }, x)));
  const bubble = (who, ...kids) => { const el = h("div", { class: "bubble " + who }, h("div", { class: "who", "aria-hidden": "true" }, who === "me" ? "You" : "✓"), h("div", { class: "msg-body" }, ...kids)); log.append(el); el.scrollIntoView({ block: "nearest", behavior: "smooth" }); return el; };
  const quick = (items, onpick) => h("div", { class: "quick" }, items.map(i => h("button", { type: "button", class: "chip", onclick: () => onpick(i) }, i)));
  function summary(p) {
    const rows = [["Source", { uk: "UK curriculum", field: "Field or book", pdf: "Your PDF" }[p.mode]], ["Level", p.year_group], ["Subject", p.subject], ["Topic", p.topic || "Whole subject"], ["Questions", p.n_questions], ["Difficulty", p.difficulty], ["For", p.purpose]];
    return h("dl", { class: "understood" }, rows.filter(r => r[1]).map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, String(v)))));
  }
  async function ask(text) {
    if (busy) return; busy = true;
    bubble("me", text);
    try {
      const p = await api("/api/parse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, has_file: !!chatFile }) });
      const kids = [h("p", null, p.reply)];
      if (p.understood || (p.mode && !p.missing.length)) {
        kids.push(summary(p), ...(p.notes.length ? [h("ul", { class: "notes" }, p.notes.map(n => h("li", null, n)))] : []));
        const go = h("button", { class: "btn", type: "button" }, "Generate questions");
        go.addEventListener("click", async () => { go.disabled = true; go.textContent = "Checking your library…"; try { await createJob(p, chatFile); } catch (e) { go.disabled = false; go.textContent = "Generate questions"; toast(e.message); } });
        kids.push(h("div", { class: "actions tight" }, go, h("button", { class: "btn ghost", type: "button", onclick: () => onEdit(p, chatFile) }, "Change details")));
        pending = "";
      } else {
        pending = text;
        const stage = p.year_group ? CAT.years.find(y => y.years.includes(p.year_group)) : null;
        if (p.missing.includes("year_group")) kids.push(quick(CAT.years.flatMap(y => y.years), v => ask2(v)));
        else if (p.missing.includes("subject")) kids.push(quick(p.notes.some(n => n.includes("Biology")) ? ["Biology", "Chemistry", "Physics"] : CAT.subjects_uk.filter(s => !stage || (CAT.subject_stages[s] || []).includes(stage.stage)).slice(0, 10), v => ask2(v)));
        else kids.push(h("p", { class: "hint" }, "Type the topic below."));
      }
      bubble("bot", ...kids);
    } catch (e) { bubble("bot", h("p", { class: "note bad" }, e.message)); }
    busy = false;
  }
  async function ask2(extra) {
    busy = false; let text = extra;
    if (pending) {                                   // answering a question I asked: join with the earlier message, unless this message is already a complete request on its own
      let alone = null; try { alone = await api("/api/parse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: extra, has_file: !!chatFile }) }); } catch (_) {}
      text = alone && alone.understood ? extra : pending + " " + extra;
    }
    ask(text);
  }
  composer.addEventListener("submit", ev => { ev.preventDefault(); const v = input.value.trim(); if (!v) return; input.value = ""; input.style.height = "auto"; ask2(v); });
  return h("section", { class: "chat", "aria-label": "Ask for questions" }, log, composer, examples);
}

async function viewNew() {
  setNav("new");
  if (!CAT) CAT = await api("/api/catalog");
  let mode = sessionStorage.getItem("mode") || "uk", file = null, prefill = null;
  let inspected = null, inspecting = false, picked = new Set(), bookOn = true, ui = null;
  const bookBox = h("div", { class: "field full bookpanel", hidden: true });
  const root = h("div", { class: "page" });
  root.append(h("div", { class: "pagehead" }, h("h1", null, "Create questions"), h("p", { class: "lede" }, "Describe what you need in plain English, or upload a PDF. Four agents write the questions and check every answer. Anything you have asked for before comes straight from your library and uses no tokens.")));
  if (window.HEALTH && !window.HEALTH.key_configured) root.append(h("p", { class: "note warn", style: "margin-top:16px" }, "No model key found. Add GROQ_API_KEY (and optionally GEMINI_API_KEY, MISTRAL_API_KEY, NVIDIA_API_KEY or HF_TOKEN) to the .env file and restart the app to create new questions. Your library still works."));
  let formOpen = false; try { formOpen = localStorage.getItem("formOpen") === "1" || sessionStorage.getItem("openForm") === "1"; sessionStorage.removeItem("openForm"); } catch (_) {}
  root.append(chatPanel((p, f) => { prefill = p; if (f) file = f; mode = p.mode; sessionStorage.setItem("mode", mode); const r = document.getElementById("m-" + mode); if (r) r.checked = true; draw(); manual.open = true; manual.scrollIntoView({ behavior: "smooth" }); }));
  root.append(h("p", { class: "checknote" }, svg(TICK, 16, 2.4), h("span", null, "Every question is checked before it is marked ready: maths answers are recomputed in code, a second AI from a different provider answers without seeing the key, and PDF answers must be backed by a quote from your file. Anything the checks cannot confirm is marked unverified and waits for you in Review mode.")));
  const modes = h("fieldset", { class: "modes" }, h("legend", { class: "no-print", style: "position:absolute;left:-999px" }, "Source"));
  const form = h("form", { class: "panel", novalidate: true }); const body = h("div");
  for (const [id, t, d] of MODES) modes.append(h("div", { class: "mode" }, h("input", { type: "radio", name: "mode", id: "m-" + id, value: id, checked: id === mode, onchange: () => { mode = id; sessionStorage.setItem("mode", id); draw(); } }), h("label", { for: "m-" + id }, h("strong", null, t), h("span", null, d))));
  const err = h("p", { class: "note bad", role: "alert", hidden: true }); const btn = h("button", { class: "btn", type: "submit" }, "Generate questions");
  form.append(body, err, h("div", { class: "actions" }, btn, h("span", { class: "hint", style: "color:var(--muted);font-size:.88rem" }, "Asking again for the same source, level and topic is answered from your library with no tokens.")));
  const manual = h("details", { class: "manual", open: formOpen }, h("summary", null, h("span", null, h("b", null, "Prefer a form?"), h("small", null, "Choose the source, year, subject, level and number of questions yourself.")), h("span", { class: "chev", "aria-hidden": "true" })), modes, form);
  manual.addEventListener("toggle", () => { try { localStorage.setItem("formOpen", manual.open ? "1" : "0"); } catch (_) {} });
  root.append(manual); $main.replaceChildren(root);

  const levelsNow = () => { const el = form.elements.difficulty; return el && el.value === "All" ? 3 : 1; };
  function estimateText() {
    const calls = picked.size * levelsNow() * 8;
    return `${picked.size} section${picked.size === 1 ? "" : "s"} × ${levelsNow()} level${levelsNow() === 1 ? "" : "s"}: about ${fmt(calls)} model calls (an estimate: a level can need more if questions are rewritten or rechecked). Free daily limits will pause a big book. It continues by itself when a model is available again, and every finished section is already saved.`;
  }
  function paintBook() {
    bookBox.replaceChildren();
    const isBook = inspected && inspected.is_book;
    bookBox.hidden = !isBook; btn.textContent = isBook && bookOn ? "Start the book" : "Generate questions";
    if (!isBook) return;
    const readable = inspected.sections.filter(x => x.has_text), est = h("p", { class: "hint est" }, estimateText());
    const sync = () => { est.textContent = estimateText(); btn.disabled = bookOn && picked.size === 0; };
    const list = h("ol", { class: "seclist" }, inspected.sections.map(x => h("li", null, h("label", null,
      h("input", { type: "checkbox", checked: picked.has(x.idx), disabled: !x.has_text, onchange: e => { e.target.checked ? picked.add(x.idx) : picked.delete(x.idx); sync(); } }),
      h("span", { class: "st" }, x.title), h("span", { class: "pg" }, x.has_text ? `pages ${x.pages}` : `pages ${x.pages} · no text`)))));
    const all = (on) => { picked = new Set(on ? readable.map(x => x.idx) : []); list.querySelectorAll("input").forEach((i, k) => { if (!i.disabled) i.checked = on; }); sync(); };
    const body = h("div", { class: "bookbody" }, h("p", null, `This document has ${inspected.n_pages} pages. Book mode cuts it into ${inspected.sections.length} sections. Each section is written, checked and saved before the next one starts, so nothing is lost if the app stops. Upload the same file again and it carries on from the first unfinished section.`),
      h("p", { class: "hint" }, "The number of questions above is per level, per section. Choose the whole book, or only the chapters you need."),
      h("div", { class: "actions tight" }, h("button", { type: "button", class: "btn small ghost", onclick: () => all(true) }, "Select all"), h("button", { type: "button", class: "btn small ghost", onclick: () => all(false) }, "Select none")), list, est);
    const sw = h("label", { class: "switch" }, h("input", { type: "checkbox", checked: bookOn, onchange: e => { bookOn = e.target.checked; body.hidden = !bookOn; paintBook(); } }), "Split into sections (recommended)");
    body.hidden = !bookOn; bookBox.append(h("span", { class: "lab" }, "Long document"), sw, body);
    if (inspected.existing && inspected.existing.length) bookBox.append(h("p", { class: "note info" }, "You started this file before. ", h("a", { href: "#/book/" + inspected.existing[0] }, "Open it"), " to see its progress. Starting again with the same choices continues it."));
    sync();
  }
  async function inspect(f) {
    if (!f || inspecting || inspected) return; inspecting = true; if (ui) ui.small.textContent = "Reading the PDF…";
    try {
      const fd = new FormData(); fd.set("file", f, f.name); const r = await api("/api/pdf/inspect", { method: "POST", body: fd });
      if (file !== f) return; inspected = r; picked = new Set(r.sections.filter(x => x.has_text).map(x => x.idx));
      if (ui) ui.small.textContent = `${(f.size / 1048576).toFixed(1)} MB · ${r.n_pages} pages`;
      if (r.is_book && form.elements.n_questions) form.elements.n_questions.value = 5;
      paintBook();
    } catch (e) { if (ui) ui.small.textContent = e.message; } finally { inspecting = false; }
  }
  form.addEventListener("change", () => { if (inspected && inspected.is_book) { const e = bookBox.querySelector(".est"); if (e) e.textContent = estimateText(); } });
  function countField() { return h("div", null, field("Number of questions", h("input", { type: "number", id: "n", name: "n_questions", min: CAT.limits.min_questions, max: CAT.limits.max_questions, value: "8" }), `${CAT.limits.min_questions} to ${CAT.limits.max_questions}. Small batches fit free-tier limits. With "All three levels" this is the number per level.`),
    h("label", { style: "display:flex;gap:8px;align-items:center;margin-top:8px;font-size:.92rem" }, h("input", { type: "checkbox", name: "force", value: "true" }), "Make new questions (don't reuse the library). Uses tokens.")); }
  function diffField() { return h("div", { class: "field" }, h("span", { class: "lab" }, "Difficulty"), seg("difficulty", CAT.difficulties, "Medium"), h("p", { class: "hint" }, "\u201cAll three levels\u201d makes three separate sets (easy, medium and hard), each with its own tab and paper.")); }
  let draw = function () {
    body.replaceChildren(); err.hidden = true;
    const g = h("div", { class: "grid" }); body.append(g);
    if (mode === "pdf") {
      const input = h("input", { type: "file", id: "pdf", accept: "application/pdf,.pdf", name: "file" });
      const name = h("span", { class: "big" }, "Choose a PDF or drop it here"), small = h("span", { class: "small" }, `Text-based PDFs up to ${CAT.limits.max_upload_mb} MB. Scans and images are not read.`);
      const drop = h("label", { class: "drop", for: "pdf" }, h("span", { "aria-hidden": "true", style: "font-size:26px" }, "⇧"), h("span", null, name, h("br"), small), input);
      ui = { name, small };
      const setFile = f => { file = f; inspected = null; inspecting = false; picked = new Set(); paintBook(); if (f) { name.textContent = f.name; small.textContent = `${(f.size / 1048576).toFixed(1)} MB`; inspect(f); } };
      input.addEventListener("change", () => setFile(input.files[0]));
      ["dragenter", "dragover"].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.add("over"); }));
      ["dragleave", "drop"].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.remove("over"); }));
      drop.addEventListener("drop", ev => { const f = ev.dataTransfer.files[0]; if (f) setFile(f); });
      g.append(h("div", { class: "field full" }, h("span", { class: "lab" }, "Document"), drop));
      const subj = h("input", { type: "text", id: "subject", name: "subject", list: "subjects", placeholder: "For example Biology", autocomplete: "off" });
      g.append(h("datalist", { id: "subjects" }, [...CAT.subjects_uk, ...CAT.fields].map(s => h("option", { value: s }))));
      g.append(field("Subject", subj), field("Level", sel("year_group", "year_group", [...yearGroups(), { label: "Other levels", items: CAT.levels }], "Year 10")),
        field("Focus topic (optional)", h("input", { type: "text", id: "topic", name: "topic", placeholder: "For example photosynthesis" }), "Leave empty to spread questions across the whole document."),
        field("Pages (optional)", h("input", { type: "text", id: "pages", name: "pages", placeholder: "3-10, 15" }), "Use this for one chapter of a long book."), diffField(), countField());
      g.append(bookBox); if (file) { name.textContent = file.name; if (inspected) { small.textContent = `${(file.size / 1048576).toFixed(1)} MB · ${inspected.n_pages} pages`; paintBook(); } else inspect(file); }
    } else if (mode === "field") {
      g.append(field("Field", sel("subject", "subject", CAT.fields, "Computer Science")), field("Level", sel("year_group", "year_group", CAT.levels, "Undergraduate")),
        field("Book or title (optional)", h("input", { type: "text", id: "book", name: "book", placeholder: "For example Campbell Biology" }), "Used to steer web research. The book itself is not read unless you upload it as a PDF."),
        field("Topic", h("input", { type: "text", id: "topic", name: "topic", placeholder: "For example cell respiration" })), diffField(), countField());
      g.append(h("p", { class: "hint full" }, "There is no official curriculum for this option, so facts come from web research."));
    } else {
      const years = Object.fromEntries(CAT.years.flatMap(y => y.years.map(n => [n, y.stage])));
      const year = sel("year_group", "year_group", yearGroups(), "Year 8");
      const subject = h("select", { id: "subject", name: "subject" });
      const purpose = sel("purpose", "purpose", CAT.purposes, CAT.purposes[0]);
      const topic = h("input", { type: "text", id: "topic", name: "topic", value: "Fractions", list: "topics", autocomplete: "off", placeholder: "Pick a suggestion or type your own" });
      const dl = h("datalist", { id: "topics" }); const status = h("p", { class: "note full" });
      function fillSubjects() {
        const stage = years[year.value], keep = subject.value;
        const names = CAT.subjects_uk.filter(s => (CAT.subject_stages[s] || []).includes(stage));
        subject.replaceChildren(...names.map(s => h("option", { value: s, selected: s === keep || (!keep && s === "Mathematics") }, s)));
      }
      function sync() {
        fillSubjects();
        dl.replaceChildren(...(CAT.topics[subject.value + "|" + years[year.value]] || []).map(t => h("option", { value: t })));
        const want = topic.value.trim().toLowerCase();
        const ok = subject.value === "Mathematics" && want && CAT.verified.some(v => v.year_group === year.value && (want === v.topic || want.includes(v.topic)));
        status.className = ok ? "note full good" : "hint full";
        status.textContent = ok ? "This topic is in the checked set. Statements are matched word for word to the live GOV.UK programme of study and every maths answer is recomputed in code."
          : subject.value === "Mathematics" ? "No GOV.UK statement is checked for this topic and year yet, so questions rely on web research and the AI checks."
          : "Topics come from the National Curriculum for England. Only maths answers are recomputed by code; other subjects rely on the AI checks and your review.";
      }
      [subject, year].forEach(e => e.addEventListener("change", sync)); topic.addEventListener("input", sync);
      g.append(field("Year group", year, "Years 1 to 11 follow the National Curriculum for England; Years 12 and 13 follow the DfE A-level content. School schemes and exam-board specifications are not used."), field("Subject", subject),
        field("Topic", topic, "Suggestions follow the curriculum for this subject and key stage."), field("What for", purpose), dl, diffField(), countField(), status);
      sync();
    }
  }
  function applyPrefill() {
    if (!prefill) return; const p = prefill; prefill = null;
    const set = (name, v) => { const el = form.elements[name]; if (!el || v == null || v === "") return; if (el instanceof RadioNodeList) el.value = v; else { el.value = v; el.dispatchEvent(new Event("change")); el.dispatchEvent(new Event("input")); } };
    set("year_group", p.year_group); set("subject", p.subject); set("topic", p.topic); set("n_questions", p.n_questions); set("difficulty", p.difficulty); set("purpose", p.purpose);
    set("subject", p.subject);
  }
  const _draw = draw; draw = function () { _draw(); applyPrefill(); };
  draw();
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); err.hidden = true;
    if (!(await independentCheckOk())) return;
    btn.disabled = true; btn.textContent = "Checking your library…";
    try {
      const fd = new FormData(form); fd.set("mode", mode); fd.delete("file");
      if (mode === "pdf" && inspected && inspected.is_book && bookOn) {
        const bf = new FormData(); bf.set("file_sha", inspected.file_sha); bf.set("file_name", inspected.file_name);
        for (const k of ["subject", "year_group", "topic", "difficulty", "n_questions"]) bf.set(k, fd.get(k) || "");
        const readable = inspected.sections.filter(x => x.has_text).length; bf.set("sections", picked.size === readable ? "" : [...picked].sort((a, b) => a - b).join(","));
        const br = await api("/api/books", { method: "POST", body: bf }); if (br.existing) sessionStorage.setItem("book-existing:" + br.book_id, "1"); location.hash = "#/book/" + br.book_id; return;
      }
      if (mode === "pdf") { if (!file) throw new Error("Choose a PDF file first."); fd.set("file", file, file.name); }
      const r = await api("/api/jobs", { method: "POST", body: fd });
      if (r.reused) sessionStorage.setItem("reused:" + r.job_id, JSON.stringify({ saved: r.tokens_saved, match: r.match }));
      location.hash = "#/job/" + r.job_id;
    } catch (e) { err.textContent = e.message; err.hidden = false; btn.disabled = false; btn.textContent = inspected && inspected.is_book && bookOn ? "Start the book" : "Generate questions"; }
  });
}

/* Every question must be checked by a DIFFERENT AI from the one that wrote it. With only one provider left (the others hit their
   free daily limit), new questions cannot become Ready: say so before tokens are spent. */
async function independentCheckOk() {
  let hl; try { hl = await api("/api/health"); } catch (_) { return true; }
  const ic = hl.independent_check || {};
  if (ic.ok || !ic.usable || !ic.usable.length || !ic.paused || !ic.paused.length) return true;
  const back = ic.back_at ? new Date(ic.back_at).toLocaleString("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "later";
  return confirm(`Only ${ic.usable.join(" + ")} is available right now. ${ic.paused.join(" and ")} ${ic.paused.length === 1 ? "is" : "are"} paused (free daily limit) until about ${back}.\n\n`
    + `New questions would be written AND checked by the same AI, so none of them can become Ready: you would have to check every one yourself.\n\n`
    + `Questions already in your library are still reused at no cost.\n\nPress OK to continue anyway, or Cancel to wait until ${back}.`);
}

/* ---------- job page ---------- */
async function viewJob(id) {
  setNav("new"); view.filter = "all"; view.tab = "ready";
  if (!AGENTS) { try { AGENTS = await api("/api/agents"); } catch (_) {} }
  if (!TEAMS) { try { TEAMS = await api("/api/teams"); } catch (_) {} }
  const root = h("div", { class: "page" }); $main.replaceChildren(root);
  let first = true;
  async function load() {
    let j;
    try { j = await api("/api/jobs/" + id); } catch (e) { show(root, ...errorView("This question set could not be opened", e.message.replace(/\.$/, "") + ". It may have been deleted, or the app was restarted with a different library.")); return; }
    if (j.status === "queued" || j.status === "running") { renderRunning(root, j); poll = setTimeout(load, 1200); return; }
    if (j.status === "error") { renderError(root, j); refreshSidebar(); return; }
    renderDone(root, j, first); first = false; refreshSidebar();
  }
  load();
}
function show(root, ...kids) { root.replaceChildren(...kids.flat().filter(Boolean)); }
function titleBlock(j) { return [h("h1", null, j.title), levelTabs(j), h("p", { class: "lede" }, `${j.params.difficulty} difficulty · ${j.params.n_questions} requested` + (j.mode === "pdf" ? ` · ${j.params.subject}, ${j.params.year_group}` : ""))]; }
function pipelineGrid(j) {
  const runs = Object.fromEntries((j.agent_runs || []).map(r => [r.agent, r]));
  const terminal = st => ["done", "skipped", "failed"].includes(st);
  const teams = TEAMS || [];
  const total = teams.reduce((n, t) => n + t.steps.length, 0), doneN = teams.reduce((n, t) => n + t.steps.filter(x => runs[x] && terminal(runs[x].status)).length, 0);
  const bar = h("div", { class: "pbar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(total), "aria-valuenow": String(doneN) }, h("span", { style: `width:${Math.round(100 * doneN / Math.max(1, total))}%` }));
  const cards = teams.map(t => {
    const sts = t.steps.map(x => runs[x] ? runs[x].status : "pending"), fin = sts.filter(terminal).length;
    const st = sts.includes("failed") ? "failed" : fin === sts.length ? (sts.every(x => x === "skipped") ? "skipped" : "done") : (sts.includes("running") || fin > 0) ? "running" : "pending";
    const mark = st === "done" ? "✓" : st === "skipped" ? "–" : st === "failed" ? "!" : st === "running" ? h("span", { class: "spin" }) : String(t.number);
    const stepMark = x => { const r = runs[x]; const m = !r ? "·" : r.status === "done" ? "✓" : r.status === "skipped" ? "–" : r.status === "failed" ? "!" : "…"; return h("li", { class: "st " + (r ? r.status : "pending") }, h("span", null, m), x); };
    return h("li", { class: "team " + st }, h("div", { class: "thead" }, h("span", { class: "tdot" }, mark), h("div", null, h("b", null, `Agent ${t.number} · ${t.name}`), h("small", null, st === "skipped" ? "Skipped: nothing to do" : `${fin} of ${sts.length} steps`))),
      h("ul", { class: "steps" }, t.steps.map(stepMark)));
  });
  return [bar, h("ol", { class: "pipeline teams" }, cards)];
}
const FRIENDLY = { "Router": "Getting started", "Curriculum mapper": "Finding the curriculum statements", "Library matcher": "Looking in your library",
  "PDF reader": "Reading your PDF", "Evidence builder": "Reading your PDF", "Curriculum verifier": "Checking the curriculum", "Researcher": "Finding teaching sources",
  "Source fetcher": "Reading the sources", "Evidence ranker": "Choosing the best sources", "Question writer": "Writing questions", "Deduplicator": "Removing repeats",
  "Maths verifier": "Checking the maths", "Blind solver": "A second AI is answering the questions", "Reviewer": "Reviewing the questions",
  "Quality gatekeeper": "Checking the evidence", "Second reviewer": "A second AI is reviewing", "Librarian": "Saving" };
function progressHead(j) {
  const runs = j.agent_runs || [], cur = runs.filter(r => r.status === "running").pop() || runs[runs.length - 1];
  const lv = j.levels && j.levels.length > 1 ? j.levels : null, idx = lv ? lv.findIndex(l => l.id === j.id) : -1;
  const lvText = lv ? `Level ${idx + 1} of ${lv.length} (${j.params.difficulty})` : `${j.params.difficulty} level`;
  const steps = lv ? h("ol", { class: "lvsteps" }, lv.map(l => h("li", { class: l.status === "done" ? "done" : l.id === j.id ? "now" : l.status === "error" ? "bad" : "" },
    l.status === "done" ? "✓ " : l.id === j.id ? "… " : "", l.difficulty))) : null;
  return h("div", { class: "progress-head" }, h("b", null, j.status === "queued" ? "Waiting for the job before it to finish" : `${lvText}: ${cur ? (FRIENDLY[cur.agent] || cur.agent) : "Starting"}…`), steps);
}
function renderRunning(root, j) {
  const last = j.events[j.events.length - 1];
  show(root, ...titleBlock(j), progressHead(j), ...pipelineGrid(j),
    h("div", { class: "live" }, h("span", { class: "pulse", "aria-hidden": "true" }), h("div", null, h("b", null, last ? last.agent : (j.status === "queued" ? "Waiting" : "Starting")),
      h("p", { "aria-live": "polite" }, last ? last.message : j.status === "queued" ? "Another job is running. Jobs run one at a time to respect free-tier limits." : "Preparing the agents."))),
    h("details", { class: "log" }, h("summary", null, `Full log (${j.events.length})`), h("ol", { class: "trace" }, j.events.map(e => h("li", null, h("span", { class: "dot" }, "✓"), h("div", null, h("span", { class: "ag" }, e.agent), h("div", { class: "msg" }, e.message)))))),
    h("p", { class: "hint", style: "color:var(--muted);margin-top:16px;font-size:.9rem" }, "This usually takes one to two minutes. You can leave this page: the job keeps running and appears in your library."));
}
function renderError(root, j) {
  show(root, ...titleBlock(j), h("p", { class: "note bad", style: "margin-top:20px", role: "alert" }, j.error || "The job stopped."),
    j.events.length ? h("ol", { class: "trace" }, j.events.map(e => h("li", null, h("span", { class: "dot" }, "✓"), h("div", null, h("span", { class: "ag" }, e.agent), h("div", { class: "msg" }, e.message))))) : null,
    h("div", { class: "actions" }, h("a", { class: "btn", href: "#/new" }, "Change the request"), h("button", { class: "btn danger", onclick: async () => { await api("/api/jobs/" + j.id, { method: "DELETE" }); location.hash = "#/library"; } }, "Remove this job")));
}
function renderDone(root, j, first) {
  const qs = j.questions || [], kept = qs.filter(q => q.decision !== "rejected"); const ready = () => qs.filter(isReady);
  const count = d => qs.filter(q => q.decision === d).length, approved = qs.filter(q => q.review_status === "approved").length;
  const reused = JSON.parse(sessionStorage.getItem("reused:" + j.id) || "null"); sessionStorage.removeItem("reused:" + j.id);   // show the banner once
  const head = [...titleBlock(j)];
  if (reused && first) head.push(h("p", { class: "note good", style: "margin-top:16px" }, `Found in your library${reused.match === "similar" ? " (a near-identical topic)" : ""}. No API call was made, saving about ${fmt(reused.saved)} tokens.` + (j.n_have < j.params.n_questions ? ` This set holds ${j.n_have} questions: the quality checks removed the rest.` : "")));
  const BOXES = [["Ready to use", "Passed every check, or you approved it."], ["Unverified", "A check could not confirm it: please read it."],
                 ["Failed the checks", "A check found a mistake. Left out of the paper."], ["Reported", "Someone said it is wrong. Hidden."]];
  const sum = h("div", { class: "sum" }, BOXES.map(([l, help], i) => h("div", { class: "stat" + (i === 1 ? " clickable" : ""), title: help, onclick: i === 1 ? () => { view.tab = "all"; view.filter = "check"; draw(); drawTabs(); } : null },
    h("b", null, 0), h("span", null, l), h("small", { class: "stat-help" }, help))));
  const toCheck = qs.filter(q => q.trust === "unverified" && q.review_status === "pending").length;
  const reviewBar = toCheck ? h("div", { class: "reviewbar" }, h("div", null, h("b", null, `${toCheck} question${toCheck === 1 ? " needs" : "s need"} your check`),
      h("p", null, "Read each one and decide. Keys: ", h("kbd", null, "A"), " approve, ", h("kbd", null, "R"), " reject, ", h("kbd", null, "W"), " report wrong answer, ", h("kbd", null, "S"), " skip.")),
    h("a", { class: "btn", href: `#/review/job/${j.id}` }, "Review them one by one")) : null;
  const note = ready().length === 0 && kept.length && !toCheck ? h("p", { class: "note warn" }, "None of these passed every automatic check, so none is marked ready. Open All questions to see why, or generate again.") : null;
  const list = h("div", { id: "qlist" });
  function chips() {
    const defs = [["all", "All"], ["ready", "Ready"], ["check", "Needs your check"], ["failed", "Failed"], ["reported", "Reported"]];
    return h("div", { class: "chips", role: "group", "aria-label": "Filter questions" }, defs.map(([k, l]) => h("button", { class: "chip", type: "button", "aria-pressed": String(view.filter === k), onclick: () => { view.filter = k; draw(); } }, l)));
  }
  const toolbar = h("div", { class: "toolbar" });
  const pendingPass = qs.filter(q => q.decision !== "rejected" && q.review_status === "pending" && (q.second_opinion || {}).label === "pass").length;
  const bulk = pendingPass ? h("div", { class: "bulk" }, h("div", null, h("b", null, `${pendingPass} question${pendingPass === 1 ? "" : "s"} passed the second reviewer.`), h("p", null, "That is a filter, not an approval. Read them, then approve in one click if you agree.")),
    h("button", { class: "btn", type: "button", onclick: async ev => { ev.target.disabled = true; try { await api(`/api/jobs/${j.id}/bulk-review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "approved", labels: ["pass"] }) }); location.reload(); } catch (e) { toast(e.message); ev.target.disabled = false; } } }, "Approve all that passed")) : null;
  const tabs = h("div", { class: "tabs", role: "tablist" }, [["ready", "Ready to use"], ["all", "All questions"]].map(([k, l]) => h("button", { role: "tab", type: "button", class: "tab", "aria-selected": String(view.tab === k), onclick: () => { view.tab = k; draw(); drawTabs(); } }, l)));
  function drawTabs() { tabs.querySelectorAll(".tab").forEach((b, i) => { b.setAttribute("aria-selected", String(view.tab === (i ? "all" : "ready"))); if (!i) b.textContent = `Ready to use (${ready().length})`; }); toolbar.hidden = view.tab === "ready"; if (bulk) bulk.hidden = view.tab === "ready"; const nums = [ready().length, ...["unverified", "failed", "reported"].map(t => qs.filter(q => q.trust === t).length)]; sum.querySelectorAll(".stat b").forEach((b, i) => { b.textContent = nums[i]; }); }
  function drawToolbar() {
    toolbar.replaceChildren(chips(), h("span", { class: "sp" }),
      h("label", { class: "switch" }, h("input", { type: "checkbox", checked: view.answers, onchange: e => { view.answers = e.target.checked; draw(); } }), "Show answers"),
      h("a", { class: "btn small ghost", href: `/api/jobs/${j.id}/export?format=csv` }, "CSV"), h("a", { class: "btn small ghost", href: `/api/jobs/${j.id}/export?format=json` }, "JSON"),
      h("a", { class: "btn small ghost", href: `/api/jobs/${j.id}/export?format=csv&approved_only=true`, title: "Only questions you approved" }, "Approved only"),
      h("button", { class: "btn small ghost", type: "button", onclick: () => window.print() }, "Print paper"),
      h("a", { class: "btn small", href: `#/paper/job/${j.id}` }, "Question paper"));
  }
  function readyList() {
    const ok = ready(), more = qs.filter(q => q.trust === "unverified").length;
    list.append(h("div", { class: "final-head" }, h("h2", null, "Ready to use"),
      h("p", null, ok.length ? `${ok.length} question${ok.length === 1 ? "" : "s"} that passed the automatic checks (code, a second model and, for PDFs, a quoted sentence from your file) or that you approved. AI-verified is not a guarantee: report any wrong answer.` : "Nothing is marked ready yet."),
      more ? h("p", { class: "hint", style: "color:var(--muted);font-size:.9rem" }, `${more} more question${more === 1 ? " is" : "s are"} unverified. They are under All questions.`) : null,
      h("div", { class: "actions tight" }, h("a", { class: "btn small", href: `#/paper/job/${j.id}` }, "Question paper (all levels)")),
      ok.length ? h("div", { class: "actions tight" }, h("a", { class: "btn small ghost", href: `/api/jobs/${j.id}/export?format=csv&ready_only=true` }, "Download CSV"), h("a", { class: "btn small ghost", href: `/api/jobs/${j.id}/export?format=json&ready_only=true` }, "JSON"),
        h("button", { class: "btn small ghost", type: "button", onclick: () => { view.answers = true; window.print(); } }, "Print with answers")) : null));
    ok.forEach((q, i) => list.append(h("article", { class: "fl" }, h("span", { class: "num" }, i + 1), h("div", null, h("p", { class: "stem" }, q.stem),
      h("ul", { class: "opts compact" }, "ABCD".split("").map(l => h("li", { class: l === q.key ? "key" : "" }, h("span", { class: "lt" }, l), h("span", null, q.options[l]), l === q.key ? h("span", { class: "pill machine_verified" }, "✓ Answer") : null))),
      h("p", { class: "expl" }, q.explanation),
      h("div", { class: "meta" }, h("span", { class: "pill " + q.trust }, TRUST[q.trust][0]), h("button", { class: "btn small ghost", type: "button", onclick: () => reportQ(q, () => { draw(); drawTabs(); refreshSidebar(); }) }, "Report wrong answer"))))));
  }
  function draw() {
    drawToolbar(); list.replaceChildren();
    if (view.tab === "ready") { readyList(); return; }
    const lab = q => (q.second_opinion || {}).label;
    const shown = qs.filter(q => view.filter === "all" ? true : view.filter === "ready" ? isReady(q) : view.filter === "check" ? q.trust === "unverified" : view.filter === "failed" ? q.trust === "failed" : view.filter === "reported" ? q.trust === "reported" : true);
    if (!shown.length) list.append(h("p", { class: "empty" }, "No questions match this filter."));
    shown.forEach(q => list.append(qCard(q, qs.indexOf(q) + 1, () => { draw(); refreshSidebar(); })));
    const printable = qs.filter(q => q.decision !== "rejected");
    document.getElementById("print-key")?.remove();
    list.append(h("section", { class: "print-key", id: "print-key" }, h("h2", null, "Answer key"), h("ol", null, printable.map(q => h("li", null, q.key)))));
  }
  const runs = j.agent_runs || [];
  const runLine = r => {
    if (r.status === "skipped") return "Skipped: " + r.detail;
    let extra = "";
    if (r.llm_calls) extra = ` — ${r.llm_calls} request${r.llm_calls === 1 ? "" : "s"} via ${r.provider}, ${fmt(r.tokens)} tokens`;
    else if (r.cache_hits) extra = ` — ${r.cache_hits} saved repl${r.cache_hits === 1 ? "y" : "ies"} reused, 0 tokens`;
    return r.role + extra;
  };
  const runItem = r => h("li", null, h("span", { class: "dot" }, r.status === "done" ? "✓" : r.status === "skipped" ? "–" : "!"),
    h("div", null, h("span", { class: "ag" }, ((TEAMS || []).find(t => t.steps.includes(r.agent)) || { name: "" }).name + " · " + r.agent + (r.uses_llm ? " · model" : " · code")), h("div", { class: "msg" }, runLine(r))));
  const trail = runs.length ? h("details", { style: "margin-top:22px" },
    h("summary", null, `How this set was made: 4 agents, ${runs.filter(r => r.status === "done").length} steps done, ${runs.filter(r => r.status === "skipped").length} skipped`),
    h("ol", { class: "trace" }, runs.map(runItem))) : null;
  const foot = h("p", { class: "hint", style: "color:var(--muted);font-size:.86rem;margin-top:26px" }, `Written by ${j.model || "the model"} through ${j.provider}. ${fmt(j.llm_calls)} request${j.llm_calls === 1 ? "" : "s"}, ${fmt(j.tokens)} tokens. `,
    h("a", { href: "#/library" }, "Open the library"), " · ", h("button", { class: "btn small danger", type: "button", onclick: async () => { if (confirm("Remove this question set from the library?")) { await api("/api/jobs/" + j.id, { method: "DELETE" }); location.hash = "#/library"; } } }, "Remove this set"));
  show(root, ...head, sum, reviewBar, note, bulk, tabs, toolbar, list, trail, foot, j.llm_warnings && j.llm_warnings.length ? h("p", { class: "hint", style: "color:var(--muted);font-size:.84rem" }, "Model notes: " + j.llm_warnings.slice(0, 3).join(" ")) : null);
  draw(); drawTabs();
}
function whyBox(q) {
  const rs = q.plain_reasons && q.plain_reasons.length ? q.plain_reasons : (q.trust_reasons || []).slice(0, 3);
  if (!rs.length) return null;
  const title = { ai_verified: "Why it is ready", approved: "Status", unverified: "Why it needs your check", failed: "Why it failed", reported: "Status" }[q.trust] || "Why";
  return h("div", { class: "why-box " + q.trust }, h("b", null, title), h("ul", null, rs.map(r => h("li", null, r))));
}
function qCard(q, n, redraw) {
  const [dl, glyph] = DECISION[q.decision] || [q.decision, "?"];
  const opts = h("ul", { class: "opts" }, "ABCD".split("").map(l => h("li", { class: view.answers && l === q.key ? "key" : "" },
    h("span", { class: "lt" }, l), h("span", null, q.options[l]), view.answers && l === q.key ? h("span", { class: "pill machine_verified" }, "✓ Key") : null,
    view.answers && q.distractor_rationales[l] ? h("span", { class: "why" }, (l === q.key ? "Why correct: " : "Why a pupil might pick it: ") + q.distractor_rationales[l]) : null)));
  const issues = q.checks.filter(c => c.level !== "pass");
  const mark = c => h("li", null, h("span", { class: "m " + c.level }, c.level === "pass" ? "✓" : c.level === "warn" ? "!" : "✕"), h("span", null, h("b", null, c.name.replace(/_/g, " ")), c.msg ? ": " + c.msg : ""));
  const marks = issues.length ? h("ul", { class: "marks" }, issues.map(mark)) : h("p", { class: "hint", style: "color:var(--green);font-size:.9rem;margin-top:10px" }, "✓ All automatic checks passed.");
  const pg = e => e.page_start ? (e.page_end && e.page_end !== e.page_start ? ` pp. ${e.page_start}-${e.page_end}` : ` p. ${e.page_start}`) : "";
  const ev = (q.evidence || []).map(e => { const url = e.url || ""; const name = e.doc_ref || url || e.chunk_id;
    return h("div", null, h("b", null, e.supports ? "Evidence (states the answer): " : "Evidence (related): "),
      url.startsWith("http") ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, name) : name, pg(e),
      e.linked_by === "code" ? " · found by code" : "", e.relevance != null ? ` · relevance ${Math.round(e.relevance * 100)}%` : "",
      e.excerpt ? h("blockquote", null, "“" + e.excerpt + "”") : null); });
  const gnd = (q.verification || {}).grounding;
  if (gnd) ev.unshift(h("div", null, h("b", null, "Grounding: "), gnd.status === "supported" ? "the answer is stated in a source" : gnd.status === "weak" ? "sources are related but do not state the answer" : "no supporting source passage",
    gnd.required ? "" : " (not required: the answer is recomputed by code)"));
  const why = whyBox(q);
  const audit = h("details", null, h("summary", null, "Audit trail"), h("div", { class: "audit" },
    h("div", null, h("b", null, "Objective: "), q.curriculum_statement_text, q.curriculum_statement_verified ? " (matched the official text)" : " (not verified against an official text)"),
    q.computation ? h("div", null, h("b", null, "Code recomputed: "), q.computation) : h("div", null, "No machine-checkable computation."),
    q.blind_answer != null ? h("div", null, h("b", null, "Blind solver answered: "), q.blind_answer) : null,
    q.judge ? h("div", null, h("b", null, "Judge: "), `one correct option ${q.judge.exactly_one_correct_option ? "yes" : "no"}, explanation supports key ${q.judge.explanation_supports_key ? "yes" : "no"}, fit ${q.judge.year_group_fit}`) : null,
    q.policy_version ? h("div", null, h("b", null, "Policy: "), `judged under verification policy ${q.policy_version}`) : null,
    h("div", null, h("b", null, "Overlap with sources: "), Math.round((q.overlap_with_sources || 0) * 100) + "%"), ...ev, h("div", null, h("b", null, "Checks: "), q.checks.map(c => `${c.name} ${c.level}`).join(", "))));
  const so = q.second_opinion;
  const aiBox = so ? h("div", { class: "ai " + so.label }, h("span", { class: "aitag" }, so.label === "pass" ? "AI review: pass" : so.label === "doubtful" ? "AI review: doubtful" : "AI review: fail"),
    h("span", { class: "airs" }, so.reason || ""), so.quote ? h("blockquote", null, "“" + so.quote + "”" + (so.page ? ` (${so.page})` : "")) : null) : null;
  const note = h("input", { type: "text", placeholder: "Reviewer note (optional)", "aria-label": "Reviewer note", value: q.review_note || "" });
  const setRev = async s => { try { const res = await api(`/api/questions/${q.row_id}/review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: s, note: note.value }) }); q.review_status = s; q.review_note = note.value; if (res && res.trust) { q.trust = res.trust; q.trust_reasons = res.reasons; } redraw(); } catch (e) { toast(e.message); } };
  const review = q.decision === "rejected" ? null : h("div", { class: "review" }, h("button", { class: "btn small", type: "button", onclick: () => setRev("approved") }, q.review_status === "approved" ? "✓ Approved" : "Approve"),
    h("button", { class: "btn small danger", type: "button", onclick: () => setRev("rejected") }, q.review_status === "rejected" ? "Rejected" : "Reject"), q.review_status !== "pending" ? h("button", { class: "btn small ghost", type: "button", onclick: () => setRev("pending") }, "Reset") : null, q.trust === "reported" ? null : h("button", { class: "btn small ghost", type: "button", onclick: () => reportQ(q, redraw) }, "Report wrong answer"), note);
  return h("article", { class: "q", "aria-label": "Question " + n },
    h("div", { class: "gutter" }, h("span", { class: "num" }, n), h("span", { class: "stamp " + q.decision, title: dl }, glyph)),
    h("div", null, h("p", { class: "stem" }, q.stem), opts, view.answers ? h("p", { class: "expl" }, q.explanation) : null,
      h("div", { class: "meta" }, h("span", { class: "pill " + q.trust }, TRUST[q.trust][0]), q.review_status === "approved" ? h("span", { class: "pill approved" }, "Approved by you") : null, q.review_status === "rejected" ? h("span", { class: "pill rej" }, "Rejected by you") : null, h("span", { style: "color:var(--muted);font-size:.84rem" }, q.difficulty)),
      aiBox, why, marks, audit, review));
}

/* ---------- library ---------- */
/* ---------- book page ---------- */
async function viewBook(id) {
  setNav("library"); const root = h("div", { class: "page" }), top = h("div"), qbox = h("div"); root.append(top, qbox); $main.replaceChildren(root);
  let level = "all", shown = false, limit = 30;
  async function questions() {
    qbox.replaceChildren(); if (!shown) return;
    const qs = await api(`/api/books/${id}/questions` + (level !== "all" ? "?level=" + level : ""));
    const chips = h("div", { class: "chips", role: "group", "aria-label": "Level" }, [["all", "All levels"], ["Easy", "Easy"], ["Medium", "Medium"], ["Hard", "Hard"]].map(([k, l]) => h("button", { class: "chip", type: "button", "aria-pressed": String(level === k), onclick: () => { level = k; limit = 30; questions(); } }, l)));
    const tools = h("div", { class: "toolbar" }, chips, h("span", { class: "sp" }), h("label", { class: "switch" }, h("input", { type: "checkbox", checked: view.answers, onchange: e => { view.answers = e.target.checked; questions(); } }), "Show answers"));
    const list = h("div"); let last = "";
    qs.slice(0, limit).forEach((q, i) => { const tag = `${q.section} · pages ${q.pages} · ${q.level}`; if (tag !== last) { list.append(h("h3", { class: "sechead" }, tag)); last = tag; } list.append(qCard(q, i + 1, () => questions())); });
    qbox.append(h("h2", { style: "margin-top:28px" }, `Questions saved so far (${qs.length})`), tools, qs.length ? list : h("p", { class: "empty" }, "No questions saved yet."),
      qs.length > limit ? h("button", { class: "btn ghost", type: "button", onclick: () => { limit += 30; questions(); } }, `Show ${Math.min(30, qs.length - limit)} more`) : null);
  }
  async function load() {
    let b; try { b = await api("/api/books/" + id); } catch (e) { show(top, ...errorView("This book could not be opened", e.message.replace(/\.$/, "") + ". It may have been deleted, or the app was restarted with a different library.")); return; }
    const pr = b.progress, total = Math.max(1, pr.total), finished = pr.done + pr.skipped, active = b.status === "queued" || b.status === "running";
    const resume = h("button", { class: "btn", type: "button", onclick: async ev => { ev.target.disabled = true; try { await api(`/api/books/${id}/resume`, { method: "POST" }); toast("Continuing from the first unfinished section."); load(); } catch (e) { toast(e.message); ev.target.disabled = false; } } }, b.status === "done_with_errors" ? "Retry the failed sections" : "Resume now");
    const idxs = [...new Set(b.sections.map(x => x.idx))], current = b.sections.find(x => x.status === "running");
    const statusBox = active ? h("div", { class: "live" }, h("span", { class: "pulse", "aria-hidden": "true" }), h("div", null, h("b", null, current ? `Working on: ${current.title}` : "Waiting in the queue"), h("p", { "aria-live": "polite" }, `${finished} of ${pr.total} finished. You can close this page: the book keeps going and continues after a restart.`)))
      : b.status === "paused" ? h("div", { class: "note warn" }, h("p", null, b.note), h("div", { class: "actions tight" }, resume))
      : b.status === "done_with_errors" ? h("div", { class: "note warn" }, h("p", null, b.note), h("div", { class: "actions tight" }, resume))
      : h("p", { class: "note good" }, b.note || "Finished.");
    const stat = (l, n) => h("div", { class: "stat" }, h("b", null, fmt(n)), h("span", null, l));
    const dl = pr.questions ? h("div", { class: "actions tight" }, h("a", { class: "btn small", href: `#/paper/book/${id}` }, "Question paper"), h("a", { class: "btn small ghost", href: `/api/books/${id}/export?format=csv&ready_only=true` }, "Download ready questions (CSV)"), h("a", { class: "btn small ghost", href: `/api/books/${id}/export?format=csv` }, "All saved (CSV)"), h("a", { class: "btn small ghost", href: `/api/books/${id}/export?format=json` }, "JSON"),
      h("button", { class: "btn small ghost", type: "button", onclick: () => { shown = !shown; questions(); } }, "Show or hide questions")) : null;
    const mk = x => h("a", { class: "cs " + x.status, href: x.job_id && x.status === "done" ? "#/job/" + x.job_id : null, title: x.note || x.status }, x.level + " ", x.status === "done" ? "✓" : x.status === "running" ? "…" : x.status === "failed" ? "!" : x.status === "skipped" ? "–" : "·");
    const rows = h("ol", { class: "secrows" }, idxs.map(i => { const ss = b.sections.filter(x => x.idx === i); return h("li", null, h("span", { class: "st" }, ss[0].title), h("span", { class: "pg" }, "pages " + ss[0].pages), h("span", { class: "cs-list" }, ss.map(mk))); }));
    const reusedNote = sessionStorage.getItem("book-existing:" + id) ? (sessionStorage.removeItem("book-existing:" + id), h("p", { class: "note info" }, "You have made this book before. Finished sections come straight from your library with no tokens, and the rest continues.")) : null;
    show(top, h("div", { class: "pagehead" }, h("h1", null, b.file_name), h("p", { class: "lede" }, `${b.n_pages} pages · ${b.params.subject}, ${b.params.year_group} · ${b.params.n_questions} per level per section` + (b.params.topic ? ` · focus: ${b.params.topic}` : ""))),
      reusedNote, h("div", { class: "pbar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(pr.total), "aria-valuenow": String(finished) }, h("span", { style: `width:${Math.round(100 * finished / total)}%` })),
      statusBox, h("div", { class: "sum", style: "margin-top:16px" }, stat("Parts finished", finished), stat("Questions saved", pr.questions), stat("Model calls", pr.calls), stat("Tokens used", pr.tokens)), dl,
      h("h2", { style: "margin-top:26px" }, "Sections"), rows,
      h("p", { class: "hint", style: "color:var(--muted);font-size:.86rem;margin-top:22px" }, h("a", { href: "#/library" }, "Open the library"), " · ", h("button", { class: "btn small danger", type: "button", onclick: async () => { if (confirm("Remove this book and every question made for it?")) { await api("/api/books/" + id, { method: "DELETE" }); location.hash = "#/library"; } } }, "Remove this book")));
    if (shown) questions();
    if (active) poll = setTimeout(load, 2500); refreshSidebar();
  }
  load();
}
async function viewLibrary() {
  setNav("library"); const root = h("div", { class: "page" }); const list = h("ul", { class: "rows" }); let kind = "all";
  const search = h("input", { type: "text", id: "q", placeholder: "Search by subject, topic or file name", "aria-label": "Search the library" });
  const filters = h("div", { class: "filters", role: "group", "aria-label": "Filter by source" });
  const KINDS = [["all", "All"], ["uk", "UK curriculum"], ["pdf", "PDF"], ["field", "Field or book"]];
  root.append(h("div", { class: "pagehead" }, h("h1", null, "Library"), h("p", { class: "lede" }, "Every set you have made, with its audit trail. Opening one costs nothing.")), h("div", { class: "search" }, search), filters, list);
  $main.replaceChildren(root);
  const paintFilters = () => filters.replaceChildren(...KINDS.map(([k, l]) => h("button", { type: "button", class: "chip", "aria-pressed": String(kind === k), onclick: () => { kind = k; paintFilters(); draw(); } }, l)));
  const booksBox = h("ul", { class: "rows" }); list.before(booksBox);
  async function drawBooks() {
    let bs = []; try { bs = await api("/api/books"); } catch (_) {}
    const qn = search.value.trim().toLowerCase(); bs = bs.filter(b => (kind === "all" || kind === "pdf") && (!qn || (b.file_name + " " + b.params.subject).toLowerCase().includes(qn))); booksBox.replaceChildren();
    for (const b of bs) { const p = b.progress, fin = p.done + p.skipped;
      booksBox.append(h("li", null, h("a", { class: "row", href: "#/book/" + b.id }, h("span", { class: "ico" }, "Book"), h("span", null, h("span", { class: "t" }, b.file_name), h("span", { class: "s" }, `Whole book, ${b.n_pages} pages. ${fin} of ${p.total} parts finished, ${p.questions} questions saved. ` + ({ paused: "Paused.", queued: "In progress.", running: "In progress.", done: "Finished.", done_with_errors: "Finished with errors." }[b.status] || ""))),
        h("span", { class: "r" }, new Date(b.created_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }), h("br"), fmt(p.tokens) + " tokens")))); }
  }
  async function draw() {
    drawBooks();
    const all = await api("/api/jobs?q=" + encodeURIComponent(search.value)); const rows = all.filter(r => kind === "all" || r.mode === kind); list.replaceChildren();
    if (!rows.length && !booksBox.children.length) { list.append(h("li", { class: "empty" }, search.value || kind !== "all" ? "Nothing matches. Try a different search or filter." : [h("p", null, "Your library is empty."), h("div", { class: "actions", style: "justify-content:center" }, h("a", { class: "btn", href: "#/new" }, "Create your first set"))])); return; }
    // the Easy / Medium / Hard jobs of one request are ONE entry
    const ORDER = { Easy: 0, Medium: 1, Hard: 2 }, groups = [], byGid = {};
    for (const r of rows) {
      if (r.gid && byGid[r.gid]) { byGid[r.gid].push(r); continue; }
      const g = [r]; if (r.gid) byGid[r.gid] = g; groups.push(g);
    }
    for (const g of groups) {
      g.sort((a, b) => (ORDER[a.difficulty] ?? 9) - (ORDER[b.difficulty] ?? 9)); const r = g[0];
      const doneJobs = g.filter(x => x.status === "done"), running = g.some(x => x.status === "queued" || x.status === "running"), failed = g.filter(x => x.status === "error");
      const nq = doneJobs.reduce((n, x) => n + (x.n_have || 0), 0), nr = doneJobs.reduce((n, x) => n + (x.ready ?? (x.counts || {}).machine_verified ?? 0), 0);
      const lv = g.map(x => x.difficulty + (x.status === "error" ? " (stopped)" : x.status !== "done" ? " (…)" : "")).join(" · ");
      const st = running ? `In progress. ${nq ? nq + " questions so far." : ""}` : doneJobs.length ? `${nq} questions, ${nr} ready to use` + (failed.length ? `. ${failed.length} level stopped with an error` : "") : "Stopped with an error";
      list.append(h("li", null, h("a", { class: "row", href: "#/job/" + r.id }, h("span", { class: "ico" }, { pdf: "PDF", field: "Any", uk: "UK" }[r.mode] || "?"),
        h("span", null, h("span", { class: "t" }, r.title), h("span", { class: "s" }, `${{ pdf: "Your PDF", field: "Field or book", uk: "UK curriculum" }[r.mode] || r.mode} · ${lv}. ${st}`)),
        h("span", { class: "r" }, new Date(g.reduce((a, x) => x.created_at > a ? x.created_at : a, r.created_at)).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }), h("br"), fmt(g.reduce((n, x) => n + (x.tokens || 0), 0)) + " tokens"))));
    }
  }
  let t; search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(draw, 200); }); paintFilters(); draw(); refreshSidebar();
}

/* ---------- home ---------- */
function viewHome(scrollTo) {
  setNav(scrollTo ? "how" : "home");
  const root = h("div", { class: "home" });
  // hero: one finished question and the checks it passed before it was marked ready
  const OPTS = [["A", "Oxygen", true], ["B", "Carbon dioxide", false], ["C", "Nitrogen", false], ["D", "Hydrogen", false]];
  const LEDGER = [["Second AI answered it blind", "A different model, without the key, chose A."], ["Reviewer checked every option", "B, C and D are each wrong for a stated reason."],
    ["Proof found in your file", "\u201cOxygen is released as a by-product\u2026\u201d"]];
  const tk = () => h("span", { class: "tk", "aria-hidden": "true" }, svg(TICK, 13, 3));
  const demo = h("div", { class: "demo", "aria-label": "Example of a checked question" },
    h("div", { class: "demo-q" }, h("span", { class: "tag" }, h("b", { class: "extag" }, "Example"), "Year 7 Science, easy level"),
      h("p", { class: "stem" }, "Which gas is released as a by-product of photosynthesis?"),
      h("ul", null, OPTS.map(([l, t, ok]) => h("li", { class: ok ? "key" : "" }, h("span", { class: "lt" }, l), h("span", null, t), h("span", { class: "mk" }, ok ? "Answer" : ""))))),
    h("ul", { class: "ledger" }, LEDGER.map(([a, b]) => h("li", null, tk(), h("span", null, a, h("small", null, b)))),
      h("li", { class: "ready" }, tk(), h("span", null, "Ready to use"))));
  const wrap = h("div", { class: "wrap" });
  root.append(h("section", { class: "hero" }, h("div", { class: "hero-in" },
    h("div", null, h("h1", null, "Multiple-choice questions for UK classrooms, checked before you use them."),
      h("p", { class: "lede" }, "Upload a PDF, pick a subject and year, or just describe what you need. Four agents write the questions, then check every answer. Ask again later and it comes straight from your library."),
      h("div", { class: "actions" }, h("a", { class: "btn big", href: "#/new" }, "Create questions"), h("a", { class: "btn big ghost", href: "#/new", onclick: () => { sessionStorage.setItem("mode", "pdf"); sessionStorage.setItem("openForm", "1"); } }, "Upload a PDF")),
      h("ul", { class: "facts" }, ["National Curriculum for England, Years 1 to 13", "Easy, medium and hard levels", "Repeat requests use no tokens"].map(t => h("li", null, svg(TICK, 16, 2.4), t)))),
    demo)));
  const START = [["Your own material", "Upload a PDF", "Textbook chapters, notes or worksheets. Questions come only from your file, and each carries the sentence that proves the answer.", "pdf"],
    ["The UK curriculum", "Choose year, subject and topic", "Years 1 to 13 of the National Curriculum for England. Maths is matched word for word to GOV.UK and every answer is recomputed in code.", "uk"],
    ["Any other subject", "Name a field or book", "From beginner to postgraduate. Facts are researched from the web, and every question is marked unverified until a check or a person confirms it.", "field"]];
  wrap.append(h("section", { class: "sect" }, h("h2", null, "Start from what you have"), h("div", { class: "starts" }, START.map(([a, b, c, m]) =>
    h("a", { class: "start", href: "#/new", onclick: () => { sessionStorage.setItem("mode", m); sessionStorage.setItem("openForm", "1"); } }, h("div", null, h("h3", null, a), h("p", null, b)), h("p", null, c), h("span", { class: "go" }, "Start"))))));
  const STEPS = [["Reader", "Reads your file or request, fingerprints it, and splits it into evidence.", "The file fingerprint, its text and its evidence chunks."],
    ["Curriculum scout", "For curriculum and subject requests, finds the official objectives and the sources.", "Objectives, research and source details, so nothing is researched twice."],
    ["Writer", "Searches the evidence and writes questions with answers in small batches.", "Questions, answers and the search vectors."],
    ["Verifier", "Serves repeats from the database. Otherwise checks each new question and labels it.", "Every check result and the trust label of each question."]];
  wrap.append(h("section", { class: "sect", id: "how" }, h("h2", null, "What happens to a request"), h("p", { class: "lede" }, "Four agents, each with one job. Each step saves its work in one database, so the same request later costs nothing."),
    h("ol", { class: "seq", style: "list-style:none;padding:0" }, STEPS.map(([n, d, st], i) => h("li", { class: "step" }, h("span", { class: "n" }, String(i + 1)), h("h3", null, n), h("p", null, d), h("p", { class: "stores" }, "Saves: " + st))))));
  const CHECKS = [["Maths proved by code", "Every maths answer is recomputed in code (fractions, roots, powers, π and trigonometry, with the rounding the question asks for), so a model cannot talk its way past it."], ["A second model", "A different AI from the writer answers the question without seeing the key, then another reviews it."],
    ["Right level, no repeats", "Questions about the curriculum itself, content beyond the year group and the same question in other words are removed by code."], ["You decide the rest", "Anything a check could not confirm waits for you in Review mode: one question at a time, with the reason in plain words."],
    ["A quoted proof", "For PDFs, the reviewer must quote the sentence that proves the answer, and code confirms the quote is in your file."], ["Your report button", "Anyone can report a wrong answer. It leaves the ready list and is never reused."]];
  wrap.append(h("section", { class: "sect" }, h("h2", null, "What “ready to use” means"), h("p", { class: "lede" }, "A question is marked ready only after it passes the checks that apply to it."),
    h("div", { class: "checklist" }, CHECKS.map(([a, b]) => h("div", { class: "check" }, svg(TICK, 22, 2.4), h("div", null, h("b", null, a), h("span", null, b))))),
    h("p", { class: "caveat" }, "AI-verified is not a guarantee. For exams and other high-stakes use, read the questions before you use them.")));
  const pol = h("section", { class: "sect", id: "policy" }, h("h2", null, "Verification policy"));
  wrap.append(pol);
  api("/api/policy").then(p => {
    pol.append(h("p", { class: "lede" }, `The labels below come straight from the rules the app applies (policy ${p.version}). The first one that fits a question is the one it gets.`),
      h("dl", { class: "rules" }, p.rules.flatMap(r => [h("dt", null, r.name), h("dd", null, r.text)])));
  }).catch(() => pol.remove());
  const sl = h("section", { class: "sect" }, h("h2", null, "Your library"));
  wrap.append(sl);
  api("/api/stats").then(st => {
    if (!st.jobs) { sl.append(h("p", { class: "lede" }, "Nothing here yet. Your first set takes about a minute."), h("div", { class: "actions" }, h("a", { class: "btn", href: "#/new" }, "Create your first set"))); return; }
    const figs = [["Question sets", st.jobs], ["Questions stored", st.questions], ["Approved by you", st.approved], ["Repeat requests served free", st.reuse_count], ["Tokens saved", st.tokens_saved]].filter(([, v], i) => i < 2 || v > 0);
    sl.append(h("div", { class: "band" }, figs.map(([l, v]) => h("div", null, h("b", null, fmt(v)), h("span", null, l)))),
      h("div", { class: "actions" }, h("a", { class: "btn ghost", href: "#/library" }, "Open the library")));
  }).catch(() => sl.remove());
  const QA = [["Can I upload a textbook?", "Upload material you have the right to use. Your file stays on this computer, and its text is sent to the model providers only to write and check questions. Keep generated questions for your own teaching."],
    ["Which curriculum does it follow?", "One national framework: the National Curriculum for England, Years 1 to 11, plus the Department for Education subject content for Years 12 and 13. School schemes and exam-board specifications are not used."],
    ["How accurate are the questions?", "Maths answers are recomputed in code. Other answers are checked by a second model and, for PDFs, against a quoted sentence from your file. That catches most mistakes but not all, so read the questions and report any wrong answer."],
    ["Why are some questions unverified?", "A question stays unverified when no check could confirm it, for example a subject with no official text to compare against. It is kept out of the ready list, but you can still review and approve it yourself."],
    ["Do I need an account?", "Not today. The app runs on your computer and keeps its library in one local database."]];
  wrap.append(h("section", { class: "sect" }, h("h2", null, "Questions people ask"), h("div", { class: "faq" }, QA.map(([q, a]) => h("details", null, h("summary", null, q), h("p", null, a))))));
  wrap.append(h("section", { class: "cta-end" }, h("h2", null, "Make a set of questions in a few minutes."), h("a", { class: "btn big", href: "#/new" }, "Create questions")));
  root.append(wrap); $main.classList.add("wide"); $main.replaceChildren(root);
  if (scrollTo) requestAnimationFrame(() => document.getElementById(scrollTo)?.scrollIntoView({ behavior: "smooth" }));
}

/* ---------- status ---------- */
async function viewStatus() {
  setNav("status"); const root = h("div", { class: "page" }); $main.replaceChildren(root);
  root.append(h("div", { class: "pagehead" }, h("h1", null, "Status"), h("p", { class: "lede" }, "Which model providers are available, what the library holds, and how much you have saved.")));
  let hl, st; try { [hl, st] = await Promise.all([api("/api/health"), api("/api/stats")]); } catch (e) { root.append(h("p", { class: "note bad" }, e.message)); return; }
  const cards = h("div", { class: "cards" });
  for (const p of hl.providers || []) {
    const state = !p.key_configured ? ["bad", "No key set"] : p.blocked_until ? ["warn", "Paused"] : ["ok", "Ready"];
    const card = h("div", { class: "card" }, h("h3", null, h("span", { class: "sdot " + state[0] }), p.label, h("span", { class: "hint", style: "font-weight:500" }, state[1])),
      h("dl", { class: "kv" }, h("dt", null, "Model"), h("dd", null, p.model), h("dt", null, "Web search"), h("dd", null, p.web_search ? "Yes" : "No"), h("dt", null, "Requests today"), h("dd", null, fmt(p.calls_today)), h("dt", null, "Tokens today"), h("dd", null, fmt(p.tokens_today))));
    if (p.blocked_until) card.append(h("p", { class: "hint", style: "margin-top:10px" }, p.reason + ". Paused until " + new Date(p.blocked_until).toLocaleString("en-GB") + "."),
      h("div", { class: "actions tight" }, h("button", { class: "btn small ghost", type: "button", onclick: async ev => { ev.target.disabled = true; try { await api(`/api/providers/${p.name}/unblock`, { method: "POST" }); toast("Resumed. Try again."); viewStatus(); refreshSidebar(); } catch (e) { toast(e.message); ev.target.disabled = false; } } }, "Resume now")));
    if (!p.key_configured) card.append(h("p", { class: "hint", style: "margin-top:10px" }, "Add the key to the .env file and restart the app."));
    cards.append(card);
  }
  root.append(h("h2", { style: "margin-top:8px;font-size:1.25rem" }, "Model providers"), cards);
  const lib = h("div", { class: "cards" },
    h("div", { class: "card" }, h("h3", null, "Library"), h("dl", { class: "kv" }, [["Question sets", st.jobs], ["Questions stored", st.questions], ["Approved by you", st.approved], ["Waiting for review", st.pending]].flatMap(([k, v]) => [h("dt", null, k), h("dd", null, fmt(v))]))),
    h("div", { class: "card" }, h("h3", null, "Saved work"), h("dl", { class: "kv" }, [["Documents remembered", st.docs_stored], ["Topics researched", st.evidence_cached], ["Search vectors", st.vectors_stored], ["Repeat requests served", st.reuse_count]].flatMap(([k, v]) => [h("dt", null, k), h("dd", null, fmt(v))]))),
    h("div", { class: "card" }, h("h3", null, "Tokens"), h("dl", { class: "kv" }, [["Spent", st.tokens_spent], ["Saved by reuse", st.tokens_saved], ["Model requests", st.api_calls]].flatMap(([k, v]) => [h("dt", null, k), h("dd", null, fmt(v))]))),
    h("div", { class: "card" }, h("h3", null, "Engine"), h("dl", { class: "kv" }, h("dt", null, "Evidence search model"), h("dd", null, hl.embed_model || "auto"), h("dt", null, "Jobs waiting"), h("dd", null, fmt(hl.queue)), h("dt", null, "Request cap per job"), h("dd", null, fmt(hl.max_api_calls_per_job)))));
  root.append(h("h2", { style: "margin-top:30px;font-size:1.25rem" }, "Library and savings"), lib);
}

/* ---------- quality benchmark ---------- */
async function viewQuality() {
  setNav("quality"); const root = h("div", { class: "page" }); $main.replaceChildren(root);
  root.append(h("div", { class: "pagehead" }, h("h1", null, "Quality benchmark"),
    h("p", { class: "lede" }, "How far can you trust \u201cAI-verified\u201d? Judge stored questions yourself, without seeing what the AI checks said, and the app compares your verdicts with the checks. No tokens are used.")));
  const labelBox = h("section", { class: "card", style: "margin-bottom:28px" }), results = h("section");
  root.append(labelBox, results);
  const skipped = new Set();
  const pct = r => r.pct == null ? "n/a" : `${r.pct}%`;
  const ci = r => r.pct == null ? "nothing labelled yet" : `${r.k} of ${r.n} · 95% range ${r.ci95[0]}\u2013${r.ci95[1]}%`;

  async function drawNext() {
    let q; try { q = await api("/api/benchmark/next?skip=" + encodeURIComponent([...skipped].join(","))); } catch (e) { labelBox.replaceChildren(h("p", { class: "note bad" }, e.message)); return; }
    if (q.done) { labelBox.replaceChildren(h("h2", null, "Nothing left to label"), h("p", { class: "hint" }, `You have labelled ${q.labelled} questions` + (skipped.size ? ` and skipped ${skipped.size} in this visit.` : ". Make more sets to label more."))); return; }
    const reason = h("input", { type: "text", placeholder: "Why (optional): e.g. B is also correct", style: "width:100%;margin-top:10px" });
    const send = async lab => { try { await api("/api/benchmark/label", { method: "POST", body: JSON.stringify({ fp: q.fp, label: lab, reason: reason.value }), headers: { "Content-Type": "application/json" } }); } catch (e) { alert(e.message); return; } drawNext(); drawResults(); };
    labelBox.replaceChildren(
      h("p", { class: "hint", style: "margin:0 0 6px" }, `Question to judge · ${q.subject} · ${q.year_group || ""} · ${{ pdf: "from a PDF", field: "field or book", uk: "UK curriculum" }[q.mode] || q.mode} · ${q.remaining} not yet labelled · ${q.labelled} labelled`),
      h("h2", { style: "font-size:1.2rem;margin:4px 0 12px" }, q.stem),
      h("ol", { type: "A", style: "margin:0 0 10px 1.2em" }, "ABCD".split("").map(L => h("li", { style: L === q.key ? "font-weight:700" : "" }, q.options[L], L === q.key ? "  \u2190 marked answer" : ""))),
      q.explanation ? h("p", { class: "hint" }, h("b", null, "Explanation: "), q.explanation) : null,
      reason,
      h("div", { class: "actions tight", style: "margin-top:12px" },
        h("button", { class: "btn small", type: "button", onclick: () => send("correct") }, "Correct"),
        h("button", { class: "btn small danger", type: "button", onclick: () => send("wrong") }, "Wrong answer"),
        h("button", { class: "btn small ghost", type: "button", onclick: () => send("flawed") }, "Flawed (ambiguous or badly written)"),
        h("button", { class: "btn small ghost", type: "button", onclick: () => { skipped.add(q.fp); drawNext(); } }, "Skip")),
      h("p", { class: "hint", style: "margin-top:10px;font-size:.84rem" }, "Wrong: the marked answer is wrong, or another option is also right. Flawed: the answer is right but you would not give this question to pupils."));
  }

  async function drawResults() {
    let r, runs; try { [r, runs] = await Promise.all([api("/api/benchmark"), api("/api/benchmark/runs")]); } catch (e) { results.replaceChildren(h("p", { class: "note bad" }, e.message)); return; }
    const tile = (title, x, note) => h("div", { class: "card" }, h("h3", null, title), h("p", { style: "font-size:2rem;font-weight:700;margin:6px 0" }, pct(x)), h("p", { class: "hint" }, ci(x)), h("p", { class: "hint", style: "font-size:.84rem" }, note));
    const note = h("input", { type: "text", placeholder: "Note for this run, e.g. after switching Mistral model", style: "flex:1;min-width:220px" });
    show(results,
      h("h2", { style: "font-size:1.25rem" }, `Results · ${r.labelled} labelled · policy ${r.policy_version}`),
      ...r.warnings.map(w => h("p", { class: "note warn" }, w)),
      h("div", { class: "cards" },
        tile("Precision of AI-verified", r.precision_ai_verified, "Of the questions the checks verified, how many you judged correct. The number that matters most."),
        tile("Bad questions caught", r.bad_caught, "Of the wrong or flawed questions, how many the checks kept out of \u201cReady to use\u201d."),
        tile("Correct ones held back", r.correct_held_back, "Correct questions the checks did not verify. Each one goes to a person to check."),
        tile("Correct ones rejected", r.correct_failed, "Correct questions the checks marked as failed.")),
      r.missed.length ? h("div", { class: "card", style: "margin-top:18px" }, h("h3", null, "Missed: bad questions the checks verified"), h("ul", null, r.missed.map(m => h("li", null, `[${m.label}, ${m.subject}] ${m.stem}`, m.human_reason ? h("span", { class: "hint" }, " \u2014 " + m.human_reason) : null)))) : null,
      Object.keys(r.caught_by).length ? h("div", { class: "card", style: "margin-top:18px" }, h("h3", null, "What caught the bad questions"), h("dl", { class: "kv" }, Object.entries(r.caught_by).flatMap(([k, v]) => [h("dt", null, k), h("dd", null, String(v))]))) : null,
      Object.keys(r.by_subject).length ? h("div", { class: "card", style: "margin-top:18px" }, h("h3", null, "By subject"), h("dl", { class: "kv" }, Object.entries(r.by_subject).flatMap(([k, b]) => [h("dt", null, `${k} (${b.labelled})`), h("dd", null, `precision ${pct(b.precision_ai_verified)} · bad caught ${pct(b.bad_caught)}`)]))) : null,
      h("p", { class: "hint", style: "margin-top:14px" }, `Cost: ${r.cost.tokens_per_ai_verified ?? "n/a"} tokens per AI-verified question (${r.cost.tokens_spent} tokens, ${r.cost.ai_verified_questions} verified).`),
      h("div", { class: "actions", style: "margin-top:18px;flex-wrap:wrap" }, note,
        h("button", { class: "btn", type: "button", disabled: !r.labelled, onclick: async () => { await api("/api/benchmark/runs", { method: "POST", body: JSON.stringify({ note: note.value }), headers: { "Content-Type": "application/json" } }); drawResults(); } }, "Save this result"),
        h("a", { class: "btn ghost", href: "/api/benchmark/report.md" }, "Download report (.md)")),
      runs.length ? h("div", { class: "card", style: "margin-top:18px" }, h("h3", null, "Saved runs"), h("dl", { class: "kv" }, runs.flatMap(x => [h("dt", null, `${x.at.slice(0, 16).replace("T", " ")} · policy ${x.policy_version}`), h("dd", null, `${x.labelled} labelled · precision ${pct(x.precision_ai_verified)} · bad caught ${pct(x.bad_caught)}${x.note ? " · " + x.note : ""}`)]))) : null);
  }
  drawNext(); drawResults();
}

/* ---------- your data ---------- */
function viewPrivacy() {
  setNav(""); const root = h("div", { class: "page" });
  root.append(h("div", { class: "pagehead" }, h("h1", null, "Your data"), h("p", { class: "lede" }, "What is stored, where it lives, and what leaves your computer.")),
    h("div", { class: "prose" },
      h("h2", null, "What is stored"), h("p", null, "Everything lives in one SQLite file, data/library.sqlite3, and uploaded PDFs in data/uploads. It holds your question sets, the text of your documents, saved research, search vectors and the audit trail of each run."),
      h("h2", null, "What leaves your computer"), h("p", null, "To write and check questions, the app sends text from your document or research, plus the questions themselves, to the providers you configured (Groq, and Gemini, Mistral, NVIDIA or Hugging Face if you added their keys). Those providers have their own terms; on its free plan Mistral may use what it receives to train its models. Nothing else is sent."),
      h("h2", null, "Your keys"), h("p", null, "API keys are read from the .env file and never shown in the interface, the logs or the exports."),
      h("h2", null, "Removing things"), h("ul", null, h("li", null, "Remove a set from its page to delete its questions and audit trail."), h("li", null, "To remove uploaded PDFs, delete the files in data/uploads."), h("li", null, "To start fresh, stop the app and delete the data folder.")),
      h("h2", null, "Copyright"), h("p", null, "Upload material you have the right to use, and keep the generated questions for your own teaching.")));
  $main.replaceChildren(root);
}

/* ---------- question paper: all levels in one clean, numbered paper ---------- */
async function viewPaper(kind, id) {
  const st = { answers: true, include: "ready" };
  const base = `/api/${kind === "book" ? "books" : "jobs"}/${id}/paper`;
  const wrap = h("div", { class: "paper-view" });
  async function draw() {
    const p = await api(`${base}?include=${st.include}`);
    const controls = h("div", { class: "toolbar paper-controls" },
      h("label", { class: "switch" }, h("input", { type: "checkbox", checked: st.answers, onchange: e => { st.answers = e.target.checked; draw(); } }), "Show answers"),
      h("label", { class: "switch" }, h("input", { type: "checkbox", checked: st.include === "all", onchange: e => { st.include = e.target.checked ? "all" : "ready"; draw(); } }), "Include questions not yet checked"),
      h("span", { class: "sp" }),
      h("button", { class: "btn small", type: "button", onclick: () => window.print() }, "Print or save as PDF"),
      h("a", { class: "btn small ghost", href: `${base}?include=${st.include}&format=md&answers=${st.answers}` }, "Download (.md)"),
      h("a", { class: "btn small ghost", href: kind === "book" ? `#/book/${id}` : `#/job/${id}` }, "Back"));
    const head = [h("h1", null, p.title), h("p", { class: "paper-sub" }, h("b", null, "Topic: "), p.topic)];
    if (p.source) head.push(h("p", { class: "paper-sub" }, `Based on your uploaded PDF (${p.source})` + (p.coverage.length ? `, covering: ${p.coverage.join("; ")}.` : ".")));
    head.push(h("ul", { class: "paper-counts" }, Object.entries(p.counts).map(([l, c]) => h("li", null, `${c} ${l}`))));
    if (p.not_included_unchecked && p.include === "ready") head.push(h("p", { class: "hint no-print", style: "color:var(--muted);font-size:.9rem" },
      `${p.not_included_unchecked} more question${p.not_included_unchecked === 1 ? " is" : "s are"} not in this paper because nobody has checked ${p.not_included_unchecked === 1 ? "it" : "them"} yet. Approve them in the set, or tick "Include questions not yet checked".`));
    if (p.repeats_skipped) head.push(h("p", { class: "hint no-print", style: "color:var(--muted);font-size:.9rem" }, `${p.repeats_skipped} repeated question${p.repeats_skipped === 1 ? " was" : "s were"} left out (the same question appeared in two levels).`));
    const body = p.sections.map((sec, i) => h("section", { class: "paper-sec" }, h("h2", null, `Section ${i + 1}: ${sec.level} (Questions ${sec.first}–${sec.last})`),
      sec.questions.map(q => h("div", { class: "paper-q" }, h("p", { class: "paper-stem" }, h("b", null, `Q${q.n}. `), q.stem),
        h("ul", null, "ABCD".split("").map(L => h("li", null, `${L}. ${q.options[L]}`))),
        st.answers ? h("p", { class: "paper-ans" }, h("b", null, `Correct answer: ${q.key}. ${q.answer}`), q.trust !== "ai_verified" && q.trust !== "approved" ? h("span", { class: "no-print", style: "color:var(--muted);font-weight:400" }, "  (not yet checked)") : null) : null))));
    wrap.replaceChildren(controls, ...head, ...(p.total ? body : [h("p", { class: "note" }, "No questions are ready yet. Approve some in the set, or tick \"Include questions not yet checked\".")]));
  }
  $main.replaceChildren(wrap); await draw();
}

/* ---------- review mode: one question at a time, all levels of a set, keyboard shortcuts ---------- */
let KEYS = null;                                   // the current page's keyboard handler (removed on every route change)
async function viewReview(kind, id) {
  setNav("library");
  const root = h("div", { class: "page review-page" }); $main.replaceChildren(root);
  const j = await api("/api/jobs/" + id);
  const levels = j.levels && j.levels.length ? j.levels : [{ id: j.id, difficulty: j.params.difficulty }];
  const all = [];
  for (const l of levels) {
    const lj = l.id === j.id ? j : await api("/api/jobs/" + l.id);
    (lj.questions || []).forEach(q => { q._level = l.difficulty; q._job = l.id; all.push(q); });
  }
  let includeReady = false, i = 0; const done = { approved: 0, rejected: 0, reported: 0, skipped: 0 };
  const queue = () => all.filter(q => q.trust !== "failed" && q.trust !== "reported" && (includeReady ? true : q.trust === "unverified" && q.review_status === "pending"));
  let items = queue();
  async function decide(q, status, note) {
    try {
      if (status === "reported") { await api(`/api/questions/${q.row_id}/report`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: note || "Reported in review" }) }); q.trust = "reported"; }
      else { const r = await api(`/api/questions/${q.row_id}/review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status, note: note || "" }) }); q.review_status = status; if (r && r.trust) q.trust = r.trust; }
      done[status] = (done[status] || 0) + 1; i++; draw();
    } catch (e) { toast(e.message); }
  }
  function finished() {
    const n = done.approved + done.rejected + done.reported;
    return [h("h1", null, n ? "Review finished" : "Nothing to review"),
      h("p", { class: "lede" }, n ? `You approved ${done.approved}, rejected ${done.rejected} and reported ${done.reported}` + (done.skipped ? `, and skipped ${done.skipped}.` : ".") :
        "Every question in this set is either ready, failed or already decided by you."),
      h("div", { class: "actions" }, h("a", { class: "btn", href: `#/paper/job/${j.id}` }, "Open the question paper"), h("a", { class: "btn ghost", href: `#/job/${j.id}` }, "Back to the set"),
        !includeReady ? h("button", { class: "btn ghost", type: "button", onclick: () => { includeReady = true; items = queue(); i = 0; draw(); } }, "Also read the ready ones") : null)];
  }
  function draw() {
    if (i >= items.length) { root.replaceChildren(...finished()); return; }
    const q = items[i]; const note = h("input", { type: "text", placeholder: "Note (optional), for example what is wrong", "aria-label": "Note" });
    const ev = (q.evidence || []).find(e => e.supports && e.excerpt) || (q.evidence || []).find(e => e.excerpt);
    const so = q.second_opinion;
    const btn = (label, key, cls, fn) => h("button", { class: "btn " + cls, type: "button", onclick: fn }, label, h("kbd", null, key));
    root.replaceChildren(
      h("div", { class: "rv-top" }, h("a", { href: `#/job/${j.id}` }, "← Back to the set"), h("span", null, `${i + 1} of ${items.length}`)),
      h("div", { class: "pbar" }, h("span", { style: `width:${Math.round(100 * i / Math.max(1, items.length))}%` })),
      h("p", { class: "rv-meta" }, `${j.params.subject} · ${j.params.year_group} · `, h("span", { class: "chip on" }, q._level), " ", h("span", { class: "pill " + q.trust }, TRUST[q.trust][0])),
      h("article", { class: "rv-card" },
        h("p", { class: "stem" }, q.stem),
        h("ul", { class: "opts" }, "ABCD".split("").map(l => h("li", { class: l === q.key ? "key" : "" }, h("span", { class: "lt" }, l), h("span", null, q.options[l]), l === q.key ? h("span", { class: "pill machine_verified" }, "✓ Marked answer") : null))),
        q.explanation ? h("p", { class: "expl" }, q.explanation) : null,
        whyBox(q),
        so && so.reason && !(q.plain_reasons || []).some(r => r.includes(so.reason.trim().slice(0, 40))) ? h("div", { class: "ai " + so.label }, h("span", { class: "aitag" }, "Second AI reviewer: " + so.label), h("span", { class: "airs" }, so.reason)) : null,
        ev ? h("blockquote", { class: "rv-ev" }, "“" + ev.excerpt.slice(0, 300) + (ev.excerpt.length > 300 ? "…" : "") + "”", h("small", null, " — " + (ev.doc_ref || ev.url || "source") + (ev.page_start ? `, p. ${ev.page_start}` : ""))) : null),
      h("div", { class: "rv-actions" },
        btn("Approve", "A", "", () => decide(q, "approved", note.value)),
        btn("Reject", "R", "danger", () => decide(q, "rejected", note.value)),
        btn("Report wrong answer", "W", "ghost", () => decide(q, "reported", note.value)),
        btn("Skip", "S", "ghost", () => { done.skipped++; i++; draw(); }),
        i > 0 ? btn("Back", "←", "ghost", () => { i--; draw(); }) : null),
      note,
      h("p", { class: "hint rv-help" }, "Approve: the question is correct and suitable. Reject: it is not good enough (unclear, too easy or hard, two right answers). Report: the marked answer is wrong."));
  }
  KEYS = ev => {
    if (ev.target && ev.target.tagName === "INPUT") return;
    const q = items[i]; if (!q) return;
    const k = ev.key.toLowerCase(); const note = root.querySelector("input")?.value || "";
    if (k === "a") decide(q, "approved", note); else if (k === "r") decide(q, "rejected", note); else if (k === "w") decide(q, "reported", note);
    else if (k === "s" || ev.key === "ArrowRight") { done.skipped++; i++; draw(); } else if (ev.key === "ArrowLeft" && i > 0) { i--; draw(); }
  };
  document.addEventListener("keydown", KEYS);
  draw();
}

/* ---------- router ---------- */
function loading(on) { const b = document.getElementById("routebar"); if (!b) return; clearTimeout(loading.t);
  if (on) loading.t = setTimeout(() => b.classList.add("on"), 150); else b.classList.remove("on"); }
async function route() {
  loading(true); clearTimeout(poll); const hash = location.hash || "#/"; $main.classList.remove("wide");
  if (KEYS) { document.removeEventListener("keydown", KEYS); KEYS = null; }
  await refreshSidebar();
  try {
    if (hash.startsWith("#/job/")) await viewJob(parseInt(hash.slice(6), 10));
    else if (hash.startsWith("#/book/")) await viewBook(parseInt(hash.slice(7), 10));
    else if (hash.startsWith("#/paper/")) { const [, , kind, pid] = hash.split("/"); await viewPaper(kind, parseInt(pid, 10)); }
    else if (hash.startsWith("#/review/")) { const [, , kind, rid] = hash.split("/"); await viewReview(kind, parseInt(rid, 10)); }
    else if (hash === "#/library") await viewLibrary();
    else if (hash === "#/new") await viewNew();
    else if (hash === "#/status") await viewStatus();
    else if (hash === "#/quality") await viewQuality();
    else if (hash === "#/privacy") viewPrivacy();
    else if (hash === "#/how") viewHome("how");
    else viewHome();
  } catch (e) { $main.replaceChildren(...errorView("This page could not load", e.message.replace(/\.$/, "") + ". If the app was just stopped, start it again and reload.", [["#/", "Go to the home page"], ["#/library", "Open the library"]])); }
  finally { loading(false); }
  if (hash !== "#/how") window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route); initChrome(); route();
