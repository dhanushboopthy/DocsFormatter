// The main page. One view is shown at a time: all documents -> formatting -> (new layout? review) -> finished.
// API contract: docs/DESIGN.md section 10. All server text goes in via textContent, never innerHTML.

import { $, api, chips, el, plural, postJson, show, showPerson, title } from "./api.js";
import { closeBatch, forget, openBatch, sendBatch, setTools } from "./batch.js";
import { fill, kindOf, said } from "./cards.js";
import { scrollTogether, showPages } from "./pages.js";

const VIEWS = ["step-upload", "step-working", "step-review", "step-output", "step-problem", "step-batch"];
const OUTPUT_STATES = ["OUTPUT_VALIDATED", "DELIVERED"];
const READY = "Your document is ready";
const GONE ="That document is no longer on the server. Please upload it again.";

let job = null;
let maxBatch = 30;

// ---- helpers ---------------------------------------------------------------------------------

const post = (action, body) => postJson(`/api/jobs/${job.id}/${action}`, body);

function setStatus(text, isError = false) {
  $("upload-status").textContent = text;
  $("upload-status").classList.toggle("error", isError);
  if (isError) $("upload-status").scrollIntoView({ block: "nearest" });
}
const statusError = (message) => setStatus(message, true);

function showView(id) {
  VIEWS.forEach((v) => show(v, v === id));
  const inside = !["step-upload", "step-batch"].includes(id);
  show("crumb", id !== "step-upload");
  show("switch", inside);
  show("tabs", id === "step-upload");
  document.body.classList.toggle("fixed", id === "step-review");  // the two columns scroll, not the page
  if (id === "step-upload") loadPackets();
}

// While the server works on the document that is on screen: nothing can be pressed, and the old pages are dimmed.
function busy(on) {
  show("progress", on);
  document.body.classList.toggle("updating", on);
  document.querySelectorAll("main button, main input, main select").forEach((e) => { e.disabled = on; });
}

function showWorking(name, text = "") {
  $("doc-name").textContent = $("working-text").textContent = name;
  if (text) $("working-text").textContent = text;
  showView("step-working");
}

const fillNotes = (id, warnings) => $(id).replaceChildren(...(warnings || []).map((w) => el("li", {}, w)));

// ---- one function decides what is on screen from the document's state ------------------------------------

async function render(next) {
  job = next;
  if (job.state === "LAYOUT_WAITING" && job.batch) {  // nothing to see here: another document is reviewed first
    location.hash = `batch-${job.batch}`;
    return;
  }
  closeBatch();
  $("doc-name").textContent = title(job.file_name);
  show("batch-back", Boolean(job.batch));
  $("batch-back").href = `#batch-${job.batch}`;
  // Kept in the address, so a refresh returns to this document instead of losing it.
  history.replaceState(null, "", `#${job.id}`);
  setStatus("");
  if (!OUTPUT_STATES.includes(job.state)) renderProblem();
  else if (job.to_review) renderReview();
  else renderOutput();
}

function renderReview() {
  showView("step-review");  // before the pages: a column that is hidden has no height to scroll
  for (const side of ["before", "after"]) {
    $(`${side}-count`).textContent = job.pages[side] ? plural(job.pages[side], "page") : "";
    showPages($(`${side}-pages`), job, side);
  }
  fillNotes("review-notes", job.report && job.report.warnings);
  const answers = job.chat.filter((m) => m.from === "system");
  $("chat-note").textContent = answers.length ? answers[answers.length - 1].text : "";
  $("chat-error").textContent = job.notice || "";  // said beside the box it is about
}

function renderOutput() {
  showView("step-output");
  $("ready-title").textContent = READY;
  $("result-name").textContent = title(job.file_name);
  showPages($("pages"), job, "after");
  fillNotes("output-notes", job.report && job.report.warnings);
  setWatermark();
  show("file-type", Boolean(job.downloads.pdf));
  if (!job.downloads.pdf) document.querySelector("[name=kind][value=docx]").checked = true;
  syncKind();
  const { level, subject, week } = job.details;
  $("header-now").textContent = `Level ${level}, ${subject}, Week ${week}`;
  Object.assign($("level"), { value: level });
  Object.assign($("subject"), { value: subject });
  Object.assign($("week"), { value: week });
  if (job.notice) setStatus(job.notice, true);
}

function renderProblem() {
  const rejected = job.state === "REJECTED";
  const failed = job.state === "FAILED";
  showView("step-problem");
  $("problem-title").textContent = rejected ? "You rejected this document" : "This document is not formatted yet";
  if (failed) $("problem-title").textContent = "This document could not be formatted";
  $("problem-text").textContent = job.notice || job.messages.join(" ") || "It was not finished. Please try again.";
  show("retry", !failed);
  show("failed-report", failed && Boolean(job.report_link));
  $("failed-report").href = job.report_link || "#";
}

// ---- actions ---------------------------------------------------------------------------------------

// The server answers at once and works on the document in line. Ask again until it is done; its id is in the
// address from the start, so a refresh meanwhile comes back here.
async function whenDone(next, onScreen) {
  let current = next;
  for (let failures = 0, wait = 300; current.working && onScreen(); wait = Math.min(wait * 1.5, 1500)) {
    history.replaceState(null, "", `#${current.id}`);
    // Only after a while: a free place is usually found at once.
    if (!$("step-working").hidden) {
      $("working-text").textContent = current.working === "waiting" && wait > 600
        ? "Waiting for other documents to finish first." : title(current.file_name);
    }
    await new Promise((done) => { setTimeout(done, wait); });
    try {
      current = await api(`/api/jobs/${current.id}`);
      failures = 0;
    } catch (err) {
      failures += 1;  // the connection may drop for a moment: the work goes on without us
      if (err.status === 401 || err.status === 404 || failures === 10) throw err;
    }
  }
  return current;
}

// What is on screen, as a number: every action, document or batch that is opened gets the next one. An answer
// for something the user has left meanwhile is dropped; the server finishes that work all the same.
let view = 0;

async function run(action, onError = statusError) {
  view += 1;
  const mine = view;
  const onScreen = () => view === mine;
  busy(true);
  try {
    const next = await whenDone(await action(), onScreen);
    if (!onScreen()) return false;
    busy(false);
    await render(next);
    return true;
  } catch (err) {
    if (onScreen()) { busy(false); onError(err.message, err.status); }
    return false;
  }
}

function goHome() {
  view += 1;
  busy(false);
  job = null;
  closeBatch();
  setStatus("");
  history.replaceState(null, "", location.pathname);
  showView("step-upload");
}
["start-over", "all-documents", "problem-back"].forEach((id) => $(id).addEventListener("click", () => { goHome(); $("file").focus({ preventScroll: true }); }));

$("retry").addEventListener("click", () => {
  const { id, file_name: name } = job;
  showWorking(title(name));
  run(() => postJson(`/api/jobs/${id}/retry`), async (message) => { await open(id); setStatus(message, true); });
});

$("approve-output").addEventListener("click", async () => {
  const waits = Boolean(job.batch);
  if (await run(() => post("output/approve"))) {
    setStatus(waits
      ? "Approved. Documents uploaded together with this one that look the same are being formatted now."
      : "Approved. Documents that look like this one are formatted without a review from now on.");
  }
});

$("reject-output").addEventListener("click", () => {
  // The pages can be the work of several rounds of changes, and they are gone after this.
  if (confirm("Reject these pages? The formatted file is deleted. Your document stays, so you can try again.")) run(() => post("reject"));
});

$("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const message = $("chat-input").value.trim();
  $("chat-note").textContent = "";
  $("chat-error").textContent = message ? "" : "Please write what should be different.";
  if (!message) { $("chat-input").focus(); return; }
  $("chat-note").textContent = "Updating the pages.";
  const sent = await run(() => post("chat", { message }), (m) => { $("chat-note").textContent = ""; $("chat-error").textContent = m; });
  if (sent && !job.notice) $("chat-input").value = "";
  $("chat-input").focus();
});

// ---- the finished document: download, watermark, page header ----------------------------------------------

const kind = () => document.querySelector("[name=kind]:checked").value;
const syncKind = () => { $("download-text").textContent = kind() === "pdf" ? "Download PDF" : "Download Word"; };
document.querySelectorAll("[name=kind]").forEach((r) => r.addEventListener("change", syncKind));

// Ask for the document first: a plain link to a deleted one would replace this page with the raw error.
async function download(id, type) {
  try {
    const { downloads } = await api(`/api/jobs/${id}`);
    if (!downloads[type]) { setStatus("This document is being updated. Please try again in a moment."); return false; }
    const link = el("a", { href: downloads[type], download: true });
    document.body.append(link);
    link.click();
    link.remove();
    return true;
  } catch (err) {
    setStatus(err.status === 404 ? GONE : err.message, true);
    return false;
  }
}

let told;
$("download").addEventListener("click", async () => {
  setStatus("");
  if (!await download(job.id, kind())) return;
  clearTimeout(told);
  $("download").classList.add("done");
  $("download-text").textContent = "Download started";
  told = setTimeout(() => { $("download").classList.remove("done"); syncKind(); }, 2500);
});

function setWatermark() {
  document.querySelector(`[name=watermark][value=${job.watermark}]`).checked = true;
  show("other-image", job.watermark === "custom");
}

function changeDetails(fields) {
  const body = new FormData();
  Object.entries(fields).forEach(([name, value]) => body.append(name, value));
  setStatus("");
  $("ready-title").textContent = "Updating the pages";
  return run(() => api(`/api/jobs/${job.id}/details`, { method: "POST", body }), (message) => {
    $("ready-title").textContent = READY;
    setWatermark();
    setStatus(message, true);
  });
}

$("watermark").addEventListener("change", (e) => {
  if (e.target.name !== "watermark") return;
  if (e.target.value === "custom") $("watermark-image").click();
  else changeDetails({ watermark: e.target.value });
});
$("other-image").addEventListener("click", () => $("watermark-image").click());
$("watermark-image").addEventListener("cancel", setWatermark);  // nothing chosen: as it was
$("watermark-image").addEventListener("change", () => {
  const [picture] = $("watermark-image").files;
  if (picture) changeDetails({ watermark: "custom", watermark_image: picture });
  else setWatermark();
  $("watermark-image").value = "";  // so the same picture can be chosen again
});
// A template without a watermark picture that a browser can show: the name is enough.
document.querySelector(".sample img").addEventListener("error", (e) => e.target.remove());

$("header-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const [level, subject, week] = ["level", "subject", "week"].map((id) => $(id).value.trim());
  if (!subject) { setStatus("Please enter a subject.", true); $("subject").focus(); return; }
  if (!week) { setStatus("Please enter the week (1 to 52).", true); $("week").focus(); return; }
  changeDetails({ level, subject, week });
});

// ---- adding documents ---------------------------------------------------------------------------------

async function start(files) {
  const docx = files.filter((f) => f.name.toLowerCase().endsWith(".docx"));
  const others = files.filter((f) => !docx.includes(f)).map((f) => `"${f.name}"`).join(", ");
  if (!files.length) return;
  if (!docx.length) { setStatus(`${others} ${files.length === 1 ? "is not a Word file" : "are not Word files"}. Please choose .docx files.`, true); return; }
  if (docx.length > maxBatch) { setStatus(`You chose ${docx.length} documents. At most ${maxBatch} can be formatted together.`, true); return; }
  setStatus("");
  const leftOut = () => { if (others) setStatus(`Left out, as only Word files (.docx) can be formatted: ${others}.`, true); };
  if (docx.length > 1) {
    const sending = sendBatch(docx);
    leftOut();
    await sending;
    return;
  }
  const body = new FormData();
  body.append("file", docx[0]);
  showWorking(title(docx[0].name), "Uploading and checking your document");
  await run(() => api("/api/jobs", { method: "POST", body }), (message) => { showView("step-upload"); setStatus(message, true); });
  leftOut();
}

$("file").addEventListener("change", () => {
  const files = [...$("file").files];
  $("file").value = "";  // so the same file can be chosen again
  start(files);
});

// The invisible file input covers the drop area, so browsers accept a drop on it themselves. A file dropped
// anywhere else on the list of documents counts too, and never replaces the page.
let dragDepth = 0;
const highlight = (on) => $("drop").classList.toggle("over", on);
window.addEventListener("dragenter", () => { dragDepth += 1; highlight(true); });
window.addEventListener("dragleave", () => { dragDepth -= 1; if (dragDepth <= 0) { dragDepth = 0; highlight(false); } });
const onInput = (e) => e.target instanceof HTMLInputElement && e.target.type === "file";
window.addEventListener("dragover", (e) => { if (!onInput(e)) e.preventDefault(); });
window.addEventListener("drop", (e) => {
  dragDepth = 0;
  highlight(false);
  if (onInput(e)) return;
  e.preventDefault();
  if (!$("step-upload").hidden) start([...e.dataTransfer.files]);
});

// ---- opening what is in the address ------------------------------------------------------------------------

setTools({
  open: (id) => { location.hash = id; },
  download: (id) => download(id, "docx"),
  status: setStatus,
  leave: goHome,
  enter() {
    if ($("step-batch").hidden) setStatus("");
    view += 1;
    busy(false);  // an action of the document just left may have switched the buttons off
    job = null;
    show("batch-back", false);
    showView("step-batch");
  },
});

function open(id) {
  return run(async () => {
    const found = await api(`/api/jobs/${id}`);
    if (found.working) showWorking(title(found.file_name));
    return found;
  }, (message, status) => {
    if (status === 404) { goHome(); setStatus(GONE, true); return; }
    showView("step-upload");  // the address stays: a refresh can still work
    setStatus(message, true);
  });
}

async function resume() {
  const id = location.hash.slice(1);
  if (/^batch-[0-9a-f]{32}$/.test(id)) {
    try {
      await openBatch(id.slice(6));
    } catch (err) {
      if (err.status !== 404) { setStatus(err.message, true); return; }
      goHome();
      setStatus("Those documents are no longer on the server. Please upload them again.", true);
    }
    return;
  }
  if (/^[0-9a-f]{32}$/.test(id)) await open(id);
  else goHome();
}
window.addEventListener("hashchange", resume);

// ---- all documents ------------------------------------------------------------------------------------------

let filter = "";
function sift() {
  const word = $("find").value.trim().toLowerCase();
  const all = [...$("packet-list").children];
  all.forEach((li) => { li.hidden = !((!filter || li.dataset.kind === filter) && li.dataset.name.includes(word)); });
  show("no-packets", !all.length);
  show("no-match", all.length > 0 && all.every((li) => li.hidden));
}
chips("filters", (value) => { filter = value; sift(); });
$("find").addEventListener("input", sift);

const listActions = {
  open: (id) => { location.hash = id; },
  download: (id) => download(id, "docx"),
  failed: statusError,
  retry: (id) => { showWorking(""); run(() => postJson(`/api/jobs/${id}/retry`), (message) => { showView("step-upload"); setStatus(message, true); }); },
  deleted: async (name, id) => {
    forget(id);
    await loadPackets();
    setStatus(`"${name}" is deleted.`);
    $("my-packets").querySelector("h2").focus();  // the button that had the focus is gone
  },
};

let again;
async function loadPackets() {
  clearTimeout(again);
  try {
    const packets = await api("/api/packets");
    fill($("packet-list"), packets, listActions);
    sift();
    if (packets.some((p) => p.working)) again = setTimeout(() => { if (!$("step-upload").hidden) loadPackets(); }, 1500);
  } catch { /* the list is a convenience: the page works without it */ }
}

// The other documents, from the name of the one that is open.
$("switch").addEventListener("toggle", async () => {
  if (!$("switch").open) return;
  let packets = [];
  try { packets = await api("/api/packets"); } catch (err) { setStatus(err.message, true); }
  $("switch-list").replaceChildren(...packets.filter((p) => p.available).slice(0, 12).map((p) => el("li", {},
    el("a", { href: `#${p.id}`, "aria-current": job && p.id === job.id ? "true" : null },
      el("span", {}, title(p.file_name)), el("small", { "data-kind": kindOf(p.status) }, said(p.status))))));
});
document.addEventListener("click", (e) => { if (!e.target.closest("#switch summary")) $("switch").open = false; });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("switch").open) { $("switch").open = false; $("switch").querySelector("summary").focus(); }
});

// ---- start -----------------------------------------------------------------------------------------

async function loadOptions() {
  try {
    const { levels, subjects, max_batch: most } = await api("/api/options");
    maxBatch = most;
    $("level").replaceChildren(...levels.map((l) => new Option(l, l)));
    if (job) $("level").value = job.details.level;
    $("subject-options").replaceChildren(...subjects.map((s) => el("option", { value: s })));
  } catch (err) { setStatus(err.message, true); }
}

async function loadPerson() {
  try { show("manage", (await showPerson()).can_manage); } catch { /* a sign-in problem shows with the next action */ }
}

scrollTogether($("before-pages").parentElement, $("after-pages").parentElement);
loadPerson();
loadOptions();
resume();
