"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
const COLORS = { red: "Rot", orange: "Orange", yellow: "Gelb", green: "Grün", cyan: "Türkis", blue: "Blau", purple: "Lila", pink: "Rosa", brown: "Braun", black: "Schwarz", white: "Weiß", gray: "Grau" };
const FLAG_LABELS = { missing_date: "Ohne sicheres Datum", scans: "Scans", blurry: "Unscharf", groups: "Gruppenfotos", corrupt: "Beschädigt", rejected: "Aussortiert", no_gps: "Ohne GPS" };
const SOURCE_LABELS = { exif: "EXIF", exif_digitized: "EXIF (digitalisiert)", filename: "Dateiname", folder: "Ordnername", file_mtime: "Dateidatum (unsicher)", unknown: "unbekannt", manual: "manuell" };
const PRECISION_LABELS = { exact: "genau", day: "Tag", month: "Monat", year: "Jahr", range: "Zeitraum" };

const state = {
  view: "timeline", filters: {}, order: "asc", photos: [], total: 0, loading: false,
  selected: new Set(), lastIndex: null, persons: [],
};

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.body && typeof opts.body !== "string") {
    init.body = JSON.stringify(opts.body);
    init.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch { /* not json */ }
    toast(msg, true);
    throw new Error(msg);
  }
  return res.json();
}

let toastTimer;
function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.style.background = isError ? "var(--bad)" : "";
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3500);
}

function fmtDate(iso, precision) {
  if (!iso) return "ohne Datum";
  const [y, m, d] = [iso.slice(0, 4), +iso.slice(5, 7), +iso.slice(8, 10)];
  if (precision === "year") return `ca. ${y}`;
  if (precision === "month") return `${MONTHS[m - 1]} ${y}`;
  const date = `${d}.${m}.${y}`;
  if (precision === "day" || iso.slice(11) === "00:00:00") return date;
  return `${date} ${iso.slice(11, 16)}`;
}
const fmtSize = (b) => b > 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.round(b / 1e3) + " kB";

// ---------------- navigation ----------------

function setView(view, filters = null) {
  state.view = view;
  if (filters !== null) state.filters = filters;
  clearSelection();
  $$("#sidebar a[data-view]").forEach((a) => {
    const f = a.dataset.flags;
    const active = a.dataset.view === view && (f ? (state.filters.flags || []).join() === f : !(state.filters.flags || []).length || view !== "timeline");
    a.classList.toggle("active", active);
  });
  render();
}

function render() {
  const v = state.view;
  $("#searchbar").style.display = v === "timeline" ? "" : "none";
  $("#filters").hidden = v !== "timeline" || !state.showFilters;
  renderChips();
  if (v === "timeline") return loadPhotos(true);
  ({ people: renderPeople, events: renderEvents, places: renderPlaces, albums: renderAlbums,
     duplicates: renderDuplicates, settings: renderSettings })[v]?.();
}

function renderChips() {
  const f = state.filters, chips = [];
  const add = (label, key) => chips.push(`<span class="chip">${esc(label)}<b data-k="${key}">×</b></span>`);
  if (state.view !== "timeline") { $("#chips").innerHTML = ""; return; }
  if (f.label) add(f.label, "label");
  if (f.similar_to) add("Ähnlich wie Foto #" + f.similar_to, "similar_to");
  (f.flags || []).filter((fl) => FLAG_LABELS[fl]).forEach((fl) => add(FLAG_LABELS[fl], "flag:" + fl));
  if (f.city) add("Ort: " + f.city, "city");
  $("#chips").innerHTML = chips.join("");
  $$("#chips b").forEach((b) => b.onclick = () => {
    const k = b.dataset.k;
    if (k.startsWith("flag:")) f.flags = f.flags.filter((x) => x !== k.slice(5));
    else if (k === "label") { delete f.label; delete f.album_id; delete f.ids; delete f.persons; delete f.date_from; delete f.date_to; delete f.country; delete f.city; syncFilterInputs(); }
    else delete f[k];
    setView("timeline");
  });
}

// ---------------- photo grid ----------------

function queryString(offset) {
  const f = state.filters, p = new URLSearchParams();
  const set = (k, v) => v && p.set(k, v);
  set("content", f.content); set("text", f.text); set("similar_to", f.similar_to);
  set("persons", f.persons); set("date_from", f.date_from); set("date_to", f.date_to);
  set("country", f.country); set("city", f.city); set("keyword", f.keyword); set("color", f.color);
  set("album_id", f.album_id); set("ids", f.ids);
  if (f.flags?.length) p.set("flags", f.flags.join(","));
  p.set("order", state.order); p.set("offset", offset); p.set("limit", 300);
  return p.toString();
}

let loadToken = 0;
async function loadPhotos(reset) {
  const token = reset ? ++loadToken : loadToken;
  if (reset) {
    state.photos = []; state.total = 0;
    $("#view").innerHTML = `<div class="empty">Lade …</div>`;
    $("#view").scrollTop = 0;
  }
  if (state.loading && !reset) return;
  state.loading = true;
  try {
    const data = await api("/api/photos?" + queryString(state.photos.length));
    if (token !== loadToken) return;
    state.photos.push(...data.photos);
    state.total = data.total;
    renderGrid();
  } finally { state.loading = false; }
}

function renderGrid() {
  const view = $("#view");
  if (!state.photos.length) {
    view.innerHTML = `<div class="empty">Keine Fotos gefunden.${state.total === 0 && !Object.keys(state.filters).length ? "<br><br>Unter <a data-go='settings'>Einstellungen</a> Bildordner hinzufügen und einlesen." : ""}</div>`;
    $$("[data-go]", view).forEach((a) => a.onclick = () => setView(a.dataset.go));
    return;
  }
  const ranked = state.photos[0].score !== undefined;
  let html = "", lastKey = null, open = false;
  state.photos.forEach((p, i) => {
    const key = ranked ? "" : (p.date_taken ? p.date_taken.slice(0, 7) : "none");
    if (key !== lastKey) {
      if (open) html += "</div>";
      if (!ranked) {
        const label = key === "none" ? "Ohne Datum" : `${MONTHS[+key.slice(5, 7) - 1]} ${key.slice(0, 4)}`;
        html += `<div class="group-head" id="m-${key}">${label}</div>`;
      } else if (i === 0) {
        html += `<div class="group-head">Treffer nach Ähnlichkeit <small>${state.total} Fotos</small></div>`;
      }
      html += `<div class="grid">`; open = true; lastKey = key;
    }
    const unsure = ["file_mtime", "unknown"].includes(p.date_source);
    const badge = p.is_scan ? `<span class="badge">Scan</span>` : unsure ? `<span class="badge warn">Datum?</span>` : "";
    html += `<div class="tile${state.selected.has(p.id) ? " sel" : ""}" data-i="${i}" title="${esc(p.filename)} – ${esc(fmtDate(p.date_taken, p.date_precision))}">
      <img loading="lazy" src="/thumb/${p.id}" alt="">${badge}<span class="check"></span></div>`;
  });
  if (open) html += "</div>";
  if (state.photos.length < state.total) html += `<div class="more" id="more">Weitere laden … (${state.photos.length} von ${state.total})</div>`;
  else html += `<div class="more">${state.total} Fotos</div>`;
  const scroll = view.scrollTop;
  view.innerHTML = html;
  view.scrollTop = scroll;
  $$(".tile", view).forEach((t) => {
    t.onclick = (e) => onTileClick(e, +t.dataset.i);
    t.ondblclick = () => openViewer(+t.dataset.i);
  });
}

function onTileClick(e, i) {
  const id = state.photos[i].id;
  if (e.target.classList.contains("check") || e.ctrlKey || e.metaKey) {
    state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
  } else if (e.shiftKey && state.lastIndex !== null) {
    const [a, b] = [Math.min(state.lastIndex, i), Math.max(state.lastIndex, i)];
    for (let k = a; k <= b; k++) state.selected.add(state.photos[k].id);
  } else if (state.selected.size) {
    state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
  } else {
    return openViewer(i);
  }
  state.lastIndex = i;
  $$(".tile").forEach((t) => t.classList.toggle("sel", state.selected.has(state.photos[+t.dataset.i].id)));
  updateSelbar();
}

function updateSelbar() {
  $("#selbar").hidden = state.selected.size === 0 || state.view !== "timeline";
  $("#selcount").textContent = `${state.selected.size} ausgewählt`;
}
function clearSelection() {
  state.selected.clear(); state.lastIndex = null;
  $$(".tile.sel").forEach((t) => t.classList.remove("sel"));
  updateSelbar();
}

$("#view").addEventListener("scroll", () => {
  const v = $("#view");
  if (state.view === "timeline" && v.scrollTop + v.clientHeight > v.scrollHeight - 800 && state.photos.length < state.total) loadPhotos(false);
});

// ---------------- viewer ----------------

let viewerIndex = 0;
async function openViewer(i) {
  viewerIndex = i;
  const p = state.photos[i];
  const d = await api(`/api/photos/${p.id}`);
  const unsure = ["file_mtime", "unknown"].includes(d.date_source);
  const m = $("#modal");
  m.hidden = false;
  m.innerHTML = `
    <div class="viewer">
      <div class="imgwrap"><img id="big" src="/original/${d.id}" alt="">
        ${d.faces.map((f) => `<div class="fbox ${f.name ? "" : "unnamed"}" data-face="${f.id}" style="left:${f.x * 100}%;top:${f.y * 100}%;width:${f.w * 100}%;height:${f.h * 100}%"><span>${esc(f.name || "?")}</span></div>`).join("")}
      </div>
      ${i > 0 ? `<button class="nav prev ghost">‹</button>` : ""}
      ${i < state.photos.length - 1 ? `<button class="nav next ghost">›</button>` : ""}
      <button class="close ghost">✕</button>
    </div>
    <aside>
      <h3>Aufnahmedatum</h3>
      <div style="font-size:18px">${esc(fmtDate(d.date_taken, d.date_precision))}
        ${d.date_offset ? `<span class="muted"> ${esc(d.date_offset)}</span>` : ""}</div>
      <div style="margin:4px 0 8px"><span class="src ${unsure ? "warn" : ""}">Quelle: ${esc(SOURCE_LABELS[d.date_source] || d.date_source)}</span>
        <span class="src">${esc(PRECISION_LABELS[d.date_precision] || "")}</span>
        ${d.date_precision === "range" && d.date_to ? `<span class="src">bis ${esc(fmtDate(d.date_to, "day"))}</span>` : ""}</div>
      <button id="v-date" class="ghost">Datum ändern</button>
      <div class="kv" style="margin-top:8px">
        <div>EXIF-Datum</div><div>${esc(d.exif_date ? fmtDate(d.exif_date) : "–")}</div>
        <div>Dateidatum</div><div>${esc(fmtDate(d.file_date))}</div>
      </div>
      ${d.history.length ? `<h3>Änderungsverlauf</h3><div class="hist">${d.history.map((h) => `<div>${esc(h.edited_at.replace("T", " "))}: ${esc(fmtDate(h.old_date, h.old_precision))} → ${esc(fmtDate(h.new_date, h.new_precision))} ${h.reason ? "– " + esc(h.reason) : ""} <a data-revert="${h.id}">rückgängig</a></div>`).join("")}</div>` : ""}

      <h3>Personen</h3>
      <div>${d.faces.length ? d.faces.map((f) => f.name ? `<a data-person="${f.person_id}">${esc(f.name)}</a>` : `<span class="muted">Unbekannt</span>`).join(", ") : `<span class="muted">Keine Gesichter erkannt</span>`}</div>

      <h3>Beschreibung</h3>
      <textarea id="v-desc" placeholder="Beschreibung">${esc(d.description)}</textarea>
      <h3>Rückseite / Notiz</h3>
      <textarea id="v-back" placeholder="z. B. Text auf der Rückseite des Papierfotos">${esc(d.back_note)}</textarea>
      <label style="display:block;margin-top:6px"><input type="checkbox" id="v-scan" ${d.is_scan ? "checked" : ""}> Eingescanntes Papierfoto</label>

      <h3>Schlagwörter</h3>
      <div>${d.keywords.map((k) => `<span class="chip">${esc(k)}<b data-kw="${esc(k)}">×</b></span>`).join(" ")}</div>
      <input id="v-kw" placeholder="Schlagwort hinzufügen + Enter" style="width:100%;margin-top:6px">

      <h3>Ort</h3>
      <div>${d.place_city ? esc(`${d.place_city}, ${d.place_admin || ""} – ${d.place_country}`) : `<span class="muted">Keine GPS-Daten</span>`}</div>

      <h3>Datei</h3>
      <div class="kv">
        <div>Name</div><div>${esc(d.filename)}</div>
        <div>Pfad</div><div style="word-break:break-all">${esc(d.path)}</div>
        <div>Größe</div><div>${d.width}×${d.height}, ${fmtSize(d.size)}</div>
        <div>Kamera</div><div>${esc([d.camera_make, d.camera_model].filter(Boolean).join(" ") || "–")}</div>
        <div>Schärfe</div><div>${d.blur_score != null ? Math.round(d.blur_score) : "–"}</div>
        <div>XMP-Datei</div><div>${d.sidecar ? "vorhanden" : "–"}</div>
        ${d.error ? `<div>Fehler</div><div style="color:var(--bad)">${esc(d.error)}</div>` : ""}
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:14px">
        <button id="v-similar" class="ghost">Ähnliche Fotos</button>
        ${d.duplicates.length ? `<button id="v-dups" class="ghost">${d.duplicates.length} Duplikat(e)</button>` : ""}
        <button id="v-reject" class="${d.rejected ? "ghost" : "danger"}">${d.rejected ? "Wiederherstellen" : "Aussortieren"}</button>
      </div>
      <p class="muted" style="font-size:12px">Das Original wird nie verändert. Änderungen landen in der Datenbank und in einer .xmp-Begleitdatei.</p>
    </aside>`;

  const save = async (patch) => { await api(`/api/photos/${d.id}`, { method: "PATCH", body: patch }); toast("Gespeichert"); };
  $(".close", m).onclick = closeViewer;
  $(".prev", m) && ($(".prev", m).onclick = () => openViewer(i - 1));
  $(".next", m) && ($(".next", m).onclick = () => openViewer(i + 1));
  $("#v-desc").onchange = (e) => save({ description: e.target.value });
  $("#v-back").onchange = (e) => save({ back_note: e.target.value });
  $("#v-scan").onchange = (e) => save({ is_scan: e.target.checked });
  $("#v-date").onclick = () => dateDialog([d.id], d, () => openViewer(i));
  $("#v-reject").onclick = async () => { await save({ rejected: !d.rejected }); openViewer(i); };
  $("#v-similar").onclick = () => { closeViewer(); state.filters = { similar_to: d.id }; setView("timeline"); };
  $("#v-dups") && ($("#v-dups").onclick = () => { closeViewer(); state.filters = { ids: [d.id, ...d.duplicates].join(","), flags: ["with_rejected"], label: "Duplikate von " + d.filename }; setView("timeline"); });
  $("#v-kw").onkeydown = async (e) => {
    if (e.key !== "Enter" || !e.target.value.trim()) return;
    await api("/api/photos/keywords", { method: "POST", body: { ids: [d.id], add: [e.target.value.trim()] } });
    openViewer(i);
  };
  $$("[data-kw]", m).forEach((b) => b.onclick = async () => {
    await api("/api/photos/keywords", { method: "POST", body: { ids: [d.id], remove: [b.dataset.kw] } });
    openViewer(i);
  });
  $$("[data-revert]", m).forEach((a) => a.onclick = async () => { await api(`/api/date-edits/${a.dataset.revert}/revert`, { method: "POST" }); openViewer(i); });
  $$("[data-person]", m).forEach((a) => a.onclick = () => { closeViewer(); openPerson(+a.dataset.person); });
  $$(".fbox", m).forEach((b) => b.onclick = () => nameFaceDialog(+b.dataset.face, () => openViewer(i)));
}

function closeViewer() { $("#modal").hidden = true; $("#modal").innerHTML = ""; }

document.addEventListener("keydown", (e) => {
  if ($("#modal").hidden || ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
  if (e.key === "Escape") closeViewer();
  if (!$("#big")) return;
  if (e.key === "ArrowLeft" && viewerIndex > 0) openViewer(viewerIndex - 1);
  if (e.key === "ArrowRight" && viewerIndex < state.photos.length - 1) openViewer(viewerIndex + 1);
});

// ---------------- dialogs ----------------

function dialog(html, onOk) {
  const m = $("#modal");
  const previous = m.hidden ? null : m.innerHTML;
  m.hidden = false;
  const wrap = document.createElement("div");
  wrap.style.cssText = "position:fixed;inset:0;display:flex;background:#0009;z-index:15";
  wrap.innerHTML = `<div class="dialog">${html}<div class="btns"><button class="ghost" data-x>Abbrechen</button><button data-ok>OK</button></div></div>`;
  document.body.appendChild(wrap);
  const close = () => { wrap.remove(); if (previous === null) m.hidden = true; };
  $("[data-x]", wrap).onclick = close;
  $("[data-ok]", wrap).onclick = async () => { if ((await onOk(wrap)) !== false) close(); };
  const first = $("input, select", wrap);
  first && first.focus();
  wrap.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName === "INPUT") $("[data-ok]", wrap).click(); if (e.key === "Escape") close(); });
  return wrap;
}

function dateDialog(ids, current, done) {
  const cur = current?.date_taken || "";
  const w = dialog(`
    <h2>Datum setzen (${ids.length} Foto${ids.length > 1 ? "s" : ""})</h2>
    <label>Genauigkeit</label>
    <select id="d-prec">
      <option value="exact">Genau (Datum + Uhrzeit)</option><option value="day">Nur Tag</option>
      <option value="month">Nur Monat (z. B. alter Abzug)</option><option value="year">Nur Jahr (ungefähr)</option>
      <option value="range">Zeitraum (von – bis)</option>
    </select>
    <label>Datum</label><input id="d-date" placeholder="1994-07-12 14:30  |  1994-07  |  1994" value="${esc(cur.replace("T", " ").slice(0, 16))}">
    <div id="d-to-wrap" hidden><label>Bis</label><input id="d-to" placeholder="1996-12-31"></div>
    <label>Zeitzone (optional)</label><input id="d-off" placeholder="+02:00" value="${esc(current?.date_offset || "")}">
    <label>Grund (für den Verlauf)</label><input id="d-reason" placeholder="z. B. Rückseite beschriftet">`, async (w) => {
    try {
      await api("/api/photos/date", { method: "POST", body: { ids, date: $("#d-date", w).value, precision: $("#d-prec", w).value, offset: $("#d-off", w).value || null, date_to: $("#d-to", w).value || null, reason: $("#d-reason", w).value } });
    } catch { return false; }
    toast("Datum gespeichert"); done?.();
  });
  if (current?.date_precision) $("#d-prec", w).value = current.date_precision;
  const sync = () => ($("#d-to-wrap", w).hidden = $("#d-prec", w).value !== "range");
  $("#d-prec", w).onchange = sync; sync();
}

function shiftDialog(ids, done) {
  dialog(`<h2>Zeit verschieben (${ids.length} Fotos)</h2>
    <p class="muted">Z. B. wenn die Kamera im Urlaub auf der falschen Zeitzone stand.</p>
    <label>Stunden</label><input id="s-h" type="number" value="0">
    <label>Tage</label><input id="s-d" type="number" value="0">
    <label>Minuten</label><input id="s-m" type="number" value="0">
    <label>Grund</label><input id="s-r" placeholder="Kamera-Uhr falsch">`, async (w) => {
    const sec = (+$("#s-d", w).value * 86400) + (+$("#s-h", w).value * 3600) + (+$("#s-m", w).value * 60);
    if (!sec) return false;
    await api("/api/photos/shift", { method: "POST", body: { ids, seconds: sec, reason: $("#s-r", w).value } });
    toast("Zeit verschoben"); done?.();
  });
}

async function nameFaceDialog(faceId, done) {
  const persons = await api("/api/persons?include_unnamed=false");
  const w = dialog(`<h2>Wer ist das?</h2>
    <img src="/face/${faceId}" style="width:120px;border-radius:8px">
    <label>Name</label><input id="n-name" list="n-list" placeholder="Name eingeben oder wählen">
    <datalist id="n-list">${persons.map((p) => `<option value="${esc(p.name)}">`).join("")}</datalist>
    <div style="margin-top:10px"><a id="n-ignore">Kein Gesicht / ignorieren</a></div>`, async (w) => {
    const name = $("#n-name", w).value.trim();
    if (!name) return false;
    await api("/api/faces/assign", { method: "POST", body: { face_ids: [faceId], name } });
    done?.();
  });
  $("#n-ignore", w).onclick = async () => { await api("/api/faces/ignore", { method: "POST", body: { face_ids: [faceId] } }); w.remove(); done?.(); };
}

async function albumDialog(ids) {
  const albums = await api("/api/albums");
  dialog(`<h2>Zu Album hinzufügen</h2>
    <label>Album</label><select id="a-sel"><option value="">– neues Album –</option>${albums.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("")}</select>
    <label>Name für neues Album</label><input id="a-name">`, async (w) => {
    let id = $("#a-sel", w).value;
    if (!id) {
      const name = $("#a-name", w).value.trim();
      if (!name) return false;
      id = (await api("/api/albums", { method: "POST", body: { name } })).id;
    }
    await api(`/api/albums/${id}/photos`, { method: "POST", body: { ids } });
    toast("Zum Album hinzugefügt");
  });
}

function keywordDialog(ids) {
  dialog(`<h2>Schlagwort (${ids.length} Fotos)</h2><label>Schlagwort(e), mit Komma getrennt</label><input id="k-in">
    <label><input type="checkbox" id="k-rm" style="width:auto"> entfernen statt hinzufügen</label>`, async (w) => {
    const words = $("#k-in", w).value.split(",").map((s) => s.trim()).filter(Boolean);
    if (!words.length) return false;
    const body = { ids, add: [], remove: [] };
    body[$("#k-rm", w).checked ? "remove" : "add"] = words;
    await api("/api/photos/keywords", { method: "POST", body });
    toast("Schlagwörter gespeichert"); loadFilterOptions();
  });
}

$("#selbar").addEventListener("click", async (e) => {
  const act = e.target.dataset.act;
  if (!act) return;
  const ids = [...state.selected];
  const refresh = () => { clearSelection(); loadPhotos(true); };
  if (act === "clear") return clearSelection();
  if (act === "date") return dateDialog(ids, null, refresh);
  if (act === "shift") return shiftDialog(ids, refresh);
  if (act === "keyword") return keywordDialog(ids);
  if (act === "album") return albumDialog(ids);
  const flag = { scan: ["is_scan", true], reject: ["rejected", true], unreject: ["rejected", false] }[act];
  await api("/api/photos/flag", { method: "POST", body: { ids, field: flag[0], value: flag[1] } });
  toast("Gespeichert"); refresh();
});

// ---------------- people ----------------

async function renderPeople() {
  const [persons, unassigned] = await Promise.all([api("/api/persons"), api("/api/faces/unassigned?limit=120")]);
  const sel = new Set();
  const named = persons.filter((p) => p.name), unnamed = persons.filter((p) => !p.name);
  const card = (p) => `<div class="card" data-p="${p.id}"><img loading="lazy" src="/face/${p.cover_face}"><div class="meta">
      <div class="t">${esc(p.name || "Unbenannt")}</div><div class="s">${p.n} Fotos${p.first_date ? ` · ${p.first_date.slice(0, 4)}–${p.last_date.slice(0, 4)}` : ""}</div></div></div>`;
  $("#view").innerHTML = `
    <div class="toolbar"><h2>Personen</h2><span class="muted">Klick öffnet · Strg+Klick wählt aus</span>
      <button id="p-merge" class="ghost" disabled>Ausgewählte zusammenführen</button></div>
    ${named.length ? `<div class="cards">${named.map(card).join("")}</div>` : `<p class="muted">Noch keine benannten Personen. Unten Gruppen benennen.</p>`}
    ${unnamed.length ? `<div class="group-head">Erkannte Gruppen <small>noch ohne Namen – ${unnamed.length}</small></div><div class="cards">${unnamed.map(card).join("")}</div>` : ""}
    ${unassigned.length ? `<div class="group-head">Einzelne Gesichter <small>keiner Gruppe zugeordnet</small></div>
      <div class="facegrid">${unassigned.map((f) => `<div class="face" data-f="${f.id}"><img loading="lazy" src="/face/${f.id}"></div>`).join("")}</div>` : ""}
    ${!persons.length && !unassigned.length ? `<div class="empty">Noch keine Gesichter. Unter Einstellungen „Gesichter erkennen“ starten.</div>` : ""}`;
  $$(".card[data-p]").forEach((c) => c.onclick = (e) => {
    const id = +c.dataset.p;
    if (e.ctrlKey || e.metaKey || sel.size) {
      sel.has(id) ? sel.delete(id) : sel.add(id);
      c.classList.toggle("sel");
      $("#p-merge").disabled = sel.size < 2;
    } else openPerson(id);
  });
  $("#p-merge").onclick = () => {
    const ids = [...sel];
    const opts = ids.map((id) => persons.find((p) => p.id === id));
    dialog(`<h2>${ids.length} Personen zusammenführen</h2><label>Behalten als</label>
      <select id="m-t">${opts.map((p) => `<option value="${p.id}">${esc(p.name || "Unbenannt #" + p.id)} (${p.n})</option>`).join("")}</select>`, async (w) => {
      const target = +$("#m-t", w).value;
      await api("/api/persons/merge", { method: "POST", body: { target, sources: ids.filter((i) => i !== target) } });
      toast("Zusammengeführt"); renderPeople();
    });
  };
  $$(".face[data-f]").forEach((f) => f.onclick = () => nameFaceDialog(+f.dataset.f, renderPeople));
}

async function openPerson(id) {
  state.view = "person";
  const [persons, faces, sugg] = await Promise.all([api("/api/persons"), api(`/api/persons/${id}/faces`), api(`/api/persons/${id}/suggestions`)]);
  const p = persons.find((x) => x.id === id) || { id, name: null, n: faces.length };
  const sel = new Set();
  $("#searchbar").style.display = "none"; $("#filters").hidden = true; $("#chips").innerHTML = "";
  $("#view").innerHTML = `
    <div class="toolbar"><a id="back">← Personen</a>
      <input id="pname" value="${esc(p.name || "")}" placeholder="Name eingeben" style="font-size:18px;width:260px">
      <button id="psave">Namen speichern</button>
      <button id="pphotos" class="ghost">Alle ${p.n} Fotos zeigen</button>
      <button id="premove" class="ghost" disabled>Ausgewählte entfernen</button>
      <button id="pmove" class="ghost" disabled>Ausgewählte zu anderer Person</button></div>
    <div class="group-head">Gesichter <small>chronologisch – Strg/Klick zum Auswählen</small></div>
    <div class="facegrid" id="pfaces">${faces.map((f) => `<div class="face" data-f="${f.id}" title="${esc(fmtDate(f.date_taken))}"><img loading="lazy" src="/face/${f.id}">${f.date_taken ? `<span class="sim">${f.date_taken.slice(0, 4)}</span>` : ""}</div>`).join("")}</div>
    ${sugg.length ? `<div class="group-head">Vorschläge zur Überprüfung <small>sieht ähnlich aus – ✓ bestätigen, ✕ ablehnen</small></div>
      <div class="facegrid" id="psugg">${sugg.map((s) => `<div class="face" data-f="${s.face_id}"><img loading="lazy" src="/face/${s.face_id}"><span class="sim">${Math.round(s.similarity * 100)}%</span>
        <div class="acts"><button data-yes>✓</button><button class="danger" data-no>✕</button></div></div>`).join("")}</div>` : ""}`;
  $("#back").onclick = () => setView("people");
  $("#psave").onclick = async () => {
    const r = await api(`/api/persons/${id}`, { method: "PATCH", body: { name: $("#pname").value } });
    toast(r.merged ? "Mit bestehender Person zusammengeführt" : "Gespeichert");
    openPerson(r.id);
  };
  $("#pphotos").onclick = () => { state.filters = { persons: String(id), label: "Person: " + (p.name || "Unbenannt") }; setView("timeline"); };
  $$("#pfaces .face").forEach((f) => f.onclick = () => {
    const fid = +f.dataset.f;
    sel.has(fid) ? sel.delete(fid) : sel.add(fid);
    f.classList.toggle("sel");
    $("#premove").disabled = $("#pmove").disabled = !sel.size;
  });
  $("#premove").onclick = async () => {
    await api("/api/faces/assign", { method: "POST", body: { face_ids: [...sel], person_id: null } });
    toast("Entfernt"); openPerson(id);
  };
  $("#pmove").onclick = async () => {
    const all = await api("/api/persons?include_unnamed=false");
    dialog(`<h2>${sel.size} Gesicht(er) verschieben</h2><label>Zu Person</label><input id="mv-name" list="mv-list">
      <datalist id="mv-list">${all.map((x) => `<option value="${esc(x.name)}">`).join("")}</datalist>`, async (w) => {
      const name = $("#mv-name", w).value.trim();
      if (!name) return false;
      await api("/api/faces/assign", { method: "POST", body: { face_ids: [...sel], name } });
      toast("Verschoben"); openPerson(id);
    });
  };
  $$("#psugg .face").forEach((f) => {
    const fid = +f.dataset.f;
    $("[data-yes]", f).onclick = async (e) => { e.stopPropagation(); await api("/api/faces/assign", { method: "POST", body: { face_ids: [fid], person_id: id } }); f.remove(); };
    $("[data-no]", f).onclick = (e) => { e.stopPropagation(); f.remove(); };
  });
}

// ---------------- events, places, albums ----------------

async function renderEvents() {
  const events = await api("/api/events");
  $("#view").innerHTML = `<div class="toolbar"><h2>Ereignisse &amp; Reisen</h2><span class="muted">automatisch aus Zeit und Ort erkannt</span></div>
    ${events.length ? `<div class="cards">${events.map((e, i) => `<div class="card wide" data-e="${i}"><img loading="lazy" src="/thumb/${e.cover_id}"><div class="meta">
      <div class="t">${e.kind === "trip" ? "✈ Reise" : ""} ${esc(e.place || "Ereignis")}</div>
      <div class="s">${esc(fmtDate(e.start, "day"))}${e.start.slice(0, 10) !== e.end.slice(0, 10) ? " – " + esc(fmtDate(e.end, "day")) : ""} · ${e.count} Fotos</div></div></div>`).join("")}</div>`
      : `<div class="empty">Noch keine Ereignisse erkannt.</div>`}`;
  $$(".card[data-e]").forEach((c) => c.onclick = () => {
    const e = events[+c.dataset.e];
    state.filters = { date_from: e.start, date_to: e.end, label: `${e.kind === "trip" ? "Reise" : "Ereignis"}: ${e.place || ""} ${fmtDate(e.start, "day")}` };
    setView("timeline");
  });
}

async function renderPlaces() {
  const rows = await api("/api/places");
  const byCountry = {};
  rows.forEach((r) => (byCountry[r.country] ||= []).push(r));
  $("#view").innerHTML = `<div class="toolbar"><h2>Orte</h2><span class="muted">aus GPS-Daten, offline ermittelt</span></div>
    <div class="places-list">${Object.entries(byCountry).map(([c, cities]) => `<div class="country"><a data-c="${esc(c)}">${esc(c)}</a> <span class="muted">${cities.reduce((s, x) => s + x.n, 0)}</span>
      <div class="cities">${cities.map((x) => `<a data-c="${esc(c)}" data-city="${esc(x.city)}">${esc(x.city)} <span class="muted">${x.n}</span></a>`).join("")}</div></div>`).join("") || `<div class="empty">Keine Fotos mit GPS-Daten.</div>`}</div>`;
  $$("[data-c]").forEach((a) => a.onclick = () => {
    state.filters = { country: a.dataset.c, city: a.dataset.city, label: "Ort: " + (a.dataset.city ? `${a.dataset.city}, ` : "") + a.dataset.c };
    setView("timeline");
  });
}

async function renderAlbums() {
  const albums = await api("/api/albums");
  $("#view").innerHTML = `<div class="toolbar"><h2>Alben</h2><button id="al-new">Neues Album</button>
    <span class="muted">Fotos in der Zeitleiste auswählen → „Zu Album“</span></div>
    ${albums.length ? `<div class="cards">${albums.map((a) => `<div class="card" data-a="${a.id}">${a.cover_id ? `<img loading="lazy" src="/thumb/${a.cover_id}">` : `<img>`}<div class="meta">
      <div class="t">${esc(a.name)}</div><div class="s">${a.n} Fotos · <a data-del="${a.id}">löschen</a></div></div></div>`).join("")}</div>` : `<div class="empty">Noch keine Alben.</div>`}`;
  $("#al-new").onclick = () => dialog(`<h2>Neues Album</h2><label>Name</label><input id="al-name">`, async (w) => {
    const name = $("#al-name", w).value.trim();
    if (!name) return false;
    await api("/api/albums", { method: "POST", body: { name } }); renderAlbums();
  });
  $$(".card[data-a]").forEach((c) => c.onclick = (e) => {
    if (e.target.dataset.del) return;
    const a = albums.find((x) => x.id === +c.dataset.a);
    state.filters = { album_id: a.id, label: "Album: " + a.name }; setView("timeline");
  });
  $$("[data-del]").forEach((b) => b.onclick = async () => {
    if (!confirm("Album löschen? Die Fotos selbst bleiben erhalten.")) return;
    await api(`/api/albums/${b.dataset.del}`, { method: "DELETE" }); renderAlbums();
  });
}

// ---------------- duplicates ----------------

async function renderDuplicates(kind = state.dupKind || "", offset = 0) {
  state.dupKind = kind;
  const data = await api(`/api/duplicates?offset=${offset}&limit=30${kind ? "&kind=" + kind : ""}`);
  $("#view").innerHTML = `<div class="toolbar"><h2>Duplikate</h2>
      <select id="dk"><option value="">Alle</option><option value="exact">Exakt gleich</option><option value="similar">Fast identisch</option></select>
      <span class="muted">${data.total} Gruppen · Es wird nichts gelöscht – „Behalten“ sortiert die anderen nur aus.</span></div>
    ${data.groups.map((g) => `<div class="dupgroup"><div class="muted" style="margin-bottom:8px">${g.kind === "exact" ? "Exakt gleiche Dateien" : "Fast identische Aufnahmen"} · ${g.photos.length} Fotos</div>
      <div class="row">${g.photos.map((p) => `<div class="dupitem ${p.id === g.best_id ? "best" : ""} ${p.rejected ? "rej" : ""}">
        <img loading="lazy" src="/thumb/${p.id}" data-open="${p.id}">
        <div>${p.width}×${p.height} · ${fmtSize(p.size)} · Schärfe ${Math.round(p.blur_score || 0)}</div>
        <div>${esc(fmtDate(p.date_taken))} <span class="src">${esc(SOURCE_LABELS[p.date_source] || "")}</span></div>
        <div class="path">${esc(p.path)}</div>
        <button data-keep="${g.group_id}:${p.id}" style="margin-top:4px" ${p.id === g.best_id ? "" : 'class="ghost"'}>Dieses behalten</button>
      </div>`).join("")}</div></div>`).join("") || `<div class="empty">Keine Duplikate gefunden. Suche unter Einstellungen starten.</div>`}
    <div class="toolbar">${offset > 0 ? `<button class="ghost" id="dprev">Zurück</button>` : ""}${offset + 30 < data.total ? `<button class="ghost" id="dnext">Weiter</button>` : ""}</div>`;
  $("#dk").value = kind;
  $("#dk").onchange = (e) => renderDuplicates(e.target.value, 0);
  $("#dprev") && ($("#dprev").onclick = () => renderDuplicates(kind, offset - 30));
  $("#dnext") && ($("#dnext").onclick = () => renderDuplicates(kind, offset + 30));
  $$("[data-keep]").forEach((b) => b.onclick = async () => {
    const [g, p] = b.dataset.keep.split(":").map(Number);
    const r = await api(`/api/duplicates/${g}/keep/${p}`, { method: "POST" });
    toast(`${r.rejected} aussortiert (nicht gelöscht)`); renderDuplicates(kind, offset);
  });
  $$("[data-open]").forEach((img) => img.onclick = () => window.open(`/original/${img.dataset.open}`, "_blank"));
}

// ---------------- settings & jobs ----------------

async function renderSettings() {
  const [s, stats] = await Promise.all([api("/api/settings"), api("/api/stats")]);
  const st = (label, n) => `<div class="stat"><b>${n.toLocaleString("de")}</b>${label}</div>`;
  $("#view").innerHTML = `
    <div class="panel"><h2>Bildordner</h2>
      <p class="muted">Ein Ordner pro Zeile. Die Originale werden nur gelesen und nie verändert.</p>
      <textarea id="roots" style="width:100%;min-height:80px" placeholder="D:\\Fotos">${esc(s.roots.join("\n"))}</textarea>
      <div style="margin-top:8px"><button id="saveroots">Speichern</button></div></div>
    <div class="panel"><h2>Aufgaben</h2>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button data-job="all">Alles: Einlesen + Analyse</button>
        <button data-job="scan" class="ghost">Nur einlesen</button>
        <button data-job="faces" class="ghost">Gesichter erkennen</button>
        <button data-job="recluster" class="ghost">Gesichter neu gruppieren</button>
        <button data-job="clip" class="ghost">Bildinhalte analysieren</button>
        <button data-job="dupes" class="ghost">Duplikate suchen</button>
        <button id="backup" class="ghost">Datenbank jetzt sichern</button>
      </div>
      <div id="joblist" style="margin-top:12px"></div></div>
    <div class="panel"><h2>Übersicht</h2><div class="stats">
      ${st("Fotos", stats.photos)}${st("ohne sicheres Datum", stats.no_date)}${st("Scans", stats.scans)}
      ${st("Gesichter", stats.faces)}${st("benannte Personen", stats.persons)}${st("Duplikat-Gruppen", stats.dup_groups)}
      ${st("aussortiert", stats.rejected)}${st("beschädigt", stats.corrupt)}${st("Dateien fehlen", stats.missing_files)}
      ${st("Gesichter ausstehend", stats.faces_pending)}${st("Inhalte ausstehend", stats.clip_pending)}
    </div><p class="muted">Datenbank, Vorschaubilder und Sicherungen: ${esc(s.data_dir)}<br>
      Alles läuft lokal auf diesem PC. Modelle werden einmalig heruntergeladen, Fotos verlassen den Rechner nie.</p></div>`;
  $("#saveroots").onclick = async () => {
    await api("/api/settings/roots", { method: "POST", body: { roots: $("#roots").value.split("\n").map((x) => x.trim()).filter(Boolean) } });
    toast("Gespeichert");
  };
  $$("[data-job]").forEach((b) => b.onclick = async () => { await api(`/api/jobs/${b.dataset.job}`, { method: "POST" }); toast("Aufgabe gestartet"); pollJobs(); });
  $("#backup").onclick = async () => { const r = await api("/api/backup", { method: "POST" }); toast("Gesichert: " + r.path); };
  pollJobs();
}

let jobTimer = null;
async function pollJobs() {
  clearTimeout(jobTimer);
  let jobs;
  try { jobs = await api("/api/jobs"); } catch { return; }
  const running = jobs.filter((j) => ["running", "queued"].includes(j.state));
  const list = $("#joblist");
  const stateLabel = { queued: "wartet", running: "läuft", done: "fertig", failed: "Fehler", cancelled: "abgebrochen" };
  if (list) list.innerHTML = jobs.slice(0, 8).map((j) => `<div class="job ${j.state}"><span style="width:200px">${esc(j.name)}</span>
    <div class="bar"><i style="width:${j.total ? Math.round(100 * j.done / j.total) : j.state === "done" ? 100 : 0}%"></i></div>
    <span style="width:300px" class="muted">${stateLabel[j.state]} · ${esc(j.message)}</span>
    ${["running", "queued"].includes(j.state) ? `<button class="ghost" data-cancel="${j.id}">Abbrechen</button>` : ""}</div>`).join("");
  $$("[data-cancel]").forEach((b) => b.onclick = async () => { await api(`/api/jobs/${b.dataset.cancel}/cancel`, { method: "POST" }); pollJobs(); });
  $("#jobmini").innerHTML = running.length ? `⏳ ${esc(running[0].name)}<br>${esc(running[0].message)}` : "";
  if (running.length) jobTimer = setTimeout(pollJobs, 1500);
  else if (state.wasRunning) { loadFilterOptions(); loadYears(); }
  state.wasRunning = running.length > 0;
}

// ---------------- filters & sidebar ----------------

async function loadFilterOptions() {
  const [persons, places, kws] = await Promise.all([api("/api/persons?include_unnamed=false"), api("/api/places"), api("/api/keywords")]);
  const countries = [...new Set(places.map((p) => p.country))];
  $("#f-person").innerHTML = `<option value="">–</option>` + persons.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
  $("#f-country").innerHTML = `<option value="">–</option>` + countries.map((c) => `<option>${esc(c)}</option>`).join("");
  $("#f-keyword").innerHTML = `<option value="">–</option>` + kws.map((k) => `<option>${esc(k.name)}</option>`).join("");
  $("#f-color").innerHTML = `<option value="">–</option>` + Object.entries(COLORS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
  syncFilterInputs();
}

function syncFilterInputs() {
  const f = state.filters;
  $("#q-content").value = f.content || ""; $("#q-text").value = f.text || "";
  $("#f-from").value = (f.date_from || "").slice(0, 10); $("#f-to").value = (f.date_to || "").slice(0, 10);
  $("#f-person").value = f.persons || ""; $("#f-country").value = f.country || "";
  $("#f-color").value = f.color || ""; $("#f-keyword").value = f.keyword || "";
}

async function loadYears() {
  const tl = await api("/api/timeline");
  const years = {};
  tl.forEach((r) => (years[r.year] = (years[r.year] || 0) + r.n));
  $("#years").innerHTML = `<div class="nav-section" style="padding-left:0">Jahre</div>` +
    Object.entries(years).map(([y, n]) => `<a data-year="${y}">${y} <span>(${n})</span></a>`).join("");
  $$("#years a").forEach((a) => a.onclick = () => {
    state.filters = { date_from: `${a.dataset.year}-01-01`, date_to: `${a.dataset.year}-12-31`, label: "Jahr " + a.dataset.year };
    state.order = "asc"; $("#btn-order").textContent = "Älteste zuerst";
    setView("timeline");
  });
}

function bindFilters() {
  let t;
  const debounced = (fn) => { clearTimeout(t); t = setTimeout(fn, 450); };
  $("#q-content").oninput = (e) => debounced(() => { state.filters.content = e.target.value.trim(); delete state.filters.similar_to; loadPhotos(true); renderChips(); });
  $("#q-text").oninput = (e) => debounced(() => { state.filters.text = e.target.value.trim(); loadPhotos(true); });
  const bind = (sel, key, transform = (v) => v) => $(sel).onchange = (e) => { state.filters[key] = transform(e.target.value); loadPhotos(true); };
  bind("#f-from", "date_from"); bind("#f-to", "date_to"); bind("#f-person", "persons");
  bind("#f-country", "country"); bind("#f-color", "color"); bind("#f-keyword", "keyword");
  $("#btn-filters").onclick = () => { state.showFilters = !state.showFilters; $("#filters").hidden = !state.showFilters; };
  $("#f-reset").onclick = () => { state.filters = {}; syncFilterInputs(); setView("timeline"); };
  $("#btn-order").onclick = (e) => {
    state.order = state.order === "asc" ? "desc" : "asc";
    e.target.textContent = state.order === "asc" ? "Älteste zuerst" : "Neueste zuerst";
    loadPhotos(true);
  };
  $$("#sidebar a[data-view]").forEach((a) => a.onclick = () => {
    const filters = a.dataset.view === "timeline" ? { flags: a.dataset.flags ? [a.dataset.flags] : [] } : null;
    setView(a.dataset.view, filters);
    if (filters) syncFilterInputs();
  });
}

bindFilters();
loadFilterOptions();
loadYears();
pollJobs();
render();
