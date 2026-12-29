// Shared by every page: calls to the server with errors people can read.

export const $ = (id) => document.getElementById(id);
export const show = (id, on) => { $(id).hidden = !on; };

function detailText(detail) {
  if (Array.isArray(detail)) return detail.map((d) => (typeof d === "string" ? d : d.msg || JSON.stringify(d))).join(" ");
  return String(detail);
}

export async function request(path, options) {
  let res;
  try { res = await fetch(path, options); } catch { throw new Error("Could not reach the server. Check your connection and try again."); }
  if (res.ok) return res;
  // Signed out meanwhile: sign in again, then come back to the same packet (its id is in the hash).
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

// The signed-in person in the app bar. Nothing is shown when sign-in is off.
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
