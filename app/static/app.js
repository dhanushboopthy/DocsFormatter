// Plain-JS UI. Flow: upload -> (known layout? result : preview + chat -> approve) -> result -> approve output.
// API contract: docs/DESIGN.md section 10. All server text goes in via textContent, never innerHTML;
// the preview HTML (ours, escaped) is shown in a sandboxed iframe.

const $ = (id) => document.getElementById(id);
const OUTPUT_STATES = ["OUTPUT_VALIDATED", "DELIVERED"];

let job = null;
let justSaved = false;

// ---- helpers ---------------------------------------------------------------------------------

function detailText(detail) {
  if (Array.isArray(detail)) return detail.map((d) => (typeof d === "string" ? d : d.msg || JSON.stringify(d))).join(" ");
  return String(detail);
}

async function api(path, options) {
  const res = await fetch(path, options);
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  if (!res.ok) throw new Error(body && body.detail ? detailText(body.detail) : `The server answered ${res.status}.`);
  return body;
}

function setStatus(text, isError = false) {
  $("upload-status").textContent = text;
  $("upload-status").classList.toggle("error", isError);
}

function busy(on) {
  document.querySelectorAll("button").forEach((b) => { b.disabled = on; });
}

function show(id, on) { $(id).hidden = !on; }

function listItem(text, kind = "") {
  const li = document.createElement("li");
  li.textContent = text;
  if (kind) li.className = kind;  // ok / info / warn / err: styled in styles.css
  return li;
}

// ---- rendering: one function decides what is visible from the job's state ----------------------------

async function renderPreview() {
  const res = await fetch(`/api/jobs/${job.id}/preview`);
  const frame = document.createElement("iframe");
  frame.title = "Layout preview";
  frame.setAttribute("sandbox", "");  // no scripts, no forms: the preview is structure only
  frame.srcdoc = await res.text();
  $("preview-frame").replaceChildren(frame);
}

function renderChat() {
  $("chat-log").replaceChildren(...job.chat.map((m) => {
    const li = listItem(m.text);
    li.className = m.from;
    return li;
  }));
}

function renderOutput() {
  const report = job.report || {};
  const items = [];
  const parts = job.watermark === "none" ? "header and footer are present (no watermark, as chosen)" : "header, footer and watermark are present";
  if (report.ok) items.push([`All checks passed: the file is valid, nothing was lost, and the ${parts}.`, "ok"]);
  (report.errors || []).forEach((e) => items.push([e, "err"]));
  if (report.old_pages) {
    items.push([`Pages: ${report.old_pages} to ${report.new_pages} (${Math.round(report.page_reduction * 100)}% fewer, approximate).`, "info"]);
  }
  (report.warnings || []).forEach((w) => items.push([w, "warn"]));
  $("validation").replaceChildren(...items.map(([text, kind]) => listItem(text, kind)));
  $("download-docx").href = job.downloads.docx || "#";
  show("pdf-part", Boolean(job.downloads.pdf));
  $("view-pdf").href = job.downloads.pdf || "#";
}

async function render(next) {
  job = next;
  const pending = job.state === "PREVIEW_PENDING";
  const output = OUTPUT_STATES.includes(job.state);
  const draft = job.rulebook && job.rulebook.status === "draft";

  show("step-preview", pending);
  show("step-output", output);
  show("step-chat", draft && (pending || output));
  show("retry", job.state === "FINGERPRINTED" && !job.rulebook);
  show("approve-output", output && draft);
  show("saved-note", justSaved);
  if (justSaved) $("saved-note").textContent = job.messages[job.messages.length - 1] || "This layout is saved.";

  const failed = job.state === "FAILED" || job.state === "FINGERPRINTED";
  setStatus(failed ? job.messages.join(" ") : "", failed);

  renderChat();
  if (pending) await renderPreview();
  if (output) renderOutput();
}

// ---- actions ---------------------------------------------------------------------------------------

async function run(action, onError) {
  busy(true);
  try {
    await render(await action());
  } catch (err) {
    onError(err.message);
  } finally {
    busy(false);
  }
}

$("upload-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  if (!form.file.files.length) { setStatus("Please choose a .docx file.", true); return; }
  // Convert sits beside the folded details, so an empty field may not have been seen yet.
  const customMark = form.watermark.value === "custom";
  const missing = [
    [form.subject, "Please enter the subject in Packet details.", !form.subject.value.trim()],
    [form.week, "Please enter the week (1 to 52) in Packet details.", !form.week.value.trim()],
    [form.watermark_image, "Please choose a watermark image in Packet details.", customMark && !form.watermark_image.files.length],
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
  ["step-preview", "step-chat", "step-output", "retry"].forEach((id) => show(id, false));
  setStatus("Uploading and checking... this can take a moment.");
  await run(() => api("/api/jobs", { method: "POST", body }), (m) => setStatus(m, true));
  loadOptions();  // a subject that just converted is suggested from now on
});

// Packet details (level, subject, week, watermark) and Convert stay folded away until a file is chosen
// and the user opens them with the toggle.
function setDetailsOpen(open) {
  $("details-toggle").setAttribute("aria-expanded", String(open));
  show("packet-details", open);
}

// Runs on change and on load: browsers such as Firefox keep a chosen file across a reload
// without firing `change`.
function syncFile() {
  const file = $("upload-form").file.files[0];
  const isDocx = Boolean(file) && file.name.toLowerCase().endsWith(".docx");
  if (file && !isDocx) setStatus(`"${file.name}" is not a Word file. Please choose a .docx packet.`, true);
  else setStatus("");
  show("upload-actions", isDocx);
  if (!isDocx) setDetailsOpen(false);
  if (isDocx) suggestWeek(file);
}

// Same file name as an earlier packet: suggest the week after its last converted one (1 if new).
// Only a suggestion: the user can still change it in Packet details.
async function suggestWeek(file) {
  try {
    const { week } = await api(`/api/weeks/next?name=${encodeURIComponent(file.name)}`);
    if ($("upload-form").file.files[0] === file) $("upload-form").week.value = week;  // still the chosen file
  } catch { /* no suggestion: the user fills the week in */ }
}

$("upload-form").file.addEventListener("change", syncFile);
window.addEventListener("pageshow", syncFile);

// The image picker only shows for "My own image"; on load too, as browsers keep the choice on reload.
function syncWatermark() {
  show("watermark-image-field", $("watermark").value === "custom");
}

$("watermark").addEventListener("change", syncWatermark);
window.addEventListener("pageshow", syncWatermark);

$("details-toggle").addEventListener("click", () => {
  setDetailsOpen($("details-toggle").getAttribute("aria-expanded") !== "true");
});

$("retry").addEventListener("click", () => {
  setStatus("Asking the AI again...");
  return run(() => api(`/api/jobs/${job.id}/retry`, { method: "POST" }), (m) => setStatus(m, true));
});

$("approve-preview").addEventListener("click", () => {
  setStatus("Converting your file... this can take a moment.");
  return run(() => api(`/api/jobs/${job.id}/preview/approve`, { method: "POST" }), (m) => setStatus(m, true));
});

$("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const message = $("chat-input").value.trim();
  if (!message) { $("chat-error").textContent = "Please describe what you would like changed."; return; }
  $("chat-error").textContent = "";
  await run(
    () => api(`/api/jobs/${job.id}/chat`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message }),
    }),
    (m) => { $("chat-error").textContent = m; },
  );
  if (!$("chat-error").textContent) $("chat-input").value = "";
});

$("approve-output").addEventListener("click", () => {
  justSaved = true;
  return run(() => api(`/api/jobs/${job.id}/output/approve`, { method: "POST" }), (m) => { justSaved = false; setStatus(m, true); });
});

// ---- start -----------------------------------------------------------------------------------------

async function loadOptions() {
  const { levels, subjects } = await api("/api/options");
  $("level").replaceChildren(...levels.map((l) => new Option(l, l)));
  // Subject is typed freely; the datalist only suggests. Prefill the first suggestion once.
  $("subject-options").replaceChildren(...subjects.map((s) => Object.assign(document.createElement("option"), { value: s })));
  if (!$("subject").value && subjects.length) $("subject").value = subjects[0];
}

loadOptions();
syncFile();
syncWatermark();
