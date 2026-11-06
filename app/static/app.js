// Plain-JS UI. Flow: upload -> (known? result : preview + chat -> approve) -> result -> approve output.
// API contract: docs/DESIGN.md section 10.

const $ = (id) => document.getElementById(id);

async function loadOptions() {
  const res = await fetch("/api/options");
  const { levels, subjects } = await res.json();
  $("level").innerHTML = levels.map((l) => `<option>${l}</option>`).join("");
  $("subject").innerHTML = subjects.map((s) => `<option>${s}</option>`).join("");
}

$("upload-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("upload-status").textContent = "Uploading and checking...";
  // TODO: POST /api/jobs (multipart), then branch on response.state:
  //   known layout   -> show result step
  //   new layout     -> show preview step (GET /api/jobs/{id}/preview)
  //   validation err -> show messages from the response
});

$("approve-preview").addEventListener("click", async () => {
  // TODO: POST /api/jobs/{id}/preview/approve -> show result step
});

$("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  // TODO: POST /api/jobs/{id}/chat {message} -> refresh preview, append to #chat-log
});

$("approve-output").addEventListener("click", async () => {
  // TODO: POST /api/jobs/{id}/output/approve
});

loadOptions();
