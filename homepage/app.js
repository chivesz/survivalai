"use strict";

const $ = (id) => document.getElementById(id);
const pct = (a, b) => (b ? Math.min(100, Math.max(0, (100 * a) / b)) : 0);
const gb = (mb) => (mb == null ? "-" : (mb / 1024).toFixed(1) + " GB");
const setBar = (id, p) => { $(id).style.width = p.toFixed(1) + "%"; };
const fmtNum = (n) => (n == null ? "-" : Number(n).toLocaleString());

function duration(sec) {
  if (sec == null || !isFinite(sec) || sec < 0) return "--";
  sec = Math.round(sec);
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m) return `${m}m`;
  return `${sec}s`;
}

function el(tag, attrs, ...children) {
  const e = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => e.setAttribute(k, v));
  children.forEach((c) => e.append(c));
  return e;
}

async function loadConfig() {
  const c = await (await fetch("/api/config")).json();
  document.title = c.title;
  $("title").textContent = c.title;
  const nav = $("buttons");
  nav.replaceChildren(...c.buttons.map((b) =>
    el("a", { href: b.url, target: "_blank", rel: "noopener" },
      el("b", {}, b.label), el("small", {}, b.description || ""))));
  if (c.https) {
    $("cert").hidden = false;
    // The certificate is served over plain HTTP on the IP address or name.
    $("cert-link").href = "http://" + location.hostname + c.cert_url;
  }
  if (!c.hardware || !c.hardware.gpu || c.hardware.gpu.vendor === "none") {
    $("card-gpu").hidden = true;
    $("card-vram").hidden = true;
  }
}

async function refresh() {
  let s;
  try {
    s = await (await fetch("/api/stats", { cache: "no-store" })).json();
  } catch (e) {
    $("foot-task").textContent = "Dashboard offline";
    return;
  }

  const g = s.gpu || {};
  if (g.vendor && g.vendor !== "none") {
    $("gpu-name").textContent = g.name || g.vendor;
    $("gpu-util").textContent = g.util == null ? "-" : g.util.toFixed(0) + "%";
    setBar("gpu-bar", g.util || 0);
    $("gpu-temp").textContent = g.temp_c == null ? "-" : g.temp_c.toFixed(0) + " °C";
    $("gpu-power").textContent = g.power_w == null ? "-" : g.power_w.toFixed(0) + " W";
    $("vram-text").textContent = `${gb(g.vram_used_mb)} of ${gb(g.vram_mb)}`;
    setBar("vram-bar", pct(g.vram_used_mb || 0, g.vram_mb || 0));
  }

  const c = s.cpu || {};
  $("cpu-name").textContent = c.name ? `${c.name} (${c.threads} threads)` : "-";
  $("cpu-pct").textContent = c.percent == null ? "-" : c.percent.toFixed(0) + "%";
  setBar("cpu-bar", c.percent || 0);
  $("cpu-load").textContent = (c.load || []).join("  ");

  const m = s.memory || {};
  $("mem-text").textContent = `${gb(m.used_mb)} of ${gb(m.total_mb)}`;
  setBar("mem-model", pct(m.model_mb || 0, m.total_mb || 0));
  setBar("mem-prog", pct(m.programs_mb || 0, m.total_mb || 0));
  $("mem-model-t").textContent = gb(m.model_mb);
  $("mem-prog-t").textContent = gb(m.programs_mb);

  const d = s.disk || {};
  $("disk-text").textContent = `${d.used_gb} of ${d.total_gb} GB`;
  setBar("disk-bar", pct(d.used_gb || 0, d.total_gb || 0));
  $("disk-free").textContent = `${d.free_gb} GB`;

  const db = s.database || {};
  const labels = { ready: "Ready", loading: "Loading", indexing: "Building search indexes", empty: "Empty",
    incomplete: "Ready (some files failed)", unsupported: "Unsupported vector store" };
  const st = $("db-state");
  st.textContent = (labels[db.state] || db.state || "-") + (db.stale ? " (stalled?)" : "");
  st.className = "state-" + db.state;
  const loading = db.state === "loading";
  $("db-progress").hidden = !loading;
  if (loading) {
    setBar("db-bar", db.percent || 0);
    $("db-pct").textContent = (db.percent || 0).toFixed(1) + "%";
    $("db-eta").textContent = duration(db.eta_sec) + " left";
    $("db-current").textContent = db.current || "-";
  }
  $("db-docs").textContent = db.documents == null ? "-"
    : loading ? `${fmtNum(db.documents)} of ${fmtNum(db.documents_total)}` : fmtNum(db.documents);
  $("db-chunks").textContent = fmtNum(db.chunks);
  const cols = db.collections || [];
  $("db-collections").replaceChildren(...(cols.length > 1 ? cols.map((c) =>
    el("div", { class: "row dim" }, el("span", {}, "\u2003" + c.name), el("span", {}, fmtNum(c.chunks)))) : []));
  $("db-size").textContent = db.size_mb == null ? "-" : gb(db.size_mb);
  $("db-store").textContent = db.store || "-";

  const mo = s.model || {};
  $("foot-model").textContent = mo.state === "stopped"
    ? (loading ? "Model: stopped while the database loads" : "Model: stopped")
    : "Model: " + (mo.loaded || "none loaded (loads on first question)");
  const t = s.tasks || {};
  $("foot-task").textContent = t.running ? "Running: " + t.running : "";
  $("foot-timers").textContent = (t.timers || []).map((x) => `${x.name} next ${x.next}`).join(" · ");
}

loadConfig().catch(() => {});
refresh();
setInterval(refresh, 3000);
