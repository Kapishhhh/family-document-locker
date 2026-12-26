"use strict";
const $ = (id) => document.getElementById(id);
let mode = "login", meta = null, folders = [];

// ---------- helpers ----------
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v !== null && v !== undefined) e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return e;
}
const opt = (value, text, selected) => h("option", { value, selected: !!selected }, text);
function toast(text, kind) { const t = $("toast"); t.textContent = text; t.className = "msg" + (kind ? " " + kind : ""); }
function fmtSize(b) { return b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB"; }
function minutesText(m) { return m >= 60 ? (m / 60) + " hour" + (m > 60 ? "s" : "") : m + " minutes"; }
async function api(path, opts = {}) {
  const res = await fetch(path, { credentials: "same-origin", ...opts });
  if (res.status === 401 && !path.startsWith("/api/login") && !path.startsWith("/api/register")) {
    showAuth(); throw new Error("Please log in.");
  }
  if (!res.ok) {
    let msg = res.statusText;
    try { const j = await res.json(); msg = Array.isArray(j.detail) ? j.detail.map((d) => d.msg).join("; ") : String(j.detail); } catch (e) { /* keep */ }
    throw new Error(msg);
  }
  return res.json();
}
const send = (method, path, obj) => api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(obj) });
async function guard(fn) { try { await fn(); } catch (err) { toast(err.message, "err"); } }

// ---------- login / create account ----------
function setMode(m) {
  mode = m;
  $("tabLogin").classList.toggle("active", m === "login");
  $("tabRegister").classList.toggle("active", m === "register");
  $("authBtn").textContent = m === "login" ? "Log in" : "Create account";
  $("password").autocomplete = m === "login" ? "current-password" : "new-password";
  setPasswordVisible(false);
  $("authMsg").textContent = ""; $("authMsg").className = "msg";
}
function setPasswordVisible(show) {
  $("password").type = show ? "text" : "password";
  const b = $("pwToggle");
  b.setAttribute("aria-pressed", String(show));
  b.setAttribute("aria-label", show ? "Hide password" : "Show password");
  b.title = show ? "Hide password" : "Show password";
  b.querySelector(".i-show").hidden = show;
  b.querySelector(".i-hide").hidden = !show;
}
$("pwToggle").onclick = () => setPasswordVisible($("password").type === "password");
$("tabLogin").onclick = () => setMode("login");
$("tabRegister").onclick = () => setMode("register");
function showAuth() { $("appView").hidden = true; $("authView").hidden = false; }
function showApp(username) { $("authView").hidden = true; $("appView").hidden = false; $("whoami").textContent = username; loadAll(); }

$("authForm").addEventListener("submit", async (e) => {
  e.preventDefault(); $("authBtn").disabled = true;
  try {
    const creds = { username: $("username").value, password: $("password").value };
    if (mode === "register") {
      await send("POST", "/api/register", creds);
      // Account created: go to the login form (do NOT log in automatically).
      const name = creds.username.trim().toLowerCase();
      setMode("login");
      $("username").value = name; $("password").value = ""; $("password").focus();
      $("authMsg").textContent = "Account created. Now log in with your username and password.";
      $("authMsg").className = "msg ok";
    } else {
      const d = await send("POST", "/api/login", creds);
      $("password").value = ""; setPasswordVisible(false); showApp(d.username);
    }
  } catch (err) { $("authMsg").textContent = err.message; $("authMsg").className = "msg err"; }
  $("authBtn").disabled = false;
});
$("logoutBtn").onclick = async () => { try { await api("/api/logout", { method: "POST" }); } catch (e) { /* ignore */ } $("rows").replaceChildren(); toast(""); showAuth(); };

// ---------- loading ----------
function filterParams() {
  const p = new URLSearchParams();
  if ($("fMember").value.trim()) p.set("member", $("fMember").value.trim());
  if ($("fType").value) p.set("doc_type", $("fType").value);
  if ($("fQ").value.trim()) p.set("q", $("fQ").value.trim());
  if ($("fFolder").value) p.set("folder_id", $("fFolder").value);
  return p;
}
async function loadAll() {
  try {
    const [f, list, exp] = await Promise.all([api("/api/folders"), api("/api/documents?" + filterParams()), api("/api/documents/expiring")]);
    folders = f.folders;
    renderFolders(); fillFolderSelects(); renderDocs(list); renderReminders(exp);
  } catch (err) { toast(err.message, "err"); }
}
async function loadDocsOnly() {
  try { renderDocs(await api("/api/documents?" + filterParams())); } catch (err) { toast(err.message, "err"); }
}
function fillFolderSelects() {
  const keepUpload = $("uploadFolder").value, keepFilter = $("fFolder").value;
  $("uploadFolder").replaceChildren(opt("", "No folder"), ...folders.map((f) => opt(f.id, f.name)));
  $("fFolder").replaceChildren(opt("", "All folders"), opt("none", "Not in a folder"), ...folders.map((f) => opt(f.id, f.name)));
  if (folders.some((f) => f.id === keepUpload)) $("uploadFolder").value = keepUpload;
  if (keepFilter === "none" || folders.some((f) => f.id === keepFilter)) $("fFolder").value = keepFilter;
}

// ---------- folders ----------
$("newFolderBtn").onclick = () => { $("folderForm").hidden = !$("folderForm").hidden; if (!$("folderForm").hidden) $("folderName").focus(); };
$("cancelFolder").onclick = () => { $("folderForm").hidden = true; $("folderForm").reset(); };
$("folderForm").addEventListener("submit", (e) => {
  e.preventDefault();
  guard(async () => {
    const f = await send("POST", "/api/folders", { name: $("folderName").value, member: $("folderMember").value, doc_type: $("folderType").value });
    $("folderForm").reset(); $("folderForm").hidden = true;
    await loadAll();
    $("uploadFolder").value = f.id; applyFolderDefaults();
    toast('Folder "' + f.name + '" created. Now choose your photos below and press Upload.', "ok");
    $("file").focus();
  });
});
function renderFolders() {
  $("folderCount").textContent = folders.length;
  $("noFolders").hidden = folders.length > 0;
  $("folderGrid").replaceChildren(...folders.map((f) => h("div", { class: "foldercard" },
    h("div", { class: "fname" }, "\uD83D\uDCC1 " + f.name),
    h("div", { class: "muted small" }, [f.member, f.doc_type].filter(Boolean).join(" \u00b7 ") || "No person or type set"),
    h("div", { class: "small" }, f.doc_count + (f.doc_count === 1 ? " file" : " files") + (f.doc_count ? " \u00b7 " + fmtSize(f.total_bytes) : "")),
    h("div", { class: "actions" },
      h("button", { class: "ghost", type: "button", onclick: () => openFolder(f.id) }, "Open"),
      h("button", { class: "ghost", type: "button", onclick: () => { $("uploadFolder").value = f.id; applyFolderDefaults(); $("uploadForm").scrollIntoView({ behavior: "smooth" }); $("file").focus(); } }, "Add files"),
      f.doc_count ? h("button", { class: "ghost", type: "button", onclick: () => { window.location.href = "/api/folders/" + f.id + "/download"; } }, "Download ZIP") : null,
      h("button", { class: "ghost", type: "button", onclick: () => guard(async () => {
        const n = prompt("New folder name:", f.name); if (!n || n === f.name) return;
        await send("PATCH", "/api/folders/" + f.id, { name: n }); toast("Folder renamed.", "ok"); loadAll();
      }) }, "Rename"),
      h("button", { class: "danger", type: "button", onclick: () => guard(() => deleteFolder(f)) }, "Delete")))));
}
function openFolder(id) {
  $("fMember").value = ""; $("fType").value = ""; $("fQ").value = ""; $("fFolder").value = id;
  loadDocsOnly(); $("docsCard").scrollIntoView({ behavior: "smooth" });
}
async function deleteFolder(f) {
  const msg = f.doc_count ? 'Delete the folder "' + f.name + '" AND its ' + f.doc_count + " file(s) permanently?" : 'Delete the empty folder "' + f.name + '"?';
  if (!confirm(msg)) return;
  await api("/api/folders/" + f.id + (f.doc_count ? "?delete_files=true" : ""), { method: "DELETE" });
  if ($("fFolder").value === f.id) $("fFolder").value = "";
  toast("Folder deleted.", "ok"); loadAll();
}
function applyFolderDefaults() {
  const f = folders.find((x) => x.id === $("uploadFolder").value);
  if (!f) return;
  if (f.member) $("member").value = f.member;
  if (f.doc_type) $("docType").value = f.doc_type;
}
$("uploadFolder").addEventListener("change", applyFolderDefaults);

// ---------- upload ----------
$("uploadForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const files = $("file").files;
  if (!files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("file", f);
  fd.append("member", $("member").value); fd.append("doc_type", $("docType").value);
  fd.append("expiry", $("expiry").value); fd.append("folder_id", $("uploadFolder").value);
  $("uploadBtn").disabled = true; toast("Uploading " + files.length + " file(s)\u2026");
  try {
    const d = await api("/api/documents", { method: "POST", body: fd });
    toast("Saved " + d.count + (d.count === 1 ? " file." : " files.") + " They stay in your locker until you delete them.", "ok");
    $("file").value = ""; $("expiry").value = ""; await loadAll();
  } catch (err) { toast(err.message, "err"); }
  $("uploadBtn").disabled = false;
});

// ---------- documents ----------
function expiryCell(d) {
  if (d.status === "none") return h("span", { class: "muted small" }, "No expiry");
  const text = d.status === "expired" ? "Date passed " + Math.abs(d.days_left) + " d ago"
             : d.status === "expiring" ? d.expiry + " (in " + d.days_left + " d)" : d.expiry;
  return h("span", { class: "chip " + d.status }, text);
}
function renderDocs(data) {
  $("count").textContent = data.count; $("empty").hidden = data.count > 0;
  $("rows").replaceChildren(...data.documents.map((d) => h("tr", {},
    h("td", {}, h("div", {}, d.filename), h("div", { class: "muted small" }, "Added " + new Date(d.uploaded_at).toLocaleDateString())),
    h("td", {}, d.member), h("td", {}, d.doc_type), h("td", {}, d.folder_name || "\u2013"),
    h("td", {}, expiryCell(d)), h("td", {}, fmtSize(d.size_bytes)),
    h("td", {}, h("div", { class: "actions" },
      h("button", { class: "ghost", type: "button", onclick: () => share(d.id, false) }, "Download"),
      h("button", { class: "ghost", type: "button", onclick: () => share(d.id, true) }, "Copy link"),
      h("button", { class: "ghost", type: "button", onclick: () => editDoc(d) }, "Edit"),
      h("button", { class: "danger", type: "button", onclick: () => removeDoc(d) }, "Delete"))))));
}
function renderReminders(exp) {
  $("alertBox").hidden = exp.count === 0;
  $("alertList").replaceChildren(...exp.documents.map((d) => {
    const when = d.status === "expired" ? "expiry date passed " + Math.abs(d.days_left) + " days ago" : "expires in " + d.days_left + " days";
    return h("li", {}, d.doc_type + " (" + d.member + ") \u2013 " + d.filename + " \u2013 " + when + " ",
      h("button", { class: "ghost", type: "button", onclick: () => editDoc(d) }, "Change date"));
  }));
}
async function share(id, copy) {
  await guard(async () => {
    const minutes = copy ? Number($("shareMin").value) : 5;
    const d = await api("/api/documents/" + id + "/share?minutes=" + minutes);
    const url = new URL(d.url, window.location.origin).href;
    if (!copy) { window.location.href = url; return; }
    try { await navigator.clipboard.writeText(url); toast("Link copied. It works for " + minutesText(minutes) + ". The document itself stays in your locker.", "ok"); }
    catch (e) { window.prompt("Copy this temporary link:", url); }
  });
}
async function removeDoc(d) {
  if (!confirm('Delete "' + d.filename + '" permanently?')) return;
  await guard(async () => { await api("/api/documents/" + d.id, { method: "DELETE" }); toast("Deleted " + d.filename, "ok"); loadAll(); });
}
function editDoc(d) {
  const f = $("editBox");
  const m = h("input", { name: "member", value: d.member, required: true, maxlength: 60 });
  const t = h("select", { name: "doc_type" }, meta.doc_types.map((x) => opt(x, x, x === d.doc_type)));
  const ex = h("input", { name: "expiry", type: "date", value: d.expiry || "" });
  const fo = h("select", { name: "folder_id" }, opt("", "No folder", !d.folder_id), folders.map((x) => opt(x.id, x.name, x.id === d.folder_id)));
  f.replaceChildren(h("div", { class: "card panel" },
    h("div", { class: "row" }, h("h2", {}, "Edit \u201c" + d.filename + "\u201d"), h("button", { class: "ghost", type: "button", onclick: () => f.replaceChildren() }, "Close")),
    h("form", { class: "grid", onsubmit: (e) => { e.preventDefault(); guard(async () => {
      await send("PATCH", "/api/documents/" + d.id, { member: m.value, doc_type: t.value, expiry: ex.value, folder_id: fo.value });
      f.replaceChildren(); toast("Saved changes.", "ok"); loadAll();
    }); } },
      h("div", {}, h("label", {}, "Family member"), m), h("div", {}, h("label", {}, "Document type"), t),
      h("div", {}, h("label", {}, "Expiry / reminder date"), ex,
        h("button", { class: "ghost tight", type: "button", onclick: () => { ex.value = ""; } }, "Remove expiry date")),
      h("div", {}, h("label", {}, "Folder"), fo),
      h("div", { class: "end" }, h("button", { class: "primary", type: "submit" }, "Save changes")))));
  f.scrollIntoView({ behavior: "smooth" });
}
$("filterForm").addEventListener("submit", (e) => { e.preventDefault(); loadDocsOnly(); });
$("clearFilter").onclick = () => { for (const id of ["fMember", "fQ", "fType", "fFolder"]) $(id).value = ""; loadDocsOnly(); };

// ---------- start ----------
(async function init() {
  try {
    const m = await api("/api/meta");
    meta = m;
    $("docType").replaceChildren(...m.doc_types.map((t) => opt(t, t)));
    $("fType").replaceChildren(opt("", "All types"), ...m.doc_types.map((t) => opt(t, t)));
    $("folderType").replaceChildren(opt("", "Any type"), ...m.doc_types.map((t) => opt(t, t)));
    $("shareMin").replaceChildren(...m.share_minutes.map((x, i) => opt(x, minutesText(x), i === 0)));
    $("file").accept = m.allowed_extensions.join(",");
    $("hint").textContent = "Allowed: " + m.allowed_extensions.join(", ") + " \u00b7 up to " + m.max_files + " files at a time \u00b7 max " + m.max_upload_mb + " MB each. Documents stay in your locker until you delete them.";
    $("tabRegister").hidden = !m.registration_open;
  } catch (e) { /* page still usable */ }
  try { const me = await api("/api/me"); showApp(me.username); } catch (e) { showAuth(); }
})();
