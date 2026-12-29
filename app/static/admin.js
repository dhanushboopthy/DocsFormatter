// Admin page: people and saved layouts. All server text goes in via textContent, never innerHTML.

import { $, api, postJson, show, showPerson } from "./api.js";

const NOBODY = "Someone without an account";  // decided while sign-in was off

function status(text, isError = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", isError);
  if (text) $("status").scrollIntoView({ block: "nearest" });
}

// Run a change, then show the lists as they are now.
async function change(action, done = "") {
  document.querySelectorAll("button").forEach((b) => { b.disabled = true; });
  try {
    await action();
    status(done);
    await load();
    return true;
  } catch (err) {
    status(err.message, true);
    return false;
  } finally {
    document.querySelectorAll("button").forEach((b) => { b.disabled = false; });
  }
}

function button(text, label, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "secondary";
  b.textContent = text;
  b.setAttribute("aria-label", label);
  b.addEventListener("click", onClick);
  return b;
}

function row(cells, buttons) {
  const tr = document.createElement("tr");
  for (const text of cells) tr.insertCell().textContent = text;
  const last = tr.insertCell();
  last.className = "row-actions";
  last.append(...buttons);
  return tr;
}

function showTemporary(name, password) {
  $("temporary-for").textContent = name;
  $("temporary-password").textContent = password;
  show("temporary", true);
}

function personRow(p) {
  const url = `/api/admin/people/${p.id}`;
  const state = p.disabled ? "Disabled" : p.must_change ? "Has not signed in yet" : "Active";
  const buttons = p.is_you ? [] : [
    button("Reset password", `Reset password of ${p.name}`, () => {
      if (!confirm(`Reset the password of ${p.name}? They are signed out and need a new temporary password.`)) return;
      change(async () => showTemporary(p.name, (await postJson(`${url}/reset`)).temporary_password));
    }),
    p.disabled
      ? button("Enable", `Enable ${p.name}`, () => change(() => postJson(url, { disabled: false }), `${p.name} can sign in again.`))
      : button("Disable", `Disable ${p.name}`, () => change(() => postJson(url, { disabled: true }), `${p.name} is signed out and can no longer sign in.`)),
  ];
  return row([p.name + (p.is_you ? " (you)" : ""), p.email, state + (p.is_admin ? ", admin" : "")], buttons);
}

function layoutRow(x) {
  const flip = () => change(() => postJson(`/api/admin/layouts/${x.id}`, { on: !x.on }), x.on ? `${x.id} is switched off.` : `${x.id} is in use again.`);
  const day = (at) => new Date(at * 1000).toLocaleDateString();
  const approved = x.approved ? `${x.approved.who || NOBODY}, ${day(x.approved.at)}` : `Not recorded, saved ${day(x.saved_at)}`;
  return row(
    [`${x.id} (version ${x.version})`, x.contents, approved, x.on ? "In use" : "Off"],
    [button(x.on ? "Switch off" : "Switch on", `Switch ${x.on ? "off" : "on"} ${x.id}`, flip)],
  );
}

function eventRow(e) {
  const tr = document.createElement("tr");
  const when = new Date(e.at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const action = e.action[0].toUpperCase() + e.action.slice(1);
  for (const text of [when, e.who || NOBODY, action, `${e.layout} (version ${e.version})`]) tr.insertCell().textContent = text;
  return tr;
}

async function load() {
  const [people, layouts, history] = await Promise.all(
    ["people", "layouts", "layouts/history"].map((list) => api(`/api/admin/${list}`)));
  $("people").replaceChildren(...people.map(personRow));
  $("layouts").replaceChildren(...layouts.map(layoutRow));
  show("no-layouts", !layouts.length);
  $("history").replaceChildren(...history.map(eventRow));
  show("history-table", history.length > 0);
  show("no-history", !history.length);
}

$("add-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const person = { name: form.elements.name.value, email: form.email.value, is_admin: form.is_admin.checked };
  const added = await change(async () => showTemporary(person.name, (await postJson("/api/admin/people", person)).temporary_password));
  if (added) form.reset();
});

$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("temporary-password").textContent);
    status("Copied.");
  } catch { status("Could not copy. Please select the password and copy it yourself.", true); }
});

try {
  await showPerson();
  await load();
} catch (err) { status(err.message, true); }
