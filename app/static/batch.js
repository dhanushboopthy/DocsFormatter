// Documents uploaded together: the list with a week for each, the uploads, and the progress of every one.
// A batch is only an id they share. (The code says "packet" for a document, people never see that word.) All text goes in via textContent, never innerHTML.

import { $, api, badge, postJson, show } from "./api.js";

const AT_ONCE = 2;  // uploads side by side
const RETRY_WAITS = [1000, 2000, 4000, 8000];  // ms, while the server cannot be reached
const sent = new Map();  // batch id -> [{ file, week, id, status, problem, done }], for batches sent from this page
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
    const { week } = await postJson("/api/weeks/next", { name: row.file.name });
    if (!row.week) { row.week = String(week); row.input.value = week; }  // not if typed meanwhile
  } catch { /* no suggestion: the user fills the week in */ }
}

export const missingWeek = () => chosen.find(({ week }) => !(Number(week) >= 1 && Number(week) <= 52));

// ---- uploading ---------------------------------------------------------------------------------------

const pause = (ms) => new Promise((done) => { setTimeout(done, ms); });

// An upload can arrive although its answer was lost: look before sending it again.
async function findArrived(id, row) {
  const known = new Set(sent.get(id).map((r) => r.id));
  let packets = [];
  try { packets = await api(`/api/batches/${id}`); } catch (err) { if (err.status !== 404) throw err; }
  return packets.find((p) => p.available && !known.has(p.id) && p.file_name === row.file.name && String(p.week) === String(Number(row.week)));
}

async function sendRow(id, row, fields) {
  Object.assign(row, { status: "Uploading", problem: null, canSend: false, done: false });
  const body = new FormData();
  fields.forEach(([name, value]) => body.append(name, value));
  body.append("week", row.week);
  body.append("batch", id);
  body.append("file", row.file);
  for (let attempt = 0; !row.done; attempt += 1) {
    try {
      const arrived = (attempt || row.sentBefore) && await findArrived(id, row);
      row.sentBefore = true;
      row.id = (arrived || await api("/api/jobs", { method: "POST", body })).id;
      row.done = true;
    } catch (err) {
      const unreachable = !err.status || err.status >= 500;
      if (unreachable && attempt < RETRY_WAITS.length) {
        row.problem = "The connection was lost. Trying again.";
        await pause(RETRY_WAITS[attempt]);
      } else {  // this file only: the others go on
        Object.assign(row, { done: true, status: unreachable ? "Not uploaded" : "Not accepted", problem: err.message });
        if (unreachable) row.send = () => sendRow(id, row, fields);
        row.canSend = unreachable;
      }
    }
  }
}

// `fields` are the values shared by all packets: level, subject, watermark and its picture.
export async function sendBatch(fields) {
  const id = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const rows = chosen.map(({ file, week }) => ({ file, week, status: "Not uploaded yet", problem: null, done: false }));
  sent.set(id, rows);
  const left = [...rows];
  const next = async () => {
    for (let row = left.shift(); row; row = left.shift()) await sendRow(id, row, fields);
  };
  history.replaceState(null, "", `#batch-${id}`);
  const sending = Promise.all(Array.from({ length: AT_ONCE }, next));
  follow(id);
  await sending;
}

const stillSending = (id) => (sent.get(id) || []).some((r) => !r.done);

window.addEventListener("beforeunload", (e) => { if ([...sent.keys()].some(stillSending)) e.preventDefault(); });

// ---- progress ------------------------------------------------------------------------------------------

function actionButton(text, name, onClick, primary = false) {
  const b = element("button", text, primary ? "" : "secondary");
  b.type = "button";
  b.setAttribute("aria-label", `${text}: ${name}`);
  b.addEventListener("click", onClick);
  return b;
}

// Deletes a document after asking, or takes a line out of the list when its files are gone already.
// `after(name)` runs once it is done. Used in both lists.
export function deleteButton(p, after) {
  const name = p.file_name || "Document";
  const gone = p.status === "Files deleted";
  const b = document.createElement("button");
  b.type = "button";
  b.className = "quiet delete";
  b.title = gone ? "Remove from the list" : "Delete";
  b.setAttribute("aria-label", `${b.title}: ${name}`);
  b.append(Object.assign(document.createElement("img"), { src: "/static/delete.svg", alt: "" }));
  b.addEventListener("click", async () => {
    if (!gone && !confirm(`Delete "${name}"? The document and its converted file are removed from the server. This cannot be undone.`)) return;
    b.disabled = true;
    try {
      await api(`/api/jobs/${p.id}`, { method: "DELETE" });
    } catch (err) {
      if (err.status !== 404) {  // 404: deleted meanwhile, for example in another tab
        b.disabled = false;
        tools.status(err.message, true);
        return;
      }
    }
    [...sent].forEach(([id, rows]) => {  // or it would show as "Waiting" for ever
      const left = rows.filter((r) => r.id !== p.id);
      if (left.length) sent.set(id, left);
      else sent.delete(id);
    });
    after(name);
  });
  return b;
}

function rowItem(p, actions) {
  const li = document.createElement("li");
  const name = p.file_name || "Document";
  const opens = p.id && ["Ready", "Needs review", "Failed", "Rejected"].includes(p.status);
  const title = element(opens ? "a" : "span", name);
  if (opens) title.href = `#${p.id}`;
  li.append(title, element("span", [p.level && `Level ${p.level}`, `Week ${p.week}`, p.problem].filter(Boolean).join(". "), "packet-details"));
  const status = badge(p.status);
  status.classList.add("packet-status");
  li.append(status);
  // A document that others wait for is opened first; it can be downloaded there too.
  if (p.status === "Needs review" || p.holds) li.append(actionButton("Review", name, () => { location.hash = p.id; }, true));
  else if (p.status === "Ready") li.append(actionButton("Download", name, () => actions.download(p.id)));
  if (p.can_retry) li.append(actionButton("Try again", name, () => actions.retry(p.id)));
  if (p.send) li.append(actionButton("Try again", name, () => actions.send(p.send)));
  if (p.created_at && !p.working) li.append(deleteButton(p, actions.deleted));  // only what is on the server
  return li;
}

function render(packets, actions) {
  const byId = new Map(packets.map((p) => [p.id, p]));
  // Files on their way, or not accepted, are known only here; the rest comes from the server.
  const rows = sent.has(viewing)
    ? sent.get(viewing).map((r) => byId.get(r.id) || {
      file_name: r.file.name, week: r.week, status: r.id ? "Waiting" : r.status, problem: r.problem, send: r.canSend && r.send,
    })
    : packets;
  const count = (...statuses) => rows.filter((r) => statuses.includes(r.status)).length;
  const ready = count("Ready");
  const review = count("Needs review");
  const stopped = count("Failed", "Rejected", "Not accepted", "Not uploaded", "Not finished", "Files deleted");
  const waiting = count("Waiting for review");
  const going = rows.length - ready - review - stopped - waiting;
  $("batch-title").textContent = going ? `Converting ${plural(rows.length, "document")}` : plural(rows.length, "document");
  $("batch-summary").textContent = [
    ready && `${ready} ready`, going && `${going} in progress`, review && `${review} to review`,
    waiting && `${waiting} waiting for a layout to be saved`, stopped && `${stopped} not converted`,
  ].filter(Boolean).join(", ") + ".";
  $("batch-zip").textContent = ready ? `Download ${plural(ready, "Word file")}` : "Download all";
  $("batch-zip").disabled = !ready;
  $("batch-list").replaceChildren(...rows.map((r) => rowItem(r, actions)));
}

let tools = {};
// From app.js: `download(id)`, `status(text, isError)`, `enter()`, which hides the other steps, and `leave()`, which
// goes back to the start.
export function setTools(given) { tools = given; }

export function closeBatch() {
  viewing = null;
  show("step-batch", false);
}

const follow = (id) => openBatch(id).catch((err) => { if (viewing === id) tools.status(err.message, true); });

// Show a batch and follow it until nothing is going on. While the server cannot be reached it says so and
// keeps asking. Rejects when the batch is not there, or the person is signed out.
export async function openBatch(id) {
  if (viewing !== id) {
    $("batch-title").textContent = "Your documents";
    $("batch-summary").textContent = "";
    $("batch-list").replaceChildren();
  }
  viewing = id;
  tools.enter();
  show("step-batch", true);
  const load = async () => {
    try {
      return await api(`/api/batches/${id}`);
    } catch (err) {
      if (err.status === 404 && sent.has(id)) return [];  // nothing has arrived yet
      throw err;
    }
  };
  const actions = {
    download: tools.download,
    retry: async (jobId) => {
      let problem = null;
      try { await postJson(`/api/jobs/${jobId}/retry`); } catch (err) { problem = err.message; }
      if (viewing !== id) return;  // the person has gone elsewhere meanwhile
      if (problem) tools.status(problem, true);
      else follow(id);
    },
    send: (again) => { again(); follow(id); },
    deleted: async (name) => {
      if (viewing !== id) return;
      try {
        await openBatch(id);
      } catch (err) {
        if (err.status !== 404) { tools.status(err.message, true); return; }
        tools.leave();  // that was the last one
      }
      tools.status(`"${name}" is deleted.`);
    },
  };
  const turn = {};  // a newer openBatch takes over from this one
  openBatch.turn = turn;
  for (let failures = 0; ;) {
    const sending = stillSending(id);  // read before the list: an upload that ends meanwhile is not in it yet
    let packets;
    try {
      packets = await load();
    } catch (err) {
      if (err.status === 401 || err.status === 404) throw err;
      failures += 1;
    }
    if (viewing !== id || openBatch.turn !== turn) return;
    if (packets) {
      if (failures) tools.status("");
      failures = 0;
      render(packets, actions);
      if (!sending && !packets.some((p) => p.working)) return;
    } else {
      tools.status("Could not reach the server. Trying again.", true);
    }
    await pause(Math.min(1000 * (failures + 1), 5000));
  }
}

$("batch-zip").addEventListener("click", async () => {
  try {
    await api(`/api/batches/${viewing}`);  // a plain link to a deleted batch would replace this page
    location.assign(`/api/batches/${viewing}/packets.zip`);
  } catch (err) {
    tools.status(err.status === 404 ? "These documents are no longer on the server." : err.message, true);
  }
});
