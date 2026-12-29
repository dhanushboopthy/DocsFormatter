// Plain-JS UI. One step is shown at a time: upload -> (new layout? review + feedback) -> result.
// API contract: docs/DESIGN.md section 10. All server text goes in via textContent, never innerHTML;
// the preview HTML (ours, escaped) is shown in a sandboxed iframe.

import { $, api, badge, postJson, request, show, showPerson } from "./api.js";
import { chooseFiles, chosenFiles, closeBatch, deleteButton, missingWeek, openBatch, sendBatch, setTools } from "./batch.js";

const OUTPUT_STATES = ["OUTPUT_VALIDATED", "DELIVERED"];
const RETRY_STATES = ["VALIDATED", "FINGERPRINTED", "REJECTED"];  // uploaded, but neither planned nor converted
const SHEETS = 28;  // drawn at most, two rows; in a longer document each sheet stands for several pages
const GONE = "That document is no longer on the server. Please upload it again.";
const form = $("upload-form");

let job = null;
let justSaved = false;
let maxBatch = 30;

// ---- helpers ---------------------------------------------------------------------------------

const post = (action, body) => postJson(`/api/jobs/${job.id}/${action}`, body);

function setStatus(text, isError = false) {
  $("upload-status").textContent = text;
  $("upload-status").classList.toggle("error", isError);
  if (isError) $("upload-status").scrollIntoView({ block: "nearest" });
}

// What is offered under the message about the last packet.
function hideOffers() {
  ["retry", "failed-report"].forEach((id) => show(id, false));
}

function busy(on) {
  document.querySelectorAll("button").forEach((b) => { b.disabled = on; });
  show("progress", on);
}

function listItem(text, kind = "") {
  const li = document.createElement("li");
  li.textContent = text;
  if (kind) li.className = kind;  // ok / note / err / user / system: styled in styles.css
  return li;
}

function frame(title) {
  const el = document.createElement("iframe");
  el.title = title;
  return el;
}

// ---- rendering: one function decides what is visible from the job's state ----------------------------

function renderSteps(current) {
  const order = ["nav-upload", "nav-review", "nav-result"];
  order.forEach((id, i) => {
    $(id).classList.toggle("done", i < order.indexOf(current));
    if (id === current) $(id).setAttribute("aria-current", "step");
    else $(id).removeAttribute("aria-current");
  });
}

async function renderPreview() {
  const res = await request(`/api/jobs/${job.id}/preview`);
  const el = frame("Layout preview");
  el.setAttribute("sandbox", "");  // no scripts, no forms: the preview is structure only
  el.srcdoc = await res.text();
  $("preview-frame").replaceChildren(el);
}

function renderChat() {
  $("chat-log").replaceChildren(...job.chat.map((m) => listItem(m.text, m.from)));
  $("chat-log").scrollTop = $("chat-log").scrollHeight;
}

function renderPages(report) {
  const most = report.old_pages;
  const each = [1, 2, 5, 10, 20, 50, 100].find((n) => most / n <= SHEETS) || Math.ceil(most / SHEETS);
  for (const [id, count] of [["pages-old", report.old_pages], ["pages-new", report.new_pages]]) {
    $(id).replaceChildren(...Array.from({ length: Math.ceil(count / each) }, () => document.createElement("i")));
    $(`${id}-text`).textContent = count === 1 ? "1 page" : `${count} pages`;
  }
  const saved = Math.round(report.page_reduction * 100);
  $("pages-note").textContent = `${saved > 0 ? `${saved}% fewer pages. ` : ""}${each > 1 ? `Each sheet stands for ${each} pages. ` : ""}Page counts are approximate and can differ slightly in Word.`;
}

function renderOutput() {
  const report = job.report || {};
  const { level, subject, week } = job.details;
  const saves = report.old_pages > report.new_pages;  // else there is nothing to compare: only how long it is
  const pages = report.new_pages && !saves && (report.new_pages === 1 ? "1 page" : `${report.new_pages} pages`);
  $("result-name").textContent = [job.file_name, `Level ${level}`, subject, `Week ${week}`, pages].filter(Boolean).join(", ");
  show("pages", saves);
  if (saves) renderPages(report);

  const parts = job.watermark === "none" ? "header and footer are present (no watermark, as chosen)" : "header, footer and watermark are present";
  const items = [];
  if (report.ok) items.push([`All checks passed: the file is valid, nothing was lost, and the ${parts}.`, "ok"]);
  (report.errors || []).forEach((e) => items.push([e, "err"]));
  (report.warnings || []).forEach((w) => items.push([w, "note"]));  // something to look at, nothing that went wrong
  $("validation").replaceChildren(...items.map(([text, kind]) => listItem(text, kind)));

  show("download-report", Boolean(job.report_link));
  $("download-report").href = job.report_link || "#";
  $("download-docx").href = job.downloads.docx || "#";
  const pdf = job.downloads.pdf;
  show("pdf-part", Boolean(pdf));
  show("pdf-frame", Boolean(pdf));
  $("view-pdf").href = pdf || "#";
  $("pdf-frame").replaceChildren();
  if (pdf) {
    const el = frame("The converted document");
    el.src = pdf;  // a new frame each time, so a reconverted file is loaded again
    $("pdf-frame").append(el);
  }
}

async function render(next) {
  job = next;
  if (job.state === "LAYOUT_WAITING" && job.batch) {  // nothing to see here: another packet is reviewed first
    location.hash = `batch-${job.batch}`;
    return;
  }
  closeBatch();
  show("batch-back", Boolean(job.batch));
  $("save-layout-why").textContent = job.batch
    ? "Documents uploaded together with this one may be waiting for this layout. Save it to convert them."
    : "Save it and documents built the same way will convert without a review.";
  $("batch-back").firstElementChild.href = `#batch-${job.batch}`;
  const pending = job.state === "PREVIEW_PENDING";
  const output = OUTPUT_STATES.includes(job.state);
  const draft = Boolean(job.rulebook) && job.rulebook.status === "draft";
  const canRetry = RETRY_STATES.includes(job.state) && !job.rulebook;

  show("step-upload", !pending && !output);
  show("step-preview", pending);
  show("step-output", output);
  show("step-chat", draft && (pending || output));
  const rejected = job.state === "REJECTED";
  show("retry", canRetry);
  $("retry").textContent = rejected ? "Plan it again" : "Try again";
  show("save-layout", output && draft);
  show("start-over", pending || output || rejected);
  show("saved-note", justSaved);
  if (justSaved) {
    $("saved-note").textContent = (job.messages[job.messages.length - 1] || "This layout is saved.")
      + (job.batch ? " Documents uploaded together with this one that have the same layout are being converted now." : "");
  }
  renderSteps(output ? "nav-result" : pending ? "nav-review" : "nav-upload");
  // Kept in the address, so a refresh returns to this packet instead of losing it.
  history.replaceState(null, "", pending || output || canRetry ? `#${job.id}` : location.pathname);

  const failed = job.state === "FAILED" || canRetry;
  const problem = job.notice || (failed ? job.messages.join(" ") : "");
  setStatus(problem, Boolean(problem) && (!rejected || Boolean(job.notice)));  // a rejected layout is no error

  show("failed-report", job.state === "FAILED" && Boolean(job.report_link));
  $("failed-report").firstElementChild.href = job.report_link || "#";

  renderChat();
  if (pending) await renderPreview();
  if (output) renderOutput();
}

// ---- actions ---------------------------------------------------------------------------------------

const statusError = (message) => setStatus(message, true);

// The server answers at once and works on the packet in line. Ask again until it is done; its id is in the
// address from the start, so a refresh meanwhile comes back here.
async function whenDone(next, onScreen) {
  let current = next;
  for (let failures = 0, wait = 300; current.working && onScreen(); wait = Math.min(wait * 1.5, 1500)) {
    history.replaceState(null, "", `#${current.id}`);
    // Only after a while: a free place is usually found at once.
    if (current.working === "waiting" && wait > 600) setStatus("Waiting for other documents to finish first.");
    else if ($("upload-status").textContent.startsWith("Waiting")) setStatus("Working on your document.");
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

// What is on screen, as a number: every action, packet or batch that is opened gets the next one. An answer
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
    await render(next);
    return true;
  } catch (err) {
    if (onScreen()) onError(err.message, err.status);
    return false;
  } finally {
    if (onScreen()) busy(false);
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!form.file.files.length) { setStatus("Please choose a .docx file.", true); return; }
  // Convert sits beside the folded details, so an empty field may not have been seen yet.
  const customMark = form.watermark.value === "custom";
  const many = chosenFiles().length > 0;
  const missing = [
    [form.subject, "Please enter the subject in Document details.", !form.subject.value.trim()],
    [form.week, "Please enter the week (1 to 52) in Document details.", !many && !form.week.value.trim()],
    [form.watermark_image, "Please choose a watermark image in Document details.", customMark && !form.watermark_image.files.length],
  ].find(([, , empty]) => empty);
  if (missing) {
    setDetailsOpen(true);
    missing[0].focus();
    setStatus(missing[1], true);
    return;
  }
  const body = new FormData(form);
  if (!customMark) body.delete("watermark_image");  // a picture is only sent when it is used
  justSaved = false;
  hideOffers();
  if (many) {
    const row = missingWeek();
    if (row) {
      row.input.focus();
      setStatus(`Please enter the week (1 to 52) of "${row.file.name}".`, true);
      return;
    }
    ["file", "week"].forEach((name) => body.delete(name));  // each packet has its own
    setStatus("");
    await sendBatch([...body]);
    loadOptions();
    return;
  }
  setStatus("Uploading and checking your document. This can take up to a minute.");
  await run(() => api("/api/jobs", { method: "POST", body }));
  loadOptions();  // a subject that just converted is suggested from now on
});

$("start-over").addEventListener("click", () => {
  view += 1;
  job = null;
  justSaved = false;
  closeBatch();
  ["step-preview", "step-output", "step-chat", "start-over", "batch-back"].forEach((id) => show(id, false));
  hideOffers();
  show("step-upload", true);
  setStatus("");
  renderSteps("nav-upload");
  history.replaceState(null, "", location.pathname);
  $("chat-error").textContent = "";
  $("chat-input").value = "";
  form.file.value = "";
  syncFile(true);
  loadPackets();
  form.file.focus();
});

$("retry").addEventListener("click", () => {
  setStatus("Planning the layout again.");
  return run(() => post("retry"));
});

$("approve-preview").addEventListener("click", () => {
  setStatus("Converting your document. This can take up to a minute.");
  return run(() => post("preview/approve"));
});

$("reject-preview").addEventListener("click", () => run(() => post("reject")));

$("reject-output").addEventListener("click", () => {
  // A result can be the work of several rounds of feedback, and it is gone after this.
  if (confirm("Reject this layout? The converted file is deleted. Your document stays, so it can be planned again.")) {
    run(() => post("reject"));
  }
});

$("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const message = $("chat-input").value.trim();
  if (!message) { $("chat-error").textContent = "Please describe what you would like changed."; return; }
  $("chat-error").textContent = "";
  setStatus("Updating the layout.");
  const sent = await run(
    () => post("chat", { message }),
    (m) => { setStatus(""); $("chat-error").textContent = m; },
  );
  if (sent && job.notice) {  // said beside the message it is about
    $("chat-error").textContent = job.notice;
    setStatus("");
  } else if (sent) $("chat-input").value = "";
});

// Ask for the packet first: a plain link to a deleted one would replace this page with the raw error.
async function openFile(id, kind) {
  try {
    const { downloads } = await api(`/api/jobs/${id}`);
    if (!downloads[kind]) setStatus("This document is being updated. Please try again in a moment.");
    else if (kind === "pdf") window.open(downloads.pdf, "_blank", "noopener");
    else location.assign(downloads.docx);  // sent as a download, so this page stays
  } catch (err) {
    setStatus(err.status === 404 ? GONE : err.message, true);
  }
}

[["download-docx", "docx"], ["view-pdf", "pdf"]].forEach(([id, kind]) => $(id).addEventListener("click", (e) => {
  e.preventDefault();
  openFile(job.id, kind);
}));

$("approve-output").addEventListener("click", async () => {
  justSaved = true;
  if (!await run(() => post("output/approve"))) justSaved = false;
});

// ---- the upload form ---------------------------------------------------------------------------------

// Packet details (level, subject, week, watermark) stay folded until opened with the toggle. The values
// that will be used are always written beside it, so nothing is applied unseen.
function setDetailsOpen(open) {
  $("details-toggle").setAttribute("aria-expanded", String(open));
  show("packet-details", open);
}

function syncSummary() {
  const mark = { default: "default watermark", custom: "own watermark", none: "no watermark" }[form.watermark.value];
  $("details-summary").textContent = [
    `Level ${form.level.value}`, form.subject.value.trim() || "no subject",
    chosenFiles().length ? "" : form.week.value ? `Week ${form.week.value}` : "no week", mark,
  ].filter(Boolean).join(", ");
}

function fileSize(bytes) {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const emptyDrop = { name: [...$("file-name").childNodes], hint: $("drop-hint").textContent };

// Runs on change and on load: browsers such as Firefox keep a chosen file across a reload
// without firing `change`. Only a real change clears the message: on load it may be one just shown.
function syncFile(changed = false) {
  const many = form.file.files.length > 1;
  show("week-field", !many);
  $("convert").textContent = "Convert";
  if (many) { syncFiles(); return; }
  chooseFiles([]);
  const file = form.file.files[0];
  const isDocx = Boolean(file) && file.name.toLowerCase().endsWith(".docx");
  if (file && !isDocx) setStatus(`"${file.name}" is not a Word file. Please choose a .docx file.`, true);
  else if (changed) setStatus("");
  $("drop").classList.toggle("chosen", isDocx);
  $("file-name").replaceChildren(...(isDocx ? [file.name] : emptyDrop.name));
  $("drop-hint").textContent = isDocx ? `${fileSize(file.size)}. Select to choose a different file.` : emptyDrop.hint;
  hideOffers();
  show("upload-actions", isDocx);
  if (!isDocx) setDetailsOpen(false);
  if (isDocx) suggestWeek(file);
  syncSummary();
}

// Several files: one level, subject and watermark for all, and a week for each in the list.
function syncFiles() {
  const all = [...form.file.files];
  const docx = all.filter((f) => f.name.toLowerCase().endsWith(".docx"));
  const others = all.filter((f) => !docx.includes(f)).map((f) => `"${f.name}"`);
  const tooMany = docx.length > maxBatch;
  const usable = docx.length > 0 && !tooMany;
  if (tooMany) setStatus(`You chose ${docx.length} documents. At most ${maxBatch} can be converted together.`, true);
  else if (others.length) setStatus(`Left out, as only Word files (.docx) can be converted: ${others.join(", ")}.`, true);
  else setStatus("");
  chooseFiles(usable ? docx : []);
  $("drop").classList.toggle("chosen", usable);
  $("file-name").replaceChildren(...(usable ? [`${docx.length} documents chosen`] : emptyDrop.name));
  $("drop-hint").textContent = usable ? "Select to choose different files." : emptyDrop.hint;
  $("convert").textContent = `Convert ${docx.length} documents`;
  hideOffers();
  show("upload-actions", usable);
  if (!usable) setDetailsOpen(false);
  syncSummary();
}

// Same file name as an earlier packet: suggest the week after its last converted one (1 if new).
// Only a suggestion: the user can still change it in Packet details.
async function suggestWeek(file) {
  try {
    const { week } = await postJson("/api/weeks/next", { name: file.name });
    if (form.file.files[0] === file) form.week.value = week;  // still the chosen file
  } catch { /* no suggestion: the user fills the week in */ }
  syncSummary();
}

// The image picker only shows for "My own image"; on load too, as browsers keep the choice on reload.
function syncWatermark() {
  show("watermark-image-field", $("watermark").value === "custom");
}

form.file.addEventListener("change", () => syncFile(true));
form.addEventListener("input", syncSummary);
$("watermark").addEventListener("change", syncWatermark);
$("details-toggle").addEventListener("click", () => {
  setDetailsOpen($("details-toggle").getAttribute("aria-expanded") !== "true");
});
window.addEventListener("pageshow", () => { if (!job) syncFile(); syncWatermark(); });

// The invisible file input covers the drop area, so browsers accept a drop on it themselves; this adds the
// highlight, and stops a file dropped beside it from replacing the page.
let dragDepth = 0;
const highlight = (on) => $("drop").classList.toggle("over", on);
$("drop").addEventListener("dragenter", () => { dragDepth += 1; highlight(true); });
$("drop").addEventListener("dragleave", () => { dragDepth -= 1; if (dragDepth <= 0) { dragDepth = 0; highlight(false); } });
$("drop").addEventListener("drop", () => { dragDepth = 0; highlight(false); });
["dragover", "drop"].forEach((type) => window.addEventListener(type, (e) => {
  if (!(e.target instanceof HTMLInputElement && e.target.type === "file")) e.preventDefault();
}));

// ---- start -----------------------------------------------------------------------------------------

async function loadOptions() {
  let options;
  try { options = await api("/api/options"); } catch (err) { setStatus(err.message, true); return; }
  const { levels, subjects } = options;
  maxBatch = options.max_batch;
  const chosen = $("level").value;  // refreshed after each conversion: keep the user's level
  $("level").replaceChildren(...levels.map((l) => new Option(l, l)));
  if (levels.includes(chosen)) $("level").value = chosen;
  // Subject is typed freely; the datalist only suggests. Prefill the first suggestion once.
  $("subject-options").replaceChildren(...subjects.map((s) => Object.assign(document.createElement("option"), { value: s })));
  if (!$("subject").value && subjects.length) $("subject").value = subjects[0];
  syncSummary();
}

setTools({
  download: (id) => openFile(id, "docx"),
  status: setStatus,
  leave: () => $("start-over").click(),
  enter() {
    view += 1;
    busy(false);  // an action of the packet just left may have switched the buttons off
    job = null;
    justSaved = false;
    ["step-upload", "step-preview", "step-output", "step-chat", "batch-back"].forEach((id) => show(id, false));
    hideOffers();
    show("start-over", true);
    renderSteps("nav-result");
    setStatus("");
  },
});

async function resume() {
  const id = location.hash.slice(1);
  if (/^batch-[0-9a-f]{32}$/.test(id)) {
    try {
      await openBatch(id.slice(6));
    } catch (err) {
      if (err.status !== 404) { setStatus(err.message, true); return; }
      $("start-over").click();
      setStatus("Those documents are no longer on the server. Please upload them again.", true);
    }
    return;
  }
  if (!/^[0-9a-f]{32}$/.test(id)) return;
  show("step-upload", false);
  await run(async () => {
    const found = await api(`/api/jobs/${id}`);
    if (found.working) setStatus("Your document is still being converted. The result will show here.");
    return found;
  }, (message, status) => {
    show("step-upload", true);
    if (status === 404) history.replaceState(null, "", location.pathname);  // otherwise a refresh can still work
    setStatus(status === 404 ? GONE : message, true);
  });
}

// ---- my packets --------------------------------------------------------------------------------------

function packetItem(p) {
  const li = document.createElement("li");
  const name = document.createElement(p.available ? "a" : "span");
  name.textContent = p.file_name || "Document";
  if (p.available) name.href = `#${p.id}`;  // opens it: see the hashchange listener
  const details = document.createElement("span");
  const when = new Date(p.created_at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  details.className = "packet-details";
  details.textContent = [`Level ${p.level}, ${p.subject}, Week ${p.week}`, when, p.problem].filter(Boolean).join(". ");
  const status = badge(p.status);
  status.classList.add("packet-status");
  li.append(name, details, status);
  const act = { Ready: ["Download", () => openFile(p.id, "docx")], "Needs review": ["Review", () => { location.hash = p.id; }] }[p.status];
  if (act) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secondary";
    button.textContent = act[0];
    button.setAttribute("aria-label", `${act[0]} ${name.textContent}`);
    button.addEventListener("click", act[1]);
    li.append(button);
  }
  if (!p.working) {
    li.append(deleteButton(p, async (deleted) => {
      if (job && job.id === p.id) $("start-over").click();  // its message and "Try again" are above the list
      await loadPackets();
      setStatus(`"${deleted}" is deleted.`);
      $("my-packets").querySelector("h2").focus();  // the button that had the focus is gone
    }));
  }
  return li;
}

async function loadPackets() {
  try {
    const packets = await api("/api/packets");
    $("packet-list").replaceChildren(...packets.map(packetItem));
    show("no-packets", !packets.length);
  } catch { /* the list is a convenience: the page works without it */ }
}

async function loadPerson() {
  try { show("manage", (await showPerson()).is_admin); } catch { /* a sign-in problem shows with the next action */ }
}

window.addEventListener("hashchange", resume);

loadPerson();
loadOptions();
loadPackets();
syncFile();
syncWatermark();
resume();
