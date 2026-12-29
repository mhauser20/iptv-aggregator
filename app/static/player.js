"use strict";
// Watch tab. Each tile has one server session (/api/player/sessions); the server fetches the channel and
// hands out HLS, which hls.js plays. Uses the helpers of app.js.

const W = { tiles: [], n: 1, sel: 0, sound: 0, volume: 1, muted: false, ready: null, page: 1 };
const inWatch = () => $("#tab-watch").classList.contains("active");

// like api(), but the caller shows the error
async function quietApi(path, method = "GET", body) {
  const r = await uiFetch(path, body ? { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : { method });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(d.detail || r.statusText), { status: r.status });
  return d;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let hlsLoading;
const loadHls = () => (hlsLoading ||= new Promise((ok, bad) => {
  const s = document.createElement("script");
  s.src = "/static/vendor/hls/hls.light.min.js";
  s.onload = ok; s.onerror = () => { hlsLoading = null; bad(new Error("The player could not be loaded")); };
  document.head.append(s);
}));

// guides are big files on the server: ask for one channel at a time
let nowQueue = Promise.resolve();
const programmeNow = (id) => (nowQueue = nowQueue.catch(() => {}).then(async () => {
  const l = await quietApi(`/api/channels/${id}/listings?hours_past=0&hours_future=6`);
  const t = Date.now();
  return l.merged.find((p) => new Date(p.start) <= t && t < new Date(p.stop));
}));

class Tile {
  constructor() {
    this.channel = null; this.stream = null; this.session = null; this.hls = null;
    this.turn = 0;                  // goes up with every start or stop; older work notices and gives up
    this.on = false;                // wanted to play
    this.work = Promise.resolve();  // starts and stops run one after the other, so connections are freed first
    this.el = document.createElement("div");
    this.el.className = "tile"; this.el.draggable = true;
    this.el.innerHTML = `<video playsinline></video><div class="say"></div>
      <div class="bar" hidden><div class="title"><div class="name"></div><div class="now"></div></div>
        <select title="Stream" aria-label="Stream" hidden></select>
        <button data-t="full" title="Full screen" aria-label="Full screen">⛶</button>
        <button data-t="close" title="Stop and empty this tile" aria-label="Stop and empty this tile">✕</button></div>`;
    this.video = $("video", this.el);
    this.el.onclick = (e) => this.click(e);
    this.el.ondblclick = (e) => { if (!e.target.closest(".bar")) fullScreen(this.el, this.video); };
    $("select", this.el).onchange = (e) => this.play(this.channel, +e.target.value || null);
    this.el.ondragstart = (e) => e.dataTransfer.setData("text/x-tile", String(W.tiles.indexOf(this)));
    this.el.ondragover = (e) => { e.preventDefault(); this.el.classList.add("drop"); };
    this.el.ondragleave = () => this.el.classList.remove("drop");
    this.el.ondrop = (e) => this.drop(e);
    this.say();
  }

  click(e) {
    const act = e.target.closest("[data-t]")?.dataset.t;
    if (act === "close") { this.clear(); return changed(); }
    if (act === "full") return fullScreen(this.el, this.video);
    if (act === "play") { select(this); return this.play(this.channel, this.stream); }
    if (!e.target.closest("select")) select(this);
  }

  drop(e) {
    e.preventDefault(); this.el.classList.remove("drop");
    const from = e.dataTransfer.getData("text/x-tile"), ch = e.dataTransfer.getData("text/x-channel");
    if (ch) { this.play(JSON.parse(ch)); return changed(); }
    if (from === "") return;
    const a = +from, b = W.tiles.indexOf(this), s = W.tiles[W.sound], c = W.tiles[W.sel];
    [W.tiles[a], W.tiles[b]] = [W.tiles[b], W.tiles[a]];
    W.sound = W.tiles.indexOf(s); W.sel = W.tiles.indexOf(c);
    changed();
  }

  // text over the picture; `kind`: error, small (picture stays visible)
  say(text, kind) {
    const s = $(".say", this.el);
    s.className = `say${kind === "small" ? " over" : ""}`;
    if (text === "") s.innerHTML = "";
    else if (text) s.innerHTML = kind === "error" ? `<div class="err">${esc(text)}</div><button data-t="play">Try again</button>` : esc(text);
    else if (this.channel) s.innerHTML = `<b>${esc(this.channel.name)}</b><button data-t="play">▶ Play</button>`;
    else s.textContent = "Click here, then pick a channel";
    s.hidden = text === "";
  }

  setChannel(ch, stream = null) {
    const other = ch?.id !== this.channel?.id;
    this.channel = ch; this.stream = stream;
    $(".bar", this.el).hidden = !ch;
    $(".name", this.el).textContent = ch?.name || "";
    if (other) { $(".now", this.el).textContent = ""; $("select", this.el).hidden = true; clearTimeout(this.nowTimer); }
  }

  // Stop playing but keep the channel. Resolves when the provider connection is free.
  stop() {
    this.turn++; this.on = false;
    this.quiet(); this.say();
    return (this.work = this.work.then(() => this.end()));
  }
  quiet() {
    clearTimeout(this.timer); clearTimeout(this.nowTimer);
    this.hls?.destroy(); this.hls = null;
    this.video.removeAttribute("src"); this.video.load();
    this.el.classList.remove("playing");
  }
  async end() {
    const id = this.session; this.session = null;
    if (id) await quietApi(`/api/player/sessions/${id}`, "DELETE").catch(() => {});
  }
  clear() { const done = this.stop(); this.setChannel(null); this.say(); return done; }

  play(ch, stream = null) {
    if (!ch) return;
    this.setChannel(ch, stream);
    const turn = ++this.turn, stale = () => turn !== this.turn;
    this.on = true; this.started = Date.now();
    this.quiet(); this.say("Connecting…");
    // the sound goes to a new channel only if nothing else has it
    if (!W.tiles[W.sound]?.on) W.sound = W.tiles.indexOf(this);
    paint();
    this.showNow(turn); this.listStreams(turn);
    this.work = this.work.then(async () => {
      await this.end();
      if (stale()) return;
      try {
        await loadHls();
        const s = await quietApi("/api/player/sessions", "POST", { channel_id: ch.id, stream_id: stream });
        this.session = s.id;  // if stale by now, the next in line ends it
        if (!stale()) this.follow(turn, s);
      } catch (e) { if (!stale()) this.fail(e.message); }
    });
  }
  fail(message) { this.on = false; this.turn++; this.quiet(); this.say(message, "error"); this.work = this.work.then(() => this.end()); paint(); }

  // Ask how the session is doing: often until it plays, then now and then, which also keeps it open.
  async follow(turn, s) {
    while (turn === this.turn) {
      if (s.state === "failed") return this.fail(s.message);
      if (s.state === "playing") { if (!this.hls) this.attach(turn, s); else if ($(".say", this.el).classList.contains("over")) this.say(""); }
      if (s.state === "reconnecting") this.say(s.message, "small");
      await new Promise((r) => { this.poke = r; this.timer = setTimeout(r, s.state === "playing" ? 15000 : 600); });
      if (turn !== this.turn) return;
      try { s = await quietApi(`/api/player/sessions/${s.id}`); } catch (e) {
        if (turn !== this.turn) return;
        if (e.status !== 404) { this.say("Waiting for the server…", "small"); s = { ...s, state: "waiting" }; await sleep(1500); continue; }
        // the server ended it, for example because it restarted or this computer slept
        this.session = null;
        if (Date.now() - this.started > 10000) return this.play(this.channel, this.stream);
        return this.fail("The server stopped this channel");
      }
    }
  }

  attach(turn, s) {
    const video = this.video;
    if (!Hls.isSupported()) return this.fail("This browser can't play live video. On an iPhone, iOS 17.1 or later is needed.");
    const hls = (this.hls = new Hls({
      liveSyncDurationCount: 3, liveMaxLatencyDurationCount: 10, maxBufferLength: 20, backBufferLength: 10,
      xhrSetup: (xhr) => xhr.setRequestHeader("X-UI-Token", UI_TOKEN),
    }));
    let repaired = 0;
    hls.on(Hls.Events.ERROR, (_, d) => {
      if (!d.fatal || turn !== this.turn) return;
      if (d.type === Hls.ErrorTypes.MEDIA_ERROR && Date.now() - repaired > 5000) { repaired = Date.now(); return hls.recoverMediaError(); }
      hls.destroy(); this.hls = null;  // attached again if the session still plays
      this.say("Reconnecting", "small");
      setTimeout(() => turn === this.turn && this.poke?.(), 1500);
    });
    hls.loadSource(s.playlist);
    hls.attachMedia(video);
    paint();
    video.play().catch((e) => {
      if (e.name !== "NotAllowedError" || turn !== this.turn) return;
      W.muted = true; paint(); video.play().catch(() => {});  // the browser wants a click before sound
    });
    video.onplaying = () => { this.el.classList.add("playing"); this.say(""); };
    const p = s.playing;
    this.el.title = `${p.source_name}: ${p.stream_name}${p.converted ? " (converted for the browser)" : ""}`;
  }

  async showNow(turn) {
    const p = await programmeNow(this.channel.id).catch(() => null);
    if (turn !== this.turn) return;
    const hm = (d) => new Date(d).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    $(".now", this.el).textContent = p ? `${p.title} · until ${hm(p.stop)}` : "";
    const wait = p ? new Date(p.stop) - Date.now() + 2000 : 15 * 60000;
    this.nowTimer = setTimeout(() => turn === this.turn && this.showNow(turn), Math.min(wait, 6 * 3600000));
  }

  async listStreams(turn) {
    const c = await quietApi(`/api/channels/${this.channel.id}`).catch(() => null);
    if (!c || turn !== this.turn) return;
    const sel = $("select", this.el);
    sel.innerHTML = `<option value="">Best stream</option>` + c.streams.map((s) =>
      `<option value="${s.id}">${esc([s.source_name, res(s.height), s.name].filter(Boolean).join(" · "))}${s.status === "dead" ? " (dead)" : ""}</option>`).join("");
    sel.value = this.stream || "";
    sel.hidden = c.streams.length < 2;
  }
}

// ------------------------------------------------------------ the tiles together
function paint() {
  $("#tiles").dataset.n = W.n;
  W.tiles.forEach((t, i) => {
    t.el.style.order = i;  // moving a video in the page would stop it, changing its order doesn't
    t.el.classList.toggle("first", i === 0);
    t.el.classList.toggle("sel", i === W.sel);
    t.el.classList.toggle("sound", i === W.sound && t.on);
    t.video.muted = W.muted || i !== W.sound;
    t.video.volume = W.volume;
  });
  $$("#w-layouts button").forEach((b) => { b.classList.toggle("on", +b.dataset.n === W.n); b.setAttribute("aria-pressed", +b.dataset.n === W.n); });
  $("#w-volume").value = W.volume;
  $("#w-mute").textContent = W.muted ? "Unmute" : "Mute";
  $("#w-resume").hidden = !W.tiles.some((t) => t.channel && !t.on);
  $("#w-stop").disabled = !W.tiles.some((t) => t.on);
  const shown = new Set(W.tiles.filter((t) => t.channel).map((t) => t.channel.id));
  $$("#w-list [data-id]").forEach((b) => b.classList.toggle("on", shown.has(+b.dataset.id)));
}
const remember = debounce(() => quietApi("/api/player/view", "PUT", {
  layout: W.n, channels: W.tiles.map((t) => t.channel?.id ?? null), sound: W.sound, volume: W.volume,
}).catch(() => {}), 500);
const changed = () => { paint(); remember(); };

function select(t) {
  W.sel = W.tiles.indexOf(t);
  if (t.on) W.sound = W.sel;
  changed();
}
function setLayout(n) {
  const keep = W.tiles[W.sound];
  if (W.sound >= n) {  // the channel you listen to stays
    [W.tiles[0], W.tiles[W.sound]] = [keep, W.tiles[0]];
    W.sound = 0;
  }
  for (const t of W.tiles.splice(n)) { t.clear(); t.el.remove(); }
  while (W.tiles.length < n) { const t = new Tile(); W.tiles.push(t); $("#tiles").append(t.el); }
  W.n = n;
  if (W.sel >= n) W.sel = W.sound;
}
function fullScreen(el, video) {
  if (document.fullscreenElement) return document.exitFullscreen();
  if (el.requestFullscreen) return el.requestFullscreen().catch(() => {});
  (video || W.tiles[W.sound].video).webkitEnterFullscreen?.();  // iPhone: only a single video can
}
const resume = () => W.tiles.forEach((t) => { if (t.channel && !t.on) t.play(t.channel, t.stream); });

// the remembered view, read once; nothing plays until asked
const viewReady = () => (W.ready ||= quietApi("/api/player/view").then((v) => {
  setLayout(v.layout);
  v.channels.forEach((c, i) => { if (c) { W.tiles[i].setChannel(c); W.tiles[i].say(); } });
  W.sound = W.sel = v.sound; W.volume = v.volume;
  paint();
}).catch((e) => { W.ready = null; throw e; }));

// also used by the Channels tab
async function watchChannel(ch, stream = null) {
  if (!inWatch()) showTab("watch");
  await viewReady();
  W.tiles[W.sel].play(ch, stream);
  changed();
}

// ------------------------------------------------------------ channel list
let listTurn = 0;
async function loadList(more) {
  W.page = more ? W.page + 1 : 1;
  const turn = ++listTurn;
  const d = await quietApi(`/api/channels?${new URLSearchParams({ enabled: 1, search: $("#w-search").value, group: $("#w-group").value, page: W.page, size: 200 })}`);
  if (turn !== listTurn) return;
  const rows = d.items.map((c) => `<button draggable="true" data-id="${c.id}" data-name="${esc(c.name)}" class="${c.dead_count === c.stream_count ? "dead" : ""}" title="${esc(c.name)}${c.dead_count === c.stream_count ? ": all streams failed the last test" : ""}">
    <span class="no">${c.out_number ?? ""}</span>${c.logo ? `<img loading="lazy" src="${esc(c.logo)}" alt="" onerror="this.remove()">` : ""}<span class="name">${esc(c.name)}</span></button>`).join("");
  const list = $("#w-list");
  $(".more", list)?.remove();
  if (more) list.insertAdjacentHTML("beforeend", rows);
  else list.innerHTML = rows || `<p class="hint">No channels here. Add a source, or change the search.</p>`;
  if (d.page * d.size < d.total) list.insertAdjacentHTML("beforeend", `<button class="more">Show more</button>`);
  paint();
}
loaders.watch = async (quiet) => {
  const gs = (await quietApi("/api/channel-groups")).filter((g) => g.enabled), sel = $("#w-group"), cur = sel.value;
  sel.innerHTML = `<option value="">All groups</option>` + gs.map((g) => `<option value="${esc(g.name)}">${esc(g.name || "(none)")}</option>`).join("");
  sel.value = cur; if (sel.selectedIndex < 0) sel.value = "";
  // a finished job reloads the open tab: don't throw away a list the user has scrolled into
  if (!quiet || W.page === 1) { const top = $("#w-list").scrollTop; await loadList(); if (quiet) $("#w-list").scrollTop = top; }
};
$("#w-search").oninput = debounce(() => loadList().catch(() => {}));
$("#w-group").onchange = () => loadList().catch(() => {});
$("#w-list").onclick = (e) => {
  if (e.target.closest(".more")) return loadList(true);
  const b = e.target.closest("[data-id]"); if (b) watchChannel({ id: +b.dataset.id, name: b.dataset.name });
};
$("#w-list").ondragstart = (e) => {
  const b = e.target.closest("[data-id]");
  if (b) e.dataTransfer.setData("text/x-channel", JSON.stringify({ id: +b.dataset.id, name: b.dataset.name }));
};

// ------------------------------------------------------------ controls
$("#w-layouts").onclick = async (e) => { const n = +e.target.dataset.n; if (n) { await viewReady(); setLayout(n); changed(); } };
$("#w-resume").onclick = resume;
$("#w-stop").onclick = () => { W.tiles.forEach((t) => t.on && t.stop()); paint(); };
$("#w-mute").onclick = () => { W.muted = !W.muted; paint(); };
$("#w-volume").oninput = (e) => { W.volume = +e.target.value; W.muted = false; changed(); };
$("#w-full").onclick = () => fullScreen($("#tiles"));
document.addEventListener("keydown", (e) => {
  if (!inWatch() || e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input, select, textarea") || $("dialog[open]")) return;
  if (e.key >= "1" && e.key <= "9") { const t = W.tiles[e.key - 1]; if (t) select(t); }
  else if (e.key === "m" || e.key === "M") $("#w-mute").click();
  else if (e.key === "f" || e.key === "F") fullScreen($("#tiles"));
});

// leaving the tab or the page frees the provider connections
let paused = [];
function onTab(name) {
  document.body.classList.toggle("watching", name === "watch");
  if (name === "watch") {
    viewReady().then(() => { const p = paused; paused = []; p.forEach((t) => { if (W.tiles.includes(t) && t.channel && !t.on) t.play(t.channel, t.stream); }); }).catch(() => {});
  } else if (W.tiles.some((t) => t.on)) {
    paused = W.tiles.filter((t) => t.on);
    paused.forEach((t) => t.stop()); paint();
  }
}
document.addEventListener("tab", (e) => onTab(e.detail));
window.addEventListener("pagehide", () => {
  for (const t of W.tiles) if (t.session) uiFetch(`/api/player/sessions/${t.session}`, { method: "DELETE", keepalive: true }).catch(() => {});
});
window.addEventListener("pageshow", (e) => { if (e.persisted) W.tiles.forEach((t) => t.on && t.play(t.channel, t.stream)); });
if (inWatch()) { loaders.watch().catch(() => {}); onTab("watch"); }
