// A document as a card, in "Your documents" and in the list of documents uploaded together.
// (The code says "packet" for a document; people never see that word.)

import { api, el, icon, title, when } from "./api.js";

const KINDS = {
  ready: ["Ready"], wait: ["Needs review", "Waiting for review"], bad: ["Failed", "Not accepted", "Not uploaded"],
  busy: ["Waiting", "Converting", "Uploading", "Not uploaded yet"],
};
const SAID = { Converting: "Formatting", Failed: "Not formatted", Waiting: "Waiting its turn" };
export const kindOf = (status) => Object.keys(KINDS).find((k) => KINDS[k].includes(status)) || "none";
export const said = (status) => SAID[status] || status;

function act(text, name, onClick, primary = false) {
  return el("button", { type: "button", class: `btn${primary ? "" : " line"}`, "aria-label": `${text}: ${name}`, onclick: onClick }, text);
}

// `actions`: open(id), download(id), retry(id), send(again), deleted(name, id), failed(message).
function card(p, actions) {
  const name = title(p.file_name);
  const opens = Boolean(p.id) && p.available !== false && ["Ready", "Needs review", "Failed", "Rejected"].includes(p.status);
  const link = opens ? `#${p.id}` : null;
  const picture = el("img", { src: p.picture || `/static/${p.status === "Ready" ? "after" : "before"}.svg`, alt: "", loading: "lazy" });
  picture.addEventListener("error", () => { picture.src = "/static/before.svg"; }, { once: true });

  const buttons = [];
  if (p.status === "Needs review") buttons.push(act("Review", name, () => actions.open(p.id), true));
  if (p.status === "Ready") buttons.push(act("Open", name, () => actions.open(p.id)));
  if (p.can_retry) buttons.push(act("Try again", name, () => actions.retry(p.id), true));
  if (p.send) buttons.push(act("Try again", name, () => actions.send(p.send), true));
  if (p.status === "Failed") buttons.push(act("Details", name, () => actions.open(p.id)));
  if (p.status === "Ready") {
    buttons.push(el("button", { type: "button", class: "small", title: "Download", "aria-label": `Download: ${name}`, onclick: () => actions.download(p.id) }, icon("down")));
  }
  if (p.created_at && !p.working) buttons.push(deleteButton(p, name, actions));  // only what is on the server

  return el("li", { class: "doc", "data-kind": kindOf(p.status), "data-name": name.toLowerCase() },
    el(link ? "a" : "span", { class: "pic", href: link, tabindex: link ? "-1" : null, "aria-hidden": "true" }, picture),
    el("b", {}, link ? el("a", { href: link }, name) : name),
    el("span", { class: "state" }, said(p.status)),
    p.created_at ? el("time", {}, when(p.created_at)) : null,
    p.problem ? el("p", { class: "why" }, p.problem) : null,
    buttons.length ? el("div", { class: "acts" }, ...buttons) : null);
}

// Fill a list, keeping the cards of documents that did not change: a list is read again every second while
// something is going on, and must not flicker, load its pictures again or lose the focus.
export function fill(list, packets, actions) {
  const keys = packets.map((p) => JSON.stringify(p));
  const old = [...list.children];
  if (keys.length === old.length && keys.every((key, i) => old[i].key === key)) return;
  const known = new Map(old.map((li) => [li.key, li]));
  list.replaceChildren(...packets.map((p, i) => {
    const li = known.get(keys[i]) || card(p, actions);
    known.delete(keys[i]);  // two files can look alike
    li.key = keys[i];
    return li;
  }));
}

// Deletes a document after asking, or takes a card out of the list when its files are gone already.
function deleteButton(p, name, actions) {
  const gone = p.status === "Files deleted";
  const text = gone ? "Remove from the list" : "Delete";
  const button = el("button", { type: "button", class: "small", title: text, "aria-label": `${text}: ${name}` }, icon("trash"));
  button.addEventListener("click", async () => {
    if (!gone && !confirm(`Delete "${name}"? The document and its formatted file are removed from the server. This cannot be undone.`)) return;
    button.disabled = true;
    try {
      await api(`/api/jobs/${p.id}`, { method: "DELETE" });
    } catch (err) {
      if (err.status !== 404) {  // 404: deleted meanwhile, for example in another tab
        button.disabled = false;
        actions.failed(err.message);
        return;
      }
    }
    actions.deleted(name, p.id);
  });
  return button;
}
