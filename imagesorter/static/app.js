"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (n) => Number(n || 0).toLocaleString("de-DE");
const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
const COLORS = { red: "Rot", orange: "Orange", yellow: "Gelb", green: "Grün", cyan: "Türkis", blue: "Blau", purple: "Lila", pink: "Rosa", brown: "Braun", black: "Schwarz", white: "Weiß", gray: "Grau" };
const UNSURE = ["file_mtime", "unknown"];
const SOURCE_TEXT = {
  exif: "Datum von der Kamera", exif_digitized: "Datum von der Kamera", filename: "Datum aus dem Dateinamen",
  folder: "Datum aus dem Ordnernamen", manual: "Datum von dir eingetragen",
  file_mtime: "Datum unsicher – bitte prüfen", unknown: "Datum unbekannt",
};

// Sidebar entries: which view and which fixed filter they show.
const NAV = {
  all: { view: "grid", title: "Alle Fotos" },
  missing_date: { view: "grid", flags: ["missing_date"], title: "Fotos ohne Datum",
    hint: "Bei diesen Fotos weiß die App nicht sicher, wann sie aufgenommen wurden. Wähle Fotos aus (Kreis oben links anklicken) und klicke auf „Datum ändern“. Ein ungefähres Jahr reicht." },
  blurry: { view: "grid", flags: ["blurry"], title: "Unscharfe Fotos", hint: "Diese Fotos sind vermutlich verwackelt oder unscharf. Du kannst sie aussortieren – gelöscht wird nichts." },
  scans: { view: "grid", flags: ["scans"], title: "Eingescannte Fotos", hint: "Eingescannte Papierfotos. Öffne ein Foto, um Datum und Text von der Rückseite einzutragen." },
  rejected: { view: "grid", flags: ["rejected"], title: "Aussortiert", hint: "Aussortierte Fotos werden sonst nicht angezeigt. Die Dateien sind weiterhin auf dem Computer. Mit „Zurückholen“ werden sie wieder angezeigt." },
  people: { view: "people" }, events: { view: "events" }, places: { view: "places" }, albums: { view: "albums" },
  duplicates: { view: "duplicates" }, settings: { view: "settings" },
};

const state = { nav: "all", view: "grid", filters: {}, order: "asc", photos: [], total: 0, loading: false, selected: new Set(), lastIndex: null };

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.body && typeof opts.body !== "string") {
    init.body = JSON.stringify(opts.body);
    init.headers = { "Content-Type": "application/json" };
  }
  let res;
  try { res = await fetch(path, init); } catch {
    toast("Die App antwortet nicht. Bitte schließe das Fenster und starte die Fotoverwaltung neu.", true);
    throw new Error("offline");
  }
  if (!res.ok) {
    let msg = "Da ist etwas schiefgegangen.";
    try { const d = (await res.json()).detail; if (typeof d === "string") msg = d; } catch { /* not json */ }
    toast(msg, true);
    throw new Error(msg);
  }
  return res.json();
}
const post = (path, body) => api(path, { method: "POST", body });

let toastTimer;
function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("error", isError);
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), isError ? 6000 : 3000);
}

function fmtDate(iso, precision) {
  if (!iso) return "ohne Datum";
  const [y, m, d] = [iso.slice(0, 4), +iso.slice(5, 7), +iso.slice(8, 10)];
  if (precision === "year") return `ungefähr ${y}`;
  if (precision === "month") return `${MONTHS[m - 1]} ${y}`;
  const date = `${d}. ${MONTHS[m - 1]} ${y}`;
  if (precision === "day" || precision === "range" || iso.slice(11) === "00:00:00") return date;
  return `${date}, ${iso.slice(11, 16)} Uhr`;
}
const fmtSize = (b) => b > 1e6 ? (b / 1e6).toFixed(1).replace(".", ",") + " MB" : Math.round(b / 1e3) + " kB";

// ---------------- navigation ----------------

function go(nav, filters = {}) {
  state.nav = nav;
  state.view = NAV[nav]?.view || nav;
  state.filters = { ...filters };
  if (NAV[nav]?.flags) state.filters.flags = NAV[nav].flags;
  clearSelection();
  syncFilterInputs();
  $$("#sidebar a[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === nav));
  render();
}

function render() {
  const grid = state.view === "grid";
  $("#searchbar").hidden = !grid;
  $("#filters").hidden = !grid || !state.showFilters;
  renderChips();
  if (grid) return loadPhotos(true);
  ({ people: renderPeople, events: renderEvents, places: renderPlaces, albums: renderAlbums,
     duplicates: renderDuplicates, settings: renderSettings })[state.view]?.();
}

function renderChips() {
  const f = state.filters, chips = [];
  if (state.view !== "grid") { $("#chips").innerHTML = ""; return; }
  if (f.label) chips.push(`<span class="chip">${esc(f.label)}<b data-k="label" title="Entfernen">×</b></span>`);
  if (f.similar_to) chips.push(`<span class="chip">Ähnliche Fotos<b data-k="similar_to" title="Entfernen">×</b></span>`);
  $("#chips").innerHTML = chips.join("");
  $$("#chips b").forEach((b) => b.onclick = () => go("all"));
}

// ---------------- photo grid ----------------

function queryString(offset) {
  const f = state.filters, p = new URLSearchParams();
  for (const k of ["q", "similar_to", "persons", "date_from", "date_to", "country", "city", "keyword", "color", "album_id", "ids"]) {
    if (f[k]) p.set(k, f[k]);
  }
  if (f.flags?.length) p.set("flags", f.flags.join(","));
  p.set("order", state.order); p.set("offset", offset); p.set("limit", 300);
  return p.toString();
}

let loadToken = 0;
async function loadPhotos(reset) {
  const token = reset ? ++loadToken : loadToken;
  if (reset) {
    state.photos = []; state.total = 0;
    $("#view").innerHTML = `<div class="empty">${state.filters.q ? "Suche läuft …" : "Fotos werden geladen …"}</div>`;
    $("#view").scrollTop = 0;
  } else if (state.loading) return;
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
  const nav = NAV[state.nav] || {};
  const title = state.filters.label || nav.title || "Fotos";
  let html = `<div class="pagehead"><h1>${esc(title)}</h1><span class="muted">${num(state.total)} Fotos</span></div>`;
  if (nav.hint && !state.filters.label) html += `<p class="hint">${esc(nav.hint)}</p>`;
  if (!state.photos.length) {
    const empty = state.filters.q ? `Zu „${esc(state.filters.q)}“ wurde nichts gefunden.`
      : state.nav === "all" && !Object.keys(state.filters).length ? "Hier erscheinen gleich deine Fotos." : "Hier ist nichts – alles erledigt!";
    view.innerHTML = html + `<div class="empty">${empty}</div>`;
    return;
  }
  const ranked = state.photos[0].score !== undefined;
  if (!state.selected.size) html += `<p class="hint small">Tipp: Klicke ein Foto an, um es groß zu sehen. Mit dem Kreis oben links wählst du mehrere Fotos aus.</p>`;
  let lastKey = null, open = false;
  state.photos.forEach((p, i) => {
    const key = ranked ? "ranked" : (p.date_taken ? p.date_taken.slice(0, 7) : "none");
    if (key !== lastKey) {
      if (open) html += "</div>";
      if (!ranked) html += `<div class="group-head">${key === "none" ? "Ohne Datum" : `${MONTHS[+key.slice(5, 7) - 1]} ${key.slice(0, 4)}`}</div>`;
      html += `<div class="grid">`; open = true; lastKey = key;
    }
    const badge = p.is_scan ? `<span class="badge">Scan</span>` : UNSURE.includes(p.date_source) ? `<span class="badge warn">Datum?</span>` : "";
    html += `<div class="tile${state.selected.has(p.id) ? " sel" : ""}" data-i="${i}" title="${esc(fmtDate(p.date_taken, p.date_precision))}">
      <img loading="lazy" src="/thumb/${p.id}" alt="">${badge}<span class="check" title="Auswählen"></span></div>`;
  });
  if (open) html += "</div>";
  if (state.photos.length < state.total) html += `<div class="more">Weitere Fotos werden geladen …</div>`;
  const scroll = view.scrollTop;
  view.innerHTML = html;
  view.scrollTop = scroll;
  $$(".tile", view).forEach((t) => t.onclick = (e) => onTileClick(e, +t.dataset.i));
}

function onTileClick(e, i) {
  const id = state.photos[i].id;
  if (e.shiftKey && state.lastIndex !== null) {
    const [a, b] = [Math.min(state.lastIndex, i), Math.max(state.lastIndex, i)];
    for (let k = a; k <= b; k++) state.selected.add(state.photos[k].id);
  } else if (e.target.classList.contains("check") || e.ctrlKey || state.selected.size) {
    state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
  } else {
    return openViewer(i);
  }
  state.lastIndex = i;
  $$(".tile").forEach((t) => t.classList.toggle("sel", state.selected.has(state.photos[+t.dataset.i].id)));
  updateSelbar();
}

function updateSelbar() {
  const n = state.selected.size;
  $("#selbar").hidden = n === 0 || state.view !== "grid";
  $("#selcount").textContent = n === 1 ? "1 Foto ausgewählt" : `${num(n)} Fotos ausgewählt`;
  const rejectedView = state.nav === "rejected";
  $('[data-act="reject"]').hidden = rejectedView;
  $('[data-act="unreject"]').hidden = !rejectedView;
}
function clearSelection() {
  state.selected.clear(); state.lastIndex = null;
  $$(".tile.sel").forEach((t) => t.classList.remove("sel"));
  updateSelbar();
}

$("#view").addEventListener("scroll", () => {
  const v = $("#view");
  if (state.view === "grid" && v.scrollTop + v.clientHeight > v.scrollHeight - 800 && state.photos.length < state.total) loadPhotos(false);
});

// ---------------- viewer ----------------

let viewerIndex = 0;
async function openViewer(i) {
  viewerIndex = i;
  const d = await api(`/api/photos/${state.photos[i].id}`);
  const unsure = UNSURE.includes(d.date_source) || !d.date_taken;
  const unnamed = d.faces.filter((f) => !f.name).length;
  const m = $("#modal");
  m.hidden = false;
  m.innerHTML = `
    <div class="viewer">
      <div class="imgwrap"><img id="big" src="/original/${d.id}" alt="">
        ${d.faces.map((f) => `<div class="fbox ${f.name ? "" : "unnamed"}" data-face="${f.id}" title="${f.name ? esc(f.name) : "Wer ist das? Klicken zum Benennen"}" style="left:${f.x * 100}%;top:${f.y * 100}%;width:${f.w * 100}%;height:${f.h * 100}%"><span>${esc(f.name || "Wer ist das?")}</span></div>`).join("")}
      </div>
      ${i > 0 ? `<button class="nav prev" title="Vorheriges Foto">‹</button>` : ""}
      ${i < state.photos.length - 1 ? `<button class="nav next" title="Nächstes Foto">›</button>` : ""}
      <button class="close" title="Schließen">✕ Schließen</button>
    </div>
    <aside>
      <div class="datebig">${esc(fmtDate(d.date_taken, d.date_precision))}</div>
      <div class="${unsure ? "warnline" : "muted"}">${esc(SOURCE_TEXT[d.date_source] || "")}${d.date_precision === "range" && d.date_to ? ` (bis ${d.date_to.slice(0, 4)})` : ""}</div>
      <button id="v-date" class="${unsure ? "" : "ghost"} small">Datum ändern</button>

      <h3>Wer ist zu sehen?</h3>
      <div>${d.faces.length ? d.faces.map((f) => f.name ? `<a class="pchip" data-person="${f.person_id}">${esc(f.name)}</a>` : `<a class="pchip unnamed" data-face="${f.id}">Wer ist das?</a>`).join(" ") : `<span class="muted">Keine Gesichter gefunden</span>`}</div>
      ${unnamed ? `<p class="muted small">Klicke auf „Wer ist das?“ oder auf den gelben Rahmen im Foto, um einen Namen einzutragen.</p>` : ""}

      <h3>Beschreibung</h3>
      <textarea id="v-desc" placeholder="Was ist auf dem Foto zu sehen? (wird automatisch gespeichert)">${esc(d.description)}</textarea>
      ${d.is_scan || d.back_note ? `<h3>Text auf der Rückseite</h3>
      <textarea id="v-back" placeholder="z. B. „Oma und Opa, Sommer 1972“">${esc(d.back_note)}</textarea>` : ""}

      <h3>Schlagwörter</h3>
      <div>${d.keywords.map((k) => `<span class="chip">${esc(k)}<b data-kw="${esc(k)}" title="Entfernen">×</b></span>`).join(" ")}</div>
      <input id="v-kw" placeholder="Neues Schlagwort eintippen und Enter drücken" style="width:100%;margin-top:6px">

      <h3>Ort</h3>
      <div>${d.place_city ? esc(`${d.place_city}, ${d.place_country}`) : `<span class="muted">unbekannt</span>`}</div>

      <div class="btnrow">
        <button id="v-similar" class="ghost">Ähnliche Fotos</button>
        <button id="v-reveal" class="ghost">Im Ordner zeigen</button>
        <button id="v-reject" class="${d.rejected ? "" : "danger"}">${d.rejected ? "Zurückholen" : "Aussortieren"}</button>
      </div>

      <details id="v-more"><summary>Mehr Details</summary>
        <div class="kv">
          <div>Dateiname</div><div>${esc(d.filename)}</div>
          <div>Speicherort</div><div style="word-break:break-all">${esc(d.path)}</div>
          <div>Größe</div><div>${d.width || "?"} × ${d.height || "?"} Pixel, ${fmtSize(d.size)}</div>
          <div>Kamera</div><div>${esc([d.camera_make, d.camera_model].filter(Boolean).join(" ") || "–")}</div>
          <div>Datum der Kamera</div><div>${esc(d.exif_date ? fmtDate(d.exif_date) : "–")}</div>
          <div>Datum der Datei</div><div>${esc(fmtDate(d.file_date))}</div>
        </div>
        <label class="check-label"><input type="checkbox" id="v-scan" ${d.is_scan ? "checked" : ""}> Das ist ein eingescanntes Papierfoto</label>
        ${d.history.length ? `<h3>Frühere Datumsänderungen</h3><div class="hist">${d.history.map((h) => `<div>${esc(h.edited_at.slice(0, 10).split("-").reverse().join("."))}: ${esc(fmtDate(h.old_date, h.old_precision))} → ${esc(fmtDate(h.new_date, h.new_precision))}${h.reason ? ` (${esc(h.reason)})` : ""} <a data-revert="${h.id}">rückgängig machen</a></div>`).join("")}</div>` : ""}
      </details>
      <p class="muted small">Das Originalfoto wird nie verändert.</p>
    </aside>`;

  const save = async (patch) => { await api(`/api/photos/${d.id}`, { method: "PATCH", body: patch }); toast("Gespeichert"); };
  $(".close", m).onclick = closeViewer;
  $(".prev", m) && ($(".prev", m).onclick = () => openViewer(i - 1));
  $(".next", m) && ($(".next", m).onclick = () => openViewer(i + 1));
  $("#v-desc").onchange = (e) => save({ description: e.target.value });
  $("#v-back") && ($("#v-back").onchange = (e) => save({ back_note: e.target.value }));
  $("#v-scan").onchange = async (e) => { await save({ is_scan: e.target.checked }); openViewer(i); };
  $("#v-date").onclick = () => dateDialog([d.id], d, () => { refreshCounts(); openViewer(i); });
  $("#v-reject").onclick = async () => {
    await save({ rejected: !d.rejected });
    toast(d.rejected ? "Foto zurückgeholt" : "Foto aussortiert – es ist nicht gelöscht");
    openViewer(i);
  };
  $("#v-reveal").onclick = () => post(`/api/photos/${d.id}/reveal`);
  $("#v-similar").onclick = () => { closeViewer(); go("all", { similar_to: d.id, label: "Ähnliche Fotos" }); };
  $("#v-kw").onkeydown = async (e) => {
    if (e.key !== "Enter" || !e.target.value.trim()) return;
    await post("/api/photos/keywords", { ids: [d.id], add: [e.target.value.trim()] });
    openViewer(i);
  };
  $$("[data-kw]", m).forEach((b) => b.onclick = async () => { await post("/api/photos/keywords", { ids: [d.id], remove: [b.dataset.kw] }); openViewer(i); });
  $$("[data-revert]", m).forEach((a) => a.onclick = async () => { await post(`/api/date-edits/${a.dataset.revert}/revert`); toast("Rückgängig gemacht"); openViewer(i); });
  $$("[data-person]", m).forEach((a) => a.onclick = () => { closeViewer(); openPerson(+a.dataset.person); });
  $$("[data-face]", m).forEach((b) => b.onclick = () => nameFaceDialog(+b.dataset.face, () => openViewer(i)));
}

function closeViewer() {
  $("#modal").hidden = true; $("#modal").innerHTML = "";
  if (state.view === "grid") loadPhotos(true);
}

document.addEventListener("keydown", (e) => {
  if ($("#modal").hidden || $(".dialogwrap") || ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
  if (e.key === "Escape") closeViewer();
  if (!$("#big")) return;
  if (e.key === "ArrowLeft" && viewerIndex > 0) openViewer(viewerIndex - 1);
  if (e.key === "ArrowRight" && viewerIndex < state.photos.length - 1) openViewer(viewerIndex + 1);
});

// ---------------- dialogs ----------------

function dialog(html, onOk, okLabel = "Speichern") {
  const wrap = document.createElement("div");
  wrap.className = "dialogwrap";
  wrap.innerHTML = `<div class="dialog">${html}<div class="btns"><button class="ghost" data-x>Abbrechen</button><button data-ok>${okLabel}</button></div></div>`;
  document.body.appendChild(wrap);
  const close = () => wrap.remove();
  $("[data-x]", wrap).onclick = close;
  $("[data-ok]", wrap).onclick = async () => { if ((await onOk(wrap)) !== false) close(); };
  const first = $("input:not([type=checkbox]), select", wrap);
  first && first.focus();
  wrap.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.tagName === "INPUT") $("[data-ok]", wrap).click();
    if (e.key === "Escape") close();
  });
  return wrap;
}

function dateDialog(ids, current, done) {
  const cur = current?.date_taken && !UNSURE.includes(current.date_source) ? current.date_taken : "";
  const prec = current?.date_precision || "exact";
  const y = cur.slice(0, 4), mo = prec !== "year" && cur ? +cur.slice(5, 7) : "", d = ["exact", "day"].includes(prec) && cur ? +cur.slice(8, 10) : "";
  const t = prec === "exact" && cur && cur.slice(11, 16) !== "00:00" ? cur.slice(11, 16) : "";
  const w = dialog(`
    <h2>Wann wurde ${ids.length > 1 ? `das (${ids.length} Fotos)` : "das Foto"} aufgenommen?</h2>
    <p class="muted">Fülle nur aus, was du weißt. Das Jahr reicht schon.</p>
    <div id="d-exact">
      <div class="row3">
        <div><label>Jahr</label><input id="d-y" type="number" min="1850" max="2100" placeholder="z. B. 1995" value="${y}"></div>
        <div><label>Monat</label><select id="d-m"><option value="">weiß nicht</option>${MONTHS.map((n, k) => `<option value="${k + 1}" ${mo === k + 1 ? "selected" : ""}>${n}</option>`).join("")}</select></div>
        <div><label>Tag</label><select id="d-d"><option value="">weiß nicht</option>${Array.from({ length: 31 }, (_, k) => `<option ${d === k + 1 ? "selected" : ""}>${k + 1}</option>`).join("")}</select></div>
      </div>
      <label>Uhrzeit (wenn bekannt)</label><input id="d-t" type="time" value="${t}">
    </div>
    <label class="check-label"><input type="checkbox" id="d-range"> Ich weiß nur einen ungefähren Zeitraum</label>
    <div id="d-rangebox" hidden class="row3">
      <div><label>Von Jahr</label><input id="d-from" type="number" placeholder="1994"></div>
      <div><label>Bis Jahr</label><input id="d-to" type="number" placeholder="1997"></div>
    </div>
    <label>Notiz (freiwillig)</label><input id="d-reason" placeholder="z. B. „steht auf der Rückseite“">`, async (w) => {
    const v = (s) => $(s, w).value.trim();
    const pad = (n) => String(n).padStart(2, "0");
    let body;
    if ($("#d-range", w).checked) {
      if (!/^\d{4}$/.test(v("#d-from")) || !/^\d{4}$/.test(v("#d-to"))) { toast("Bitte beide Jahre eintragen.", true); return false; }
      body = { date: v("#d-from"), precision: "range", date_to: `${v("#d-to")}-12-31` };
    } else {
      if (!/^\d{4}$/.test(v("#d-y"))) { toast("Bitte mindestens das Jahr eintragen (4 Ziffern).", true); return false; }
      const [Y, M, D, T] = [v("#d-y"), v("#d-m"), v("#d-d"), v("#d-t")];
      if (D && !M) { toast("Bitte auch den Monat auswählen.", true); return false; }
      if (!M) body = { date: Y, precision: "year" };
      else if (!D) body = { date: `${Y}-${pad(M)}`, precision: "month" };
      else if (!T) body = { date: `${Y}-${pad(M)}-${pad(D)}`, precision: "day" };
      else body = { date: `${Y}-${pad(M)}-${pad(D)} ${T}`, precision: "exact" };
    }
    try { await post("/api/photos/date", { ids, ...body, reason: v("#d-reason") }); } catch { return false; }
    toast("Datum gespeichert"); done?.();
  });
  $("#d-range", w).onchange = (e) => { $("#d-rangebox", w).hidden = !e.target.checked; $("#d-exact", w).hidden = e.target.checked; };
}

function shiftDialog(ids, done) {
  dialog(`<h2>Uhrzeit korrigieren (${ids.length} Fotos)</h2>
    <p class="muted">Praktisch, wenn die Kamera-Uhr falsch eingestellt war – z. B. im Urlaub in einer anderen Zeitzone.</p>
    <div class="row3">
      <div><label>Tage</label><input id="s-d" type="number" value="0"></div>
      <div><label>Stunden</label><input id="s-h" type="number" value="0"></div>
      <div><label>Minuten</label><input id="s-m" type="number" value="0"></div>
    </div>
    <p class="muted small">Positive Zahl = später, negative Zahl (z. B. −2) = früher.</p>`, async (w) => {
    const sec = (+$("#s-d", w).value * 86400) + (+$("#s-h", w).value * 3600) + (+$("#s-m", w).value * 60);
    if (!sec) { toast("Bitte eine Verschiebung eintragen.", true); return false; }
    await post("/api/photos/shift", { ids, seconds: sec, reason: "Uhrzeit korrigiert" });
    toast("Uhrzeit korrigiert"); done?.();
  });
}

async function nameFaceDialog(faceId, done) {
  const persons = await api("/api/persons?include_unnamed=false");
  const w = dialog(`<h2>Wer ist das?</h2>
    <img src="/face/${faceId}" class="facebig" alt="">
    <label>Name</label><input id="n-name" list="n-list" placeholder="Namen eintippen">
    <datalist id="n-list">${persons.map((p) => `<option value="${esc(p.name)}">`).join("")}</datalist>
    <p class="muted small">Die App merkt sich das Gesicht und erkennt die Person auf anderen Fotos.</p>
    <a id="n-ignore" class="small">Das ist kein Gesicht / nicht wichtig</a>`, async (w) => {
    const name = $("#n-name", w).value.trim();
    if (!name) { toast("Bitte einen Namen eintippen.", true); return false; }
    await post("/api/faces/assign", { face_ids: [faceId], name });
    toast(`Gespeichert: ${name}`); done?.();
  });
  $("#n-ignore", w).onclick = async () => { await post("/api/faces/ignore", { face_ids: [faceId] }); w.remove(); done?.(); };
}

async function albumDialog(ids) {
  const albums = await api("/api/albums");
  const w = dialog(`<h2>Zu Album hinzufügen</h2>
    ${albums.length ? `<label>Album</label><select id="a-sel">${albums.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("")}<option value="">+ Neues Album …</option></select>` : ""}
    <div id="a-newbox" ${albums.length ? "hidden" : ""}><label>Name des neuen Albums</label><input id="a-name" placeholder="z. B. Hochzeit 2012"></div>`, async (w) => {
    let id = $("#a-sel", w)?.value;
    if (!id) {
      const name = $("#a-name", w).value.trim();
      if (!name) { toast("Bitte einen Namen für das Album eintippen.", true); return false; }
      id = (await post("/api/albums", { name })).id;
    }
    await post(`/api/albums/${id}/photos`, { ids });
    toast("Zum Album hinzugefügt"); clearSelection();
  }, "Hinzufügen");
  $("#a-sel", w) && ($("#a-sel", w).onchange = (e) => ($("#a-newbox", w).hidden = !!e.target.value));
}

function keywordDialog(ids) {
  dialog(`<h2>Schlagwort hinzufügen (${ids.length} Fotos)</h2>
    <label>Schlagwort</label><input id="k-in" placeholder="z. B. Weihnachten">
    <p class="muted small">Mehrere Schlagwörter mit Komma trennen. Du findest die Fotos später über die Suche.</p>`, async (w) => {
    const words = $("#k-in", w).value.split(",").map((s) => s.trim()).filter(Boolean);
    if (!words.length) return false;
    await post("/api/photos/keywords", { ids, add: words });
    toast("Schlagwort gespeichert"); clearSelection();
  });
}

$("#selbar").addEventListener("click", async (e) => {
  const act = e.target.dataset.act;
  if (!act) return;
  const ids = [...state.selected];
  const refresh = () => { clearSelection(); loadPhotos(true); refreshCounts(); };
  if (act === "clear") return clearSelection();
  if (act === "date") return dateDialog(ids, null, refresh);
  if (act === "shift") return shiftDialog(ids, refresh);
  if (act === "keyword") return keywordDialog(ids);
  if (act === "album") return albumDialog(ids);
  const value = act === "reject";
  await post("/api/photos/flag", { ids, field: "rejected", value });
  toast(value ? `${ids.length} Foto(s) aussortiert – nichts wurde gelöscht` : `${ids.length} Foto(s) zurückgeholt`);
  refresh();
});

// ---------------- people ----------------

async function renderPeople() {
  const [persons, single] = await Promise.all([api("/api/persons"), api("/api/faces/unassigned?limit=200")]);
  const named = persons.filter((p) => p.name), unnamed = persons.filter((p) => !p.name);
  const years = (p) => p.first_date && p.first_date.slice(0, 4) !== p.last_date.slice(0, 4) ? ` · ${p.first_date.slice(0, 4)}–${p.last_date.slice(0, 4)}` : "";
  $("#view").innerHTML = `
    <div class="pagehead"><h1>Personen</h1></div>
    ${!persons.length && !single.length ? `<div class="empty">Noch keine Gesichter gefunden. Die App sucht automatisch danach, während sie deine Fotos vorbereitet.</div>` : ""}
    ${named.length ? `<div class="cards">${named.map((p) => `<div class="card" data-p="${p.id}"><img loading="lazy" src="/face/${p.cover_face}" alt=""><div class="meta">
      <div class="t">${esc(p.name)}</div><div class="s">${num(p.n)} Fotos${years(p)}</div></div></div>`).join("")}</div>` : ""}
    ${unnamed.length ? `<div class="group-head">Wer ist das?</div>
      <p class="hint">Die App hat diese Personen auf mehreren Fotos gefunden. Tippe einen Namen ein und drücke Enter. Gibst du einen Namen ein, der schon existiert, werden beide zusammengelegt.</p>
      <div class="cards">${unnamed.map((p) => `<div class="card" data-p="${p.id}"><img loading="lazy" src="/face/${p.cover_face}" alt="" title="Alle Gesichter dieser Gruppe ansehen"><div class="meta">
        <input class="namein" data-p="${p.id}" list="pl" placeholder="Name eintippen"><div class="s">${num(p.n)} Fotos</div></div></div>`).join("")}</div>
      <datalist id="pl">${named.map((p) => `<option value="${esc(p.name)}">`).join("")}</datalist>` : ""}
    ${single.length ? `<details class="single"><summary>Weitere einzelne Gesichter (${single.length})</summary>
      <div class="facegrid">${single.map((f) => `<div class="face" data-f="${f.id}" title="Wer ist das?"><img loading="lazy" src="/face/${f.id}" alt=""></div>`).join("")}</div></details>` : ""}`;
  $$(".card[data-p]").forEach((c) => c.onclick = (e) => { if (!e.target.classList.contains("namein")) openPerson(+c.dataset.p); });
  $$(".namein").forEach((inp) => inp.onkeydown = async (e) => {
    if (e.key !== "Enter" || !inp.value.trim()) return;
    const r = await api(`/api/persons/${inp.dataset.p}`, { method: "PATCH", body: { name: inp.value.trim() } });
    toast(r.merged ? `Zu „${inp.value.trim()}“ hinzugefügt` : `Gespeichert: ${inp.value.trim()}`);
    renderPeople(); loadFilterOptions();
  });
  $$(".face[data-f]").forEach((f) => f.onclick = () => nameFaceDialog(+f.dataset.f, renderPeople));
}

async function openPerson(id) {
  state.view = "person";
  $("#searchbar").hidden = true; $("#filters").hidden = true; $("#chips").innerHTML = ""; $("#selbar").hidden = true;
  const [persons, faces, sugg] = await Promise.all([api("/api/persons"), api(`/api/persons/${id}/faces`), api(`/api/persons/${id}/suggestions`)]);
  const p = persons.find((x) => x.id === id);
  if (!p) return go("people");
  const who = p.name || "diese Person";
  $("#view").innerHTML = `
    <a id="back" class="backlink">← Zurück zu Personen</a>
    <div class="pagehead">
      <input id="pname" value="${esc(p.name || "")}" placeholder="Name eintippen" class="namebig">
      <button id="psave">Namen speichern</button>
      <button id="pphotos" class="ghost">Alle ${num(p.n)} Fotos ansehen</button>
    </div>
    ${sugg.length ? `<div class="group-head">Ist das auch ${esc(who)}?</div>
      <p class="hint">Diese Gesichter sehen ähnlich aus. Klicke „Ja“, wenn es dieselbe Person ist.</p>
      <div class="facegrid">${sugg.map((s) => `<div class="face sugg" data-f="${s.face_id}"><img loading="lazy" src="/face/${s.face_id}" alt="">
        <div class="acts always"><button data-yes>Ja</button><button class="ghost" data-no>Nein</button></div></div>`).join("")}</div>` : ""}
    <div class="group-head">Gesichter von ${esc(who)}</div>
    <p class="hint">Ist hier jemand falsch? Fahre mit der Maus über das Gesicht und klicke auf „Falsch“.</p>
    <div class="facegrid">${faces.map((f) => `<div class="face" data-f="${f.id}" title="${esc(fmtDate(f.date_taken))}"><img loading="lazy" src="/face/${f.id}" alt="">
      ${f.date_taken ? `<span class="sim">${f.date_taken.slice(0, 4)}</span>` : ""}<div class="acts"><button class="danger" data-wrong>Falsch</button></div></div>`).join("")}</div>`;
  $("#back").onclick = () => go("people");
  const saveName = async () => {
    const name = $("#pname").value.trim();
    if (!name) return;
    const r = await api(`/api/persons/${id}`, { method: "PATCH", body: { name } });
    toast(r.merged ? `Mit „${name}“ zusammengelegt` : "Name gespeichert");
    loadFilterOptions(); openPerson(r.id);
  };
  $("#psave").onclick = saveName;
  $("#pname").onkeydown = (e) => e.key === "Enter" && saveName();
  $("#pphotos").onclick = () => go("all", { persons: String(id), label: `Fotos von ${p.name || "unbekannter Person"}` });
  $$(".face").forEach((f) => {
    const fid = +f.dataset.f;
    $("[data-wrong]", f) && ($("[data-wrong]", f).onclick = async () => { await post("/api/faces/assign", { face_ids: [fid], person_id: null }); f.remove(); toast("Entfernt"); });
    $("[data-yes]", f) && ($("[data-yes]", f).onclick = async () => { await post("/api/faces/assign", { face_ids: [fid], person_id: id }); f.remove(); });
    $("[data-no]", f) && ($("[data-no]", f).onclick = () => f.remove());
  });
}

// ---------------- events, places, albums ----------------

async function renderEvents() {
  const events = await api("/api/events");
  $("#view").innerHTML = `<div class="pagehead"><h1>Ereignisse &amp; Reisen</h1></div>
    <p class="hint">Automatisch zusammengestellt: Fotos, die kurz hintereinander oder auf Reisen aufgenommen wurden.</p>
    ${events.length ? `<div class="cards">${events.map((e, i) => `<div class="card wide" data-e="${i}"><img loading="lazy" src="/thumb/${e.cover_id}" alt=""><div class="meta">
      <div class="t">${e.kind === "trip" ? "Reise: " : ""}${esc(e.place || "Ereignis")}</div>
      <div class="s">${esc(fmtDate(e.start, "day"))}${e.start.slice(0, 10) !== e.end.slice(0, 10) ? " – " + esc(fmtDate(e.end, "day")) : ""} · ${num(e.count)} Fotos</div></div></div>`).join("")}</div>`
      : `<div class="empty">Noch keine Ereignisse erkannt.</div>`}`;
  $$(".card[data-e]").forEach((c) => c.onclick = () => {
    const e = events[+c.dataset.e];
    go("all", { ids: e.ids.join(","), label: `${e.kind === "trip" ? "Reise" : "Ereignis"}: ${e.place || ""}, ${fmtDate(e.start, "day")}` });
  });
}

async function renderPlaces() {
  const rows = await api("/api/places");
  const byCountry = {};
  rows.forEach((r) => (byCountry[r.country] ||= []).push(r));
  $("#view").innerHTML = `<div class="pagehead"><h1>Orte</h1></div>
    <p class="hint">Aus den Standortdaten der Fotos (viele Handyfotos haben welche).</p>
    <div class="places-list">${Object.entries(byCountry).map(([c, cities]) => `<div class="country"><a data-c="${esc(c)}">${esc(c)}</a> <span class="muted">${num(cities.reduce((s, x) => s + x.n, 0))} Fotos</span>
      <div class="cities">${cities.map((x) => `<a data-c="${esc(c)}" data-city="${esc(x.city)}">${esc(x.city)} <span class="muted">${num(x.n)}</span></a>`).join("")}</div></div>`).join("") || `<div class="empty">Keine Fotos mit Standortdaten.</div>`}</div>`;
  $$("[data-c]").forEach((a) => a.onclick = () => go("all", { country: a.dataset.c, city: a.dataset.city || "", label: a.dataset.city ? `${a.dataset.city}, ${a.dataset.c}` : a.dataset.c }));
}

async function renderAlbums() {
  const albums = await api("/api/albums");
  $("#view").innerHTML = `<div class="pagehead"><h1>Alben</h1><button id="al-new">Neues Album</button></div>
    <p class="hint">So füllst du ein Album: Unter „Alle Fotos“ Fotos auswählen (Kreis oben links) und auf „Zu Album hinzufügen“ klicken.</p>
    ${albums.length ? `<div class="cards">${albums.map((a) => `<div class="card" data-a="${a.id}">${a.cover_id ? `<img loading="lazy" src="/thumb/${a.cover_id}" alt="">` : `<div class="noimg"></div>`}<div class="meta">
      <div class="t">${esc(a.name)}</div><div class="s">${num(a.n)} Fotos · <a data-del="${a.id}">Album löschen</a></div></div></div>`).join("")}</div>` : `<div class="empty">Noch keine Alben.</div>`}`;
  $("#al-new").onclick = () => dialog(`<h2>Neues Album</h2><label>Name</label><input id="al-name" placeholder="z. B. Urlaub Italien 2005">`, async (w) => {
    const name = $("#al-name", w).value.trim();
    if (!name) return false;
    await post("/api/albums", { name }); renderAlbums();
  }, "Erstellen");
  $$(".card[data-a]").forEach((c) => c.onclick = (e) => {
    if (e.target.dataset.del) return;
    const a = albums.find((x) => x.id === +c.dataset.a);
    go("all", { album_id: a.id, label: "Album: " + a.name });
  });
  $$("[data-del]").forEach((b) => b.onclick = () => dialog(`<h2>Album löschen?</h2><p>Nur das Album wird gelöscht. Die Fotos selbst bleiben erhalten.</p>`, async () => {
    await api(`/api/albums/${b.dataset.del}`, { method: "DELETE" }); renderAlbums();
  }, "Album löschen"));
}

// ---------------- duplicates ----------------

async function renderDuplicates(offset = 0) {
  const data = await api(`/api/duplicates?offset=${offset}&limit=20`);
  $("#view").innerHTML = `<div class="pagehead"><h1>Doppelte Fotos</h1><span class="muted">${num(data.total)} Gruppen</span></div>
    <p class="hint">Diese Fotos sind gleich oder fast gleich. Klicke beim Foto, das du behalten möchtest, auf „Dieses behalten“. Die anderen werden aussortiert – gelöscht wird nichts.</p>
    ${data.groups.map((g) => `<div class="dupgroup">
      <div class="row">${g.photos.map((p) => `<div class="dupitem ${p.id === g.best_id ? "best" : ""}">
        <img loading="lazy" src="/thumb/${p.id}" alt="">
        ${p.id === g.best_id ? `<div class="rec">Empfohlen – beste Qualität</div>` : `<div class="rec muted">&nbsp;</div>`}
        <div class="small muted">${p.width} × ${p.height} Pixel · ${fmtSize(p.size)}</div>
        <button data-keep="${g.group_id}:${p.id}" ${p.id === g.best_id ? "" : 'class="ghost"'}>Dieses behalten</button>
      </div>`).join("")}</div></div>`).join("") || `<div class="empty">Keine doppelten Fotos – alles aufgeräumt!</div>`}
    <div class="btnrow">${offset > 0 ? `<button class="ghost" id="dprev">Zurück</button>` : ""}${offset + 20 < data.total ? `<button class="ghost" id="dnext">Weitere Gruppen</button>` : ""}</div>`;
  $("#dprev") && ($("#dprev").onclick = () => renderDuplicates(offset - 20));
  $("#dnext") && ($("#dnext").onclick = () => renderDuplicates(offset + 20));
  $$("[data-keep]").forEach((b) => b.onclick = async () => {
    const [g, p] = b.dataset.keep.split(":").map(Number);
    const r = await post(`/api/duplicates/${g}/keep/${p}`);
    toast(`Erledigt – ${r.rejected} Foto(s) aussortiert, nichts gelöscht`);
    b.closest(".dupgroup").remove();
    refreshCounts();
  });
}

// ---------------- settings ----------------

async function renderSettings() {
  const [s, stats] = await Promise.all([api("/api/settings"), api("/api/stats")]);
  const backup = stats.last_backup ? `${stats.last_backup.slice(6, 8)}.${stats.last_backup.slice(4, 6)}.${stats.last_backup.slice(0, 4)} um ${stats.last_backup.slice(9, 11)}:${stats.last_backup.slice(11, 13)} Uhr` : "noch keine";
  $("#view").innerHTML = `
    <div class="pagehead"><h1>Einstellungen</h1></div>
    <div class="panel"><h2>Deine Fotoordner</h2>
      <p class="muted">Die App zeigt alle Fotos aus diesen Ordnern (auch aus Unterordnern). Die Fotos bleiben, wo sie sind, und werden nicht verändert.</p>
      <div id="rootlist">${s.roots.map((r) => `<div class="rootrow"><span>${r.available ? "✓" : "⚠"}</span><span class="path">${esc(r.path)}</span>
        ${r.available ? "" : `<span class="warnline small">gerade nicht erreichbar</span>`}<a data-rm="${esc(r.path)}">entfernen</a></div>`).join("") || `<p class="muted">Noch kein Ordner ausgewählt.</p>`}</div>
      <div class="btnrow"><button id="addroot">Ordner hinzufügen</button><button id="refresh" class="ghost">Nach neuen Fotos suchen</button></div>
      <p class="muted small">Neue Fotos werden bei jedem Start automatisch gefunden.</p></div>
    <div class="panel"><h2>Sicherung</h2>
      <p class="muted">Die App sichert automatisch alles, was du eingetragen hast (Namen, Daten, Alben, Beschreibungen). Letzte Sicherung: <b>${backup}</b>.</p>
      <p class="muted small">Tipp: Sichere deinen Fotoordner zusätzlich regelmäßig auf eine externe Festplatte.</p>
      <button id="backup" class="ghost">Jetzt sichern</button></div>
    <div class="panel"><h2>Version</h2>
      <p class="muted">Du nutzt Version <b>${esc(s.version)}</b>. Die App schaut bei jedem Start automatisch nach Updates.</p>
      <button id="u-check" class="ghost">Jetzt nach Updates suchen</button></div>
    <div class="panel"><h2>Übersicht</h2><div class="stats">
      <div class="stat"><b>${num(stats.photos)}</b>Fotos</div>
      <div class="stat"><b>${num(stats.persons)}</b>Personen mit Namen</div>
      <div class="stat"><b>${num(stats.no_date)}</b>ohne sicheres Datum</div>
      <div class="stat"><b>${num(stats.open_dup_groups)}</b>Gruppen doppelter Fotos</div>
      <div class="stat"><b>${num(stats.scans)}</b>eingescannte Fotos</div>
      <div class="stat"><b>${num(stats.rejected)}</b>aussortiert</div>
    </div></div>
    <details class="panel"><summary>Erweitert</summary>
      <p class="muted small">Normalerweise nicht nötig – die App erledigt das automatisch.</p>
      <div class="btnrow">
        <button data-job="faces" class="ghost">Gesichter erneut suchen</button>
        <button data-job="recluster" class="ghost">Gesichter neu gruppieren</button>
        <button data-job="clip" class="ghost">Bildinhalte erneut erkennen</button>
        <button data-job="dupes" class="ghost">Doppelte Fotos erneut suchen</button>
      </div>
      <div id="joblist"></div>
      <p class="muted small">Daten der App: ${esc(s.data_dir)}${stats.corrupt ? ` · ${num(stats.corrupt)} Dateien konnten nicht gelesen werden` : ""}</p>
    </details>`;
  $("#addroot").onclick = pickFolder(renderSettings);
  $("#refresh").onclick = async () => { await post("/api/refresh"); toast("Suche nach neuen Fotos gestartet"); pollJobs(); };
  $("#backup").onclick = async () => { await post("/api/backup"); toast("Gesichert"); renderSettings(); };
  $("#u-check").onclick = async () => {
    updateDismissed = false;
    const u = await post("/api/update/check");
    const msg = { none: "Du hast schon die neueste Version.", offline: "Keine Verbindung zum Internet – bitte später nochmal versuchen.",
      dev: "Entwicklerversion – Updates sind hier ausgeschaltet.", available: "Eine neue Version ist da!" }[u.status];
    if (msg) toast(msg);
    pollUpdate();
  };
  $$("[data-rm]").forEach((a) => a.onclick = () => dialog(`<h2>Ordner entfernen?</h2>
    <p>Die Fotos aus <b>${esc(a.dataset.rm)}</b> werden in der App nicht mehr angezeigt. Die Dateien selbst bleiben auf dem Computer erhalten.</p>`, async () => {
    await post("/api/settings/roots/remove", { path: a.dataset.rm }); toast("Ordner entfernt"); renderSettings(); refreshCounts();
  }, "Entfernen"));
  $$("[data-job]").forEach((b) => b.onclick = async () => { await post(`/api/jobs/${b.dataset.job}`); toast("Gestartet"); pollJobs(); });
  pollJobs();
}

function pickFolder(after) {
  return async () => {
    toast("Ein Fenster zur Ordnerauswahl öffnet sich …");
    const r = await post("/api/pick-folder");
    if (r.added) { toast("Ordner hinzugefügt"); await post("/api/refresh"); pollJobs(); }
    else if (r.already) toast("Dieser Ordner ist schon dabei.");
    after?.(r);
  };
}

// ---------------- welcome ----------------

async function renderWelcome() {
  const s = await api("/api/settings");
  $("#modal").hidden = false;
  $("#modal").innerHTML = `<div class="welcome">
    <img src="icon.png" alt="" class="welcome-icon">
    <h1>Willkommen in deiner Fotoverwaltung!</h1>
    <p>Hier findest du all deine Fotos an einem Ort – sortiert nach Datum, Personen und Orten.</p>
    <div class="step"><b>Wo sind deine Fotos gespeichert?</b>
      <p class="muted">Wähle den Ordner aus, in dem deine Fotos liegen – zum Beispiel „Bilder“ oder eine externe Festplatte. Unterordner werden automatisch mit eingelesen.</p>
      <div id="w-roots">${s.roots.map((r) => `<div class="rootrow"><span>✓</span><span class="path">${esc(r.path)}</span></div>`).join("")}</div>
      <button id="w-pick" class="big">${s.roots.length ? "Weiteren Ordner hinzufügen" : "Ordner mit Fotos auswählen"}</button>
    </div>
    ${s.roots.length ? `<button id="w-go" class="big primary">Fertig – los geht's!</button>` : ""}
    <p class="muted small">Deine Fotos bleiben genau dort, wo sie sind, und werden nicht verändert. Alles bleibt auf diesem Computer – nichts wird ins Internet hochgeladen.</p>
  </div>`;
  $("#w-pick").onclick = pickFolder(() => renderWelcome());
  $("#w-go") && ($("#w-go").onclick = () => { $("#modal").hidden = true; $("#modal").innerHTML = ""; start(); });
}

// ---------------- status, counts, filters ----------------

let jobTimer = null, wasRunning = false, pollCount = 0;
async function pollJobs() {
  clearTimeout(jobTimer);
  let jobs;
  try { jobs = await api("/api/jobs"); } catch { return; }
  const running = jobs.find((j) => ["running", "queued"].includes(j.state));
  const st = $("#status");
  if (running) {
    const pct = running.total ? Math.round(100 * running.done / running.total) : 0;
    st.hidden = false;
    st.innerHTML = `<div><b>Deine Fotos werden vorbereitet.</b> Du kannst die App währenddessen schon benutzen.
      <span class="muted">${esc(running.message || "Einen Moment …")}${running.total ? ` – ${num(running.done)} von ${num(running.total)}` : ""}</span></div>
      <div class="bar"><i style="width:${pct}%"></i></div>`;
    jobTimer = setTimeout(pollJobs, 1500);
  } else {
    st.hidden = true;
    if (wasRunning) {
      refreshCounts(); loadFilterOptions(); loadYears();
      if (state.view === "grid" && !state.filters.q) loadPhotos(true);
      toast("Fertig! Alle Fotos sind vorbereitet.");
    }
  }
  // During the first import, show photos as they arrive.
  if (running && ++pollCount % 8 === 0 && state.view === "grid" && state.photos.length < 300 && !state.filters.q && $("#modal").hidden) loadPhotos(true);
  wasRunning = !!running;
  const list = $("#joblist");
  const label = { queued: "wartet", running: "läuft", done: "fertig", failed: "Fehler", cancelled: "abgebrochen" };
  if (list) list.innerHTML = jobs.slice(0, 6).map((j) => `<div class="job ${j.state}"><span>${esc(j.name)}</span>
    <span class="muted">${label[j.state]}${j.message ? " · " + esc(j.message) : ""}</span></div>`).join("");
}

async function refreshCounts() {
  loadYears();
  const s = await api("/api/stats");
  $("#c-nodate").textContent = s.no_date ? num(s.no_date) : "";
  $("#c-dups").textContent = s.open_dup_groups ? num(s.open_dup_groups) : "";
  const missing = (await api("/api/settings")).roots.filter((r) => !r.available);
  const n = $("#notice");
  n.hidden = !missing.length;
  n.innerHTML = missing.map((r) => `Der Ordner <b>${esc(r.path)}</b> ist gerade nicht erreichbar. Ist die externe Festplatte angeschlossen?`).join("<br>");
}

async function loadFilterOptions() {
  const [persons, places] = await Promise.all([api("/api/persons?include_unnamed=false"), api("/api/places")]);
  const countries = [...new Set(places.map((p) => p.country))];
  $("#f-person").innerHTML = `<option value="">alle</option>` + persons.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
  $("#f-country").innerHTML = `<option value="">alle</option>` + countries.map((c) => `<option>${esc(c)}</option>`).join("");
  $("#f-color").innerHTML = `<option value="">alle</option>` + Object.entries(COLORS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
  syncFilterInputs();
}

function syncFilterInputs() {
  const f = state.filters;
  $("#q").value = f.q || "";
  $("#f-from").value = (f.date_from || "").slice(0, 10); $("#f-to").value = (f.date_to || "").slice(0, 10);
  $("#f-person").value = f.persons || ""; $("#f-country").value = f.country || ""; $("#f-color").value = f.color || "";
}

async function loadYears() {
  const tl = await api("/api/timeline");
  const years = {};
  tl.forEach((r) => (years[r.year] = (years[r.year] || 0) + r.n));
  const entries = Object.entries(years);
  $("#years").innerHTML = entries.length ? `<div class="nav-section">Jahre</div>` +
    entries.map(([y, n]) => `<a data-year="${y}" title="${num(n)} Fotos">${y}</a>`).join("") : "";
  $$("#years a").forEach((a) => a.onclick = () => {
    state.order = "asc"; $("#btn-order").textContent = "Älteste zuerst";
    go("all", { date_from: `${a.dataset.year}-01-01`, date_to: `${a.dataset.year}-12-31`, label: "Jahr " + a.dataset.year });
  });
}

function bindUi() {
  let t;
  $("#q").oninput = (e) => {
    clearTimeout(t);
    t = setTimeout(() => {
      const q = e.target.value.trim();
      if (state.nav !== "all" || state.filters.label) go("all");
      state.filters.q = q;
      $("#q").value = q;
      loadPhotos(true);
    }, 500);
  };
  const bind = (sel, key) => $(sel).onchange = (e) => { state.filters[key] = e.target.value; loadPhotos(true); };
  bind("#f-from", "date_from"); bind("#f-to", "date_to"); bind("#f-person", "persons"); bind("#f-country", "country"); bind("#f-color", "color");
  $("#btn-filters").onclick = () => { state.showFilters = !state.showFilters; $("#filters").hidden = !state.showFilters; };
  $("#f-reset").onclick = () => go("all");
  $("#btn-order").onclick = (e) => {
    state.order = state.order === "asc" ? "desc" : "asc";
    e.target.textContent = state.order === "asc" ? "Älteste zuerst" : "Neueste zuerst";
    loadPhotos(true);
  };
  $$("#sidebar a[data-nav]").forEach((a) => a.onclick = () => go(a.dataset.nav));
  // Heartbeat: tells the app the window is still open (the app quits a while after the window is closed).
  setInterval(() => fetch("/api/ping").catch(() => {}), 20000);
  fetch("/api/ping").catch(() => {});
}

// ---------------- updates ----------------

let updateDismissed = false, updateTimer = null;
async function pollUpdate() {
  clearTimeout(updateTimer);
  let u;
  try { u = await api("/api/update"); } catch { return; }
  const box = $("#update");
  box.className = "";
  if (u.status === "available" && !updateDismissed) {
    box.hidden = false;
    box.innerHTML = `<div><b>Eine neue Version der Fotoverwaltung ist da (${esc(u.latest)}).</b>
      ${u.notes ? `<div class="muted small notes">${esc(u.notes)}</div>` : ""}</div>
      <div class="btnrow"><button id="u-go">Jetzt aktualisieren</button><button id="u-later" class="ghost">Später</button></div>`;
    $("#u-go").onclick = async () => { await post("/api/update/install"); pollUpdate(); };
    $("#u-later").onclick = () => { updateDismissed = true; box.hidden = true; };
  } else if (["downloading", "installing"].includes(u.status)) {
    box.hidden = false;
    box.innerHTML = `<div><b>${esc(u.message)} …</b> <span class="muted">Bitte das Fenster nicht schließen.</span></div>
      <div class="bar"><i style="width:${u.status === "downloading" ? u.progress : 100}%"></i></div>`;
    updateTimer = setTimeout(pollUpdate, 1000);
  } else if (u.status === "ready") {
    restartAfterUpdate();
  } else if (u.status === "error") {
    box.hidden = false; box.className = "error";
    box.innerHTML = `<div>${esc(u.message)}</div><div class="btnrow"><button class="ghost" id="u-close">OK</button></div>`;
    $("#u-close").onclick = () => (box.hidden = true);
  } else {
    box.hidden = true;
    if (u.status === "checking") updateTimer = setTimeout(pollUpdate, 2000);
  }
  return u;
}

async function restartAfterUpdate() {
  $("#modal").hidden = false;
  $("#modal").innerHTML = `<div class="welcome"><img src="icon.png" alt="" class="welcome-icon">
    <h1>Fast geschafft!</h1><p>Die Fotoverwaltung startet mit der neuen Version neu. Das dauert nur einen Moment …</p></div>`;
  await fetch("/api/update/restart", { method: "POST" }).catch(() => {});
  let wentDown = false;
  for (let i = 0; i < 180; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    try {
      const r = await fetch("/api/ping", { cache: "no-store" });
      if (r.ok && wentDown) return location.reload();
    } catch { wentDown = true; }
  }
  location.reload();
}

function start() {
  refreshCounts(); loadFilterOptions(); loadYears(); pollJobs();
  setTimeout(pollUpdate, 4000);
  go("all");
}

bindUi();
api("/api/settings").then((s) => (s.roots.length ? start() : renderWelcome()));
