// Admin page: people and saved layouts. All server text goes in via textContent, never innerHTML.

import { $, api, badge, postJson, show, showPerson } from "./api.js";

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
  for (const cell of cells) tr.insertCell().append(...[cell].flat());  // text, or a badge and text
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
  return row([p.name + (p.is_you ? " (you)" : ""), p.email, [badge(state), p.is_admin ? " Admin" : ""]], buttons);
}

const day = (at) => new Date(at * 1000).toLocaleDateString();
const approvedBy = (x) => x.approved ? `${x.approved.who || NOBODY}, ${day(x.approved.at)}` : `Not recorded, saved ${day(x.saved_at)}`;

function layoutRow(x) {
  const flip = () => change(() => postJson(`/api/admin/layouts/${x.id}`, { on: !x.on }), x.on ? `${x.id} is switched off.` : `${x.id} is in use again.`);
  const buttons = [button(x.on ? "Switch off" : "Switch on", `Switch ${x.on ? "off" : "on"} ${x.id}`, flip)];
  if (x.versions > 1) buttons.unshift(button("Versions", `Versions of ${x.id}`, () => openVersions(x)));
  return row([`${x.id} (version ${x.version})`, x.contents, approvedBy(x), badge(x.on ? "In use" : "Off")], buttons);
}

let opened = null;  // the layout whose versions are shown

async function openVersions(x) {
  try {
    await showVersions(x);
    opened = x.id;
    $("versions-title").focus();
  } catch (err) { status(err.message, true); }
}

async function showVersions(layout) {
  if (layout) {
    const versions = await api(`/api/admin/layouts/${layout.id}/versions`);
    const used = versions.find((v) => v.in_use);
    $("versions-title").textContent = `Versions of ${layout.id}`;
    $("versions").replaceChildren(...versions.map((v) => versionRow(layout, v, used)));
  }
  show("versions-of", Boolean(layout));
}

function versionRow(layout, v, used) {
  const now = v.in_use && layout.on;
  const use = () => change(() => postJson(`/api/admin/layouts/${layout.id}/versions/${v.version}`), `${layout.id} now uses version ${v.version}.`);
  return row(
    [`Version ${v.version}${now ? " (in use)" : ""}`, approvedBy(v), v.in_use ? "" : difference(v.settings, used.settings)],
    now ? [] : [button("Use this version", `Use version ${v.version} of ${layout.id}`, use)],
  );
}

// What a version does that the one in use does not, and the other way round.
function difference(settings, used) {
  const added = settings.filter((line) => !used.includes(line)).join("; ");
  const missing = used.filter((line) => !settings.includes(line)).join("; ");
  if (added && missing) return `${added} (in use now: ${missing})`;
  if (added) return `Also: ${added}`;
  return missing ? `Without: ${missing}` : "Nothing in the main settings";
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
  await showVersions(layouts.find((x) => x.id === opened));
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
