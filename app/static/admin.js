// Manage: people and saved layouts. Without accounts, as in the program for one computer, only the saved layouts.
// All server text goes in via textContent, never innerHTML.

import { $, api, chips, el, postJson, show, showPerson, svg } from "./api.js";

let accounts = true;
const nobody = () => accounts ? "Someone without an account" : "You";  // decided while sign-in was off

function status(text, isError = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", isError);
  if (text) $("status").scrollIntoView({ block: "nearest" });
}

// Run a change, then show the lists as they are now.
async function change(action, done = "") {
  document.querySelectorAll("main button, main input").forEach((e) => { e.disabled = true; });
  try {
    await action();
    status(done);
    await load();
    return true;
  } catch (err) {
    status(err.message, true);
    await load().catch(() => {});  // a switch or a name that was not saved shows as it is
    return false;
  } finally {
    document.querySelectorAll("main button, main input").forEach((e) => { e.disabled = false; });
  }
}

const button = (text, label, onClick) => el("button", { type: "button", class: "link", "aria-label": label, onclick: onClick }, text);

// ---- people ---------------------------------------------------------------------------------------------

function showTemporary(name, password) {
  $("temporary-for").textContent = name;
  $("temporary-password").textContent = password;
  show("temporary", true);
}

function initials(name) {
  const names = name.split(/\s+/).filter(Boolean);
  return [names[0], names.length > 1 && names[names.length - 1]].filter(Boolean).map((n) => [...n][0].toUpperCase()).join("");
}

function person(p) {
  const url = `/api/admin/people/${p.id}`;
  const state = p.disabled ? "Disabled" : p.must_change ? "Has not signed in yet" : p.is_admin ? "Can manage" : "";
  const actions = p.is_you ? [] : [
    button("Reset password", `Reset password of ${p.name}`, () => {
      if (!confirm(`Reset the password of ${p.name}? They are signed out and need a new temporary password.`)) return;
      change(async () => showTemporary(p.name, (await postJson(`${url}/reset`)).temporary_password));
    }),
    p.disabled
      ? button("Enable", `Enable ${p.name}`, () => change(() => postJson(url, { disabled: false }), `${p.name} can sign in again.`))
      : button("Disable", `Disable ${p.name}`, () => change(() => postJson(url, { disabled: true }), `${p.name} is signed out and can no longer sign in.`)),
  ];
  return el("li", { class: `person${p.disabled ? " off" : ""}` },
    el("i", { "aria-hidden": "true" }, initials(p.name)),
    el("b", {}, p.name + (p.is_you ? " (you)" : "")), el("span", { class: "email" }, p.email), el("span", { class: "role" }, state),
    el("span", { class: "acts" }, ...actions));
}

$("add-open").addEventListener("click", () => {
  const open = $("add-form").hidden;
  show("add-form", open);
  $("add-open").setAttribute("aria-expanded", String(open));
  if (open) $("add-form").elements.name.focus();
});

$("add-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const who = { name: form.elements.name.value, email: form.email.value, is_admin: form.is_admin.checked };
  const added = await change(async () => showTemporary(who.name, (await postJson("/api/admin/people", who)).temporary_password));
  if (added) form.reset();
});

$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("temporary-password").textContent);
    status("Copied.");
  } catch { status("Could not copy. Please select the password and copy it yourself.", true); }
});

// ---- saved layouts -----------------------------------------------------------------------------------------

// A small page drawn from the kinds of block in a layout. The saved layout holds no text of any document.
function drawing(blocks) {
  const parts = [svg("path", { fill: "#fff", d: "M0 0h170v220H0z" }), svg("path", { fill: "#0b5cd5", d: "M20 20h130v1H20z" })];
  const bar = (x, y, w, h, fill = "#c3cad6") => parts.push(svg("rect", { x, y, width: w, height: h, rx: 0.8, fill }));
  let y = 30;
  for (const block of blocks) {
    if (y > 205) break;
    const columns = Number((block.match(/^table_(\d+)col/) || [])[1] || 0);
    if (block === "title") { bar(20, y, 84, 7, "#17233b"); y += 14; }
    else if (block.endsWith("heading")) { bar(20, y + 2, 48, 4.5, "#0b5cd5"); y += 12; }
    else if (block === "directions") { bar(20, y, 74, 2.8, "#5d6678"); y += 7; }
    else if (columns) {
      const lines = [1, 2].map((n) => `M20 ${y + n * 8}h130`).join("") + Array.from({ length: columns - 1 }, (_, n) => `M${20 + (130 / columns) * (n + 1)} ${y}v24`).join("");
      parts.push(svg("path", { d: `M20 ${y}h130v24H20z${lines}`, fill: "none", stroke: "#8e98aa", "stroke-width": 0.8 }));
      y += 31;
    } else if (block === "numbered_item") {
      for (let n = 0; n < 3; n += 1) { bar(20, y, 54 - n * 5, 2.5); bar(90, y, 50 + n * 3, 2.5); y += 7; }
      y += 3;
    } else if (block === "image") { bar(50, y, 70, 30, "#dbe3ef"); y += 36; }
    else if (block !== "page_break") { bar(20, y, 130, 2.5); bar(20, y + 6, 98, 2.5); y += 14; }
  }
  return svg("svg", { viewBox: "0 0 170 220", "aria-hidden": "true" }, ...parts);
}

let names = {};
const nameOf = (id) => names[id] || id;
const day = (at) => new Date(at * 1000).toLocaleDateString();
const approvedBy = (x) => x.approved ? `${x.approved.who || nobody()},${day(x.approved.at)}` : `Not recorded, saved ${day(x.saved_at)}`;

function layout(x) {
  const url = `/api/admin/layouts/${x.id}`;
  const name = el("input", { type: "text", class: "name", value: x.name, maxlength: 60, "aria-label": `Name of ${x.name}`, title: "Change the name" });
  name.addEventListener("change", () => change(() => postJson(url, { name: name.value }), "The name is saved."));
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") name.blur(); });
  const turn = el("input", { type: "checkbox", role: "switch", class: "switch-on", checked: x.on, "aria-label": `Use ${x.name}` });
  turn.addEventListener("change", () => change(() => postJson(url, { on: turn.checked }), x.on ? `${x.name} is switched off.` : `${x.name} is in use again.`));
  return el("li", { class: `doc${x.on ? "" : " off"}` },
    el("span", { class: "pic" }, drawing(x.blocks)),
    el("div", { class: "name-line" }, name, turn),
    x.versions > 1 ? button("Earlier versions", `Earlier versions of ${x.name}`, () => openVersions(x)) : null);
}

let opened = null;  // the layout whose versions are shown

async function openVersions(x) {
  try {
    await showVersions(x);
    opened = x.id;
    $("more").open = true;
    $("versions-title").focus();
  } catch (err) { status(err.message, true); }
}

async function showVersions(x) {
  if (x) {
    const versions = await api(`/api/admin/layouts/${x.id}/versions`);
    const used = versions.find((v) => v.in_use);
    $("versions-title").textContent = `Versions of ${x.name}`;
    $("versions").replaceChildren(...versions.map((v) => versionRow(x, v, used)));
  }
  show("versions-of", Boolean(x));
}

const row = (...cells) => el("tr", {}, ...cells.map((cell) => el("td", {}, cell)));

function versionRow(x, v, used) {
  const now = v.in_use && x.on;
  const use = () => change(() => postJson(`/api/admin/layouts/${x.id}/versions/${v.version}`), `${x.name} now uses version ${v.version}.`);
  return row(`Version ${v.version}${now ? " (in use)" : ""}`, approvedBy(v), v.in_use ? "" : difference(v.settings, used.settings),
    now ? "" : button("Use this version", `Use version ${v.version} of ${x.name}`, use));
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
  const when = new Date(e.at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  return row(when, e.who || nobody(), e.action[0].toUpperCase() + e.action.slice(1), `${nameOf(e.layout)} (version ${e.version})`);
}

// ---- both ------------------------------------------------------------------------------------------------------

async function load() {
  const [layouts, history, people] = await Promise.all(
    ["layouts", "layouts/history", ...(accounts ? ["people"] : [])].map((list) => api(`/api/admin/${list}`)));
  names = Object.fromEntries(layouts.map((x) => [x.id, x.name]));
  if (people) $("people").replaceChildren(...people.map(person));
  $("layouts").replaceChildren(...layouts.map(layout));
  show("no-layouts", !layouts.length);
  await showVersions(layouts.find((x) => x.id === opened));
  $("history").replaceChildren(...history.map(eventRow));
  show("history-table", history.length > 0);
  show("no-history", !history.length);
}

const press = chips("panes", (pane) => {
  ["people", "layouts"].forEach((p) => show(`pane-${p}`, p === pane));
  history.replaceState(null, "", pane === "layouts" ? "#layouts" : location.pathname);
});

try {
  accounts = (await showPerson()).signed_in;
  show("panes", accounts);
  press(!accounts || location.hash === "#layouts" ? "layouts" : "people");  // a refresh stays where it was
  await load();
} catch (err) { status(err.message, true); }
