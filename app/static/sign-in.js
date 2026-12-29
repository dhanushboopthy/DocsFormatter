// Sign in, then (with a temporary password) choose your own, then on to the app.

import { $, api, postJson, show } from "./api.js";

const signIn = $("sign-in-form");
const password = $("password-form");
const enter = () => location.replace(`/${location.hash}`);  // the hash names the packet someone was looking at

function choosePassword(current = "") {
  show("step-sign-in", false);
  show("step-password", true);
  password.email.value = signIn.email.value;  // so a password manager saves it for the right person
  password.current.value = current;
  (current ? password.new : password.current).focus();
}

async function submit(form, errorId, action) {
  const button = form.querySelector("button");
  button.disabled = true;
  $(errorId).textContent = "";
  try { await action(); } catch (err) { $(errorId).textContent = err.message; } finally { button.disabled = false; }
}

signIn.addEventListener("submit", (e) => {
  e.preventDefault();
  submit(signIn, "sign-in-error", async () => {
    const typed = signIn.password.value;
    const { must_change: mustChange } = await postJson("/api/sign-in", { email: signIn.email.value, password: typed });
    if (mustChange) choosePassword(typed);
    else enter();
  });
});

password.addEventListener("submit", (e) => {
  e.preventDefault();
  submit(password, "password-error", async () => {
    if (password.new.value !== password.again.value) throw new Error("The two new passwords are not the same.");
    await postJson("/api/password", { current: password.current.value, new: password.new.value });
    enter();
  });
});

// Already signed in, for example after going back in the browser.
try {
  const me = await api("/api/me");
  if (me.must_change) choosePassword();
  else enter();
} catch (err) {
  show("step-sign-in", true);
  if (err.status !== 401) $("sign-in-error").textContent = err.message;
  signIn.email.focus();
}
