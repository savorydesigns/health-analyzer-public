"use strict";

// Mirrors analyzer.MODELS (kept in sync manually — small, stable list).
const MODELS = [
  { id: "claude-opus-4-8", name: "Opus 4.8", desc: "Complex projects, Agents, Coding" },
  { id: "claude-sonnet-4-6", name: "Sonnet 4.6", desc: "Everyday tasks, Writing, Cost-efficient" },
  { id: "claude-haiku-4-5", name: "Haiku 4.5", desc: "Fastest, Lowest cost, High volume" },
];

const $ = (id) => document.getElementById(id);
const state = { filePath: null, kind: null, payload: null, labsOnly: false };

// ---- screen switching ----
function show(screen) {
  document.querySelectorAll(".screen").forEach((s) => s.classList.add("hidden"));
  $("screen-" + screen).classList.remove("hidden");
}
function progress(title, msg) {
  $("progress-title").textContent = title;
  $("progress-msg").textContent = msg || "";
  show("progress");
}
function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.add("hidden"), 4000);
}

// ---- theme ----
$("theme-toggle").addEventListener("click", () => {
  const root = document.documentElement;
  const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
  root.setAttribute("data-theme", next);
  try { localStorage.setItem("theme", next); } catch {}
});
try {
  const saved = localStorage.getItem("theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
} catch {}

// ---- model dropdown ----
const modelSel = $("model");
MODELS.forEach((m) => {
  const o = document.createElement("option");
  o.value = m.id;
  o.textContent = m.name;
  modelSel.appendChild(o);
});
function updateModelDesc() {
  const m = MODELS.find((x) => x.id === modelSel.value) || MODELS[0];
  $("model-desc").textContent = m.desc;
}
modelSel.addEventListener("change", updateModelDesc);
updateModelDesc();

// ---- API key show/hide ----
$("key-toggle").addEventListener("click", () => {
  const el = $("api-key");
  const showing = el.type === "text";
  el.type = showing ? "password" : "text";
  $("key-toggle").textContent = showing ? "Show" : "Hide";
});

// ---- file selection ----
function setFile(p) {
  state.filePath = p;
  $("file-name").textContent = p.replace(/^.*[\\/]/, "");
  $("file-pill").classList.remove("hidden");
}
$("dropzone").addEventListener("click", async () => {
  const p = await window.api.chooseFile();
  if (p) setFile(p);
});
$("dropzone").addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") $("dropzone").click();
});
const dz = $("dropzone");
["dragover", "dragenter"].forEach((ev) =>
  dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); })
);
["dragleave", "drop"].forEach((ev) =>
  dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag"); })
);
dz.addEventListener("drop", (e) => {
  const f = e.dataTransfer.files[0];
  if (f && f.path) setFile(f.path);
});

// ---- medication rows ----
function addMedRow(name = "", dose = "", freq = "") {
  const row = document.createElement("div");
  row.className = "med-row";
  row.innerHTML =
    '<input class="input med-name" placeholder="e.g. Atorvastatin">' +
    '<input class="input med-dose" placeholder="20 mg">' +
    '<input class="input med-freq" placeholder="once daily">' +
    '<button class="btn ghost small med-rm" type="button" title="Remove">✕</button>';
  row.querySelector(".med-name").value = name;
  row.querySelector(".med-dose").value = dose;
  row.querySelector(".med-freq").value = freq;
  row.querySelector(".med-rm").addEventListener("click", () => {
    row.remove();
    if (!$("meds").children.length) addMedRow();
  });
  $("meds").appendChild(row);
}
$("add-med").addEventListener("click", () => addMedRow());
addMedRow();

// ---- labs-only toggle ----
$("labs-only").addEventListener("change", (e) => {
  state.labsOnly = e.target.checked;
  $("intake").style.opacity = e.target.checked ? 0.45 : 1;
  $("intake").style.pointerEvents = e.target.checked ? "none" : "auto";
});

function collectIntake() {
  if (state.labsOnly) return {};
  const meds = [];
  document.querySelectorAll(".med-row").forEach((r) => {
    const name = r.querySelector(".med-name").value.trim();
    if (!name) return;
    const parts = [name];
    const dose = r.querySelector(".med-dose").value.trim();
    const freq = r.querySelector(".med-freq").value.trim();
    if (dose) parts.push(dose);
    if (freq) parts.push(freq);
    meds.push("- " + parts.join(" | "));
  });
  return {
    sex: $("sex").value.trim(),
    age: $("age").value.trim(),
    conditions: $("conditions").value.trim(),
    current_medications: meds.join("\n"),
    current_feeling: $("current_feeling").value.trim(),
    new_symptoms: $("new_symptoms").value.trim(),
    goals: $("goals").value.trim(),
  };
}

// ---- run: load + scrub ----
$("run").addEventListener("click", async () => {
  if (!state.filePath) return toast("Choose a record file first.");
  if (!$("api-key").value.trim()) return toast("Enter your Anthropic API key.");
  state.intake = collectIntake();
  progress("Working…", "Parsing and scrubbing your record…");
  try {
    const res = await window.api.load(state.filePath);
    state.kind = res.kind;
    state.payload = res;
    showReview();
  } catch (err) {
    toast(String(err.message || err));
    show("home");
  }
});

// ---- review ----
function showReview() {
  const text =
    state.kind === "text"
      ? state.payload.scrubbed_text
      : JSON.stringify(state.payload.record, null, 2);
  const count = (text.match(/\[REDACTED\]/g) || []).length;
  $("review-text").value = text;
  $("redaction-count").textContent = count;
  show("review");
}
$("review-cancel").addEventListener("click", () => show("home"));
$("review-send").addEventListener("click", async () => {
  const edited = $("review-text").value;
  const args = {
    kind: state.kind,
    age_bucket: state.payload.age_bucket,
    intake: state.intake,
    labs_only: state.labsOnly,
    model: modelSel.value,
    api_key: $("api-key").value.trim(),
  };
  if (state.kind === "text") {
    args.scrubbed_text = edited;
  } else {
    try {
      args.record = JSON.parse(edited);
    } catch (e) {
      return toast("Edited data is no longer valid JSON: " + e.message);
    }
  }
  progress("Analyzing…", "Sending to Claude — this may take a moment.");
  try {
    const res = await window.api.analyze(args);
    state.reportPath = res.filename;
    renderReport(res.content, res.filename);
    show("report");
  } catch (err) {
    toast(String(err.message || err));
    showReview();
  }
});

// ---- report ----
function esc(s) {
  return s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
}
function inlineMd(s) {
  return esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}
function renderReport(md, filename) {
  $("report-path").textContent = filename;
  const html = [];
  let inList = false;
  const closeList = () => { if (inList) { html.push("</ul>"); inList = false; } };
  for (const line of md.split("\n")) {
    if (/^\s*[-*]\s+/.test(line)) {
      if (!inList) { html.push("<ul>"); inList = true; }
      html.push("<li>" + inlineMd(line.replace(/^\s*[-*]\s+/, "")) + "</li>");
      continue;
    }
    closeList();
    if (line.startsWith("## ")) html.push("<h2>" + inlineMd(line.slice(3)) + "</h2>");
    else if (line.startsWith("### ")) html.push("<h3>" + inlineMd(line.slice(4)) + "</h3>");
    else if (line.startsWith(">")) html.push("<blockquote>" + inlineMd(line.replace(/^>\s?/, "")) + "</blockquote>");
    else if (line.trim() === "") html.push("");
    else html.push("<p>" + inlineMd(line) + "</p>");
  }
  closeList();
  $("report-body").innerHTML = html.join("\n");
}
$("report-new").addEventListener("click", () => show("home"));
$("report-open").addEventListener("click", () => window.api.openReport(state.reportPath));

// ---- backend failure (e.g. python missing) ----
window.api.onBackendError((msg) => toast("Backend error: " + msg));
