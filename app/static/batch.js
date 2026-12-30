// Documents uploaded together: the uploads, and the progress of every one. A batch is only an id they share.

import { $, api, plural, postJson, show } from "./api.js";
import { fill } from "./cards.js";

const AT_ONCE = 2;  // uploads side by side
const RETRY_WAITS = [1000, 2000, 4000, 8000];  // ms, while the server cannot be reached
const sent = new Map();  // batch id -> [{ file, id, status, problem, done }], for batches sent from this page
let viewing = null;  // id of the batch on screen

// ---- uploading ---------------------------------------------------------------------------------------

const pause = (ms) => new Promise((done) => { setTimeout(done, ms); });

// An upload can arrive although its answer was lost: look before sending it again.
async function findArrived(id, row) {
  const known = new Set(sent.get(id).map((r) => r.id));
  let packets = [];
  try { packets = await api(`/api/batches/${id}`); } catch (err) { if (err.status !== 404) throw err; }
  return packets.find((p) => p.available && !known.has(p.id) && p.file_name === row.file.name);
}

async function sendRow(id, row) {
  Object.assign(row, { status: "Uploading", problem: null, canSend: false, done: false });
  const body = new FormData();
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
        if (unreachable) row.send = () => sendRow(id, row);
        row.canSend = unreachable;
      }
    }
  }
}

export async function sendBatch(files) {
  const id = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const rows = files.map((file) => ({ file, status: "Not uploaded yet", problem: null, done: false }));
  sent.set(id, rows);
  const left = [...rows];
  const next = async () => {
    for (let row = left.shift(); row; row = left.shift()) await sendRow(id, row);
  };
  history.replaceState(null, "", `#batch-${id}`);
  const sending = Promise.all(Array.from({ length: AT_ONCE }, next));
  follow(id);
  await sending;
}

const stillSending = (id) => (sent.get(id) || []).some((r) => !r.done);

window.addEventListener("beforeunload", (e) => { if ([...sent.keys()].some(stillSending)) e.preventDefault(); });

// A deleted document would show as "Waiting" for ever.
export function forget(jobId) {
  [...sent].forEach(([id, rows]) => {
    const left = rows.filter((r) => r.id !== jobId);
    if (left.length) sent.set(id, left);
    else sent.delete(id);
  });
}

// ---- progress ------------------------------------------------------------------------------------------

function render(packets, actions) {
  const byId = new Map(packets.map((p) => [p.id, p]));
  // Files on their way, or not accepted, are known only here; the rest comes from the server.
  const rows = sent.has(viewing)
    ? sent.get(viewing).map((r) => byId.get(r.id) || {
      file_name: r.file.name, status: r.id ? "Waiting" : r.status, problem: r.problem, send: r.canSend && r.send,
    })
    : packets;
  const count = (...statuses) => rows.filter((r) => statuses.includes(r.status)).length;
  const ready = count("Ready");
  const review = count("Needs review");
  const stopped = count("Failed", "Rejected", "Not accepted", "Not uploaded", "Not finished", "Files deleted");
  const waiting = count("Waiting for review");
  const going = rows.length - ready - review - stopped - waiting;
  $("batch-title").textContent = going ? `Formatting ${plural(rows.length, "document")}` : plural(rows.length, "document");
  $("batch-summary").textContent = [
    ready && `${ready} ready`, going && `${going} in progress`, review && `${review} to review`,
    waiting && `${waiting} waiting for another one to be approved`, stopped && `${stopped} not formatted`,
  ].filter(Boolean).join(", ") + ".";
  $("batch-zip-text").textContent = ready ? `Download ${plural(ready, "Word file")}` : "Download all";
  $("batch-zip").disabled = !ready;
  fill($("batch-list"), rows, actions);
}

let tools = {};
// From app.js: `open(id)`, `download(id)`, `status(text, isError)`, `enter()`, which shows this list instead of
// what was on screen, and `leave()`, which goes back to all documents.
export function setTools(given) { tools = given; }

export function closeBatch() { viewing = null; }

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
  const load = async () => {
    try {
      return await api(`/api/batches/${id}`);
    } catch (err) {
      if (err.status === 404 && sent.has(id)) return [];  // nothing has arrived yet
      throw err;
    }
  };
  const actions = {
    open: tools.open,
    download: tools.download,
    failed: (message) => tools.status(message, true),
    retry: async (jobId) => {
      let problem = null;
      try { await postJson(`/api/jobs/${jobId}/retry`); } catch (err) { problem = err.message; }
      if (viewing !== id) return;  // the person has gone elsewhere meanwhile
      if (problem) tools.status(problem, true);
      else follow(id);
    },
    send: (again) => { again(); follow(id); },
    deleted: async (name, jobId) => {
      forget(jobId);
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
