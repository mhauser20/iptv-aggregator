"use strict";
const form = document.getElementById("login-form"), message = document.getElementById("login-message");
const say = (text) => { message.textContent = text; message.hidden = !text; };

const PROBLEMS = {
  failed: "Signing in there was cancelled or failed. Try again, or use your password.",
  provider: "The provider can't be reached right now. Use your password, or try again later.",
  expired: "That sign-in took too long or was already used. Try again.",
  unlinked: "That account is not linked to a user here. Log in with your password, then link it in the menu under your name.",
  refused: "Signing in was not possible. Ask the person who runs this app.",
};
const problem = new URLSearchParams(location.search).get("error");
if (problem) {
  say(PROBLEMS[problem] || PROBLEMS.failed);
  history.replaceState(null, "", "/login" + location.hash);
}

// the tab to go back to: in the address, or remembered while the browser was at the provider
const tab = location.hash || sessionStorage.getItem("tab") || "";
if (tab) sessionStorage.setItem("tab", tab);

form.onsubmit = async (e) => {
  e.preventDefault();
  const button = form.querySelector("button");
  button.disabled = true; say("");
  try {
    const r = await fetch("/api/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: form.elements.name.value, password: form.elements.password.value }),
    });
    if (r.ok || r.status === 409) { location.replace("/" + tab); return; }  // 409: login was switched off meanwhile
    say((await r.json().catch(() => ({}))).detail || "Something went wrong on the server. Try again.");
    form.elements.password.select();
  } catch { say("The server can't be reached."); }
  button.disabled = false;
};
