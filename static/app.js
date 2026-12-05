const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const fmt = n => (n === null || n === undefined || n === "") ? "—" : Number(n).toLocaleString("zh-CN");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hostOf = u => { try { return new URL(u).host; } catch { return u; } };
const ts = t => t ? new Date(t * 1000).toLocaleTimeString("zh-CN", { hour12: false }) : "—";
const dt = t => t ? new Date(t * 1000).toLocaleString("zh-CN", { hour12: false, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";

const STATUS_TEXT = { alive: "可用", empty: "空源", blocked: "被拦截", dead: "失效", invalid: "无效", unknown: "待验证" };
const PHASE_TEXT = { idle: "空闲", collect: "采集配置", discover: "GitHub 发现", normalize: "写入源库", probe: "可用性验证", live: "直播校验", done: "已完成", stopped: "已停止", error: "异常" };
const PHASE_ORDER = ["collect", "discover", "normalize", "probe", "live", "done"];

const state = {
  tab: "overview",
  running: false,
  phase: "idle",
  scanStart: null,
  site: { status: "all", q: "", sort: "score", page: 0, limit: 50, total: 0 },
  live: { page: 0, limit: 40, total: 0 },
  subUrl: "",
  overview: null,
};

/* ---------------- 基础 ---------------- */
function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), 1900);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("已复制到剪贴板");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
    toast("已复制到剪贴板");
  }
}

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (r.status === 401) {
    location.href = "/login";
    throw new Error("登录已过期");
  }
  if (!r.ok) {
    let msg = "";
    try { msg = (await r.json()).detail || ""; } catch { msg = (await r.text()).slice(0, 120); }
    throw new Error(msg || `请求失败 ${r.status}`);
  }
  return r.json();
}

/* ---------------- tabs ---------------- */
$("#tabs").addEventListener("click", e => {
  const btn = e.target.closest("button[data-tab]");
  if (!btn) return;
  const tab = btn.dataset.tab;
  state.tab = tab;
  $$("#tabs button").forEach(b => b.classList.toggle("active", b === btn));
  $$(".tab-panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + tab));
  if (tab === "sites") loadSites();
  if (tab === "lives") loadLives();
  if (tab === "scans") loadScans();
  if (tab === "export") { loadPreview(); loadSettings(); }
  if (tab === "config") loadConfig();
  if (tab === "seeds") loadSeeds();
});

/* ---------------- 总览 ---------------- */
function renderKpis(st, lives) {
  $("#kTotal").textContent = fmt(st.total);
  $("#kTotalSub").textContent = st.last_scan ? `上次巡检 ${dt(st.last_scan.started)}` : "等待首次扫描";
  $("#kAlive").textContent = fmt(st.alive);
  const rate = st.total ? (st.alive / st.total * 100).toFixed(1) : 0;
  $("#kAliveSub").textContent = `可用率 ${rate}% · 可搜索 ${st.searchable || 0}`;
  $("#kLatency").textContent = st.avg_latency ? st.avg_latency + "ms" : "—";
  $("#kChannels").textContent = fmt(lives?.channels || 0);
  $("#kLivesSub").textContent = `${lives?.alive || 0} / ${lives?.total || 0} 个清单可用`;
  $("#kLibrary").textContent = st.library ? (st.library > 9999 ? (st.library / 10000).toFixed(1) + "万" : fmt(st.library)) : "0";
}

function renderDonut(st) {
  const segs = [
    ["可用", st.alive, "#34d399"],
    ["空源", st.empty, "#fbbf24"],
    ["被拦截", st.blocked, "#a78bfa"],
    ["失效", st.dead, "#fb7185"],
    ["无效", st.invalid, "#64748b"],
    ["待验证", st.unknown, "#334155"],
  ];
  const total = segs.reduce((a, b) => a + b[1], 0) || 1;
  let acc = 0;
  const stops = segs.filter(s => s[1] > 0).map(([_, v, c]) => {
    const from = acc / total * 100, to = (acc + v) / total * 100;
    acc += v;
    return `${c} ${from}% ${to}%`;
  });
  $("#donut").style.background = stops.length ? `conic-gradient(${stops.join(",")})` : "conic-gradient(rgba(255,255,255,.08) 0 100%)";
  $("#donutPct").textContent = (st.total ? st.alive / st.total * 100 : 0).toFixed(0) + "%";
  $("#legend").innerHTML = segs.map(([n, v, c]) =>
    `<div class="legend-row"><i style="background:${c}"></i>${n}<b>${fmt(v)}</b></div>`).join("");
}

function renderRank(list) {
  const box = $("#rankList");
  if (!list.length) { box.innerHTML = `<div class="empty">暂无数据，等待扫描完成</div>`; return; }
  box.innerHTML = list.map((s, i) => `
    <div class="rank-item">
      <div class="rank-no">${i + 1}</div>
      <div>
        <div class="rank-name">${esc(s.name)}</div>
        <div class="rank-host">${esc(hostOf(s.api))}</div>
      </div>
      <div class="rank-bar"><span style="width:${Math.max(3, s.score)}%"></span></div>
      <div class="rank-meta">${fmt(s.total)} 部 · ${s.latency}ms</div>
      <div class="rank-score">${s.score}</div>
    </div>`).join("");
}

function renderScanState(s) {
  state.running = !!s.running;
  state.phase = s.phase || "idle";
  const pill = $("#statusPill");
  pill.className = "status " + (s.running ? "running" : (s.phase === "done" ? "done" : "idle"));
  $("#statusText").textContent = s.running
    ? `扫描中 · ${PHASE_TEXT[s.phase] || s.phase}`
    : (s.phase === "done" ? "巡检完成" : "空闲");
  $("#scanBtnText").textContent = s.running ? "停止扫描" : "开始扫描";
  $("#scanBtn").disabled = false;
  $("#scanPhase").textContent = PHASE_TEXT[s.phase] || s.phase || "空闲";
  $("#scanPhase").className = "badge" + (s.running ? " on" : "");
  const pct = s.total ? Math.min(100, s.done / s.total * 100) : (s.phase === "done" ? 100 : 0);
  $("#progressBar").style.width = pct + "%";
  $("#scanCount").textContent = `${fmt(s.done)} / ${fmt(s.total)}`;
  $("#scanAlive").textContent = `可用 ${fmt(s.alive)}`;
  $("#scanMsg").textContent = s.message || "等待开始";

  const idx = PHASE_ORDER.indexOf(s.phase === "normalize" ? "discover" : s.phase);
  $$("#steps .step").forEach((el, i) => {
    const p = el.dataset.phase;
    const pi = PHASE_ORDER.indexOf(p);
    el.classList.toggle("active", p === s.phase || (s.phase === "normalize" && p === "discover"));
    el.classList.toggle("done", s.phase === "done" ? true : (pi > -1 && idx > -1 && pi < idx));
  });
  if (s.running && !state.scanStart && s.started) state.scanStart = s.started;
  if (!s.running) state.scanStart = null;
}

function appendLog(item) {
  const box = $("#terminal");
  if (box.querySelector(".log-line.muted")) box.innerHTML = "";
  const cls = item.level === "ok" ? "ok" : item.level === "warn" ? "warn" : item.level === "error" ? "error" : "";
  const div = document.createElement("div");
  div.className = "log-line " + cls;
  div.innerHTML = `<span class="t">${ts(item.t)}</span>${esc(item.msg)}`;
  box.appendChild(div);
  while (box.children.length > 160) box.removeChild(box.firstChild);
  box.scrollTop = box.scrollHeight;
}

async function loadOverview() {
  const d = await api("/api/overview");
  state.overview = d;
  state.subUrl = d.sub_url;
  if (d.version) { $("#ver").textContent = d.version; document.title = `TVBox 扫源台 v${d.version}`; }
  $("#subUrl").textContent = d.sub_url;
  renderKpis(d.stats, d.lives);
  renderDonut(d.stats);
  renderRank(d.top || []);
  renderScanState(d.state);
}

/* ---------------- 点播源 ---------------- */
async function loadSites() {
  const s = state.site;
  const qs = new URLSearchParams({ status: s.status, q: s.q, sort: s.sort, limit: s.limit, offset: s.page * s.limit });
  const d = await api("/api/sites?" + qs);
  s.total = d.total;
  const body = $("#siteBody");
  if (!d.items.length) {
    body.innerHTML = `<tr><td colspan="8" class="empty">没有匹配的源</td></tr>`;
    $("#pager").innerHTML = "";
    return;
  }
  body.innerHTML = d.items.map((x, i) => `
    <tr>
      <td class="rank">${s.page * s.limit + i + 1}</td>
      <td>
        <div class="name-cell">
          <b>${esc(x.name)}</b>
          <small>${esc((x.origin || "").split("|").slice(0, 2).join(" · ").slice(0, 46))}</small>
        </div>
      </td>
      <td class="api"><span title="${esc(x.api)}">${esc(x.api)}</span></td>
      <td class="lat">${x.latency != null ? x.latency + "ms" : "—"}</td>
      <td class="num">${fmt(x.total)}</td>
      <td>
        <div class="score-cell"><b>${x.score || 0}</b><div class="bar"><span style="width:${Math.max(2, x.score || 0)}%"></span></div></div>
      </td>
      <td><span class="pill ${x.status}">${STATUS_TEXT[x.status] || x.status}</span></td>
      <td>
        <button class="icon-btn" data-copy="${esc(x.api)}" title="复制接口">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/></svg>
        </button>
      </td>
    </tr>`).join("");
  renderPager("#pager", s, loadSites);
}

function renderPager(sel, s, reload) {
  const pages = Math.max(1, Math.ceil(s.total / s.limit));
  $(sel).innerHTML = `
    <button ${s.page <= 0 ? "disabled" : ""} data-p="-1">上一页</button>
    <span>第 ${s.page + 1} / ${pages} 页 · 共 ${fmt(s.total)} 条</span>
    <span class="spacer"></span>
    <button ${s.page >= pages - 1 ? "disabled" : ""} data-p="1">下一页</button>`;
  $$(sel + " button").forEach(b => b.onclick = () => {
    s.page = Math.max(0, Math.min(pages - 1, s.page + Number(b.dataset.p)));
    reload();
  });
}

$("#statusChips").addEventListener("click", e => {
  const b = e.target.closest("button[data-status]");
  if (!b) return;
  $$("#statusChips button").forEach(x => x.classList.toggle("active", x === b));
  state.site.status = b.dataset.status;
  state.site.page = 0;
  loadSites();
});
$("#sortSelect").addEventListener("change", e => { state.site.sort = e.target.value; state.site.page = 0; loadSites(); });
let searchTimer;
$("#searchInput").addEventListener("input", e => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.site.q = e.target.value.trim(); state.site.page = 0; loadSites(); }, 280);
});
document.addEventListener("click", e => {
  const b = e.target.closest("[data-copy]");
  if (b) copyText(b.dataset.copy);
});

/* ---------------- 直播源 ---------------- */
async function loadLives() {
  const s = state.live;
  const qs = new URLSearchParams({ limit: s.limit, offset: s.page * s.limit });
  const d = await api("/api/lives?" + qs);
  s.total = d.total;
  const body = $("#liveBody");
  if (!d.items.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty">暂无直播清单，运行一次完整扫描后生成</td></tr>`;
    $("#livePager").innerHTML = "";
    return;
  }
  body.innerHTML = d.items.map((x, i) => `
    <tr>
      <td class="rank">${s.page * s.limit + i + 1}</td>
      <td><div class="name-cell"><b>${esc(x.name)}</b><small>${esc((x.groups || "[]").replace(/[\[\]"]/g, "").slice(0, 40) || x.kind)}</small></div></td>
      <td class="api"><span title="${esc(x.url)}">${esc(x.url)}</span></td>
      <td class="num">${fmt(x.channels)}</td>
      <td class="num">${x.stream_ok != null ? Math.round(x.stream_ok * 100) + "%" : "—"}</td>
      <td><div class="score-cell"><b>${x.score || 0}</b><div class="bar"><span style="width:${Math.max(2, x.score || 0)}%"></span></div></div></td>
      <td><span class="pill ${x.status}">${STATUS_TEXT[x.status] || x.status}</span></td>
    </tr>`).join("");
  renderPager("#livePager", s, loadLives);
}

/* ---------------- 巡检记录 ---------------- */
async function loadScans() {
  const rows = await api("/api/scans");
  const body = $("#scanBody");
  if (!rows.length) { body.innerHTML = `<tr><td colspan="8" class="empty">暂无记录</td></tr>`; return; }
  const modeText = { init: "首次", auto: "定时", manual: "手动", full: "全量", quick: "快速" };
  body.innerHTML = rows.map(r => {
    const dur = r.finished && r.started ? Math.round((r.finished - r.started)) + "s" : "—";
    const st = r.status === "done" ? `<span class="pill alive">完成</span>` :
      r.status === "running" ? `<span class="pill empty">进行中</span>` :
        r.status === "stopped" ? `<span class="pill blocked">已停止</span>` : `<span class="pill dead">异常</span>`;
    return `<tr>
      <td class="api"><span>${esc(r.id)}</span></td>
      <td>${modeText[r.mode] || r.mode}</td>
      <td class="lat">${dt(r.started)}</td>
      <td class="lat">${dur}</td>
      <td class="num">${fmt(r.configs)}</td>
      <td class="num">${fmt(r.probed)}</td>
      <td class="num" style="color:#6ee7b7">${fmt(r.alive)}</td>
      <td>${st}</td>
    </tr>`;
  }).join("");
}

/* ---------------- 导出 ---------------- */
function exportQs() {
  const limit = $("#expLimit").value || 200;
  const min = $("#expMin").value || 0;
  const tag = $("#expTag").checked ? 1 : 0;
  return `limit=${limit}&min_score=${min}&tag=${tag}`;
}
async function loadPreview() {
  const cfg = await api("/api/preview?" + exportQs());
  $("#previewCount").textContent = `${cfg.sites.length} 个可用源 · ${(cfg.lives || []).length} 个直播清单`;
  const txt = JSON.stringify(cfg, null, 2);
  $("#configPreview").textContent = txt.length > 12000 ? txt.slice(0, 12000) + "\n... (已截断，请下载完整文件)" : txt;
  const map = { dlJson: "json", dlZip: "zip", dlTxt: "txt", dlCsv: "csv", dlLives: "lives", dlM3u: "m3u" };
  for (const [id, t] of Object.entries(map)) {
    const el = $("#" + id);
    if (el) el.href = `/api/export?fmt=${t}&download=1&` + exportQs();
  }
}
$("#refreshPreview").onclick = loadPreview;
["expLimit", "expMin", "expTag"].forEach(id => $("#" + id).addEventListener("change", loadPreview));

/* ---------------- 设置 ---------------- */
async function loadSettings() {
  const d = await api("/api/settings");
  $("#autoScan").checked = !!d.auto_scan;
  $("#ghDiscovery").checked = !!d.github_discovery;
  $("#intervalHours").value = d.interval_hours || 6;
  $("#apiToken").value = d.api_token_set ? "已生成（重置可查看新值）" : "";
  loadBackup();
}
$("#rotateApiToken").onclick = async () => {
  if (!confirm("重置后旧令牌立即失效，确定生成新令牌？")) return;
  const d = await api("/api/settings", {
    method: "POST", body: JSON.stringify({ rotate_api_token: true })
  });
  $("#apiToken").value = d.api_token || "";
  try { await navigator.clipboard.writeText(d.api_token || ""); toast("新令牌已生成并复制"); }
  catch (e) { toast("新令牌已生成，请手动复制"); }
};
async function loadBackup() {
  try {
    const d = await api("/api/backup");
    const el = $("#backupState");
    if (!d.enabled) { el.value = "未配置"; return; }
    const t = d.last_upload ? new Date(d.last_upload * 1000).toLocaleTimeString() : "等待首次";
    el.value = `已启用 · ${t} · ${Math.round((d.last_size || 0) / 1024)} KB`;
  } catch (e) { /* 忽略 */ }
}
$("#backupNow").onclick = async () => {
  const d = await api("/api/backup/run", { method: "POST" });
  toast(d.ok ? "已上传快照" : (d.enabled ? "上传失败，看服务日志" : "未配置对象存储"));
  loadBackup();
};
$("#copyApiToken").onclick = async () => {
  const v = $("#apiToken").value;
  if (!v || v.startsWith("已生成")) { toast("请先点「生成 / 重置」拿到明文令牌"); return; }
  try { await navigator.clipboard.writeText(v); toast("已复制"); }
  catch (e) { $("#apiToken").select(); toast("已选中，请手动复制"); }
};
$("#saveSettings").onclick = async () => {
  await api("/api/settings", {
    method: "POST", body: JSON.stringify({
      auto_scan: $("#autoScan").checked,
      github_discovery: $("#ghDiscovery").checked,
      interval_hours: Number($("#intervalHours").value) || 6,
    })
  });
  toast("设置已保存");
};

/* ---------------- 种子池 ---------------- */
async function loadSeeds() {
  const rows = await api("/api/seeds");
  $("#seedCount").textContent = `${rows.length} 条`;
  $("#seedList").innerHTML = rows.map(r => `
    <div class="seed-row ${r.enabled ? "" : "off"}">
      <span class="tag ${r.kind === "api" ? "api" : ""}">${r.kind === "api" ? "接口" : "配置"}</span>
      <code title="${esc(r.url)}">${esc(r.url)}</code>
      <input type="checkbox" class="switch" style="width:32px;height:18px;flex:0 0 32px" ${r.enabled ? "checked" : ""} data-toggle="${r.id}">
      <button class="icon-btn" data-del="${r.id}" title="删除">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13"/></svg>
      </button>
    </div>`).join("") || `<div class="empty">暂无种子</div>`;
  $$("#seedList [data-toggle]").forEach(el => el.onchange = async () => {
    await api(`/api/seeds/${el.dataset.toggle}/toggle`, { method: "POST", body: JSON.stringify({ enabled: el.checked }) });
    loadSeeds();
  });
  $$("#seedList [data-del]").forEach(el => el.onclick = async () => {
    await api(`/api/seeds/${el.dataset.del}`, { method: "DELETE" });
    loadSeeds();
  });
}
$("#addSeed").onclick = async () => {
  const url = $("#seedUrl").value.trim();
  if (!url) return;
  await api("/api/seeds", { method: "POST", body: JSON.stringify({ url, kind: $("#seedKind").value || undefined }) });
  $("#seedUrl").value = "";
  toast("已添加种子");
  loadSeeds();
};
$("#seedUrl").addEventListener("keydown", e => { if (e.key === "Enter") $("#addSeed").click(); });

/* ---------------- 扫描 ---------------- */
$("#scanBtn").onclick = async () => {
  if (state.running) {
    await api("/api/scan/stop", { method: "POST" });
    toast("已请求停止");
    return;
  }
  $("#scanBtn").disabled = true;
  try {
    await api("/api/scan", { method: "POST", body: JSON.stringify({ mode: "manual" }) });
    $("#terminal").innerHTML = "";
    toast("扫描已启动");
  } catch (e) { toast("启动失败：" + e.message); }
  setTimeout(() => $("#scanBtn").disabled = false, 1200);
};
$("#scanExtra").onclick = async () => {
  const urls = $("#extraUrls").value.split("\n").map(x => x.trim()).filter(Boolean);
  if (!urls.length) return toast("请先填写地址");
  await api("/api/scan", { method: "POST", body: JSON.stringify({ mode: "manual", urls }) });
  toast("已提交 " + urls.length + " 个地址");
  $("#extraUrls").value = "";
};
/* ---------------- 会话 ---------------- */
$("#logoutBtn").onclick = async () => {
  await fetch("/api/logout", { method: "POST" });
  location.href = "/login";
};
$("#savePw").onclick = async () => {
  const pw = $("#newPw").value.trim();
  if (pw.length < 6) return toast("新密码至少 6 位");
  try {
    await api("/api/password", { method: "POST", body: JSON.stringify({ new_password: pw }) });
    $("#newPw").value = "";
    toast("密码已修改");
  } catch (e) { toast(e.message); }
};

/* ---------------- 参数配置 ---------------- */
const CFG_FIELDS = {
  cfgConc: "concurrency", cfgLiveConc: "live_concurrency", cfgTimeout: "timeout",
  cfgMaxCfg: "max_configs", cfgMaxRepos: "max_repos", cfgMaxFiles: "max_files_per_repo",
  wSpeed: "score_speed", wLib: "score_library", wSearch: "score_search", wHttps: "score_https",
  cfgInterval: "interval_hours", cfgExport: "export_limit",
  cfgMinScore: "export_min_score", cfgMaxCode: "max_code_files",
};
function updateWeightHint() {
  const v = ["#wSpeed", "#wLib", "#wSearch", "#wHttps"].map(s => Number($(s).value) || 0);
  const sum = v.reduce((a, b) => a + b, 0) || 1;
  $("#weightHint").textContent = "归一化后：" + v.map((x, i) =>
    ["速度", "片库", "搜索", "HTTPS"][i] + " " + Math.round(x / sum * 100) + "%").join(" · ");
}
["wSpeed", "wLib", "wSearch", "wHttps"].forEach(id => $("#" + id).addEventListener("input", updateWeightHint));

async function loadConfig() {
  const d = await api("/api/config");
  const c = d.config;
  for (const [id, key] of Object.entries(CFG_FIELDS)) {
    const el = $("#" + id);
    if (el && c[key] !== undefined) el.value = c[key];
  }
  $("#cfgDiscovery").checked = !!c.discovery;
  $("#cfgSearch").checked = !!c.search_check;
  $("#cfgCodeSearch").checked = !!c.code_search;
  $("#cfgSearchKw").value = c.search_keywords || "";
  $("#cfgCodeKw").value = c.code_keywords || "";
  $("#cfgAuto").checked = !!c.auto_scan;
  $("#quickConc").value = c.concurrency;
  $("#tokenState").textContent = c.github_token_set ? "已配置" : "未配置";
  $("#tokenState").className = "badge" + (c.github_token_set ? " on" : "");
  $("#cfgToken").value = "";
  $("#cfgToken").placeholder = c.github_token_set ? `已保存 ${c.github_token_hint}，输入新值可替换` : "ghp_... 或 github_pat_...";
  $("#ver").textContent = d.version;
  updateWeightHint();
}

async function saveConfig(patch) {
  const body = patch || {
    concurrency: Number($("#cfgConc").value),
    live_concurrency: Number($("#cfgLiveConc").value),
    timeout: Number($("#cfgTimeout").value),
    max_configs: Number($("#cfgMaxCfg").value),
    max_repos: Number($("#cfgMaxRepos").value),
    max_files_per_repo: Number($("#cfgMaxFiles").value),
    discovery: $("#cfgDiscovery").checked,
    search_check: $("#cfgSearch").checked,
    score_speed: Number($("#wSpeed").value),
    score_library: Number($("#wLib").value),
    score_search: Number($("#wSearch").value),
    score_https: Number($("#wHttps").value),
    auto_scan: $("#cfgAuto").checked,
    interval_hours: Number($("#cfgInterval").value),
    export_limit: Number($("#cfgExport").value),
    export_min_score: Number($("#cfgMinScore").value),
    search_keywords: $("#cfgSearchKw").value.trim(),
    code_search: $("#cfgCodeSearch").checked,
    code_keywords: $("#cfgCodeKw").value.trim(),
    max_code_files: Number($("#cfgMaxCode").value),
  };
  const d = await api("/api/config", { method: "POST", body: JSON.stringify(body) });
  toast("参数已保存");
  $("#quickConc").value = d.config.concurrency;
  updateWeightHint();
  return d.config;
}
$("#saveConfig").onclick = () => saveConfig();
$("#saveToken").onclick = async () => {
  const tok = $("#cfgToken").value.trim();
  if (!tok) return toast("请先粘贴 Token");
  await saveConfig({ github_token: tok });
  $("#cfgToken").value = "";
  await loadConfig();
  toast("Token 已保存");
};
$("#quickConc").onchange = async e => {
  await saveConfig({ concurrency: Number(e.target.value) });
  $("#cfgConc").value = e.target.value;
  toast("并发已切换为 " + e.target.value);
};

/* ---------------- 网址检测 ---------------- */
$("#inspectBtn").onclick = async () => {
  const url = $("#inspectUrl").value.trim();
  if (!url) return toast("请输入网址");
  const box = $("#inspectResult");
  box.className = "inspect-result";
  box.innerHTML = "检测中…";
  try {
    const r = await api("/api/inspect", { method: "POST", body: JSON.stringify({ url }) });
    const good = ["config", "multi", "api", "sites", "live", "disguise"].includes(r.kind);
    box.className = "inspect-result " + (good ? "ok" : (r.kind === "html" || r.kind === "image" ? "warn" : "bad"));
    box.innerHTML = `
      <div class="inspect-head">
        <b>${esc(r.label || r.kind)}</b>
        <span class="pill ${good ? "alive" : (r.kind === "unreachable" ? "dead" : "empty")}">HTTP ${r.http || "—"}</span>
        ${r.redirected ? `<span class="muted">已跳转</span>` : ""}
        ${r.carrier ? `<span class="badge on">${esc(r.carrier)}</span>` : ""}
        ${r.method ? `<span class="muted">${esc(r.method)}</span>` : ""}
      </div>
      <div>${esc(r.note || "")}</div>
      <div class="inspect-kv">${esc(r.final_url || url)}</div>
      ${r.suggest ? `<div class="inspect-actions"><button class="btn tiny primary" data-add-seed="${esc(url)}" data-kind="${r.suggest}">加入种子池</button></div>` : ""}`;
    $$("#inspectResult [data-add-seed]").forEach(b => b.onclick = async () => {
      await api("/api/seeds", { method: "POST", body: JSON.stringify({ url: b.dataset.addSeed, kind: b.dataset.kind }) });
      toast("已加入种子池");
    });
  } catch (e) {
    box.className = "inspect-result bad";
    box.textContent = "检测失败：" + e.message;
  }
};
$("#inspectUrl").addEventListener("keydown", e => { if (e.key === "Enter") $("#inspectBtn").click(); });

$("#copySubBtn").onclick = () => copyText(state.subUrl);
$("#copySub2").onclick = () => copyText(state.subUrl);

/* ---------------- WebSocket ---------------- */
let ws, retry = 0;
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => { retry = 0; };
  ws.onmessage = ev => {
    const d = JSON.parse(ev.data);
    if (d.type === "hello") {
      (d.logs || []).forEach(appendLog);
      renderScanState(d.state);
    } else if (d.type === "progress") {
      renderScanState(d);
    } else if (d.type === "log") {
      appendLog(d);
    } else if (d.type === "done") {
      renderScanState(d);
      loadOverview().then(() => {
        if (state.tab === "sites") loadSites();
        if (state.tab === "lives") loadLives();
      });
    }
  };
  ws.onclose = () => {
    retry++;
    setTimeout(connect, Math.min(8000, 800 * retry));
  };
}

/* ---------------- 初始化 ---------------- */
loadOverview().catch(e => toast("加载失败：" + e.message));
connect();
setInterval(() => { if (!state.running) loadOverview().catch(() => { }); }, 25000);
setInterval(() => {
  if (state.running && state.scanStart) {
    const s = Math.round(Date.now() / 1000 - state.scanStart);
    $("#scanMsg").dataset.elapsed = s;
  }
}, 1000);
