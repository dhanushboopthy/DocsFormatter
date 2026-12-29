// Packets uploaded together: the list with a week for each, the uploads, and the progress of every packet.
// A batch is only an id the packets share. All text goes in via textContent, never innerHTML.

import { $, api, postJson, show } from "./api.js";

const AT_ONCE = 2;  // uploads side by side
let uploading = null;  // { id, rows: [{ file, week, id, status, problem }] } of the last batch sent from this page
let viewing = null;  // id of the batch on screen

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function element(tag, text, className = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  if (className) el.className = className;
  return el;
}

// ---- before uploading: which files, and the week of each -------------------------------------------------

let chosen = [];

export const chosenFiles = () => chosen;

export function chooseFiles(files) {
  chosen = files.map((file) => ({ file, week: "" }));
  $("file-list").replaceChildren(...chosen.map((row) => {
    const li = document.createElement("li");
    const label = element("label", "Week ");
    const week = Object.assign(document.createElement("input"), { type: "number", min: 1, max: 52 });
    week.setAttribute("aria-label", `Week of ${row.file.name}`);
    week.addEventListener("input", () => { row.week = week.value; });
    label.append(week);
    li.append(element("span", row.file.name), label);
    row.input = week;
    suggestWeek(row);
    return li;
  }));
  show("file-list", chosen.length > 0);
}

async function suggestWeek(row) {
  try {
    const { week } = await api(`/api/weeks/next?name=${encodeURIComponent(row.file.name)}`);
    if (!row.week) { row.week = String(week); row.input.value = week; }  // not if typed meanwhile
  } catch { /* no suggestion: the user fills the week in */ }
}

export const missingWeek = () => chosen.find(({ week }) => !(Number(week) >= 1 && Number(week) <= 52));

// ---- uploading ---------------------------------------------------------------------------------------

// `fields` are the values shared by all packets: level, subject, watermark and its picture.
export async function sendBatch(fields) {
  const id = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const batch = { id, rows: chosen.map(({ file, week }) => ({ file, week, status: "Not uploaded yet", problem: null })) };
  uploading = batch;
  const left = [...batch.rows];
  const next = async () => {
    for (let row = left.shift(); row; row = left.shift()) {
      row.status = "Uploading";
      const body = new FormData();
      fields.forEach(([name, value]) => body.append(name, value));
      body.append("week", row.week);
      body.append("batch", id);
      body.append("file", row.file);
      try {
        row.id = (await api("/api/jobs", { method: "POST", body })).id;
      } catch (err) {  // this file only: the others go on
        row.status = "Not accepted";
        row.problem = err.message;
      }
      row.done = true;
    }
  };
  history.replaceState(null, "", `#batch-${id}`);
  const sent = Promise.all(Array.from({ length: AT_ONCE }, next));
  openBatch(id).catch(() => {});
  await sent;
}

const stillSending = () => Boolean(uploading) && uploading.rows.some((r) => !r.done);

window.addEventListener("beforeunload", (e) => { if (stillSending()) e.preventDefault(); });

// ---- progress ------------------------------------------------------------------------------------------

function actionButton(text, name, onClick, primary = false) {
  const b = element("button", text, primary ? "" : "secondary");
  b.type = "button";
  b.setAttribute("aria-label", `${text}: ${name}`);
  b.addEventListener("click", onClick);
  return b;
}

function rowItem(p, actions) {
  const li = document.createElement("li");
  const name = p.file_name || "Packet";
  const opens = p.id && ["Ready", "Needs review", "Failed"].includes(p.status);
  const title = element(opens ? "a" : "span", name);
  if (opens) title.href = `#${p.id}`;
  li.append(title, element("span", [p.level && `Level ${p.level}`, `Week ${p.week}`, p.problem].filter(Boolean).join(". "), "packet-details"));
  li.append(element("span", p.status, "packet-status"));
  if (p.status === "Ready") li.append(actionButton("Download", name, () => actions.download(p.id)));
  if (p.status === "Needs review") li.append(actionButton("Review", name, () => { location.hash = p.id; }, true));
  if (p.can_retry) li.append(actionButton("Try again", name, () => actions.retry(p.id)));
  return li;
}

function render(packets, actions) {
  const byId = new Map(packets.map((p) => [p.id, p]));
  // Files on their way, or not accepted, are known only here; the rest comes from the server.
  const rows = uploading && uploading.id === viewing
    ? uploading.rows.map((r) => byId.get(r.id) || { file_name: r.file.name, week: r.week, status: r.id ? "Waiting" : r.status, problem: r.problem })
    : packets;
  const count = (...statuses) => rows.filter((r) => statuses.includes(r.status)).length;
  const ready = count("Ready");
  const review = count("Needs review");
  const stopped = count("Failed", "Not accepted", "Not finished", "Files deleted");
  const waiting = count("Waiting for review");
  const going = rows.length - ready - review - stopped - waiting;
  $("batch-title").textContent = going ? `Converting ${plural(rows.length, "packet")}` : plural(rows.length, "packet");
  $("batch-summary").textContent = [
    ready && `${ready} ready`, going && `${going} in progress`, review && `${review} to review`,
    waiting && `${waiting} waiting for that review`, stopped && `${stopped} not converted`,
  ].filter(Boolean).join(", ") + ".";
  $("batch-zip").textContent = ready ? `Download ${plural(ready, "Word file")}` : "Download all";
  $("batch-zip").disabled = !ready;
  $("batch-list").replaceChildren(...rows.map((r) => rowItem(r, actions)));
}

let tools = {};
// From app.js: `download(id)`, `status(text, isError)` and `enter()`, which hides the other steps.
export function setTools(given) { tools = given; }

export function closeBatch() {
  viewing = null;
  show("step-batch", false);
}

// Show a batch and follow it until nothing is going on. Rejects when it cannot be shown at all.
export async function openBatch(id) {
  viewing = id;
  tools.enter();
  show("step-batch", true);
  const load = async () => {
    try {
      return await api(`/api/batches/${id}`);
    } catch (err) {
      if (err.status === 404 && uploading && uploading.id === id) return [];  // nothing has arrived yet
      throw err;
    }
  };
  const actions = {
    download: tools.download,
    retry: async (jobId) => {
      try { await postJson(`/api/jobs/${jobId}/retry`); } catch (err) { tools.status(err.message, true); return; }
      openBatch(id).catch((err) => tools.status(err.message, true));
    },
  };
  const turn = {};  // a newer openBatch takes over from this one
  openBatch.turn = turn;
  for (let failures = 0; viewing === id && openBatch.turn === turn;) {
    let packets;
    try {
      packets = await load();
      failures = 0;
    } catch (err) {
      failures += 1;  // the connection may drop for a moment
      if (err.status === 401 || err.status === 404 || failures === 10) throw err;
    }
    if (viewing !== id || openBatch.turn !== turn) return;
    if (packets) {
      render(packets, actions);
      const sending = stillSending() && uploading.id === id;
      if (!sending && !packets.some((p) => p.working)) return;
    }
    await new Promise((done) => { setTimeout(done, 1000); });
  }
}

$("batch-zip").addEventListener("click", async () => {
  try {
    await api(`/api/batches/${viewing}`);  // a plain link to a deleted batch would replace this page
    location.assign(`/api/batches/${viewing}/packets.zip`);
  } catch (err) {
    tools.status(err.status === 404 ? "These packets are no longer on the server." : err.message, true);
  }
});
