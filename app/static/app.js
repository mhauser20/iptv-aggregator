"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// marks requests as the web UI's own, so the API access settings never lock it out
const UI_TOKEN = $('meta[name="ui-token"]').content;
// who is logged in; both blank while login is off, when everyone may do everything
const ROLE = $('meta[name="user-role"]').content, USER = $('meta[name="user-name"]').content;
const may = (role) => !ROLE || ROLE === "admin" || ROLE === role;

async function uiFetch(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { ...(opts.headers || {}), "X-UI-Token": UI_TOKEN } });
  // the login has ended (a 401 that asks for ADMIN_PASSWORD names a scheme): log in, then come back to this tab
  if (r.status === 401 && !r.headers.get("WWW-Authenticate")) {
    location.replace("/login" + location.hash);
    return new Promise(() => {});  // the page is going away: nothing more to do or to complain about
  }
  return r;
}
async function api(path, opts = {}) {
  const o = { ...opts, headers: { ...(opts.headers || {}) } };
  if (o.body && !(o.body instanceof FormData)) {
    o.headers["Content-Type"] = "application/json";
    o.body = JSON.stringify(o.body);
  }
  const r = await uiFetch(path, o);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    alert(`Error: ${msg}`);
    throw new Error(msg);
  }
  return r.json();
}
// like api(), but the caller shows the error
async function quietApi(path, method = "GET", body) {
  const r = await uiFetch(path, body ? { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : { method });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(d.detail || r.statusText), { status: r.status });
  return d;
}
const post = (p, body = {}) => api(p, { method: "POST", body });
const put = (p, body) => api(p, { method: "PUT", body });
const del = (p) => api(p, { method: "DELETE" });
const debounce = (fn, ms = 300) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const ago = (iso) => {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
};
const res = (h) => !h ? "" : h >= 2000 ? "4K" : h >= 1000 ? "1080p" : h >= 700 ? "720p" : `${h}p`;

// ------------------------------------------------------------ tabs
const loaders = {};
$$("#tabs a").forEach((a) => a.addEventListener("click", () => showTab(a.dataset.tab)));
function showTab(name) {
  if (!$(`#tabs [data-tab="${CSS.escape(name)}"]`)) name = "dashboard";  // unknown, or not for this role
  $$("#tabs a").forEach((a) => a.classList.toggle("active", a.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${name}`));
  location.hash = name;
  loaders[name]?.();
  document.dispatchEvent(new CustomEvent("tab", { detail: name }));  // player.js stops and resumes with it
}

// ------------------------------------------------------------ dashboard / status
let lastJob = null;
async function refreshStatus() {
  let st;
  try { st = await (await uiFetch("/api/status")).json(); } catch { return; }
  const c = st.counts;
  $("#stats").innerHTML = [
    ["Sources", c.sources], ["Streams", c.streams], ["Working streams", c.streams_ok],
    ["Dead streams", c.streams_dead], ["Merged channels", c.channels],
    ["In playlist", c.channels_enabled], ["With guide", c.channels_with_epg],
  ].map(([l, n]) => `<div class="card"><div class="n">${(n ?? 0).toLocaleString()}</div><div class="l">${l}</div></div>`).join("");
  if (may("editor")) {
    $("#url-playlist").value = st.urls.playlist;
    $("#url-epg").value = st.urls.epg;
    $("#joblog").textContent = [...st.job.log].reverse().join("\n");
  } else $("#app-version").textContent = `v${st.version}`;
  const p = st.probe;
  let txt = st.job.current ? `Working: ${st.job.current.replace("_", " ")}` : "Idle";
  if (p.running) txt += ` — tested ${p.done}/${p.total} (${p.ok} ok, ${p.dead} dead)`;
  if (st.job.pending.length > 1) txt += ` · ${st.job.pending.length - 1} queued`;
  $("#jobstatus").textContent = txt;
  // when a job finishes, reload whatever tab is open
  if (lastJob && !st.job.current) loaders[location.hash.slice(1) || "dashboard"]?.(true);
  lastJob = st.job.current;
}
setInterval(refreshStatus, 3000);
loaders.dashboard = refreshStatus;
$$("[data-copy]").forEach((b) => b.addEventListener("click", () => {
  const i = $("#" + b.dataset.copy); i.select();
  // browsers only offer the clipboard API on https and localhost
  if (navigator.clipboard) navigator.clipboard.writeText(i.value); else document.execCommand("copy");
  b.textContent = "Copied"; setTimeout(() => (b.textContent = "Copy"), 1200);
}));
$("#btn-refresh-all").onclick = () => post("/api/jobs/refresh_all").then(refreshStatus);
$("#btn-test-enabled").onclick = () => post("/api/jobs/test_streams?scope=enabled").then(refreshStatus);
$("#btn-test-untested").onclick = () => post("/api/jobs/test_streams?scope=untested").then(refreshStatus);
$("#btn-rebuild").onclick = () => post("/api/jobs/rebuild").then(refreshStatus);

// ------------------------------------------------------------ sources
loaders.sources = async () => {
  const rows = await api("/api/sources");
  $("#sources-table").innerHTML = `<tr><th>Name</th><th>Type</th><th>Streams</th><th>Priority</th><th>Max conn.</th><th>Last refresh</th><th></th></tr>` +
    rows.map((s) => `<tr class="${s.enabled ? "" : "off"}">
      <td>${esc(s.name)}${s.last_error ? `<div class="err">${esc(s.last_error)}</div>` : ""}</td>
      <td>${s.type === "xtream" ? "Xtream" : "M3U"}</td><td>${s.stream_count}</td><td>${s.priority}</td>
      <td>${s.max_connections}</td><td>${ago(s.last_refresh)}</td>
      <td><button class="small" data-act="refresh" data-id="${s.id}">Refresh</button>
          <button class="small" data-act="edit" data-id="${s.id}">Edit</button>
          <button class="small danger" data-act="delete" data-id="${s.id}">Delete</button></td></tr>`).join("");
  $("#sources-table").onclick = async (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const id = b.dataset.id;
    if (b.dataset.act === "refresh") await post(`/api/sources/${id}/refresh`);
    if (b.dataset.act === "delete" && confirm("Delete this source and its streams?")) { await del(`/api/sources/${id}`); loaders.sources(); }
    if (b.dataset.act === "edit") fillSourceForm(rows.find((r) => r.id == id));
    refreshStatus();
  };
};
function fillSourceForm(s) {
  const f = $("#source-form");
  f.reset();
  $("#source-form-title").textContent = s ? `Edit ${s.name}` : "Add source";
  if (s) for (const el of f.elements) {
    if (!el.name || !(el.name in s)) continue;
    if (el.type === "checkbox") el.checked = !!s[el.name]; else el.value = s[el.name] ?? "";
  }
  f.elements.id.value = s ? s.id : "";
  toggleXt();
}
function toggleXt() { const xt = $("#source-form").elements.type.value === "xtream"; $$("#source-form .xt").forEach((e) => (e.style.display = xt ? "" : "none")); }
$("#source-form").elements.type.addEventListener("change", toggleXt);
$("#source-form-reset").onclick = () => fillSourceForm(null);
$("#source-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target, d = {};
  for (const el of f.elements) {
    if (!el.name || el.name === "id") continue;
    d[el.name] = el.type === "checkbox" ? (el.checked ? 1 : 0) : el.type === "number" ? Number(el.value) : el.value.trim();
  }
  if (f.elements.id.value) await put(`/api/sources/${f.elements.id.value}`, d); else await post("/api/sources", d);
  fillSourceForm(null); loaders.sources(); refreshStatus();
};
$("#upload-form").onsubmit = async (e) => {
  e.preventDefault();
  await api("/api/sources/upload", { method: "POST", body: new FormData(e.target) });
  e.target.reset(); loaders.sources();
};
toggleXt();

// ------------------------------------------------------------ categories
let groupRows = [];
loaders.groups = async () => {
  const srcs = await api("/api/sources");
  const sel = $("#groups-source"), cur = sel.value;
  sel.innerHTML = `<option value="">All sources</option>` + srcs.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
  sel.value = cur;
  $("#rule-source").innerHTML = `<option value="">any source</option>` + srcs.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
  await loadGroups();
  await loadCategoryTools();
  const fl = await api("/api/filters");
  $("#filters").innerHTML = fl.map((f) => `<li><code>${esc(f.pattern)}</code> <button class="small danger" data-id="${f.id}">Remove</button></li>`).join("") || `<li class="muted">No filters</li>`;
};
async function loadGroups() {
  const p = new URLSearchParams({ search: $("#groups-search").value });
  if ($("#groups-source").value) p.set("source_id", $("#groups-source").value);
  groupRows = await api(`/api/groups?${p}`);
  $("#groups-table").innerHTML = `<tr><th></th><th>Category</th><th>Source</th><th>Streams</th><th>In playlist as</th></tr>` +
    groupRows.map((g) => `<tr class="${g.enabled ? "" : "off"}"><td><input type="checkbox" data-id="${g.id}" ${g.enabled ? "checked" : ""}></td>
      <td>${esc(g.name || "(no category)")}</td><td class="muted">${esc(g.source_name)}</td><td>${g.stream_count}</td>
      <td>${g.output_group === null ? `<span class="pill dead">dropped by rule</span>` : g.output_group !== g.name ? `<span class="pill ok">${esc(g.output_group || "(none)")}</span>` : `<span class="muted">same</span>`}</td></tr>`).join("");
}
let ruleRows = [], orderRows = [];
async function loadCategoryTools() {
  const [sug, rules, order] = await Promise.all([api("/api/category-suggestions"), api("/api/category-rules"), api("/api/group-order")]);
  ruleRows = rules; orderRows = order;
  $("#suggestions").innerHTML = sug.length ? sug.map((x, i) => `<div class="toolbar" data-sug="${i}">
      <input value="${esc(x.target_group)}" style="width:180px"> ←
      <span>${x.categories.map((c) => `<code>${esc(c)}</code>`).join(" ")}</span>
      <span class="muted">${x.streams} streams</span><button class="small primary" data-accept="${i}">Accept</button></div>`).join("")
    : `<p class="muted">No suggestions right now.</p>`;
  $("#suggestions").onclick = async (e) => {
    const b = e.target.closest("[data-accept]"); if (!b) return;
    const x = sug[+b.dataset.accept], name = $(`[data-sug="${b.dataset.accept}"] input`).value.trim();
    await post("/api/category-suggestions/accept", { target_group: name || x.target_group, categories: x.categories });
    loaders.groups();
  };
  $("#rules-table").innerHTML = rules.length ? `<tr><th>#</th><th>Category</th><th>Source</th><th>Becomes</th><th></th></tr>` + rules.map((r, i) => `<tr>
      <td class="muted">${i + 1}</td>
      <td>${r.match_type === "regex" ? `<span class="pill">regex</span> ` : ""}<code>${esc(r.pattern)}</code></td>
      <td class="muted">${esc(r.source_name || "any")}</td>
      <td>${r.action === "drop" ? `<span class="pill dead">dropped</span>` : esc(r.target_group)}</td>
      <td><button class="small" data-ract="up" data-i="${i}" ${i === 0 ? "disabled" : ""}>↑</button>
          <button class="small" data-ract="down" data-i="${i}" ${i === rules.length - 1 ? "disabled" : ""}>↓</button>
          <button class="small danger" data-ract="delete" data-i="${i}">Delete</button></td></tr>`).join("")
    : `<tr><td class="muted">No rules yet.</td></tr>`;
  $("#order-table").innerHTML = order.map((g, i) => `<tr${g.ordered ? "" : ' class="muted"'}>
      <td class="muted">${i + 1}</td><td>${esc(g.name || "Uncategorized")}</td>
      <td><button class="small" data-oact="up" data-i="${i}" ${i === 0 ? "disabled" : ""}>↑</button>
          <button class="small" data-oact="down" data-i="${i}" ${i === order.length - 1 ? "disabled" : ""}>↓</button>
          <button class="small" data-oact="top" data-i="${i}" ${i === 0 ? "disabled" : ""}>Top</button></td></tr>`).join("") || `<tr><td class="muted">No groups yet.</td></tr>`;
}
$("#rules-table").onclick = async (e) => {
  const b = e.target.closest("[data-ract]"); if (!b) return;
  const i = +b.dataset.i, ids = ruleRows.map((r) => r.id);
  if (b.dataset.ract === "delete") await del(`/api/category-rules/${ids[i]}`);
  else { const j = b.dataset.ract === "up" ? i - 1 : i + 1; [ids[i], ids[j]] = [ids[j], ids[i]]; await post("/api/category-rules/reorder", { ids }); }
  loaders.groups();
};
$("#order-table").onclick = async (e) => {
  const b = e.target.closest("[data-oact]"); if (!b) return;
  const i = +b.dataset.i, names = orderRows.map((g) => g.name);
  if (b.dataset.oact === "top") names.unshift(names.splice(i, 1)[0]);
  else { const j = b.dataset.oact === "up" ? i - 1 : i + 1; [names[i], names[j]] = [names[j], names[i]]; }
  orderRows = await put("/api/group-order", { names });
  loadCategoryTools();
};
$("#rule-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  await post("/api/category-rules", { match_type: f.match_type.value, pattern: f.pattern.value, source_id: f.source_id.value || null, action: f.action.value, target_group: f.target_group.value });
  f.reset(); setTimeout(loaders.groups, 1500);
};
$("#groups-table").onchange = async (e) => {
  const cb = e.target; if (!cb.dataset.id) return;
  await post("/api/groups/bulk", { ids: [cb.dataset.id], enabled: cb.checked });
  cb.closest("tr").classList.toggle("off", !cb.checked);
};
$("#groups-search").oninput = debounce(loadGroups);
$("#groups-source").onchange = loadGroups;
$("#groups-all-on").onclick = async () => { await post("/api/groups/bulk", { ids: groupRows.map((g) => g.id), enabled: true }); loadGroups(); };
$("#groups-all-off").onclick = async () => { await post("/api/groups/bulk", { ids: groupRows.map((g) => g.id), enabled: false }); loadGroups(); };
$("#filter-add").onclick = async () => { const v = $("#filter-pattern").value.trim(); if (!v) return; await post("/api/filters", { pattern: v }); $("#filter-pattern").value = ""; loaders.groups(); };
$("#filters").onclick = async (e) => { const b = e.target.closest("button"); if (b) { await del(`/api/filters/${b.dataset.id}`); loaders.groups(); } };

// ------------------------------------------------------------ channels
const chState = { page: 1, size: 100, selected: new Set() };
loaders.channels = async (quiet) => {
  if (!quiet) {
    const gs = await api("/api/channel-groups");
    const sel = $("#ch-group"), cur = sel.value;
    sel.innerHTML = `<option value="">All groups</option>` + gs.map((g) => `<option value="${esc(g.name)}">${esc(g.name || "(none)")} (${g.enabled}/${g.count})</option>`).join("");
    sel.value = cur;
  }
  const p = new URLSearchParams({
    search: $("#ch-search").value, group: $("#ch-group").value, enabled: $("#ch-enabled").value,
    health: $("#ch-health").value, epg: $("#ch-epg").value, page: chState.page, size: chState.size,
  });
  const data = await api(`/api/channels?${p}`);
  const pages = Math.max(1, Math.ceil(data.total / data.size));
  $("#ch-count").textContent = `${data.total.toLocaleString()} channels`;
  $("#ch-page").textContent = `${data.page} / ${pages}`;
  chState.pages = pages;
  $("#channels-table").innerHTML = `<tr><th><input type="checkbox" id="ch-all"></th><th>#</th><th></th><th>Name</th><th>Group</th><th>Streams</th><th>Best</th><th>Guide</th><th>On</th></tr>` +
    data.items.map((c) => {
      const health = c.ok_count ? `<span class="pill ok">${c.ok_count} ok</span>` : c.dead_count === c.stream_count ? `<span class="pill dead">dead</span>` : `<span class="pill">untested</span>`;
      const best = c.best_height ? `${res(c.best_height)}${c.best_fps ? ` · ${Math.round(c.best_fps)}fps` : ""}` : "";
      return `<tr class="${c.enabled ? "" : "off"}" data-id="${c.id}">
        <td><input type="checkbox" class="sel" data-id="${c.id}" ${chState.selected.has(c.id) ? "checked" : ""}></td>
        <td class="${c.number ? "" : "muted"}" title="${c.number ? "fixed number" : "automatic number"}">${c.out_number ?? c.number ?? ""}</td>
        <td>${c.logo ? `<img class="logo" loading="lazy" src="${esc(c.logo)}" onerror="this.style.visibility='hidden'">` : ""}</td>
        <td><button class="small" data-play="${c.id}" data-name="${esc(c.name)}" title="Watch" aria-label="Watch ${esc(c.name)}">▶</button> <a class="link" data-open="${c.id}">${esc(c.name)}</a></td>
        <td class="muted">${esc(c.group_title)}</td>
        <td>${c.stream_count} ${health}</td><td>${best}</td>
        <td>${c.epg_channel_id ? `<span class="pill ok" title="${esc(c.epg_channel_id)}">yes</span>` : `<span class="pill warn">none</span>`}</td>
        <td><input type="checkbox" class="en" data-id="${c.id}" ${c.enabled ? "checked" : ""}></td></tr>`;
    }).join("");
};
const reloadChannels = debounce(() => { chState.page = 1; loaders.channels(true); });
["#ch-search"].forEach((s) => ($(s).oninput = reloadChannels));
["#ch-group", "#ch-enabled", "#ch-health", "#ch-epg"].forEach((s) => ($(s).onchange = () => { chState.page = 1; loaders.channels(true); }));
$("#ch-prev").onclick = () => { if (chState.page > 1) { chState.page--; loaders.channels(true); } };
$("#ch-next").onclick = () => { if (chState.page < chState.pages) { chState.page++; loaders.channels(true); } };
$("#channels-table").onclick = (e) => {
  const a = e.target.closest("[data-open]"); if (a) openChannel(+a.dataset.open);
  const w = e.target.closest("[data-play]"); if (w) watchChannel({ id: +w.dataset.play, name: w.dataset.name });
};
$("#channels-table").onchange = async (e) => {
  const t = e.target;
  if (t.id === "ch-all") { $$("#channels-table .sel").forEach((cb) => { cb.checked = t.checked; chState.selected[t.checked ? "add" : "delete"](+cb.dataset.id); }); return; }
  if (t.classList.contains("sel")) chState.selected[t.checked ? "add" : "delete"](+t.dataset.id);
  if (t.classList.contains("en")) { await put(`/api/channels/${t.dataset.id}`, { enabled: t.checked }); t.closest("tr").classList.toggle("off", !t.checked); }
};
async function bulk(body) { await post("/api/channels/bulk", { ids: [...chState.selected], ...body }); chState.selected.clear(); loaders.channels(); }
$("#ch-enable").onclick = () => bulk({ enabled: true });
$("#ch-disable").onclick = () => bulk({ enabled: false });
$("#ch-test-sel").onclick = async () => {
  const ids = [...chState.selected];
  if (!ids.length) return alert("Select one or more channels to test.");
  const r = await post("/api/channels/test", { ids });
  const b = $("#ch-test-sel");
  b.textContent = r.queued ? `Testing ${r.streams} streams…` : "Already queued";
  setTimeout(() => (b.textContent = "Test selected"), 3000);
  refreshStatus();
};
$("#ch-setgroup").onclick = () => { const g = prompt("Group name for selected channels:"); if (g) bulk({ group_title: g }); };
$("#ch-merge").onclick = async () => {
  const ids = [...chState.selected];
  if (ids.length < 2) return alert("Select two or more channels to merge.");
  if (!confirm(`Merge ${ids.length} channels into one? The first selected keeps its name and settings.`)) return;
  await post(`/api/channels/${ids[0]}/merge`, { ids: ids.slice(1) });
  chState.selected.clear(); loaders.channels();
};

async function openChannel(id) {
  const c = await api(`/api/channels/${id}`);
  const dlg = $("#ch-dialog");
  const how = { tvg: "tvg-id", name: "name", loose: "loose name" };
  const guideRows = c.guides.map((g, i) => `<tr${g.source_enabled ? "" : ' class="off"'}>
      <td class="muted">${i + 1}</td>
      <td><span class="pill ${i === 0 ? "ok" : ""}">${esc(g.xml_id)}</span> ${esc(g.display_names.join(", "))}</td>
      <td class="muted">${esc(g.source_name)}${g.how ? ` · by ${how[g.how] || g.how}` : ""}${i === 0 ? " · main" : " · fills gaps"}</td>
      <td><button class="small" data-gact="up" data-i="${i}" ${i === 0 ? "disabled" : ""}>↑</button>
          <button class="small" data-gact="down" data-i="${i}" ${i === c.guides.length - 1 ? "disabled" : ""}>↓</button>
          <button class="small danger" data-gact="remove" data-i="${i}">Remove</button></td></tr>`).join("");
  $("#ch-detail").innerHTML = `
    <div class="detail-head">${c.logo ? `<img src="${esc(c.logo)}">` : ""}<div><h2>${esc(c.name)}</h2>
      <div class="muted">Matched as: ${esc(c.auto_name)} · ${c.streams.length} streams</div></div></div>
    <form class="form" id="ch-form">
      <label>Name <input name="name" value="${esc(c.name)}"></label>
      <label>Group <input name="group_title" value="${esc(c.group_title)}"></label>
      <label>Logo URL <input name="logo" value="${esc(c.logo)}"></label>
      <label>Channel number (blank = auto) <input name="number" type="number" value="${c.number ?? ""}"></label>
      <label class="check"><input type="checkbox" name="enabled" ${c.enabled ? "checked" : ""}> In playlist</label>
      <div class="span2"><button type="submit">Save</button> <button type="button" id="ch-watch">▶ Watch</button> <button type="button" id="ch-test">Test all streams</button>
        <span class="muted">Clearing name, group or logo returns to the automatic value.</span></div>
    </form>
    <h3>Guide</h3>
    <p class="hint">The first guide is used in full; the ones below only fill times it leaves empty. ${c.epg_manual ? "Set by hand." : "Matched automatically."}</p>
    ${c.guides.length ? `<table class="grid" id="guide-table">${guideRows}</table>` : `<span class="pill warn">no guide</span>`}
    <div style="margin-top:6px">${c.epg_manual ? `<button class="small" id="epg-auto">Back to automatic</button>` : ""}
      ${c.guides.length ? `<button class="small" id="epg-none">No guide</button>` : ""}</div>
    <input id="epg-search" placeholder="Search guide channels to add…" style="margin-top:8px;width:100%">
    <div class="epg-results" id="epg-results" hidden></div>
    <h3>Listings</h3>
    <p class="hint">What each guide has for this channel, lined up by time, next to what your player gets. Times are in this browser's time zone. Use Compare in the search above to look at a guide channel before adding it.</p>
    <div class="listings" id="listings"><span class="muted">Loading listings…</span></div>
    <h3>Streams (best first)</h3>
    <table class="grid" id="stream-table"><tr><th>Source</th><th>Original name</th><th>Status</th><th>Video</th><th>Checked</th><th></th></tr>
    ${c.streams.map((s, i) => `<tr>
      <td>${esc(s.source_name)}${i === 0 ? ' <span class="pill ok">plays</span>' : ""}${s.preference ? ' <span class="pill warn">preferred</span>' : ""}${s.pinned_channel_id ? ' <span class="pill">pinned</span>' : ""}</td>
      <td>${esc(s.name)}<div class="muted">${esc(s.group_title)}</div></td>
      <td><span class="pill ${s.status === "ok" ? "ok" : s.status === "dead" ? "dead" : ""}">${s.status}</span>${s.check_error ? `<div class="err">${esc(s.check_error)}</div>` : ""}</td>
      <td>${s.height ? `${s.width}×${s.height}${s.fps ? ` @ ${s.fps}` : ""}<div class="muted">${esc(s.vcodec || "")} ${esc(s.acodec || "")}${s.bitrate ? ` · ${(s.bitrate / 1e6).toFixed(1)} Mb/s` : ""}</div>` : ""}</td>
      <td class="muted">${ago(s.checked_at)}</td>
      <td><button class="small" data-sact="watch" data-sid="${s.id}" title="Watch this stream">▶</button>
        <button class="small" data-sact="test" data-sid="${s.id}">Test</button>
        <button class="small" data-sact="prefer" data-sid="${s.id}" data-p="${s.preference ? 0 : 1}">${s.preference ? "Unprefer" : "Prefer"}</button>
        <button class="small" data-sact="detach" data-sid="${s.id}">Split out</button>
        ${s.pinned_channel_id ? `<button class="small" data-sact="unpin" data-sid="${s.id}">Unpin</button>` : ""}</td></tr>`).join("")}
    </table>`;
  if (!dlg.open) dlg.showModal();

  $("#ch-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    await put(`/api/channels/${id}`, { name: f.name.value.trim(), group_title: f.group_title.value.trim(), logo: f.logo.value.trim(), number: f.number.value, enabled: f.enabled.checked });
    dlg.close(); loaders.channels();
  };
  $("#ch-watch").onclick = () => { dlg.close(); watchChannel({ id, name: c.name }); };
  $("#ch-test").onclick = async () => { await post(`/api/channels/${id}/test`); refreshStatus(); setTimeout(() => openChannel(id), 4000); };
  const setGuides = async (list) => {
    await put(`/api/channels/${id}/epg`, { guides: list.map((g) => ({ epg_source_id: g.epg_source_id, xml_id: g.xml_id })) });
    openChannel(id);
  };
  const noneBtn = $("#epg-none");
  if (noneBtn) noneBtn.onclick = () => setGuides([]);
  const autoBtn = $("#epg-auto");
  if (autoBtn) autoBtn.onclick = async () => { await put(`/api/channels/${id}/epg`, { auto: true }); setTimeout(() => openChannel(id), 1500); };
  const gt = $("#guide-table");
  if (gt) gt.onclick = (e) => {
    const b = e.target.closest("[data-gact]"); if (!b) return;
    const list = [...c.guides], i = +b.dataset.i;
    if (b.dataset.gact === "remove") list.splice(i, 1);
    else { const j = b.dataset.gact === "up" ? i - 1 : i + 1; [list[i], list[j]] = [list[j], list[i]]; }
    setGuides(list);
  };
  const box = $("#epg-results");
  $("#epg-search").oninput = debounce(async (e) => {
    const v = e.target.value.trim(); if (!v) { box.hidden = true; return; }
    const r = await api(`/api/epg-channels?search=${encodeURIComponent(v)}`);
    box.hidden = false;
    box.innerHTML = r.map((x) => `<div data-src="${x.epg_source_id}" data-xid="${esc(x.xml_id)}"><button class="small" data-preview title="Show its listings below without adding it">Compare</button> <b>${esc(x.xml_id)}</b> ${esc(JSON.parse(x.display_names).join(", "))} <span class="muted">· ${esc(x.source_name)}</span></div>`).join("") || `<div class="muted">No matches</div>`;
  });
  box.onclick = async (e) => {
    const d = e.target.closest("[data-xid]"); if (!d) return;
    if (e.target.closest("[data-preview]")) {
      const key = `${d.dataset.src}|${d.dataset.xid}`;
      if (!listingPreviews.cols.some((p) => p.key === key)) {
        const p = await api(`/api/epg-sources/${d.dataset.src}/listings?xml_id=${encodeURIComponent(d.dataset.xid)}`);
        listingPreviews.cols.push({ ...p, key });
      }
      showListings(id);
      $("#listings").scrollIntoView({ behavior: "smooth", block: "nearest" });
      return;
    }
    setGuides([...c.guides, { epg_source_id: +d.dataset.src, xml_id: d.dataset.xid }]);
  };
  if (listingPreviews.cid !== id) { listingPreviews.cid = id; listingPreviews.cols = []; }
  listingCache = null;
  showListings(id);
  $("#stream-table").onclick = async (e) => {
    const b = e.target.closest("[data-sact]"); if (!b) return;
    const sid = b.dataset.sid;
    if (b.dataset.sact === "watch") { dlg.close(); return watchChannel({ id, name: c.name }, +sid); }
    if (b.dataset.sact === "test") { b.textContent = "…"; await post(`/api/streams/${sid}/test`); openChannel(id); }
    if (b.dataset.sact === "prefer") { await post(`/api/streams/${sid}/prefer`, { preference: +b.dataset.p }); openChannel(id); }
    if (b.dataset.sact === "unpin") { await post(`/api/streams/${sid}/unpin`); setTimeout(() => openChannel(id), 1500); }
    if (b.dataset.sact === "detach") {
      const name = prompt("Name for the new channel (blank = automatic):", "");
      if (name === null) return;
      const r = await post(`/api/streams/${sid}/detach`, { name: name || null });
      openChannel(r.channel_id);
    }
  };
}

// Guide listings side by side in the channel dialog. Previews are guide channels
// the user is comparing before adding; they last while the same channel is open.
const listingPreviews = { cid: null, cols: [] };
let listingCache = null;

async function showListings(cid) {
  const el = $("#listings");
  if (!el) return;
  try {
    if (!listingCache || listingCache.cid !== cid) listingCache = { cid, data: await api(`/api/channels/${cid}/listings`) };
  } catch (err) { el.innerHTML = `<span class="err">Couldn't read the guides: ${esc(String(err.message || err))}</span>`; return; }
  if ($("#listings") !== el || listingCache.cid !== cid) return;  // dialog moved on meanwhile
  el.innerHTML = renderListings(listingCache.data, listingPreviews.cols);
  el.onclick = (e) => {
    const b = e.target.closest("[data-unpreview]"); if (!b) return;
    listingPreviews.cols = listingPreviews.cols.filter((p) => p.key !== b.dataset.unpreview);
    showListings(cid);
  };
  const now = el.querySelector("tr.now-row");
  if (now) el.scrollTop = Math.max(0, now.offsetTop - el.querySelector("thead").offsetHeight);
}

function renderListings(data, previews) {
  const cols = [
    { label: "Your player gets", sub: "merged", progs: data.merged, merged: true },
    ...data.guides.map((g, i) => ({ label: `#${i + 1} ${g.source_name}`, sub: g.xml_id, progs: g.programmes })),
    ...previews.map((p) => ({ label: p.source_name, sub: p.xml_id, progs: p.programmes, key: p.key })),
  ];
  if (!data.guides.length && !previews.length) return `<span class="muted">This channel has no guide yet. Search above and press Compare to look at one.</span>`;
  const t = (s) => new Date(s).getTime();
  const from = t(data.from), nowMs = Date.now();
  const starts = [...new Set(cols.flatMap((c) => c.progs.map((p) => Math.max(t(p.start), from))))].sort((a, b) => a - b);
  if (!starts.length) return `<span class="muted">None of these guides has programmes for the next day. The guide file may be old or empty; try refreshing it on the Guide (EPG) page.</span>`;
  const hm = (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const day = (ms) => new Date(ms).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  const ptr = cols.map(() => 0);
  let html = `<table class="grid listing-grid"><thead><tr><th>Time</th>${cols.map((c) =>
    `<th${c.merged ? ' class="merged"' : ""}>${esc(c.label)}${c.key ? ` <span class="pill warn">not added</span> <button class="small" data-unpreview="${esc(c.key)}">✕</button>` : ""}<div class="muted">${esc(c.sub)} · ${c.progs.length} programmes</div></th>`).join("")}</tr></thead><tbody>`;
  let lastDay = "";
  for (const s of starts) {
    if (day(s) !== lastDay) { lastDay = day(s); html += `<tr class="day"><td colspan="${cols.length + 1}">${esc(lastDay)}</td></tr>`; }
    const cells = cols.map((c, ci) => {
      const ps = c.progs;
      while (ptr[ci] < ps.length && t(ps[ptr[ci]].stop) <= s && Math.max(t(ps[ptr[ci]].start), from) < s) ptr[ci]++;
      const p = ps[ptr[ci]];
      if (!p || Math.max(t(p.start), from) > s) return `<td class="gap">${c.merged ? "nothing" : ""}</td>`;
      const isNow = t(p.start) <= nowMs && nowMs < t(p.stop);
      if (Math.max(t(p.start), from) < s) return `<td class="cont${isNow ? " now" : ""}"></td>`;
      const tip = `${hm(t(p.start))}–${hm(t(p.stop))}${p.subtitle ? `\n${p.subtitle}` : ""}${p.desc ? `\n\n${p.desc}` : ""}`;
      return `<td class="prog${isNow ? " now" : ""}" title="${esc(tip)}"><b>${esc(p.title || "(no title)")}</b>${c.merged && p.rank > 0 ? ` <span class="pill warn">from #${p.rank + 1}</span>` : ""}
        ${p.subtitle ? `<div class="muted">${esc(p.subtitle)}</div>` : ""}<div class="muted">until ${hm(t(p.stop))}</div></td>`;
    });
    const rowNow = s <= nowMs && cols.some((c, ci) => { const p = c.progs[ptr[ci]]; return p && t(p.start) <= nowMs && nowMs < t(p.stop) && Math.max(t(p.start), from) === s; });
    html += `<tr${rowNow ? ' class="now-row"' : ""}><td class="muted">${hm(s)}</td>${cells.join("")}</tr>`;
  }
  return html + "</tbody></table>";
}

// ------------------------------------------------------------ EPG
loaders.epg = async () => {
  if (!pub.catalogs.length) loadPublic().catch(() => {});
  const rows = await api("/api/epg-sources");
  $("#epg-table").innerHTML = `<tr><th></th><th>Name</th><th>URL</th><th>Channels</th><th>Programmes</th><th>Priority</th><th>Last refresh</th><th>On</th><th></th></tr>` +
    rows.map((e) => `<tr class="${e.enabled ? "" : "off"}" data-id="${e.id}">
      <td class="drag" draggable="true" title="Drag to change priority">⠿</td>
      <td>${esc(e.name)}${e.origin_source_id ? ' <span class="pill">provider</span>' : ""}${e.last_error ? `<div class="err">${esc(e.last_error)}</div>` : ""}</td>
      <td class="muted" style="max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(e.url)}</td>
      <td>${e.channel_count}</td><td>${e.programme_count.toLocaleString()}</td>
      <td><input type="number" value="${e.priority}" data-prio="${e.id}" style="width:64px"></td>
      <td>${ago(e.last_refresh)}</td>
      <td><input type="checkbox" data-en="${e.id}" ${e.enabled ? "checked" : ""}></td>
      <td><button class="small" data-act="refresh" data-id="${e.id}">Refresh</button>
          <button class="small danger" data-act="delete" data-id="${e.id}">Delete</button></td></tr>`).join("");
};
// drag guide rows to set priority (top = highest)
let dragRow = null;
const clearDrop = () => document.querySelectorAll("#epg-table tr.drop-before, #epg-table tr.drop-after")
  .forEach((r) => r.classList.remove("drop-before", "drop-after"));
$("#epg-table").addEventListener("dragstart", (e) => {
  dragRow = e.target.closest("tr[data-id]");
  if (!dragRow) return;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", dragRow.dataset.id);
  e.dataTransfer.setDragImage(dragRow, 20, 20);
  dragRow.classList.add("dragging");
});
$("#epg-table").addEventListener("dragover", (e) => {
  const tr = e.target.closest("tr[data-id]");
  if (!dragRow || !tr || tr === dragRow) return;
  e.preventDefault();
  clearDrop();
  const r = tr.getBoundingClientRect();
  tr.classList.add(e.clientY < r.top + r.height / 2 ? "drop-before" : "drop-after");
});
$("#epg-table").addEventListener("drop", async (e) => {
  const tr = e.target.closest("tr[data-id]");
  if (!dragRow || !tr || tr === dragRow) return;
  e.preventDefault();
  if (tr.classList.contains("drop-before")) tr.before(dragRow); else tr.after(dragRow);
  clearDrop();
  const ids = [...document.querySelectorAll("#epg-table tr[data-id]")].map((r) => +r.dataset.id);
  await put("/api/epg-sources/order", { ids });
  loaders.epg(); refreshStatus();
});
$("#epg-table").addEventListener("dragend", () => {
  if (dragRow) dragRow.classList.remove("dragging");
  dragRow = null; clearDrop();
});
$("#epg-table").onclick = async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.act === "refresh") await post(`/api/epg-sources/${b.dataset.id}/refresh`);
  if (b.dataset.act === "delete" && confirm("Delete this guide source?")) { await del(`/api/epg-sources/${b.dataset.id}`); loaders.epg(); }
  refreshStatus();
};
$("#epg-table").onchange = async (e) => {
  const t = e.target;
  if (t.dataset.en) await put(`/api/epg-sources/${t.dataset.en}`, { enabled: t.checked ? 1 : 0 });
  if (t.dataset.prio) { await put(`/api/epg-sources/${t.dataset.prio}`, { priority: +t.value }); loaders.epg(); }
};
// public guide catalogs
const pub = { catalogs: [], entries: [] };
const pubChecked = () => [...document.querySelectorAll("#pub-list input:checked:not(:disabled)")];
async function loadPublic(refresh = false) {
  if (!pub.catalogs.length) {
    pub.catalogs = await api("/api/public-epg");
    $("#pub-catalog").innerHTML = pub.catalogs.map((c) => `<option value="${c.key}">${esc(c.title)}</option>`).join("");
  }
  const key = $("#pub-catalog").value;
  const cat = pub.catalogs.find((c) => c.key === key);
  $("#pub-note").innerHTML = `${esc(cat.note)} <a class="link" href="${cat.homepage}" target="_blank" rel="noopener">${esc(cat.homepage)}</a>`;
  $("#pub-hours").value = cat.refresh_hours;
  $("#pub-list").innerHTML = `<div class="muted" style="padding:8px">Loading…</div>`;
  const r = await api(`/api/public-epg/${key}${refresh ? "?refresh=1" : ""}`);
  if (key !== $("#pub-catalog").value) return;
  pub.entries = r.entries;
  $("#pub-error").hidden = !r.error;
  $("#pub-error").textContent = r.error || "";
  renderPublic();
}
function renderPublic() {
  const f = $("#pub-filter").value.trim().toLowerCase();
  const rows = pub.entries.filter((e) => !f || `${e.name} ${e.detail}`.toLowerCase().includes(f));
  $("#pub-list").innerHTML = rows.map((e) => `<label class="${e.added ? "added" : ""}" title="${esc(e.url)}">
      <input type="checkbox" value="${esc(e.id)}" ${e.added ? "checked disabled" : ""}>
      <span>${esc(e.name)}${e.added ? ' <span class="pill ok">added</span>' : ""}${e.detail ? `<div class="d">${esc(e.detail)}</div>` : ""}</span></label>`).join("")
    || `<div class="muted" style="padding:8px">${pub.entries.length ? "No matches" : "No guides listed"}</div>`;
  pubSelChanged();
}
function pubSelChanged() {
  const n = pubChecked().length;
  $("#pub-add").disabled = !n;
  $("#pub-add").textContent = n ? `Add ${n} selected` : "Add selected";
}
$("#pub-catalog").onchange = () => { $("#pub-filter").value = ""; loadPublic(); };
$("#pub-reload").onclick = () => loadPublic(true);
$("#pub-filter").oninput = debounce(renderPublic, 150);
$("#pub-list").onchange = pubSelChanged;
$("#pub-add").onclick = async () => {
  const ids = pubChecked().map((i) => i.value);
  if (!ids.length) return;
  $("#pub-add").disabled = true;
  await post(`/api/public-epg/${$("#pub-catalog").value}`, { ids, priority: +$("#pub-priority").value, refresh_hours: +$("#pub-hours").value });
  await loadPublic(); loaders.epg(); refreshStatus();
};
$("#epg-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  await post("/api/epg-sources", { name: f.name.value, url: f.url.value, priority: +f.priority.value, refresh_hours: +f.refresh_hours.value });
  f.reset(); loaders.epg(); refreshStatus();
};

// ------------------------------------------------------------ settings
loaders.settings = async (quiet) => {
  if (quiet) return;
  const s = await api("/api/settings");
  const f = $("#settings-form");
  for (const el of f.elements) {
    if (!el.name || !(el.name in s)) continue;
    if (el.type === "checkbox") el.checked = !!s[el.name]; else el.value = s[el.name] ?? "";
  }
};
$("#settings-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = {};
  for (const el of e.target.elements) {
    if (!el.name) continue;
    d[el.name] = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value.trim();
  }
  await put("/api/settings", d);
  loaders.settings(); refreshStatus();
};
$("#gen-token").onclick = async () => {
  if (!confirm("Generate a new token? You will need to update the playlist link in IPTV Deck.")) return;
  await put("/api/settings", { output_token: "generate" }); loaders.settings(); refreshStatus();
};

// ------------------------------------------------------------ API access
let apiKeys = [];
const keyWorks = (k) => k.enabled && !k.expired;
async function loadApiAccess() {
  const [s, keys] = await Promise.all([api("/api/settings"), api("/api/keys")]);
  apiKeys = keys;
  $("#api-enabled").checked = !!s.api_enabled;
  $("#api-required").checked = !!s.api_key_required;
  $("#api-required").disabled = !s.api_enabled;
  $("#api-open").hidden = !!ROLE || s.admin_password_set;
  $("#login-basic").hidden = !s.admin_password_set;
  const needsKey = s.api_key_required || (ROLE && !s.admin_password_set);
  $("#api-nokey").hidden = !(s.api_enabled && needsKey && !keys.some(keyWorks));
  $("#api-docs").hidden = !s.api_enabled;
  const day = (iso) => new Date(iso).toLocaleDateString();
  $("#keys-table").innerHTML = !keys.length ? `<tr><td class="muted">No keys yet.</td></tr>` :
    `<tr><th>Name</th><th>Key</th><th>Access</th><th>Created</th><th>Expires</th><th>Last used</th><th></th></tr>` +
    keys.map((k) => `<tr class="${keyWorks(k) ? "" : "off"}">
      <td>${esc(k.name)}</td><td><code>${esc(k.prefix)}…</code></td>
      <td><select data-key="${k.id}" aria-label="Access of ${esc(k.name)}"><option value="read">Read only</option><option value="full"${k.access === "full" ? " selected" : ""}>Full access</option></select></td>
      <td>${day(k.created_at)}</td>
      <td>${k.expired ? `<span class="pill dead">Expired</span>` : k.expires_at ? day(k.expires_at) : "never"}</td>
      <td>${ago(k.last_used_at)}${k.last_used_ip ? `<div class="muted">${esc(k.last_used_ip)}</div>` : ""}</td>
      <td><button class="small" data-act="toggle" data-id="${k.id}">${k.enabled ? "Switch off" : "Switch on"}</button>
          <button class="small" data-act="rename" data-id="${k.id}">Rename</button>
          <button class="small danger" data-act="remove" data-id="${k.id}">Remove</button></td></tr>`).join("");
}
// save, then show what the server really has, also when saving failed
const apiSave = (request) => request.catch(() => {}).then(loadApiAccess);
$("#api-enabled").onchange = (e) => {
  if (!e.target.checked && !confirm("Switch the API off? Scripts and other programs that use it stop working. This web UI and your player are not affected.")) { e.target.checked = true; return; }
  apiSave(put("/api/settings", { api_enabled: e.target.checked }));
};
$("#api-required").onchange = (e) => {
  if (e.target.checked && !apiKeys.some(keyWorks) && !confirm("You have no working API key, so no program can use the API until you create one. Continue?")) { e.target.checked = false; return; }
  apiSave(put("/api/settings", { api_key_required: e.target.checked }));
};
$("#keys-table").onchange = (e) => {
  if (e.target.dataset.key) apiSave(put(`/api/keys/${e.target.dataset.key}`, { access: e.target.value }));
};
$("#keys-table").onclick = (e) => {
  const b = e.target.closest("button"); if (!b) return;
  const k = apiKeys.find((x) => x.id == b.dataset.id);
  if (b.dataset.act === "toggle") apiSave(put(`/api/keys/${k.id}`, { enabled: !k.enabled }));
  if (b.dataset.act === "rename") {
    const name = prompt("Name of the key", k.name)?.trim();
    if (name) apiSave(put(`/api/keys/${k.id}`, { name }));
  }
  if (b.dataset.act === "remove" && confirm(`Remove the key "${k.name}"? Programs that use it stop working. This can't be undone.`)) apiSave(del(`/api/keys/${k.id}`));
};
$("#key-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  const k = await post("/api/keys", { name: f.elements.name.value, access: f.access.value,
    expires_in_days: f.expires.value ? Number(f.expires.value) : null });
  f.reset();
  $("#key-value").value = k.key; $("#key-new").hidden = false;
  loadApiAccess();
};
$("#key-done").onclick = () => { $("#key-new").hidden = true; $("#key-value").value = ""; };
const _settingsLoaderApi = loaders.settings;
loaders.settings = async (quiet) => { await _settingsLoaderApi(quiet); if (!quiet && may("admin")) loadApiAccess(); };

// ------------------------------------------------------------ users and login
const ROLES = { viewer: "Viewer", editor: "Editor", admin: "Admin" };
let login = {}, userRows = [];
async function loadLogin() {
  [login, userRows] = await Promise.all([api("/api/login-settings"), api("/api/users")]);
  $("#login-http").hidden = location.protocol !== "http:";
  $("#login-on").checked = login.enabled;
  $("#login-on").disabled = !login.enabled && !login.admin_ready;
  $("#login-no-admin").hidden = login.enabled || login.admin_ready;
  $("#login-enable").hidden = true;
  $("#login-days").elements.session_days.value = login.session_days;
  $("#users-table").innerHTML = !userRows.length ? `<tr><td class="muted">No users yet.</td></tr>` :
    `<tr><th>Name</th><th>Role</th><th>State</th><th>Linked account</th><th>Last login</th><th></th></tr>` +
    userRows.map((u) => `<tr class="${u.enabled ? "" : "off"}">
      <td>${esc(u.name)}${u.name === USER ? ` <span class="pill">you</span>` : ""}</td>
      <td><select data-user="${u.id}" aria-label="Role of ${esc(u.name)}">${Object.entries(ROLES).map(([v, l]) => `<option value="${v}"${v === u.role ? " selected" : ""}>${l}</option>`).join("")}</select></td>
      <td>${u.enabled ? "On" : "Off"}${u.has_password ? "" : `<div class="muted">no password</div>`}</td>
      <td>${u.linked ? `<span class="pill ok">${esc(u.linked_name || "linked")}</span>` : `<span class="muted">none</span>`}</td>
      <td>${ago(u.last_login_at)}</td>
      <td><button class="small" data-act="toggle" data-id="${u.id}">${u.enabled ? "Switch off" : "Switch on"}</button>
          <button class="small" data-act="rename" data-id="${u.id}">Rename</button>
          <button class="small" data-act="password" data-id="${u.id}">Set password</button>
          ${u.linked ? `<button class="small" data-act="unlink" data-id="${u.id}">Remove link</button>` : ""}
          <button class="small danger" data-act="remove" data-id="${u.id}">Delete</button></td></tr>`).join("");
}
// save, then show what the server really has, also when saving failed
const loginSave = (request) => request.catch(() => {}).then(loadLogin);
$("#login-on").onchange = async (e) => {
  if (e.target.checked) {
    $("#login-enable").hidden = false;
    $("#login-enable").elements.name.focus();
  } else if (!login.enabled) $("#login-enable").hidden = true;
  else if (confirm("Switch login off? Everyone who can reach this server can then open this web UI, unless ADMIN_PASSWORD is set.")) {
    await put("/api/login-settings", { enabled: false });
    location.reload();
  } else e.target.checked = true;
};
$("#login-enable-cancel").onclick = () => { $("#login-enable").reset(); $("#login-enable").hidden = true; $("#login-on").checked = false; };
$("#login-enable").onsubmit = async (e) => {
  e.preventDefault();
  if (!confirm("Switch login on? Every other browser then sees the login page. Scripts and other programs that use the API without a key or ADMIN_PASSWORD stop working: create keys for them under API access.")) return;
  const f = e.target.elements;
  await post("/api/login-settings/enable", { name: f.name.value, password: f.password.value });
  location.reload();  // now as this user
};
$("#login-days").onsubmit = (e) => { e.preventDefault(); loginSave(put("/api/login-settings", { session_days: Number(e.target.elements.session_days.value) })); };
$("#user-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  await post("/api/users", { name: f.name.value, password: f.password.value, role: f.role.value });
  e.target.reset(); loadLogin();
};
$("#users-table").onchange = (e) => {
  if (!e.target.dataset.user) return;
  const own = userRows.find((u) => u.id == e.target.dataset.user)?.name === USER;
  if (own && !confirm("Change your own role? You may not be able to undo that yourself.")) return loadLogin();
  loginSave(put(`/api/users/${e.target.dataset.user}`, { role: e.target.value }).then(() => own && location.reload()));
};
$("#users-table").onclick = (e) => {
  const b = e.target.closest("button"); if (!b) return;
  const u = userRows.find((x) => x.id == b.dataset.id), path = `/api/users/${u.id}`;
  if (b.dataset.act === "toggle" && (!u.enabled || confirm(`Switch ${u.name} off? They are logged out everywhere.`))) loginSave(put(path, { enabled: !u.enabled }));
  if (b.dataset.act === "rename") {
    const name = prompt("User name", u.name)?.trim();
    if (name) loginSave(put(path, { name }).then(() => { if (u.name === USER) location.reload(); }));
  }
  if (b.dataset.act === "password") askPassword({
    title: `New password for ${u.name}`, user: u.name, hint: "This logs the user out everywhere.",
    save: (f) => quietApi(path, "PUT", { password: f.password }).then(loadLogin),
  });
  if (b.dataset.act === "unlink" && confirm(`Remove the linked account of ${u.name}?${u.has_password ? "" : " They have no password, so they can't log in until you set one."}`)) loginSave(del(`${path}/link`));
  if (b.dataset.act === "remove" && confirm(`Delete the user ${u.name}? This can't be undone.`)) loginSave(del(path));
};

// the outside provider
const providerFields = () => [...$("#provider-form").elements].filter((el) => el.name);
function providerUi() {
  const f = $("#provider-form").elements;
  $$("#provider-form [data-kind]").forEach((el) => (el.hidden = el.dataset.kind !== f.provider_kind.value));
  $("#provider-callback").value = `${(f.app_url.value.trim() || location.origin).replace(/\/+$/, "")}/auth/callback`;
}
function fillProvider() {
  for (const el of providerFields()) if (el.type === "checkbox") el.checked = !!login[el.name]; else el.value = login[el.name] ?? "";
  const f = $("#provider-form").elements;
  if (!login.app_url) f.app_url.value = location.origin;
  f.client_secret.placeholder = login.client_secret_set ? "saved (type to replace)" : "not set";
  $("#provider-clear").hidden = !login.client_secret_set;
  providerUi();
}
const readProvider = () => Object.fromEntries(providerFields().map((el) => [el.name, el.type === "checkbox" ? el.checked : el.value.trim()]));
// links belong to a provider; the same rule as oauth.issuer() on the server
const issuerOf = (d) => d.provider_kind === "oidc" ? d.provider_url.replace(/\/\.well-known\/openid-configuration$/, "").replace(/\/+$/, "") : d.authorize_url ? `${d.authorize_url}#${d.id_field}` : "";
$("#provider-form").oninput = providerUi;
$("#provider-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = readProvider(), n = login.links;
  if (n && issuerOf(d) !== login.issuer && !confirm(`This is another provider for the app: ${n === 1 ? "1 linked account stops" : `${n} linked accounts stop`} working, and those users have to link again. Save anyway?`)) return;
  login = await put("/api/login-settings", d);
  fillProvider();
  $("#provider-result").textContent = "Saved."; $("#provider-result").className = "muted";
  loadLogin(); loadAccount();
};
$("#provider-test").onclick = async () => {
  const out = $("#provider-result");
  out.textContent = "Testing…"; out.className = "muted";
  const r = await quietApi("/api/login-settings/test", "POST", readProvider()).catch((e) => ({ ok: false, error: e.message }));
  out.textContent = r.ok ? "The provider answers. To check the client ID and secret, save, switch login on and link your account." : r.error;
  out.className = r.ok ? "" : "err";
};
$("#provider-clear").onclick = async () => {
  if (!confirm("Remove the saved client secret?")) return;
  login = await put("/api/login-settings", { client_secret: "clear" }); fillProvider();
};
$("#api-goto-login").onclick = () => $("#login-panel").scrollIntoView();
const _settingsLoaderLogin = loaders.settings;
loaders.settings = async (quiet) => { await _settingsLoaderLogin(quiet); if (!quiet && may("admin")) loadLogin().then(fillProvider); };

// ------------------------------------------------------------ account menu
let pwSave = null;
function askPassword({ title, user, hint, current, save }) {
  const f = $("#pw-form");
  f.reset(); f.elements.username.value = user; pwSave = save;
  $("#pw-title").textContent = title; $("#pw-hint").textContent = hint;
  $("#pw-current").hidden = !current; f.elements.current.required = !!current;
  $("#pw-error").hidden = true;
  $("#pw-dialog").showModal();
  f.elements[current ? "current" : "password"].focus();
}
$("#pw-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target.elements, err = $("#pw-error");
  const fail = (text) => { err.textContent = text; err.hidden = false; };
  if (f.password.value !== f.again.value) return fail("The two new passwords differ.");
  try { await pwSave({ current: f.current.value, password: f.password.value }); } catch (x) { return fail(x.message); }
  e.target.reset(); $("#pw-dialog").close();
};
function notice(text) { $("#notice span").textContent = text; $("#notice").hidden = false; }
$("#notice button").onclick = () => ($("#notice").hidden = true);

let account = null;
async function loadAccount() {
  if (!ROLE) return;
  account = await quietApi("/api/auth/me").catch(() => null);
  if (!account) return;
  $("#account-password").textContent = account.has_password ? "Change password" : "Set a password";
  const b = $("#account-link");
  b.hidden = !account.provider;
  b.textContent = account.linked ? `Unlink ${account.provider}${account.linked_name ? ` (${account.linked_name})` : ""}` : `Link ${account.provider}`;
}
$("#account-password").onclick = () => {
  $("#account").open = false;
  askPassword({
    title: account?.has_password === false ? "Set a password" : "Change your password", user: USER,
    hint: "Your other devices have to log in again.", current: account?.has_password !== false,
    save: async (f) => {
      await quietApi("/api/auth/password", "PUT", { current_password: f.current || null, new_password: f.password });
      notice("Your new password is saved."); loadAccount();
    },
  });
};
$("#account-link").onclick = async () => {
  if (account.linked) {
    if (!confirm(`Unlink ${account.provider}? You then log in with your password.`)) return;
    await del("/api/auth/link"); return loadAccount();
  }
  const { url } = await post("/api/auth/link");
  sessionStorage.setItem("tab", location.hash);  // where to come back to
  location.assign(url);
};
$("#account-logout").onclick = async () => { await post("/api/auth/logout"); location.replace("/login"); };
document.addEventListener("click", (e) => { if (!e.target.closest("#account")) $("#account").open = false; });
$("#account").addEventListener("keydown", (e) => { if (e.key === "Escape") { $("#account").open = false; $("#account summary").focus(); } });
const LINK_RESULTS = {
  linked: "Your account is linked. From now on you can log in with it.",
  taken: "Nothing was linked: that account already belongs to another user here.",
  provider: "Nothing was linked: the provider can't be reached right now.",
  expired: "Nothing was linked: that took too long or was already used. Try again.",
  failed: "Nothing was linked: signing in there was cancelled or failed.",
};

// ------------------------------------------------------------ Plex
let plexPoll = null;
async function loadPlex(keepForm) {
  const p = await api("/api/plex");
  $("#plex-off").hidden = p.connected; $("#plex-on").hidden = !p.connected;
  clearTimeout(plexPoll);
  if (!p.connected) {
    if (!$("#plex-app").value) $("#plex-app").value = (await api("/api/settings")).base_url || location.origin;
    return;
  }
  const where = p.server_name || p.server_url;
  $("#plex-status").innerHTML = (p.last_sync
    ? `<span class="pill ${p.error ? "unknown" : "ok"}">${p.error ? "Retrying" : "Up to date"}</span> ${p.channels.toLocaleString()} channels in <b>${esc(where)}</b>, checked ${ago(p.last_sync)}`
    : `<span class="pill unknown">Setting up</span> Sending your channels to <b>${esc(where)}</b>. This can take a few minutes.`)
    + (p.left_out ? `<br>${p.left_out.toLocaleString()} channels were left out because of the limit below.` : "")
    + `<br><span class="muted">${p.tuners} tuner${p.tuners === 1 ? "" : "s"}, ${p.watching} in use</span>`;
  $("#plex-error").hidden = !p.error;
  $("#plex-error").textContent = p.error || "";
  if ($("#tab-settings").classList.contains("active")) plexPoll = setTimeout(() => loadPlex(true).catch(() => {}), p.last_sync && !p.error ? 30000 : 5000);
  if (keepForm) return;
  const [s, groups] = await Promise.all([api("/api/settings"), api("/api/channel-groups")]);
  const f = $("#plex-form");
  for (const k of ["plex_max_channels", "plex_tuners", "plex_app_url"]) f.elements[k].value = s[k] ?? "";
  const picked = new Set(s.plex_groups || []);
  const names = [...new Set([...groups.map((g) => g.name || "Uncategorized"), ...picked])];
  $("#plex-groups").innerHTML = names.map((n) => `<label><input type="checkbox" value="${esc(n)}"${picked.has(n) ? " checked" : ""}> ${esc(n)}</label>`).join("");
}
async function plexConnect(body) {
  await post("/api/plex/connect", { app_url: $("#plex-app").value.trim(), ...body });
  $("#plex-wait").textContent = ""; $("#plex-pick").hidden = true; $("#plex-signin").hidden = false;
  loadPlex();
}
$("#plex-signin").onclick = async () => {
  const win = window.open("", "_blank"); // opened now, or the browser blocks it as a pop-up
  let url;
  try { ({ url } = await post("/api/plex/sign-in")); } catch { win?.close(); return; }
  if (win) { win.opener = null; win.location = url; }
  $("#plex-wait").innerHTML = `Waiting for you to approve. <a href="${esc(url)}" target="_blank" rel="noopener">Open the Plex page</a> if it didn't open.`;
  for (let i = 0; i < 150; i++) {
    await new Promise((r) => setTimeout(r, 2000));
    const r = await post("/api/plex/sign-in/check");
    if (!r.signed_in) continue;
    $("#plex-wait").textContent = r.servers.length ? "" : "Signed in, but this account owns no Plex server.";
    $("#plex-server").innerHTML = r.servers.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}${s.online ? "" : " (offline)"}</option>`).join("");
    $("#plex-pick").hidden = !r.servers.length; $("#plex-signin").hidden = !!r.servers.length;
    return;
  }
  $("#plex-wait").textContent = "The sign-in timed out. Try again.";
};
$("#plex-connect").onclick = () => plexConnect({ server_id: $("#plex-server").value });
$("#plex-manual").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  await plexConnect({ url: f.elements.url.value.trim(), token: f.elements.token.value.trim() });
  f.reset();
};
$("#plex-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  await put("/api/settings", { plex_max_channels: Number(f.plex_max_channels.value) || 480, plex_tuners: Number(f.plex_tuners.value) || 0,
    plex_app_url: f.plex_app_url.value.trim(), plex_groups: $$("#plex-groups input:checked").map((x) => x.value) });
  loadPlex();
};
$("#plex-sync").onclick = async () => { await post("/api/plex/sync"); setTimeout(() => loadPlex(true), 1500); };
$("#plex-remove").onclick = async () => {
  if (!confirm("Remove this app from Plex? Its Live TV channels disappear there and Plex forgets the recordings scheduled on them. Finished recordings and other tuners stay.")) return;
  try { await post("/api/plex/remove"); } catch {
    if (!confirm("Plex couldn't be reached to remove the tuner there. Disconnect here anyway? You then have to delete the tuner in Plex yourself.")) return;
    await post("/api/plex/remove", { forget: true });
  }
  $("#plex-app").value = ""; loadPlex();
};
const _settingsLoaderPlex = loaders.settings;
loaders.settings = async (quiet) => { await _settingsLoaderPlex(quiet); loadPlex(quiet).catch(() => {}); };

// ------------------------------------------------------------ AI assistant
const AI_HINTS = {
  "": "",
  anthropic: "Model: <code>claude-opus-5-5</code> is the default and most careful; <code>claude-haiku-5-5</code> costs far less per run. Leave Server URL blank.",
  openai: "Ollama: Server URL <code>http://&lt;host&gt;:11434/v1</code>, model e.g. <code>llama3.1:8b</code> or <code>qwen2.5:14b</code>, no key. LM Studio: <code>http://&lt;host&gt;:1234/v1</code>. OpenAI: <code>https://api.openai.com/v1</code> with a key. Bigger models give better suggestions. Requests are sized to the model's context window: leave \"Model context size\" at 0 and it is learned from the first \"too long\" error. Ollama's default window is small (often 4096); for better results start Ollama with <code>OLLAMA_CONTEXT_LENGTH=16384</code> and set the same number here.",
};
function aiFormUi() {
  const f = $("#ai-form"), p = f.ai_provider.value;
  f.ai_model.placeholder = p === "anthropic" ? "claude-opus-5-5" : p === "openai" ? "llama3.1:8b" : "";
  f.ai_base_url.placeholder = p === "anthropic" ? "blank = api.anthropic.com" : "http://192.168.1.20:11434/v1";
  $("#ai-hint").innerHTML = AI_HINTS[p] || "";
}
async function loadAiSettings() {
  const s = await api("/api/settings");
  const f = $("#ai-form");
  for (const k of ["ai_provider", "ai_model", "ai_base_url", "ai_batch_size", "ai_context_tokens"]) f[k].value = s[k] ?? "";
  f.ai_api_key.value = "";
  f.ai_api_key.placeholder = s.ai_api_key_set ? "saved (type to replace)" : "not set";
  $("#ai-clear-key").hidden = !s.ai_api_key_set;
  aiFormUi();
}
$("#ai-form").ai_provider.onchange = aiFormUi;
$("#ai-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  await put("/api/settings", { ai_provider: f.ai_provider.value, ai_model: f.ai_model.value.trim(),
    ai_base_url: f.ai_base_url.value.trim(), ai_api_key: f.ai_api_key.value.trim(),
    ai_batch_size: Number(f.ai_batch_size.value) || 300, ai_context_tokens: Number(f.ai_context_tokens.value) || 0 });
  $("#ai-test-result").textContent = "Saved.";
  $("#ai-test-result").className = "muted";
  loadAiSettings();
};
$("#ai-clear-key").onclick = async () => {
  if (!confirm("Remove the saved API key?")) return;
  await put("/api/settings", { ai_api_key: "clear" }); loadAiSettings();
};
$("#ai-test").onclick = async () => {
  const out = $("#ai-test-result");
  out.textContent = "Testing…"; out.className = "muted";
  const r = await post("/api/ai/test");
  out.textContent = r.ok ? `Works: ${r.model} answered.${r.context_tokens ? ` Context: ${r.context_tokens} tokens.` : ""}` : r.error;
  out.className = r.ok ? "pill ok" : "err";
};
const _settingsLoaderAi = loaders.settings;
loaders.settings = async (quiet) => { await _settingsLoaderAi(quiet); if (!quiet) loadAiSettings(); };

const AI_LABEL = { hide: "Hide", merge: "Merge", group: "Move", rename: "Rename" };
let aiRows = [], aiPoll = null;
const aiSel = new Set();
function chName(c) { return c.name == null ? `<span class="err">#${c.id} gone</span>` : `<a class="link" data-open="${c.id}">${esc(c.name)}</a>`; }
function aiChange(r) {
  const c = r.channels;
  if (r.action === "hide") return `${chName(c[0])} <span class="muted">(${esc(c[0].group_title || "no group")})</span>`;
  if (r.action === "merge") return `${c.slice(1).map(chName).join(", ")} → into ${chName(c[0])}`;
  if (r.action === "group") return `${chName(c[0])}: <span class="muted">${esc(c[0].group_title || "no group")}</span> → <b>${esc(r.value)}</b>`;
  return `${chName(c[0])} → <b>${esc(r.value)}</b>`;
}
async function loadAi() {
  const d = await api("/api/ai/suggestions");
  $("#ai-off").hidden = d.configured; $("#ai-on").hidden = !d.configured;
  const p = d.progress;
  $("#ai-progress").innerHTML = p.running ? `Working… batch ${p.done + 1} of ${p.total}, ${p.added} suggestions so far`
    : p.error ? `<span class="err">${esc(p.error)}</span>` : "";
  $("#ai-run").disabled = p.running;
  if (p.running && !aiPoll) aiPoll = setInterval(loadAi, 3000);
  if (!p.running && aiPoll) { clearInterval(aiPoll); aiPoll = null; }
  aiRows = d.items;
  const kind = $("#ai-filter").value;
  const rows = aiRows.filter((r) => !kind || r.action === kind);
  for (const id of [...aiSel]) if (!aiRows.some((r) => r.id === id)) aiSel.delete(id);
  $("#ai-count").textContent = `${rows.length} of ${aiRows.length} suggestions`;
  $("#ai-table").innerHTML = rows.length ? `<tr><th><input type="checkbox" id="ai-all"></th><th>Action</th><th>Change</th><th>Why</th><th></th></tr>` +
    rows.map((r) => `<tr data-id="${r.id}">
      <td><input type="checkbox" class="ai-sel" data-id="${r.id}" ${aiSel.has(r.id) ? "checked" : ""}></td>
      <td><span class="pill ${r.action === "hide" ? "dead" : r.action === "merge" ? "ok" : "warn"}">${AI_LABEL[r.action]}</span></td>
      <td>${aiChange(r)}</td><td class="muted">${esc(r.reason)}</td>
      <td style="white-space:nowrap"><button class="small" data-ai-accept="${r.id}">Accept</button> <button class="small" title="Dismiss" data-ai-dismiss="${r.id}">✕</button></td></tr>`).join("")
    : `<tr><td class="muted">No suggestions waiting. Press "Ask AI" to get some.</td></tr>`;
}
$("#ai-goto-settings").onclick = () => { showTab("settings"); $("#ai-settings").scrollIntoView(); };
$("#ai-filter").onchange = loadAi;
$("#ai-run").onclick = async () => {
  const r = await post("/api/ai/suggest", { instruction: $("#ai-instruction").value });
  if (!r.queued) alert("Already running.");
  refreshStatus(); setTimeout(loadAi, 800);
  if (!aiPoll) aiPoll = setInterval(loadAi, 3000);
};
async function aiDo(kind, ids) {
  if (!ids.length) return alert("Check one or more suggestions first.");
  const r = await post(`/api/ai/suggestions/${kind}`, { ids });
  if (kind === "apply" && r.stale) alert(`${r.applied} applied. ${r.stale} skipped because their channels changed since.`);
  ids.forEach((i) => aiSel.delete(i));
  await loadAi(); if (kind === "apply") loaders.channels(true);
}
$("#ai-accept").onclick = () => aiDo("apply", [...aiSel]);
$("#ai-dismiss").onclick = () => aiDo("dismiss", [...aiSel]);
$("#ai-table").onclick = (e) => {
  const o = e.target.closest("[data-open]"); if (o) return openChannel(+o.dataset.open);
  const a = e.target.closest("[data-ai-accept]"); if (a) return aiDo("apply", [+a.dataset.aiAccept]);
  const d = e.target.closest("[data-ai-dismiss]"); if (d) return aiDo("dismiss", [+d.dataset.aiDismiss]);
};
$("#ai-table").onchange = (e) => {
  const t = e.target;
  if (t.id === "ai-all") { $$("#ai-table .ai-sel").forEach((cb) => { cb.checked = t.checked; aiSel[t.checked ? "add" : "delete"](+cb.dataset.id); }); return; }
  if (t.classList.contains("ai-sel")) aiSel[t.checked ? "add" : "delete"](+t.dataset.id);
};
const _channelsLoaderAi = loaders.channels;
loaders.channels = async (quiet) => { await _channelsLoaderAi(quiet); if (!quiet) loadAi().catch(() => {}); };

// ------------------------------------------------------------ AI chat
function renderChat(d) {
  $("#chat-panel").hidden = !d.configured;
  $("#chat-undo").disabled = !d.can_undo;
  const box = $("#chat-log");
  box.innerHTML = d.display.length ? d.display.map((m) => m.role === "user"
    ? `<div class="msg user">${esc(m.text)}</div>`
    : `<div class="msg ai">${m.error ? `<span class="err">${esc(m.error)}</span>` : esc(m.text).replace(/\n/g, "<br>")}` +
      (m.changes?.length ? `<ul class="changes${m.undone ? " undone" : ""}">${m.changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` +
        (m.undone ? `<div class="muted">Undone</div>` : "") : "") + `</div>`).join("")
    : `<div class="muted">Try: "hide every channel in the Adult group", "move all HBO channels to Movies", or "which channels have only dead streams?"</div>`;
  box.scrollTop = box.scrollHeight;
}
async function loadChat() { renderChat(await api("/api/ai/chat")); }
$("#chat-form").onsubmit = async (e) => {
  e.preventDefault();
  const inp = $("#chat-input"), msg = inp.value.trim();
  if (!msg) return;
  const btn = $("#chat-send");
  btn.disabled = true; inp.disabled = true;
  $("#chat-log").insertAdjacentHTML("beforeend", `<div class="msg user">${esc(msg)}</div><div class="msg ai muted" id="chat-wait">Thinking…</div>`);
  $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
  try {
    const r = await post("/api/ai/chat", { message: msg });
    inp.value = "";
    if (r.changed) { loaders.channels(true); loadAi().catch(() => {}); }
    else if (r.changes?.length) loadAi().catch(() => {});
  } finally {
    btn.disabled = false; inp.disabled = false; inp.focus();
    loadChat();
  }
};
$("#chat-undo").onclick = async () => {
  const r = await post("/api/ai/chat/undo");
  if (r.undone) loaders.channels(true);
  loadChat();
};
$("#chat-new").onclick = async () => {
  if (!confirm("Start a new chat? The conversation is cleared and its changes can no longer be undone.")) return;
  await del("/api/ai/chat"); loadChat();
};
const _channelsLoaderChat = loaders.channels;
loaders.channels = async (quiet) => { await _channelsLoaderChat(quiet); if (!quiet) loadChat().catch(() => {}); };

// ------------------------------------------------------------ updates
let updPolling = null, updStartCommit = null;
const short = (c) => (c || "").slice(0, 7);
const HOWTO = {
  setup_needed: "One-time setup: in the LXC console run <code>bash /opt/iptv-aggregator/deploy/install-lxc.sh update</code>. After that, updates install from this button.",
  docker: "Docker install: run <code>git pull && docker compose up -d --build</code> in the folder with docker-compose.yml.",
  manual: "This copy isn't a git checkout, so it can't update itself. Reinstall from GitHub to get the Update button.",
};
function renderUpdate(u) {
  const { local: l, check: c, progress: p } = u;
  if (may("admin")) $("#upd-version").innerHTML = `Running version <b>${esc(l.version)}</b>` +
    (l.commit ? `, commit <code>${esc(short(l.commit))}</code> on <b>${esc(l.branch || "detached")}</b>` +
      (l.committed ? ` (${esc(ago(l.committed))})` : "") : "");
  const verText = `v${l.version}` + (l.commit ? ` · ${short(l.commit)}` : "");
  $("#app-version").textContent = verText;
  $("#app-version").title = l.commit ? `${l.branch || "detached"} ${l.commit}` : "";
  $("#settings-version").innerHTML = `Version <b>${esc(l.version)}</b>` +
    (l.commit ? `, commit <code>${esc(short(l.commit))}</code> on <b>${esc(l.branch || "detached")}</b>` +
      (l.committed ? `, from ${esc(new Date(l.committed).toLocaleString())}` : "") : "");
  if (!may("admin")) return false;
  const offBranch = l.commit && l.branch !== l.update_branch && l.mode !== "docker";
  $("#upd-branch").hidden = !offBranch;
  $("#upd-branch").textContent = offBranch
    ? `Installed from branch "${l.branch || "detached"}". Updates follow "${l.update_branch}", so the next update switches to it.` : "";
  let summary = "";
  if (!c) summary = "Not checked yet. Click Check now.";
  else if (c.error) summary = c.error;
  else if (c.available) summary = `${c.behind} new change${c.behind === 1 ? "" : "s"} on GitHub (checked ${ago(c.checked)}):`;
  else summary = `Up to date (checked ${ago(c.checked)}).`;
  $("#upd-summary").textContent = summary;
  $("#upd-commits").innerHTML = (c?.commits || []).map((x) => `<li><code>${esc(x.sha)}</code>${esc(x.message)}</li>`).join("");
  const busy = ["running", "requested"].includes(p.state);
  $("#upd-install").hidden = !(l.mode === "button" && (c?.available || busy || p.state === "stuck"));
  $("#upd-install").disabled = busy;
  $("#upd-install").textContent = busy ? "Updating…" : "Update now";
  $("#upd-howto").hidden = !HOWTO[l.mode];
  $("#upd-howto").innerHTML = HOWTO[l.mode] || "";
  const showLog = busy || ["failed", "stuck"].includes(p.state) || (updStartCommit && p.log);
  $("#upd-log").hidden = !showLog;
  $("#upd-log").textContent = [p.message && `${p.state}: ${p.message}`, p.log].filter(Boolean).join("\n\n");
  $("#update-badge").hidden = !(c?.available || busy);
  $("#update-badge").textContent = busy ? "Updating…" : "Update available";
  return busy;
}
async function loadUpdate(path = "/api/update", method = "GET") {
  const r = await uiFetch(path, { method });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  const u = await r.json();
  if (renderUpdate(u)) pollUpdate();
  return u;
}
function pollUpdate() {
  if (updPolling) return;
  updPolling = setInterval(async () => {
    let u;
    try { u = await (await uiFetch("/api/update")).json(); } catch { return; }  // restarting
    const busy = renderUpdate(u);
    if (busy) return;
    clearInterval(updPolling); updPolling = null;
    if (u.progress.state === "done" && updStartCommit && u.local.commit !== updStartCommit) {
      $("#upd-summary").textContent = "Updated. Waiting for the app to restart…";
      await waitForRestart();
      location.reload();
    }
  }, 2000);
}
async function waitForRestart() {
  await new Promise((r) => setTimeout(r, 4000));
  for (let i = 0; i < 60; i++) {
    try { if ((await fetch("/healthz")).ok) return; } catch {}
    await new Promise((r) => setTimeout(r, 1000));
  }
}
$("#update-badge").onclick = () => { showTab("settings"); $("#updates").scrollIntoView(); };
$("#upd-check").onclick = async () => {
  $("#upd-check").disabled = true;
  try { await loadUpdate("/api/update/check", "POST"); } catch (e) { $("#upd-summary").textContent = e.message; }
  $("#upd-check").disabled = false;
};
$("#upd-install").onclick = async () => {
  if (!confirm("Install the update now? The app restarts for a few seconds; your settings, sources and channels are kept. A stream test or refresh in progress starts again after the restart.")) return;
  try {
    const u = await loadUpdate("/api/update", "POST");
    updStartCommit = u.local.commit;
  } catch (e) { alert(`Error: ${e.message}`); }
};
const _settingsLoader = loaders.settings;
loaders.settings = async (quiet) => { await _settingsLoader(quiet); if (!quiet) loadUpdate().catch(() => {}); };

// ------------------------------------------------------------ boot
// what this role can't use goes away; the server refuses it anyway
$$("[data-role]").forEach((el) => { if (!may(el.dataset.role)) el.remove(); });
if (ROLE) {
  $("#account").hidden = false;
  $("#account-name").textContent = USER;
  $("#account-role").textContent = ROLES[ROLE];
  loadAccount();
}
const linkResult = new URLSearchParams(location.search).get("account");
if (linkResult) { notice(LINK_RESULTS[linkResult] || LINK_RESULTS.failed); history.replaceState(null, "", "/" + location.hash); }
// the tab from before the login, when the browser came back from the provider without it
const cameBackTo = sessionStorage.getItem("tab"); sessionStorage.removeItem("tab");
showTab((location.hash || cameBackTo || "").slice(1) || "dashboard");
refreshStatus();
if (may("editor") && location.hash.slice(1) !== "settings") loadUpdate().catch(() => {});
