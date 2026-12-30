// Shared by every page: calls to the server with errors people can read, and small helpers to build the page.
// All text goes in via textContent or el(), never innerHTML.

export const $ = (id) => document.getElementById(id);
export const show = (id, on) => { $(id).hidden = !on; };

// el("a", { href: "#x", class: "btn" }, "Open", icon("down"))
export function el(tag, props = {}, ...children) {
  const made = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith("on")) made.addEventListener(name.slice(2), value);
    else made.setAttribute(name, value === true ? "" : value);
  }
  made.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return made;
}

const SVG = "http://www.w3.org/2000/svg";
export function svg(tag, props = {}, ...children) {
  const made = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(props)) made.setAttribute(name, value);
  made.append(...children);
  return made;
}
export const icon = (name) => svg("svg", { class: "ic", "aria-hidden": "true" }, svg("use", { href: `/static/icons.svg#${name}` }));

export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
export const title = (fileName) => (fileName || "Document").replace(/\.docx$/i, "");

export function when(seconds) {
  const at = new Date(seconds * 1000), day = (d) => d.toDateString(), before = new Date();
  before.setDate(before.getDate() - 1);
  if (day(at) === day(new Date())) return at.toLocaleTimeString([], { timeStyle: "short" });
  return day(at) === day(before) ? "Yesterday" : at.toLocaleDateString([], { dateStyle: "medium" });
}

// Buttons of which one is pressed, such as All / Needs review / Ready. `pick(value)` gets its data-pick.
export function chips(id, pick) {
  const buttons = [...$(id).querySelectorAll("button")];
  const press = (value) => {
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.pick === value)));
    pick(value);
  };
  buttons.forEach((b) => b.addEventListener("click", () => press(b.dataset.pick)));
  return press;
}

function detailText(detail) {
  if (Array.isArray(detail)) return detail.map((d) => (typeof d === "string" ? d : d.msg || JSON.stringify(d))).join(" ");
  return String(detail);
}

export async function request(path, options) {
  let res;
  try { res = await fetch(path, options); } catch { throw new Error("Could not reach the server. Check your connection and try again."); }
  if (res.ok) return res;
  // Signed out meanwhile: sign in again, then come back to the same document (its id is in the hash).
  if (res.status === 401 && location.pathname !== "/sign-in") location.assign(`/sign-in${location.hash}`);
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  const error = new Error(body && body.detail ? detailText(body.detail) : `The server answered ${res.status}. Please try again.`);
  error.status = res.status;
  throw error;
}

export const api = async (path, options) => (await request(path, options)).json();
export const postJson = (path, body = {}) => api(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

// The signed-in person in the top bar. Nothing is shown when sign-in is off.
export async function showPerson() {
  const me = await api("/api/me");
  if (!me.signed_in) return me;
  $("person").textContent = me.name;
  show("account", true);
  $("sign-out").addEventListener("click", async () => {
    try { await postJson("/api/sign-out"); } finally { location.assign("/sign-in"); }
  });
  return me;
}
