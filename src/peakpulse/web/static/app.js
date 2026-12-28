/* PeakPulse Desktop Dashboard Frontend */

const state = {
  view: "monthly",
  sport: "All",
  allSports: [],
  year: "",
  month: "",
  monthlySport: "All",
  monthlyCompare: "prev",
  availableMonths: [],
  search: "",
  racesOnly: false,
  distMinKm: null,
  distMaxKm: null,
  distAvailableMaxKm: 100,
  sortBy: "date",
  sortDir: "desc",
  page: 0,
  pageSize: 50,
  overviewData: null,
  monthlyData: null,
  mapData: null,
  loadedMapFilterKey: null,
  placesMap: null,
  placesCanvasRenderer: null,
  placesTileLayer: null,
  placesHeatLayer: null,
  placesRoutesLayer: null,
  placesMarkersLayer: null,
  placesNeedsFit: false,
  placesResizeObserver: null,
  mapMode: "both",
  mapBasemap: "light",
  mapColorBy: "glow",
  placeResolveRunId: 0,
  tableCityResolveRunId: 0,
  reqSeq: { overview: 0, monthly: 0, places: 0, activities: 0, photos: 0, records: 0, health: 0, insights: 0 },
  photosData: null,
  photosItems: [],
  photosSearch: "",
  lightboxIndex: -1,
  recordsSport: "",
  recordsData: null,
  recordsExpandedDists: {},
  insightsSport: "All",
  insightsData: null,
  insightsSelectedId: null,
  insightsGenerating: false,
  coachChatOpen: false,
  coachChatScope: null,
  coachChatContextKey: null,
  coachChatProviders: [],
  coachChatMessages: [],
  coachChatStreaming: false,
  coachChatAbort: null,
  insightProviders: [],
  placeMarkersByRank: {},
  detailRecord: null,
  detailStreams: null,
  detailReturnView: "activities",
  detailReturnScrollTop: 0,
  detailTab: "laps",
  syncEventSource: null,
  wasSyncRunning: false,
  syncRunning: false,
  syncPhase: "idle",
  syncMessage: "",
  charts: {},
  map: null,
  mapLayer: null,
  settings: {
    auto_sync_on_startup: true,
    color_scheme: "auto",
    unit_system: "metric",
    photos_enabled: false,
    garmin_configured: false,
    ai_configured: false,
    update_check_enabled: true,
    default_sport: "All",
    coach_language: "it",
    ai_cloud_timeout_sec: 150,
    ai_local_timeout_sec: 600,
    system_theme: null,
  },
  healthDays: 30,
  healthData: null,
  settingsSavedTimer: null,
  updateInfo: null,
  selectedImportFile: null,
  importUploading: false,
};

// ---------- Formatting & Unit Helpers ----------

const KM_TO_MI = 0.6213711922;
const M_TO_FT = 3.280839895;

function isImperial() {
  return state.settings.unit_system === "imperial";
}

function distUnit() {
  return isImperial() ? "mi" : "km";
}

function elevUnit() {
  return isImperial() ? "ft" : "m";
}

function speedUnit() {
  return isImperial() ? "mph" : "km/h";
}

function convDist(km) {
  if (km === null || km === undefined || Number.isNaN(km)) return km;
  return isImperial() ? Number(km) * KM_TO_MI : Number(km);
}

function convElev(meters) {
  if (meters === null || meters === undefined || Number.isNaN(meters)) return meters;
  return isImperial() ? Number(meters) * M_TO_FT : Number(meters);
}

function convSpeedKmh(kmh) {
  if (kmh === null || kmh === undefined || Number.isNaN(kmh)) return kmh;
  return isImperial() ? Number(kmh) * KM_TO_MI : Number(kmh);
}

function fmtDist(km, decimals = 1) {
  if (km === null || km === undefined || Number.isNaN(km)) return "—";
  return `${fmtNumber(convDist(km), decimals)} ${distUnit()}`;
}

function fmtElev(meters, decimals = 0) {
  if (meters === null || meters === undefined || Number.isNaN(meters)) return "—";
  return `${fmtNumber(convElev(meters), decimals)} ${elevUnit()}`;
}

function fmtNumber(n, decimals = 0) {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  return Number(n).toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function fmtDuration(seconds) {
  if (!seconds) return "0:00";
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

function fmtPaceOrSpeed(speedMps, sport) {
  if (!speedMps || speedMps <= 0.1) return "—";
  const isRunLike = ["Run", "TrailRun", "Walk", "Hike"].includes(sport);
  if (isRunLike) {
    const metersPerUnit = isImperial() ? 1609.344 : 1000;
    const totalSec = Math.round(metersPerUnit / speedMps);
    const min = Math.floor(totalSec / 60);
    const sec = totalSec % 60;
    return `${min}:${String(sec).padStart(2, "0")} /${distUnit()}`;
  }
  const speed = isImperial() ? speedMps * 2.236936292 : speedMps * 3.6;
  return `${speed.toFixed(1)} ${speedUnit()}`;
}

function fmtBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(2)} ${units[i]}`;
}

function fmtDateShort(iso) {
  if (!iso) return "—";
  return iso.slice(0, 10);
}

function fmtMonthLabel(ym, short = false) {
  if (!ym || ym.length < 7) return ym || "—";
  const [y, m] = ym.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, 1));
  return dt.toLocaleDateString("en-US", {
    month: short ? "short" : "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

function decodePolyline(str) {
  if (!str) return [];
  let index = 0;
  let lat = 0;
  let lng = 0;
  const coords = [];
  while (index < str.length) {
    let shift = 0;
    let result = 0;
    let b;
    do {
      b = str.charCodeAt(index++) - 63;
      result |= (b & 0x1f) << shift;
      shift += 5;
    } while (b >= 0x20);
    lat += result & 1 ? ~(result >> 1) : result >> 1;

    shift = 0;
    result = 0;
    do {
      b = str.charCodeAt(index++) - 63;
      result |= (b & 0x1f) << shift;
      shift += 5;
    } while (b >= 0x20);
    lng += result & 1 ? ~(result >> 1) : result >> 1;

    coords.push([lat / 1e5, lng / 1e5]);
  }
  return coords;
}

// ---------- Theme ----------

function getThemeColors() {
  const dark = document.documentElement.getAttribute("data-theme") === "dark";
  return {
    dark,
    text: dark ? "#e2e8f0" : "#1e293b",
    muted: dark ? "#94a3b8" : "#64748b",
    grid: dark ? "#334155" : "#e2e8f0",
    surface: dark ? "#1e293b" : "#ffffff",
    tooltipBg: dark ? "rgba(15, 23, 42, 0.96)" : "rgba(255, 255, 255, 0.97)",
    orange: dark ? "#ff5e1a" : "#fc4c02",
    cyan: dark ? "#22d3ee" : "#06a7c7",
    slate: dark ? "#64748b" : "#334155",
    green: dark ? "#22c55e" : "#16a34a",
    heatmapEmpty: dark ? "#162032" : "#eef2f6",
  };
}

function axisTooltip(c, extra = {}) {
  return {
    trigger: "axis",
    backgroundColor: c.tooltipBg,
    borderColor: c.grid,
    borderWidth: 1,
    textStyle: { color: c.text, fontSize: 12.5 },
    ...extra,
  };
}

function safeStorageGet(key, fallback = null) {
  try {
    return window.localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function safeStorageSet(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Ignore when localStorage is unavailable (e.g. restricted WebKitGTK context)
  }
}

function resolveEffectiveTheme(scheme) {
  if (scheme === "dark") return "dark";
  if (scheme === "light") return "light";
  if (state.settings.system_theme === "dark" || state.settings.system_theme === "light") {
    return state.settings.system_theme;
  }
  if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
    return "dark";
  }
  return "light";
}

function applyTheme(scheme) {
  const effective = resolveEffectiveTheme(scheme);
  document.documentElement.setAttribute("data-theme", effective);
  safeStorageSet("peakpulse-theme", scheme);
  // Keep Places basemap in sync with Light/Dark theme unless user chose satellite/topo
  if (state.mapBasemap === "light" || state.mapBasemap === "dark") {
    const syncedBasemap = effective === "dark" ? "dark" : "light";
    const sel = document.getElementById("map-basemap");
    if (sel) sel.value = syncedBasemap;
    setPlacesBasemap(syncedBasemap);
  }
  if (state.overviewData) renderOverviewCharts(state.overviewData);
  if (state.monthlyData) renderMonthlyCharts(state.monthlyData);
  if (state.detailStreams) renderTelemetryChart(state.detailStreams, state.detailRecord);
  if (state.healthData && state.view === "health") renderHealthCharts(state.healthData);
}

function updateStaticUnitLabels() {
  const distMeta = document.getElementById("kpi-distance-meta");
  if (distMeta) distMeta.textContent = isImperial() ? "Miles logged" : "Kilometers logged";
  const elevMeta = document.getElementById("kpi-elevation-meta");
  if (elevMeta) elevMeta.textContent = isImperial() ? "Total vertical feet" : "Total vertical meters";
  const monthlyHint = document.getElementById("overview-monthly-hint");
  if (monthlyHint) monthlyHint.textContent = `Distance (${distUnit()}) & Elevation (${elevUnit()})`;
}

function applyPhotosVisibility() {
  const enabled = state.settings.photos_enabled === true;
  const navBtn = document.getElementById("nav-photos");
  if (navBtn) navBtn.classList.toggle("hidden", !enabled);
  if (!enabled && state.view === "photos") {
    switchView("monthly");
  }
}

function applyHealthVisibility() {
  const enabled = state.settings.garmin_configured === true;
  const navBtn = document.getElementById("nav-health");
  if (navBtn) navBtn.classList.toggle("hidden", !enabled);
  const syncHealthBtn = document.getElementById("btn-sync-health");
  if (syncHealthBtn) syncHealthBtn.classList.toggle("hidden", !enabled);
  if (!enabled && state.view === "health") {
    switchView("monthly");
  }
}

function applyInsightsVisibility() {
  const enabled = state.settings.ai_configured === true;
  const navBtn = document.getElementById("nav-insights");
  if (navBtn) navBtn.classList.toggle("hidden", !enabled);
  if (!enabled && state.view === "insights") {
    switchView("monthly");
  }
  updateAskCoachButtonVisibility();
}

function updateAskCoachButtonVisibility() {
  const btn = document.getElementById("btn-ask-coach");
  if (!btn) return;
  const aiReady = state.settings.ai_configured === true;
  const onTraining = state.view === "monthly";
  const onHealth = state.view === "health";
  const detailPanel = document.getElementById("activity-detail-panel");
  const onActivityDetail =
    state.view === "activities" &&
    detailPanel &&
    !detailPanel.classList.contains("hidden") &&
    Boolean(state.detailRecord && state.detailRecord.id);
  const show = aiReady && (onTraining || onHealth || onActivityDetail);
  btn.classList.toggle("hidden", !show);
  if (!show && state.coachChatOpen) {
    closeCoachDrawer();
  }
}

function applyDefaultSport(defaultSport) {
  const sp = defaultSport || "All";
  state.sport = sp;
  state.monthlySport = sp;
  state.insightsSport = sp;
  state.recordsSport = sp !== "All" ? sp : "";
  state.page = 0;
  state.loadedMapFilterKey = null;
  state.insightsSelectedId = null;
  state.recordsExpandedDists = {};

  const filterSportEl = document.getElementById("filter-sport");
  if (filterSportEl && Array.from(filterSportEl.options).some((o) => o.value === sp)) {
    filterSportEl.value = sp;
  }
  const insightsSportEl = document.getElementById("insights-sport");
  if (insightsSportEl && Array.from(insightsSportEl.options).some((o) => o.value === sp)) {
    insightsSportEl.value = sp;
  }
  const recordsSportEl = document.getElementById("records-sport");
  if (recordsSportEl && sp !== "All" && Array.from(recordsSportEl.options).some((o) => o.value === sp)) {
    recordsSportEl.value = sp;
  }
}

function populateSettingsSportDropdown(sports) {
  const sel = document.getElementById("set-default-sport");
  if (!sel) return;
  const current = state.settings.default_sport || "All";
  sel.innerHTML = `<option value="All">All Sports</option>`;
  (sports || []).forEach((sp) => {
    const opt = document.createElement("option");
    opt.value = sp;
    opt.textContent = sp;
    sel.appendChild(opt);
  });
  if (current !== "All" && !(sports || []).includes(current)) {
    const opt = document.createElement("option");
    opt.value = current;
    opt.textContent = current;
    sel.appendChild(opt);
  }
  sel.value = current;
}

function renderSettingsControls() {
  const s = state.settings;
  document.querySelectorAll("#set-color-scheme .seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.scheme === s.color_scheme);
  });
  document.querySelectorAll("#set-unit-system .seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.unit === s.unit_system);
  });
  const autoChk = document.getElementById("set-auto-sync");
  if (autoChk) autoChk.checked = Boolean(s.auto_sync_on_startup);
  const phChk = document.getElementById("set-photos-enabled");
  if (phChk) phChk.checked = s.photos_enabled === true;
  const updChk = document.getElementById("set-update-check-enabled");
  if (updChk) updChk.checked = s.update_check_enabled !== false;
  const sportSel = document.getElementById("set-default-sport");
  if (sportSel && Array.from(sportSel.options).some((o) => o.value === s.default_sport)) {
    sportSel.value = s.default_sport;
  }
  const langEl = document.getElementById("insight-language");
  if (langEl && (s.coach_language === "it" || s.coach_language === "en")) {
    langEl.value = s.coach_language;
  }
  const cloudToEl = document.getElementById("set-ai-cloud-timeout");
  if (cloudToEl) cloudToEl.value = String(s.ai_cloud_timeout_sec ?? 150);
  const localToEl = document.getElementById("set-ai-local-timeout");
  if (localToEl) localToEl.value = String(s.ai_local_timeout_sec ?? 600);
}

function flashSettingsSaved() {
  const pill = document.getElementById("settings-saved-pill");
  if (!pill) return;
  pill.classList.remove("hidden");
  clearTimeout(state.settingsSavedTimer);
  state.settingsSavedTimer = setTimeout(() => {
    pill.classList.add("hidden");
  }, 1600);
}

function applyLoadedSettings(payload, { applySport = false } = {}) {
  if (!payload) return;
  if (typeof payload.auto_sync_on_startup === "boolean") {
    state.settings.auto_sync_on_startup = payload.auto_sync_on_startup;
  }
  if (payload.color_scheme === "auto" || payload.color_scheme === "light" || payload.color_scheme === "dark") {
    state.settings.color_scheme = payload.color_scheme;
  }
  if (payload.unit_system === "metric" || payload.unit_system === "imperial") {
    state.settings.unit_system = payload.unit_system;
  }
  if (typeof payload.photos_enabled === "boolean") {
    state.settings.photos_enabled = payload.photos_enabled;
  }
  if (typeof payload.garmin_configured === "boolean") {
    state.settings.garmin_configured = payload.garmin_configured;
  }
  if (typeof payload.ai_configured === "boolean") {
    state.settings.ai_configured = payload.ai_configured;
  }
  if (typeof payload.update_check_enabled === "boolean") {
    state.settings.update_check_enabled = payload.update_check_enabled;
    if (!payload.update_check_enabled) {
      applyUpdateStatus(null);
    }
  }
  if (typeof payload.default_sport === "string" && payload.default_sport.trim()) {
    state.settings.default_sport = payload.default_sport.trim();
  }
  if (payload.coach_language === "it" || payload.coach_language === "en") {
    state.settings.coach_language = payload.coach_language;
  }
  if (typeof payload.ai_cloud_timeout_sec === "number" && Number.isFinite(payload.ai_cloud_timeout_sec)) {
    state.settings.ai_cloud_timeout_sec = payload.ai_cloud_timeout_sec;
  }
  if (typeof payload.ai_local_timeout_sec === "number" && Number.isFinite(payload.ai_local_timeout_sec)) {
    state.settings.ai_local_timeout_sec = payload.ai_local_timeout_sec;
  }
  if (payload.system_theme === "dark" || payload.system_theme === "light" || payload.system_theme === null) {
    state.settings.system_theme = payload.system_theme;
  }
  if (Array.isArray(payload.available_sports)) {
    state.allSports = payload.available_sports;
    populateSettingsSportDropdown(payload.available_sports);
  }
  if (applySport) {
    applyDefaultSport(state.settings.default_sport);
  }
  updateStaticUnitLabels();
  applyTheme(state.settings.color_scheme);
  applyPhotosVisibility();
  applyHealthVisibility();
  applyInsightsVisibility();
  renderSettingsControls();
}

async function loadSettingsView() {
  const [cfg, integ] = await Promise.all([
    apiGet("/api/settings"),
    apiGet("/api/integrations").catch(() => null),
  ]);
  applyLoadedSettings(cfg);
  if (integ) renderIntegrations(integ);
}

let integrationsSavedTimer = null;
let oauthPollTimer = null;
const intPanelState = { stravaOpen: null, garminOpen: null, aiOpen: null, localAiOpen: null };

function setIntegrationPanelOpen(panel, open) {
  const map = {
    strava: { body: "int-strava-body", btn: "btn-toggle-strava-panel", key: "stravaOpen" },
    garmin: { body: "int-garmin-body", btn: "btn-toggle-garmin-panel", key: "garminOpen" },
    ai: { body: "int-ai-body", btn: "btn-toggle-ai-panel", key: "aiOpen" },
    localAi: { body: "int-local-ai-body", btn: "btn-toggle-local-ai-panel", key: "localAiOpen" },
  };
  const cfg = map[panel];
  if (!cfg) return;
  const bodyEl = document.getElementById(cfg.body);
  const btnEl = document.getElementById(cfg.btn);
  intPanelState[cfg.key] = open;
  if (bodyEl) bodyEl.classList.toggle("hidden", !open);
  if (btnEl) {
    btnEl.setAttribute("aria-expanded", open ? "true" : "false");
    btnEl.innerHTML = open ? "Close &#9652;" : "Edit &#9662;";
  }
}

function setGarminIntegrationMessage(text, tone = "info") {
  const el = document.getElementById("int-garmin-msg");
  if (!el) return;
  if (!text) {
    el.textContent = "";
    el.className = "int-msg hidden";
    return;
  }
  el.textContent = text;
  el.className = `int-msg ${tone === "err" ? "int-msg-err" : tone === "ok" ? "int-msg-ok" : ""}`.trim();
}

function setLocalAiIntegrationMessage(text, tone = "info") {
  const el = document.getElementById("int-local-ai-msg");
  if (!el) return;
  if (!text) {
    el.textContent = "";
    el.className = "int-msg hidden";
    return;
  }
  el.textContent = text;
  el.className = `int-msg ${tone === "err" ? "int-msg-err" : tone === "ok" ? "int-msg-ok" : ""}`.trim();
}

function flashIntegrationsSaved() {
  const pill = document.getElementById("int-saved-pill");
  if (!pill) return;
  pill.classList.remove("hidden");
  clearTimeout(integrationsSavedTimer);
  integrationsSavedTimer = setTimeout(() => pill.classList.add("hidden"), 1800);
}

function setStravaIntegrationMessage(text, tone = "info") {
  const el = document.getElementById("int-strava-msg");
  if (!el) return;
  if (!text) {
    el.textContent = "";
    el.className = "int-msg hidden";
    return;
  }
  el.textContent = text;
  el.className = `int-msg ${tone === "err" ? "int-msg-err" : tone === "ok" ? "int-msg-ok" : ""}`.trim();
}

function renderIntegrations(data) {
  if (!data) return;

  const st = data.strava || {};
  const statusEl = document.getElementById("int-strava-status");
  if (statusEl) {
    if (st.oauth_in_progress) {
      statusEl.textContent = "Waiting for browser authorization...";
      statusEl.className = "badge badge-cyan";
    } else if (st.authenticated) {
      statusEl.textContent = "Connected";
      statusEl.className = "badge badge-ok";
    } else if (st.has_credentials) {
      statusEl.textContent = "Credentials saved · Not authorized";
      statusEl.className = "badge badge-warn";
    } else {
      statusEl.textContent = "Not configured";
      statusEl.className = "badge badge-idle";
    }
  }

  const idInput = document.getElementById("int-strava-id");
  if (idInput && !idInput.value && st.client_id && st.client_id.hint) {
    idInput.value = st.client_id.hint;
  }
  const secretHint = document.getElementById("int-strava-secret-hint");
  const secretInput = document.getElementById("int-strava-secret");
  if (secretHint) {
    secretHint.textContent = st.client_secret && st.client_secret.configured
      ? `(saved ${st.client_secret.hint || "••••"})`
      : "";
  }
  if (secretInput) {
    secretInput.placeholder = st.client_secret && st.client_secret.configured
      ? "Leave blank to keep saved secret"
      : "Enter Client Secret";
  }

  const connectBtn = document.getElementById("btn-int-connect-strava");
  const cancelBtn = document.getElementById("btn-int-cancel-strava");
  const disconnectBtn = document.getElementById("btn-int-disconnect-strava");
  if (connectBtn) {
    connectBtn.textContent = st.authenticated ? "Reconnect Strava" : "Connect Strava";
    connectBtn.disabled = Boolean(st.oauth_in_progress) || !st.has_credentials;
  }
  if (cancelBtn) cancelBtn.classList.toggle("hidden", !st.oauth_in_progress);
  if (disconnectBtn) disconnectBtn.classList.toggle("hidden", !st.authenticated || Boolean(st.oauth_in_progress));

  if (st.oauth_error) {
    setStravaIntegrationMessage(st.oauth_error, "err");
  } else if (st.oauth_in_progress) {
    setStravaIntegrationMessage("Browser opened for Strava authorization. Complete approval in your browser to finish.", "info");
  }

  // Default collapse state: closed once connected, open if not yet connected/in progress
  if (intPanelState.stravaOpen === null) {
    setIntegrationPanelOpen("strava", !st.authenticated || Boolean(st.oauth_in_progress));
  } else if (st.oauth_in_progress) {
    setIntegrationPanelOpen("strava", true);
  }

  // Poll while OAuth is in progress
  if (st.oauth_in_progress) {
    if (!oauthPollTimer) {
      oauthPollTimer = setInterval(() => {
        apiGet("/api/integrations")
          .then((fresh) => {
            renderIntegrations(fresh);
            if (!fresh.strava.oauth_in_progress) {
              clearInterval(oauthPollTimer);
              oauthPollTimer = null;
              if (fresh.strava.authenticated && !fresh.strava.oauth_error) {
                setStravaIntegrationMessage("Strava connected successfully! You can now start syncing.", "ok");
                setIntegrationPanelOpen("strava", false);
                flashIntegrationsSaved();
                loadStatus().catch(() => {});
              }
            }
          })
          .catch(() => {});
      }, 1500);
    }
  } else if (oauthPollTimer) {
    clearInterval(oauthPollTimer);
    oauthPollTimer = null;
  }

  // Garmin Connect Personal API (Health)
  const garmin = data.garmin || {};
  state.settings.garmin_configured = Boolean(garmin.configured);
  const garminStatusEl = document.getElementById("int-garmin-status");
  if (garminStatusEl) {
    if (garmin.configured) {
      garminStatusEl.textContent = "Connected";
      garminStatusEl.className = "badge badge-ok";
    } else {
      garminStatusEl.textContent = "Optional · Not set";
      garminStatusEl.className = "badge badge-idle";
    }
  }
  if (intPanelState.garminOpen === null) {
    setIntegrationPanelOpen("garmin", false);
  }
  const garminKeyHint = document.getElementById("int-garmin-key-hint");
  const garminKeyInp = document.getElementById("int-garmin-api-key");
  const garminKeyInfo = garmin.api_key || {};
  if (garminKeyHint) {
    garminKeyHint.textContent = garminKeyInfo.configured
      ? `(saved ${garminKeyInfo.hint || "••••"})`
      : "";
  }
  if (garminKeyInp) {
    garminKeyInp.placeholder = garminKeyInfo.configured
      ? "Leave blank to keep saved key"
      : "Paste Garmin Connect Personal API Key";
  }
  const clearGarminBtn = document.getElementById("btn-clear-garmin");
  if (clearGarminBtn) {
    clearGarminBtn.classList.toggle("hidden", !garmin.configured || garminKeyInfo.source === "env");
  }

  // AI providers
  const ai = data.ai || {};
  state.settings.ai_configured = Boolean(
    ai.configured ||
    (ai.gemini && ai.gemini.configured) ||
    (ai.openai && ai.openai.configured) ||
    (ai.anthropic && ai.anthropic.configured) ||
    (ai.local && ai.local.configured)
  );
  applyHealthVisibility();
  applyInsightsVisibility();
  const activeAiNames = [];
  if (ai.gemini && ai.gemini.configured) activeAiNames.push("Gemini");
  if (ai.openai && ai.openai.configured) activeAiNames.push("OpenAI");
  if (ai.anthropic && ai.anthropic.configured) activeAiNames.push("Claude");

  const aiSummaryEl = document.getElementById("int-ai-summary");
  if (aiSummaryEl) {
    if (activeAiNames.length > 0) {
      aiSummaryEl.textContent = `Connected · ${activeAiNames.join(", ")}`;
      aiSummaryEl.className = "badge badge-ok";
    } else {
      aiSummaryEl.textContent = "Optional · Not set";
      aiSummaryEl.className = "badge badge-idle";
    }
  }
  if (intPanelState.aiOpen === null) {
    setIntegrationPanelOpen("ai", false);
  }
  [
    ["gemini", "int-gemini-badge", "int-gemini-key", "btn-clear-gemini"],
    ["openai", "int-openai-badge", "int-openai-key", "btn-clear-openai"],
    ["anthropic", "int-anthropic-badge", "int-anthropic-key", "btn-clear-anthropic"],
  ].forEach(([key, badgeId, inputId, clearId]) => {
    const info = ai[key] || {};
    const bEl = document.getElementById(badgeId);
    const inp = document.getElementById(inputId);
    const clr = document.getElementById(clearId);
    if (bEl) {
      if (info.configured) {
        bEl.textContent = `Connected ${info.hint || ""}`.trim();
        bEl.className = "badge badge-ok";
      } else {
        bEl.textContent = "Not set";
        bEl.className = "badge badge-idle";
      }
    }
    if (inp) {
      inp.placeholder = info.configured ? "Leave blank to keep saved key" : `${key.toUpperCase()}_API_KEY`;
    }
    if (clr) {
      clr.classList.toggle("hidden", !info.configured || info.source === "env");
    }
  });

  // Local AI (Ollama / OpenAI-compatible)
  const localAi = ai.local || {};
  const localSummaryEl = document.getElementById("int-local-ai-summary");
  if (localSummaryEl) {
    if (localAi.configured && localAi.base_url) {
      localSummaryEl.textContent = `Connected · ${localAi.base_url}`;
      localSummaryEl.className = "badge badge-ok";
    } else {
      localSummaryEl.textContent = "Optional · Not set";
      localSummaryEl.className = "badge badge-idle";
    }
  }
  if (intPanelState.localAiOpen === null) {
    setIntegrationPanelOpen("localAi", false);
  }
  const localUrlInp = document.getElementById("int-local-ai-url");
  if (localUrlInp && !localUrlInp.value && localAi.base_url) {
    localUrlInp.value = localAi.base_url;
  }
  const localKeyHint = document.getElementById("int-local-ai-key-hint");
  const localKeyInp = document.getElementById("int-local-ai-key");
  const localKeyInfo = localAi.api_key || {};
  if (localKeyHint) {
    localKeyHint.textContent = localKeyInfo.configured
      ? `(saved ${localKeyInfo.hint || "••••"})`
      : "";
  }
  if (localKeyInp) {
    localKeyInp.placeholder = localKeyInfo.configured
      ? "Leave blank to keep saved key"
      : "Leave blank for Ollama / LM Studio";
  }
  const clearLocalBtn = document.getElementById("btn-clear-local-ai");
  if (clearLocalBtn) {
    clearLocalBtn.classList.toggle("hidden", !localAi.configured || localAi.source === "env");
  }
}

async function saveStravaCredentials() {
  const idVal = (document.getElementById("int-strava-id")?.value || "").trim();
  const secretVal = (document.getElementById("int-strava-secret")?.value || "").trim();
  const patch = {};
  if (idVal) patch.strava_client_id = idVal;
  if (secretVal) patch.strava_client_secret = secretVal;
  if (!Object.keys(patch).length) {
    setStravaIntegrationMessage("Enter Client ID and/or Client Secret before saving.", "err");
    return;
  }
  setStravaIntegrationMessage("");
  const res = await apiPost("/api/integrations", patch);
  const secInp = document.getElementById("int-strava-secret");
  if (secInp) secInp.value = "";
  renderIntegrations(res);
  flashIntegrationsSaved();
  if (res.strava && res.strava.authenticated) {
    setStravaIntegrationMessage("");
    setIntegrationPanelOpen("strava", false);
  } else {
    setStravaIntegrationMessage("Strava credentials saved securely. Now click Connect Strava.", "ok");
  }
  loadStatus().catch(() => {});
}

async function startStravaOAuth() {
  // Auto-save any typed credentials before starting OAuth
  const idVal = (document.getElementById("int-strava-id")?.value || "").trim();
  const secretVal = (document.getElementById("int-strava-secret")?.value || "").trim();
  if (idVal || secretVal) {
    const patch = {};
    if (idVal) patch.strava_client_id = idVal;
    if (secretVal) patch.strava_client_secret = secretVal;
    await apiPost("/api/integrations", patch);
    const secInp = document.getElementById("int-strava-secret");
    if (secInp) secInp.value = "";
  }
  setStravaIntegrationMessage("Opening browser for Strava authorization...", "info");
  await apiPost("/api/integrations/strava/connect");
  const fresh = await apiGet("/api/integrations");
  renderIntegrations(fresh);
}

async function saveGarminCredentials() {
  const keyVal = (document.getElementById("int-garmin-api-key")?.value || "").trim();
  if (!keyVal) {
    setGarminIntegrationMessage("Enter your Garmin Connect Personal API Key before saving.", "err");
    return;
  }
  setGarminIntegrationMessage("");
  const res = await apiPost("/api/integrations", { garmin_api_key: keyVal });
  const keyInp = document.getElementById("int-garmin-api-key");
  if (keyInp) keyInp.value = "";
  renderIntegrations(res);
  flashIntegrationsSaved();
  setGarminIntegrationMessage(
    "Garmin Connect Personal API Key saved securely. The Health tab is now available.",
    "ok"
  );
  loadStatus().catch(() => {});
}

async function testGarminConnection() {
  const keyVal = (document.getElementById("int-garmin-api-key")?.value || "").trim();
  setGarminIntegrationMessage("Testing connection to Garmin Connect Personal API...", "info");
  const body = keyVal ? { api_key: keyVal } : {};
  await apiPost("/api/integrations/garmin/test", body);
  setGarminIntegrationMessage("Connected to Garmin Connect Personal API successfully.", "ok");
}

async function clearGarminCredentials() {
  const res = await apiPost("/api/integrations", { garmin_api_key: "" });
  const keyInp = document.getElementById("int-garmin-api-key");
  if (keyInp) keyInp.value = "";
  renderIntegrations(res);
  flashIntegrationsSaved();
  setGarminIntegrationMessage("Garmin Connect Personal API Key cleared.", "info");
}

async function saveAiKeys() {
  const gVal = (document.getElementById("int-gemini-key")?.value || "").trim();
  const oVal = (document.getElementById("int-openai-key")?.value || "").trim();
  const aVal = (document.getElementById("int-anthropic-key")?.value || "").trim();
  const patch = {};
  if (gVal) patch.gemini_api_key = gVal;
  if (oVal) patch.openai_api_key = oVal;
  if (aVal) patch.anthropic_api_key = aVal;
  if (!Object.keys(patch).length) return;
  const res = await apiPost("/api/integrations", patch);
  ["int-gemini-key", "int-openai-key", "int-anthropic-key"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  renderIntegrations(res);
  flashIntegrationsSaved();
  setIntegrationPanelOpen("ai", false);
}

async function clearAiKey(provider) {
  const fieldMap = {
    gemini: "gemini_api_key",
    openai: "openai_api_key",
    anthropic: "anthropic_api_key",
  };
  const field = fieldMap[provider];
  if (!field) return;
  const res = await apiPost("/api/integrations", { [field]: "" });
  renderIntegrations(res);
  flashIntegrationsSaved();
  setIntegrationPanelOpen("ai", false);
}

async function saveLocalAiConfig() {
  const urlVal = (document.getElementById("int-local-ai-url")?.value || "").trim();
  const keyVal = (document.getElementById("int-local-ai-key")?.value || "").trim();
  if (!urlVal) {
    setLocalAiIntegrationMessage("Enter a Base URL (e.g. http://localhost:11434) before saving.", "err");
    return;
  }
  setLocalAiIntegrationMessage("");
  const patch = { local_ai_base_url: urlVal };
  if (keyVal) patch.local_ai_api_key = keyVal;
  const res = await apiPost("/api/integrations", patch);
  const keyInp = document.getElementById("int-local-ai-key");
  if (keyInp) keyInp.value = "";
  renderIntegrations(res);
  flashIntegrationsSaved();
  setLocalAiIntegrationMessage("Local AI endpoint saved. Click 'Test & Discover Models' to verify.", "ok");
}

async function testLocalAiConnection() {
  const urlVal = (document.getElementById("int-local-ai-url")?.value || "").trim();
  const keyVal = (document.getElementById("int-local-ai-key")?.value || "").trim();
  const btn = document.getElementById("btn-int-test-local-ai");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Testing...";
  }
  setLocalAiIntegrationMessage("Connecting and discovering local models...", "info");
  try {
    const payload = {};
    if (urlVal) payload.base_url = urlVal;
    if (keyVal) payload.api_key = keyVal;
    const res = await apiPost("/api/integrations/local-ai/test", payload);
    if (res.reachable) {
      const backendLabel = res.backend === "ollama" ? "Ollama" : "OpenAI-compatible";
      const models = res.models || [];
      if (models.length > 0) {
        const preview = models.slice(0, 6).join(", ") + (models.length > 6 ? ` (+${models.length - 6} more)` : "");
        setLocalAiIntegrationMessage(
          `Connected (${backendLabel}) · ${models.length} ${models.length === 1 ? "model" : "models"} found: ${preview}`,
          "ok"
        );
      } else {
        setLocalAiIntegrationMessage(
          `Connected (${backendLabel}), but no chat models were found. Pull or load a model first (e.g. 'ollama pull llama3.2').`,
          "info"
        );
      }
    } else {
      setLocalAiIntegrationMessage(res.error || "Could not reach local AI server.", "err");
    }
  } catch (err) {
    setLocalAiIntegrationMessage(err.message || "Failed to test local AI connection.", "err");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Test & Discover Models";
    }
  }
}

async function clearLocalAiConfig() {
  const res = await apiPost("/api/integrations", {
    local_ai_base_url: "",
    local_ai_api_key: "",
  });
  const urlInp = document.getElementById("int-local-ai-url");
  const keyInp = document.getElementById("int-local-ai-key");
  if (urlInp) urlInp.value = "";
  if (keyInp) keyInp.value = "";
  setLocalAiIntegrationMessage("");
  renderIntegrations(res);
  flashIntegrationsSaved();
  setIntegrationPanelOpen("localAi", false);
}

async function persistSettings(patch) {
  const res = await apiPost("/api/settings", patch);
  applyLoadedSettings(res);
  flashSettingsSaved();
  return res;
}

function rerenderActiveViewForUnits() {
  updateStaticUnitLabels();
  syncDistanceSliderUI();
  if (state.overviewData) {
    renderOverviewKpis(state.overviewData.kpis);
    renderOverviewCharts(state.overviewData);
  }
  if (state.monthlyData) {
    renderMonthlyKpis(state.monthlyData);
    renderMonthlyCharts(state.monthlyData);
    renderMonthlySessions(state.monthlyData.sessions || []);
  }
  if (state.mapData) {
    document.getElementById("p-kpi-furthest").textContent = fmtDist(state.mapData.stats.furthest_from_home_km, 0);
    renderPlacesList(state.mapData.places || []);
    if (state.placesMap) renderPlacesLayers(state.mapData, false);
  }
  if (state.recordsData) {
    renderRecordsCards(state.recordsData);
    renderBestEffortsTable(state.recordsData);
  }
  if (state.healthData) {
    renderHealth(state.healthData);
  }
  if (state.insightsData && state.insightsData.context) {
    renderInsightHorizons(state.insightsData.context);
    renderSelectedInsight();
  }
  if (state.detailRecord) {
    renderDetailTable();
    if (state.detailStreams) renderTelemetryChart(state.detailStreams, state.detailRecord);
  }
}

// ---------- ECharts Helpers ----------

function getChart(id) {
  const el = document.getElementById(id);
  if (!el || typeof window.echarts === "undefined") return null;
  if (!state.charts[id]) {
    const chart = window.echarts.init(el);
    state.charts[id] = chart;
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => {
        if (el.clientWidth > 0 && el.clientHeight > 0) {
          chart.resize();
        }
      });
      ro.observe(el);
    }
  }
  return state.charts[id];
}

window.addEventListener("resize", () => {
  Object.values(state.charts).forEach((ch) => ch && ch.resize());
  if (state.map) state.map.invalidateSize();
});

// ---------- API Calls ----------

async function apiGet(url) {
  const res = await fetch(url);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || res.statusText);
  }
  return res.json();
}

async function apiPost(url, body = {}) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || res.statusText);
  }
  return res.json();
}

async function apiDelete(url) {
  const res = await fetch(url, { method: "DELETE" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || res.statusText);
  }
  return res.json();
}

// ---------- Navigation ----------

const VIEW_META = {
  overview: ["Overview", "Training volume, consistency, and trends"],
  monthly: ["Training", "Monthly progress vs previous month & last year"],
  places: ["Places & Heatmap", "Explore every route, hotspot, and region you have visited"],
  activities: ["Activities", "Browse all sessions, GPS routes, and per-second telemetry"],
  photos: ["Photos", "Local gallery of your Strava activity photos"],
  records: ["Records & Personal Bests", "All-time and yearly PRs, best efforts, and top achievements by sport"],
  health: ["Health", "Daily HRV, resting heart rate, sleep, Body Battery, stress, and steps from Garmin Connect"],
  insights: ["AI Coach Insights", "Manual AI coaching feedback across 7-day, 30-day, and 365-day training windows"],
  sync: ["Sync & API Control Panel", "Incremental Strava sync, rate limits, and archive health"],
  settings: ["Settings", "Appearance, units of measurement, default sport, and sync preferences"],
};

function switchView(viewName, { skipActivitiesLoad = false } = {}) {
  if (viewName === "insights" && state.settings.ai_configured !== true) {
    viewName = "monthly";
  }
  if (viewName === "health" && state.settings.garmin_configured !== true) {
    viewName = "monthly";
  }
  if (viewName === "photos" && state.settings.photos_enabled !== true) {
    viewName = "monthly";
  }
  if (state.view === "photos" && viewName !== "photos") {
    // Release decoded gallery image memory when leaving Photos tab
    const galleryEl = document.getElementById("photos-gallery");
    if (galleryEl) galleryEl.innerHTML = "";
  }
  state.view = viewName;
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `view-${viewName}`);
  });
  const [title, subtitle] = VIEW_META[viewName] || ["PeakPulse", ""];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = subtitle;

  const hideFilters = viewName === "sync" || viewName === "settings";
  const filters = document.getElementById("global-filters");
  filters.style.visibility = hideFilters ? "hidden" : "visible";
  const isMonthly = viewName === "monthly";
  const isInsights = viewName === "insights";
  const isRecords = viewName === "records";
  const isHealth = viewName === "health";
  const showGlobalSport = !isMonthly && !isInsights && !isRecords && !isHealth && !hideFilters;
  const showGlobalYear = !isMonthly && !isInsights && !isHealth && !hideFilters;
  document.getElementById("monthly-topbar-controls").style.display = isMonthly ? "flex" : "none";
  document.getElementById("insights-topbar-controls").style.display = isInsights ? "flex" : "none";
  document.getElementById("records-topbar-controls").style.display = isRecords ? "flex" : "none";
  document.getElementById("health-topbar-controls").style.display = isHealth ? "flex" : "none";
  document.getElementById("filter-sport").style.display = showGlobalSport ? "" : "none";
  document.getElementById("filter-year").style.display = showGlobalYear ? "" : "none";
  updateAskCoachButtonVisibility();

  if (viewName === "overview") {
    loadOverview().catch(console.error);
  } else if (viewName === "monthly") {
    loadMonthly().catch(console.error);
  } else if (viewName === "places") {
    const currentKey = `${state.sport}|${state.year}`;
    state.placesNeedsFit = true;
    if (state.mapData && state.loadedMapFilterKey === currentKey && state.placesMap) {
      requestAnimationFrame(() => {
        if (state.view !== "places" || !state.placesMap) return;
        state.placesMap.invalidateSize({ animate: false, pan: false });
        fitAllPlaces(false);
      });
    } else {
      loadPlacesMap().catch(console.error);
    }
  } else if (viewName === "activities") {
    closeActivityDetail();
    if (!skipActivitiesLoad) {
      loadActivities().catch(console.error);
    }
  } else if (viewName === "photos") {
    loadPhotos().catch(console.error);
  } else if (viewName === "records") {
    loadRecords().catch(console.error);
  } else if (viewName === "health") {
    loadHealth().catch(console.error);
  } else if (viewName === "insights") {
    loadInsights().catch(console.error);
  } else if (viewName === "sync") {
    loadStatus().catch(console.error);
  } else if (viewName === "settings") {
    loadSettingsView().catch(console.error);
  }
  setTimeout(() => {
    Object.values(state.charts).forEach((ch) => ch && ch.resize());
  }, 60);
}

// ---------- Overview ----------

async function loadOverview() {
  const seq = ++state.reqSeq.overview;
  const params = new URLSearchParams();
  if (state.sport && state.sport !== "All") params.set("sport", state.sport);
  if (state.year) params.set("year", state.year);

  const data = await apiGet(`/api/overview?${params.toString()}`);
  if (seq !== state.reqSeq.overview) return;
  state.overviewData = data;
  populateFilterDropdowns(data.filters);
  renderOverviewKpis(data.kpis);
  renderOverviewCharts(data);
}

function populateSportDropdown(sports) {
  const sportSel = document.getElementById("filter-sport");
  sportSel.innerHTML = `<option value="All">All Sports</option>`;
  sports.forEach((sp) => {
    const opt = document.createElement("option");
    opt.value = sp;
    opt.textContent = sp;
    sportSel.appendChild(opt);
  });
  if (state.sport !== "All" && !sports.includes(state.sport)) {
    state.sport = "All";
  }
  sportSel.value = state.sport;
}

function populateFilterDropdowns(filters) {
  if (filters.available_sports.length > 0) {
    state.allSports = filters.available_sports;
    populateSportDropdown(state.allSports);
    populateSettingsSportDropdown(state.allSports);
  }
  const yearSel = document.getElementById("filter-year");
  if (yearSel.options.length <= 1 && filters.available_years.length > 0) {
    filters.available_years.forEach((yr) => {
      const opt = document.createElement("option");
      opt.value = String(yr);
      opt.textContent = String(yr);
      yearSel.appendChild(opt);
    });
  }
}

function renderOverviewKpis(kpis) {
  updateStaticUnitLabels();
  document.getElementById("kpi-count").textContent = fmtNumber(kpis.total_activities);
  document.getElementById("kpi-longest").textContent = `Longest: ${fmtDist(kpis.longest_distance_km, 1)}`;
  document.getElementById("kpi-distance").textContent = fmtDist(kpis.total_distance_km, 1);
  document.getElementById("kpi-elevation").textContent = fmtElev(kpis.total_elevation_m);
  document.getElementById("kpi-time").textContent = `${fmtNumber(kpis.total_moving_hours, 1)} h`;
  document.getElementById("kpi-hr").textContent = kpis.avg_heartrate ? `${kpis.avg_heartrate} bpm` : "—";
}

function renderOverviewCharts(data) {
  if (typeof window.echarts === "undefined") return;
  const c = getThemeColors();
  const du = distUnit();
  const eu = elevUnit();

  // 1. Monthly Volume
  const monthlyChart = getChart("chart-monthly");
  monthlyChart.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, textStyle: { color: c.muted } },
    grid: { left: 48, right: 50, top: 36, bottom: 28 },
    xAxis: {
      type: "category",
      data: data.monthly.map((m) => m.month),
      axisLabel: { color: c.muted, fontSize: 11 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: [
      {
        type: "value",
        name: du,
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { lineStyle: { color: c.grid, type: "dashed" } },
      },
      {
        type: "value",
        name: `elev (${eu})`,
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: `Distance (${du})`,
        type: "bar",
        data: data.monthly.map((m) => Number(convDist(m.distance_km).toFixed(1))),
        itemStyle: { color: c.orange, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: `Elevation (${eu})`,
        type: "line",
        yAxisIndex: 1,
        smooth: true,
        showSymbol: false,
        data: data.monthly.map((m) => Math.round(convElev(m.elevation_m))),
        itemStyle: { color: c.cyan },
        lineStyle: { width: 2.2, color: c.cyan },
      },
    ],
  });

  // 2. Yearly Progression
  const yearlyChart = getChart("chart-yearly");
  yearlyChart.setOption({
    tooltip: axisTooltip(c, {
      formatter: (params) => {
        const p = params[0];
        const row = data.yearly[p.dataIndex];
        return `<strong>${row.year}</strong><br/>Distance: ${fmtDist(row.distance_km, 1)}<br/>Activities: ${row.count}<br/>Elevation: ${fmtElev(row.elevation_m)}`;
      },
    }),
    grid: { left: 52, right: 20, top: 24, bottom: 28 },
    xAxis: {
      type: "category",
      data: data.yearly.map((y) => y.year),
      axisLabel: { color: c.muted },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: {
      type: "value",
      name: du,
      nameTextStyle: { color: c.muted },
      axisLabel: { color: c.muted },
      splitLine: { lineStyle: { color: c.grid, type: "dashed" } },
    },
    series: [
      {
        name: `Distance (${du})`,
        type: "bar",
        barMaxWidth: 42,
        data: data.yearly.map((y) => Number(convDist(y.distance_km).toFixed(1))),
        itemStyle: { color: c.orange, borderRadius: [6, 6, 0, 0] },
      },
    ],
  });

  // 3. Calendar Heatmap
  const hmYear = data.filters.heatmap_year;
  document.getElementById("heatmap-year-label").textContent = `Daily distance (${hmYear})`;
  const hmData = data.heatmap.map((d) => [d.date, Number(convDist(d.distance_km).toFixed(1))]);
  const maxDist = Math.max(isImperial() ? 6 : 10, ...hmData.map((d) => d[1]));
  const heatmapChart = getChart("chart-heatmap");
  heatmapChart.setOption({
    tooltip: {
      backgroundColor: c.tooltipBg,
      borderColor: c.grid,
      borderWidth: 1,
      textStyle: { color: c.text, fontSize: 12.5 },
      formatter: (p) => `${p.value[0]}<br/><strong>${p.value[1]} ${du}</strong>`,
    },
    visualMap: {
      min: 0,
      max: Math.ceil(maxDist),
      show: false,
      inRange: {
        color: [c.heatmapEmpty, "#fed7aa", "#fb923c", "#fc4c02", "#b91c1c"],
      },
    },
    calendar: {
      top: 28,
      left: 36,
      right: 16,
      bottom: 10,
      cellSize: ["auto", 16],
      range: String(hmYear),
      itemStyle: { borderWidth: 2, borderColor: c.surface, color: c.heatmapEmpty },
      splitLine: { show: false },
      yearLabel: { show: false },
      dayLabel: { color: c.muted, fontSize: 10 },
      monthLabel: { color: c.muted, fontSize: 11 },
    },
    series: [
      {
        type: "heatmap",
        coordinateSystem: "calendar",
        data: hmData,
      },
    ],
  });

  // 4. Sport Breakdown
  const sportsHint = document.getElementById("overview-sports-hint");
  if (sportsHint) {
    const scopeLabel = data.filters.year ? String(data.filters.year) : "All Years";
    sportsHint.textContent = `Share of activities (${scopeLabel})`;
  }
  const sportsChart = getChart("chart-sports");
  const palette = [c.orange, c.cyan, "#6366f1", "#10b981", "#f59e0b", "#ec4899"];
  const sportItems = (data.sport_breakdown || []).map((s) => ({ name: s.sport, value: s.count }));
  const totalSportsCount = sportItems.reduce((acc, s) => acc + s.value, 0);
  const sportMap = Object.fromEntries(sportItems.map((s) => [s.name, s.value]));
  sportsChart.setOption(
    {
      tooltip: {
        trigger: "item",
        backgroundColor: c.tooltipBg,
        borderColor: c.grid,
        borderWidth: 1,
        textStyle: { color: c.text, fontSize: 12.5 },
        formatter: "{b}: {c} ({d}%)",
      },
      title: {
        text: fmtNumber(totalSportsCount),
        subtext: totalSportsCount === 1 ? "activity" : "activities",
        left: "31.5%",
        top: "42%",
        textAlign: "center",
        itemGap: 2,
        textStyle: { color: c.text, fontSize: 20, fontWeight: 700 },
        subtextStyle: { color: c.muted, fontSize: 11.5 },
      },
      legend: {
        type: "scroll",
        orient: "vertical",
        left: "56%",
        top: "middle",
        itemWidth: 11,
        itemHeight: 11,
        itemGap: 12,
        icon: "roundRect",
        formatter: (name) => {
          const val = sportMap[name] ?? 0;
          const pct = totalSportsCount ? ((val / totalSportsCount) * 100).toFixed(1) : "0.0";
          return `{name|${name}}{val|${fmtNumber(val)}}{pct|${pct}%}`;
        },
        textStyle: {
          rich: {
            name: { color: c.text, fontSize: 12.5, fontWeight: 500, width: 92 },
            val: { color: c.text, fontSize: 12.5, fontWeight: 600, align: "right", width: 46 },
            pct: { color: c.muted, fontSize: 11.5, align: "right", width: 46 },
          },
        },
      },
      color: palette,
      series: [
        {
          type: "pie",
          radius: ["56%", "82%"],
          center: ["32%", "50%"],
          minAngle: 5,
          itemStyle: { borderRadius: 6, borderColor: c.surface, borderWidth: 2 },
          label: { show: false },
          labelLine: { show: false },
          emphasis: { scale: true, scaleSize: 5 },
          data: sportItems,
        },
      ],
    },
    true,
  );

  // 5. Annual Relative Effort (Monthly Load + 3-Month Trend)
  const re = data.relative_effort || { year: hmYear, total_effort: 0, source: "", months: [] };
  const effortHint = document.getElementById("overview-effort-hint");
  if (effortHint) {
    effortHint.textContent = `${re.year} · Total: ${fmtNumber(re.total_effort)} (${re.source})`;
  }
  const effortChart = getChart("chart-effort");
  effortChart.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, textStyle: { color: c.muted } },
    grid: { left: 48, right: 20, top: 36, bottom: 28 },
    xAxis: {
      type: "category",
      data: (re.months || []).map((m) => m.label),
      axisLabel: { color: c.muted, fontSize: 11 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: {
      type: "value",
      name: "effort",
      nameTextStyle: { color: c.muted },
      axisLabel: { color: c.muted },
      splitLine: { lineStyle: { color: c.grid, type: "dashed" } },
    },
    series: [
      {
        name: "Relative Effort",
        type: "bar",
        barMaxWidth: 32,
        data: (re.months || []).map((m) => m.effort),
        itemStyle: { color: c.orange, borderRadius: [5, 5, 0, 0] },
      },
      {
        name: "3-Month Trend",
        type: "line",
        smooth: true,
        showSymbol: false,
        connectNulls: true,
        data: (re.months || []).map((m) => m.rolling_3m),
        itemStyle: { color: c.cyan },
        lineStyle: { width: 2.4, color: c.cyan },
      },
    ],
  });
}

// ---------- Monthly Dashboard ----------

function fmtDelta(curr, prev, unit = "", decimals = 1, prevLabel = "prev") {
  if (prev === null || prev === undefined) return "—";
  const diff = curr - prev;
  if (prev === 0 && curr === 0) return `0${unit} vs ${prevLabel}`;
  const sign = diff > 0 ? "+" : "";
  const cls = diff > 0 ? "delta-pos" : diff < 0 ? "delta-neg" : "";
  const pct = prev > 0 ? ` (${sign}${((diff / prev) * 100).toFixed(0)}%)` : "";
  return `<span class="${cls}">${sign}${fmtNumber(diff, decimals)}${unit}${pct}</span> vs ${prevLabel}`;
}

function populateMonthlySportDropdown(sports) {
  const sel = document.getElementById("monthly-sport");
  sel.innerHTML = `<option value="All">All Sports</option>`;
  sports.forEach((sp) => {
    const opt = document.createElement("option");
    opt.value = sp;
    opt.textContent = sp;
    sel.appendChild(opt);
  });
  if (state.monthlySport !== "All" && !sports.includes(state.monthlySport)) {
    state.monthlySport = "All";
  }
  sel.value = state.monthlySport;
}

async function loadMonthly() {
  const seq = ++state.reqSeq.monthly;
  const params = new URLSearchParams();
  if (state.month) params.set("month", state.month);
  if (state.monthlySport && state.monthlySport !== "All") params.set("sport", state.monthlySport);

  const data = await apiGet(`/api/monthly?${params.toString()}`);
  if (seq !== state.reqSeq.monthly) return;

  // Restrict Monthly's own sport selector to sports actually performed in the selected month
  const monthSports = (data.sport_breakdown || []).map((s) => s.sport);
  if (state.monthlySport !== "All" && !monthSports.includes(state.monthlySport)) {
    state.monthlySport = "All";
    populateMonthlySportDropdown(monthSports);
    return loadMonthly();
  }
  populateMonthlySportDropdown(monthSports);

  state.monthlyData = data;
  state.month = data.month;
  state.availableMonths = data.available_months || [];

  const sel = document.getElementById("filter-month");
  sel.innerHTML = "";
  const months = state.availableMonths.includes(data.month)
    ? state.availableMonths
    : [data.month, ...state.availableMonths];
  months.forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = fmtMonthLabel(m);
    if (m === data.month) opt.selected = true;
    sel.appendChild(opt);
  });

  const idx = months.indexOf(data.month);
  document.getElementById("month-prev").disabled = idx < 0 || idx >= months.length - 1;
  document.getElementById("month-next").disabled = idx <= 0;

  renderMonthlyKpis(data);
  renderMonthlyCharts(data);
  renderMonthlySessions(data.sessions || []);
}

function renderMonthlyKpis(data) {
  const mode = state.monthlyCompare;
  const useYoy = mode === "yoy";
  const showCompare = mode !== "none";
  const refKpis = useYoy ? data.yoy_kpis : data.prev_kpis;
  const refLabel = fmtMonthLabel(useYoy ? data.yoy_month : data.prev_month, true);

  document.getElementById("m-kpi-count").textContent = fmtNumber(data.kpis.count);
  document.getElementById("m-kpi-distance").textContent = fmtDist(data.kpis.distance_km, 1);
  document.getElementById("m-kpi-elevation").textContent = fmtElev(data.kpis.elevation_m);
  document.getElementById("m-kpi-time").textContent = `${fmtNumber(data.kpis.moving_hours, 1)} h`;
  document.getElementById("m-kpi-hr").textContent = data.kpis.avg_hr ? `${data.kpis.avg_hr} bpm` : "—";

  if (!showCompare) {
    document.getElementById("m-kpi-count-delta").textContent = "Sessions logged";
    document.getElementById("m-kpi-distance-delta").textContent = isImperial() ? "Miles logged" : "Kilometers logged";
    document.getElementById("m-kpi-elevation-delta").textContent = isImperial() ? "Vertical feet" : "Vertical meters";
    document.getElementById("m-kpi-time-delta").textContent = "Active hours";
    document.getElementById("m-kpi-hr-delta").textContent = "Beats per minute";
    return;
  }

  document.getElementById("m-kpi-count-delta").innerHTML = fmtDelta(data.kpis.count, refKpis.count, "", 0, refLabel);
  document.getElementById("m-kpi-distance-delta").innerHTML = fmtDelta(convDist(data.kpis.distance_km), convDist(refKpis.distance_km), ` ${distUnit()}`, 1, refLabel);
  document.getElementById("m-kpi-elevation-delta").innerHTML = fmtDelta(convElev(data.kpis.elevation_m), convElev(refKpis.elevation_m), ` ${elevUnit()}`, 0, refLabel);
  document.getElementById("m-kpi-time-delta").innerHTML = fmtDelta(data.kpis.moving_hours, refKpis.moving_hours, " h", 1, refLabel);
  document.getElementById("m-kpi-hr-delta").textContent = refKpis.avg_hr
    ? `${refLabel}: ${refKpis.avg_hr} bpm`
    : `No HR data in ${refLabel}`;
}

function fmtZoneDuration(seconds) {
  if (!seconds || seconds <= 0) return "0m";
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m`;
  return `${s}s`;
}

function renderMonthlyHrZones(hrZones) {
  const badge = document.getElementById("m-zones-badge");
  const body = document.getElementById("m-zones-body");
  if (!badge || !body) return;

  if (!hrZones || !hrZones.total_seconds) {
    badge.className = "badge badge-idle";
    badge.textContent = "No HR data";
    body.innerHTML = `<div class="hr-zones-empty muted">No heart rate data available for this month.</div>`;
    return;
  }

  const pol = hrZones.polarization || { easy_pct: 0, tempo_pct: 0, hard_pct: 0 };
  const intensityPct = Math.max(0, 100 - pol.easy_pct);
  let badgeTone = "badge-cyan";
  if (pol.easy_pct >= 70) badgeTone = "badge-ok";
  else if (pol.tempo_pct >= 35) badgeTone = "badge-warn";

  badge.className = `badge ${badgeTone}`;
  badge.textContent = `${pol.easy_pct}% Easy · ${pol.tempo_pct}% Tempo · ${pol.hard_pct}% Hard`;

  const stackedSegs = (hrZones.zones || [])
    .filter((z) => z.pct > 0)
    .map(
      (z) =>
        `<div class="hr-zones-stacked-seg" style="width:${z.pct}%;background:${z.color}" title="${z.zone} ${z.name} (${z.bpm_range}): ${fmtZoneDuration(z.seconds)} (${z.pct}%)"></div>`
    )
    .join("");

  const rowsHtml = (hrZones.zones || [])
    .map(
      (z) => `
      <div class="hr-zone-row">
        <div class="hr-zone-label">
          <span class="hr-zone-code">${escapeHtml(z.zone)}</span>
          <span class="hr-zone-name">${escapeHtml(z.name)}</span>
          <span class="hr-zone-bpm">${escapeHtml(z.bpm_range)}</span>
        </div>
        <div class="hr-zone-track">
          <div class="hr-zone-fill" style="width:${Math.min(100, z.pct)}%;background:${z.color}"></div>
        </div>
        <div class="hr-zone-val">
          <strong>${fmtZoneDuration(z.seconds)}</strong> (${Math.round(z.pct)}%)
        </div>
      </div>`
    )
    .join("");

  const srcParts = [];
  if (hrZones.stream_sessions > 0) srcParts.push(`${hrZones.stream_sessions} per-sec streams`);
  if (hrZones.fallback_sessions > 0) srcParts.push(`${hrZones.fallback_sessions} avg HR`);

  body.innerHTML = `
    <div class="hr-zones-stacked-wrap">
      <div class="hr-zones-stacked">${stackedSegs}</div>
      <div class="hr-zones-split-labels">
        <span>Z1–Z2 Aerobic Base (${pol.easy_pct}%)</span>
        <span>Z3–Z5 Intensity (${intensityPct}%)</span>
      </div>
    </div>
    <div class="hr-zones-rows">${rowsHtml}</div>
    <div class="hr-zones-footer">
      <span>Max HR ref: <strong>${hrZones.max_hr_ref} bpm</strong></span>
      <span>${fmtZoneDuration(hrZones.total_seconds)} tracked · ${srcParts.join(" + ")}</span>
    </div>
  `;
}

function renderMonthlyCharts(data) {
  if (typeof window.echarts === "undefined") return;
  const c = getThemeColors();

  // 1. Cumulative Distance Curve (stop current month line at today's day)
  const currShort = fmtMonthLabel(data.month, true);
  const prevShort = fmtMonthLabel(data.prev_month, true);
  const yoyShort = fmtMonthLabel(data.yoy_month, true);
  const mode = state.monthlyCompare;
  const now = new Date();
  const todayYm = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  const isCurrentMonth = data.month === todayYm;
  const todayDay = now.getDate();

  const cumHintMap = {
    none: `Cumulative distance (${currShort})`,
    prev: `${currShort} vs ${prevShort}`,
    yoy: `${currShort} vs ${yoyShort}`,
    both: `${currShort} vs ${prevShort} & ${yoyShort}`,
  };
  document.getElementById("m-cum-hint").textContent = cumHintMap[mode] || currShort;

  const cumSeries = [
    {
      name: currShort,
      type: "line",
      smooth: true,
      showSymbol: false,
      data: data.daily.map((d) => (isCurrentMonth && d.day > todayDay ? null : Number(convDist(d.cum_distance_km).toFixed(1)))),
      lineStyle: { color: c.orange, width: 2.8 },
      itemStyle: { color: c.orange },
      areaStyle: { color: "rgba(252, 76, 2, 0.10)" },
    },
  ];
  if (mode === "prev" || mode === "both") {
    cumSeries.push({
      name: prevShort,
      type: "line",
      smooth: true,
      showSymbol: false,
      data: data.daily.map((d) => Number(convDist(d.prev_cum_distance_km).toFixed(1))),
      lineStyle: { color: c.cyan, width: 2, type: "dashed" },
      itemStyle: { color: c.cyan },
    });
  }
  if (mode === "yoy" || mode === "both") {
    cumSeries.push({
      name: yoyShort,
      type: "line",
      smooth: true,
      showSymbol: false,
      data: data.daily.map((d) => Number(convDist(d.yoy_cum_distance_km).toFixed(1))),
      lineStyle: { color: c.slate, width: 1.6, type: "dotted" },
      itemStyle: { color: c.slate },
    });
  }

  const du = distUnit();
  const eu = elevUnit();
  const su = speedUnit();

  const cumChart = getChart("chart-m-cumulative");
  cumChart.clear();
  cumChart.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, textStyle: { color: c.muted }, lineStyle: { type: "solid" } },
    grid: { left: 48, right: 20, top: 36, bottom: 28 },
    xAxis: {
      type: "category",
      data: data.daily.map((d) => d.label),
      axisLabel: { color: c.muted, fontSize: 11 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: {
      type: "value",
      name: du,
      nameTextStyle: { color: c.muted },
      axisLabel: { color: c.muted },
      splitLine: { lineStyle: { color: c.grid, type: "dashed" } },
    },
    series: cumSeries,
  });

  // 2. Daily Volume
  const dailyChart = getChart("chart-m-daily");
  dailyChart.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, textStyle: { color: c.muted } },
    grid: { left: 46, right: 48, top: 36, bottom: 28 },
    xAxis: {
      type: "category",
      data: data.daily.map((d) => d.label),
      axisLabel: { color: c.muted, fontSize: 11 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: [
      {
        type: "value",
        name: du,
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { lineStyle: { color: c.grid, type: "dashed" } },
      },
      {
        type: "value",
        name: `elev (${eu})`,
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: `Distance (${du})`,
        type: "bar",
        data: data.daily.map((d) => Number(convDist(d.distance_km).toFixed(1))),
        itemStyle: { color: c.orange, borderRadius: [3, 3, 0, 0] },
      },
      {
        name: `Elevation (${eu})`,
        type: "line",
        yAxisIndex: 1,
        smooth: true,
        showSymbol: false,
        data: data.daily.map((d) => Math.round(convElev(d.elevation_m))),
        itemStyle: { color: c.cyan },
        lineStyle: { color: c.cyan, width: 2 },
      },
    ],
  });

  // 3. Heart Rate Zones (Z1-Z5) & Polarization
  renderMonthlyHrZones(data.hr_zones);

  // 4. Session Speed & HR
  const chronological = [...(data.sessions || [])].reverse();
  const trendChart = getChart("chart-m-trend");
  trendChart.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, textStyle: { color: c.muted } },
    grid: { left: 46, right: 48, top: 36, bottom: 28 },
    xAxis: {
      type: "category",
      data: chronological.map((s) => fmtDateShort(s.start_date_local).slice(5)),
      axisLabel: { color: c.muted, fontSize: 11 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: [
      {
        type: "value",
        name: su,
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { lineStyle: { color: c.grid, type: "dashed" } },
      },
      {
        type: "value",
        name: "bpm",
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: `Avg Speed (${su})`,
        type: "line",
        smooth: true,
        showSymbol: false,
        data: chronological.map((s) => (s.speed_kmh != null ? Number(convSpeedKmh(s.speed_kmh).toFixed(2)) : null)),
        itemStyle: { color: c.orange },
        lineStyle: { color: c.orange, width: 2 },
      },
      {
        name: "Avg HR (bpm)",
        type: "line",
        yAxisIndex: 1,
        smooth: true,
        showSymbol: false,
        data: chronological.map((s) => s.average_heartrate),
        itemStyle: { color: c.cyan },
        lineStyle: { color: c.cyan, width: 2 },
      },
    ],
  });
}

function renderMonthlySessions(sessions) {
  document.getElementById("m-sessions-count").textContent = `${sessions.length} sessions`;
  const tbody = document.getElementById("m-sessions-tbody");
  tbody.innerHTML = "";
  if (!sessions.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="muted" style="text-align:center;padding:22px;">No activities recorded in this month.</td></tr>`;
    return;
  }
  sessions.forEach((act) => {
    const tr = document.createElement("tr");
    tr.className = "clickable";
    const badges = [];
    if (act.has_details) badges.push(`<span class="badge badge-ok">Details</span>`);
    if (act.has_streams) badges.push(`<span class="badge badge-cyan">Telemetry</span>`);
    if (!badges.length) badges.push(`<span class="badge badge-idle">Summary</span>`);
    const cityCell = act.start_city
      ? escapeHtml(act.start_city)
      : (act.start_lat !== null && act.start_lat !== undefined ? "…" : "—");
    const cellKey = (act.start_lat !== null && act.start_lat !== undefined)
      ? `${act.start_lat.toFixed(2)},${act.start_lng.toFixed(2)}`
      : "";

    tr.innerHTML = `
      <td>${fmtDateShort(act.start_date_local)}</td>
      <td><strong>${escapeHtml(act.name || "Untitled")}</strong></td>
      <td class="muted" data-city-cell="${cellKey}" title="${escapeHtml(act.start_place || "")}">${cityCell}</td>
      <td><span class="badge badge-sport">${escapeHtml(act.sport)}</span></td>
      <td class="num">${fmtDist(act.distance_km, 2)}</td>
      <td class="num">${fmtDuration(act.moving_time)}</td>
      <td class="num">${fmtPaceOrSpeed(act.average_speed, act.sport)}</td>
      <td class="num">${fmtElev(act.elevation_m)}</td>
      <td class="num">${act.average_heartrate ? `${act.average_heartrate} bpm` : "—"}</td>
      <td><div class="badge-group">${badges.join("")}</div></td>
    `;
    tr.addEventListener("click", () => {
      openActivityFromView(act.id, "monthly");
    });
    tbody.appendChild(tr);
  });
  resolveMissingActivityCities(sessions);
}

async function resolveMissingActivityCities(items) {
  const runId = ++state.tableCityResolveRunId;
  const seen = new Set();
  const toResolve = [];
  for (const act of items) {
    if (act.start_city || act.start_lat === null || act.start_lat === undefined) continue;
    const key = `${act.start_lat.toFixed(2)},${act.start_lng.toFixed(2)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    toResolve.push({ key, lat: act.start_lat, lng: act.start_lng });
  }
  for (const item of toResolve) {
    if (runId !== state.tableCityResolveRunId) return;
    try {
      const res = await apiPost("/api/map/resolve-place", { lat: item.lat, lng: item.lng });
      if (runId !== state.tableCityResolveRunId) return;
      if (res && res.label) {
        const city = res.label.split(",")[0].trim() || res.label;
        document.querySelectorAll(`[data-city-cell="${item.key}"]`).forEach((td) => {
          td.textContent = city;
          td.title = res.label;
        });
      }
      if (!res.cached) {
        await new Promise((r) => setTimeout(r, 1100));
      }
    } catch {
      return;
    }
  }
}

// ---------- Places & Heatmap ----------

const BASEMAPS = {
  dark: {
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attr: "&copy; OpenStreetMap contributors",
  },
  light: {
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attr: "&copy; OpenStreetMap contributors",
  },
  satellite: {
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attr: "Tiles &copy; Esri",
  },
  topo: {
    url: "https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
    attr: "&copy; OpenTopoMap",
  },
};

const SPORT_COLORS = {
  Run: "#fc4c02",
  TrailRun: "#ea580c",
  Ride: "#06b6d4",
  Walk: "#16a34a",
  Hike: "#10b981",
  Swim: "#2563eb",
  Kayaking: "#9333ea",
};

const YEAR_PALETTE = [
  "#6366f1",
  "#2563eb",
  "#06b6d4",
  "#10b981",
  "#84cc16",
  "#eab308",
  "#f97316",
  "#ef4444",
  "#ec4899",
];

function getYearColor(yr) {
  const idx = Math.max(0, (yr || 2018) - 2018) % YEAR_PALETTE.length;
  return YEAR_PALETTE[idx];
}

function getRouteColor(route) {
  if (state.mapColorBy === "sport") {
    return SPORT_COLORS[route.sport] || "#f59e0b";
  }
  if (state.mapColorBy === "year") {
    return getYearColor(route.year);
  }
  return "#ff5e1a";
}

function getPlaceMarkerColor(place) {
  if (state.mapColorBy === "sport") {
    return SPORT_COLORS[place.top_sport] || "#f59e0b";
  }
  if (state.mapColorBy === "year") {
    return getYearColor(place.last_year);
  }
  return "#06a7c7";
}

function updateMapColorLegend(data) {
  const box = document.getElementById("map-color-legend");
  if (!box) return;
  if (!data || state.mapColorBy === "glow") {
    box.innerHTML = "";
    return;
  }
  if (state.mapColorBy === "sport") {
    const sports = [...new Set((data.routes || []).map((r) => r.sport))];
    box.innerHTML = sports
      .map((sp) => {
        const col = SPORT_COLORS[sp] || "#f59e0b";
        return `<span class="map-legend-item"><span class="map-legend-swatch" style="background:${col}"></span>${escapeHtml(sp)}</span>`;
      })
      .join("");
    return;
  }
  if (state.mapColorBy === "year") {
    const years = [...new Set((data.routes || []).map((r) => r.year).filter(Boolean))].sort();
    box.innerHTML = years
      .map((yr) => {
        const col = getYearColor(yr);
        return `<span class="map-legend-item"><span class="map-legend-swatch" style="background:${col}"></span>${yr}</span>`;
      })
      .join("");
  }
}

function ensurePlacesMap() {
  if (typeof window.L === "undefined") return null;
  const mapEl = document.getElementById("places-map");
  if (!mapEl) return null;
  if (!state.placesMap) {
    state.placesCanvasRenderer = L.canvas({ padding: 0.35 });
    state.placesMap = L.map(mapEl, {
      zoomControl: true,
      preferCanvas: true,
      renderer: state.placesCanvasRenderer,
    }).setView([45.4642, 9.19], 10);
    setPlacesBasemap(state.mapBasemap);

    if (typeof ResizeObserver !== "undefined" && !state.placesResizeObserver) {
      state.placesResizeObserver = new ResizeObserver(() => {
        if (state.view !== "places" || !state.placesMap) return;
        if (mapEl.clientWidth <= 0 || mapEl.clientHeight <= 0) return;
        state.placesMap.invalidateSize({ animate: false, pan: false });
        if (state.placesNeedsFit && state.mapData) {
          fitAllPlaces(false);
        }
      });
      state.placesResizeObserver.observe(mapEl);
    }
  }
  return state.placesMap;
}

function setPlacesBasemap(styleKey) {
  state.mapBasemap = styleKey;
  const mapEl = document.getElementById("places-map");
  if (mapEl) {
    mapEl.classList.remove("basemap-dark", "basemap-light");
    if (styleKey === "dark") mapEl.classList.add("basemap-dark");
    if (styleKey === "light") mapEl.classList.add("basemap-light");
  }
  if (!state.placesMap) return;
  if (state.placesTileLayer) {
    state.placesMap.removeLayer(state.placesTileLayer);
  }
  const cfg = BASEMAPS[styleKey] || BASEMAPS.dark;
  state.placesTileLayer = L.tileLayer(cfg.url, {
    attribution: cfg.attr,
    maxZoom: 18,
  }).addTo(state.placesMap);
}

async function loadPlacesMap() {
  const seq = ++state.reqSeq.places;
  const params = new URLSearchParams();
  if (state.sport && state.sport !== "All") params.set("sport", state.sport);
  if (state.year) params.set("year", state.year);

  const data = await apiGet(`/api/map?${params.toString()}`);
  if (seq !== state.reqSeq.places) return;
  state.mapData = data;
  state.loadedMapFilterKey = `${state.sport}|${state.year}`;

  document.getElementById("p-kpi-tracks").textContent = fmtNumber(data.stats.gps_activities);
  document.getElementById("p-kpi-places").textContent = fmtNumber(data.stats.places_count);
  document.getElementById("p-kpi-furthest").textContent = fmtDist(data.stats.furthest_from_home_km, 0);
  document.getElementById("p-kpi-cells").textContent = fmtNumber(data.stats.heat_cells);

  renderPlacesList(data.places || []);
  renderPlacesLayers(data, true);
  resolveMissingPlaceNames(data.places || []);
}

function clearPlacesLayers() {
  if (!state.placesMap) return;
  if (state.placesHeatLayer) {
    state.placesMap.removeLayer(state.placesHeatLayer);
    state.placesHeatLayer = null;
  }
  if (state.placesRoutesLayer) {
    state.placesMap.removeLayer(state.placesRoutesLayer);
    state.placesRoutesLayer = null;
  }
  if (state.placesMarkersLayer) {
    state.placesMap.removeLayer(state.placesMarkersLayer);
    state.placesMarkersLayer = null;
  }
}

function renderPlacesLayers(data, autoFocus = false) {
  const map = ensurePlacesMap();
  if (!map || !data) return;
  clearPlacesLayers();
  updateMapColorLegend(data);

  const showHeat = state.mapMode === "heat" || state.mapMode === "both";
  const showRoutes = state.mapMode === "routes" || state.mapMode === "both";

  if (showHeat && typeof L.heatLayer === "function") {
    if (state.mapColorBy === "glow" && data.heat_points.length) {
      state.placesHeatLayer = L.heatLayer(data.heat_points, {
        radius: 14,
        blur: 18,
        maxZoom: 15,
        minOpacity: 0.32,
        gradient: {
          0.15: "#06b6d4",
          0.45: "#f59e0b",
          0.72: "#fc4c02",
          1.0: "#fff176",
        },
      }).addTo(map);
    } else if (data.routes && data.routes.length) {
      // Group heat layers by sport or year so each group glows in its own color
      const bucketsByColor = new Map();
      data.routes.forEach((rt) => {
        const col = getRouteColor(rt);
        let b = bucketsByColor.get(col);
        if (!b) {
          b = new Map();
          bucketsByColor.set(col, b);
        }
        for (const [ptLat, ptLng] of rt.coords) {
          const key = `${Math.round(ptLat * 1500)},${Math.round(ptLng * 1500)}`;
          b.set(key, (b.get(key) || 0) + 1);
        }
      });
      const heatGroup = L.layerGroup();
      bucketsByColor.forEach((cellMap, col) => {
        let maxV = 1;
        cellMap.forEach((v) => { if (v > maxV) maxV = v; });
        const logMax = Math.log1p(maxV) || 1;
        const pts = [];
        cellMap.forEach((v, k) => {
          const [la, ln] = k.split(",").map(Number);
          pts.push([la / 1500, ln / 1500, Math.log1p(v) / logMax]);
        });
        L.heatLayer(pts, {
          radius: 13,
          blur: 16,
          maxZoom: 15,
          minOpacity: 0.38,
          gradient: { 0.2: col, 0.7: col, 1.0: "#ffffff" },
        }).addTo(heatGroup);
      });
      heatGroup.addTo(map);
      state.placesHeatLayer = heatGroup;
    }
  }

  if (showRoutes && data.routes.length) {
    const group = L.layerGroup();
    const isCategorized = state.mapColorBy !== "glow";
    const opacity = state.mapMode === "both" ? (isCategorized ? 0.65 : 0.35) : 0.75;
    const weight = isCategorized ? 2.6 : 2.2;
    data.routes.forEach((rt) => {
      const poly = L.polyline(rt.coords, {
        renderer: state.placesCanvasRenderer,
        color: getRouteColor(rt),
        weight,
        opacity,
      });
      poly.on("click", (ev) => {
        const cityPart = rt.start_city ? ` • ${escapeHtml(rt.start_city)}` : "";
        L.popup()
          .setLatLng(ev.latlng)
          .setContent(
            `<strong>${escapeHtml(rt.name)}</strong><br/>` +
            `${escapeHtml(rt.sport)}${cityPart} • ${rt.date} • ${fmtDist(rt.distance_km, 1)}<br/>` +
            `<a href="#" data-open-activity="${rt.id}" style="color:#fc4c02;font-weight:600;">Open Telemetry &rarr;</a>`
          )
          .openOn(map);
      });
      poly.addTo(group);
    });
    group.addTo(map);
    state.placesRoutesLayer = group;
  }

  // Place cluster markers (colored consistently with selected Color mode)
  state.placeMarkersByRank = {};
  if (data.places && data.places.length) {
    const mGroup = L.layerGroup();
    data.places.forEach((pl) => {
      const label = pl.place_name || `${pl.lat.toFixed(2)}, ${pl.lng.toFixed(2)}`;
      const marker = L.circleMarker([pl.lat, pl.lng], {
        renderer: state.placesCanvasRenderer,
        radius: Math.min(13, 5 + Math.log1p(pl.count) * 1.4),
        color: "#ffffff",
        weight: 1.5,
        fillColor: getPlaceMarkerColor(pl),
        fillOpacity: 0.88,
      });
      const sportsSummary = formatPlaceSportsSummary(pl);
      marker.bindTooltip(
        `<strong>#${pl.rank} ${escapeHtml(label)}</strong><br/>${pl.count} activities • ${fmtDist(pl.distance_km, 0)}` +
        (sportsSummary ? `<br/>${escapeHtml(sportsSummary)}` : ""),
        { direction: "top" }
      );
      marker.on("click", () => map.flyTo([pl.lat, pl.lng], 13, { duration: 0.8 }));
      marker.addTo(mGroup);
      state.placeMarkersByRank[pl.rank] = marker;
    });
    mGroup.addTo(map);
    state.placesMarkersLayer = mGroup;
  }

  if (autoFocus) {
    state.placesNeedsFit = true;
    requestAnimationFrame(() => {
      if (state.view !== "places") return;
      fitAllPlaces(false);
    });
  }
}

function fitAllPlaces(animate = true) {
  if (!state.placesMap || !state.mapData) return;
  const mapEl = document.getElementById("places-map");
  if (!mapEl || state.view !== "places" || mapEl.clientWidth <= 0 || mapEl.clientHeight <= 0) {
    state.placesNeedsFit = true;
    return;
  }
  state.placesMap.invalidateSize({ animate: false, pan: false });

  const pts = [];
  if (state.mapData.routes && state.mapData.routes.length) {
    state.mapData.routes.forEach((rt) => {
      if (rt.coords && rt.coords.length) {
        pts.push(rt.coords[0]);
        pts.push(rt.coords[rt.coords.length - 1]);
        if (rt.coords.length > 2) pts.push(rt.coords[Math.floor(rt.coords.length / 2)]);
      }
    });
  } else if (state.mapData.places && state.mapData.places.length) {
    state.mapData.places.forEach((p) => pts.push([p.lat, p.lng]));
  }
  state.placesNeedsFit = false;
  if (!pts.length) return;
  if (pts.length === 1) {
    if (animate) state.placesMap.flyTo(pts[0], 13, { duration: 0.7 });
    else state.placesMap.setView(pts[0], 13, { animate: false });
  } else {
    const bounds = L.latLngBounds(pts);
    if (animate) state.placesMap.flyToBounds(bounds, { padding: [36, 36], duration: 0.8 });
    else state.placesMap.fitBounds(bounds, { padding: [36, 36], animate: false });
  }
}

function flyToHomeBase() {
  if (!state.placesMap || !state.mapData || !state.mapData.stats.home_lat) return;
  state.placesMap.flyTo(
    [state.mapData.stats.home_lat, state.mapData.stats.home_lng],
    12,
    { duration: 0.8 }
  );
}

function haversineKm(lat1, lng1, lat2, lng2) {
  const toRad = (deg) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return 6371.0 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

function formatPlaceSportsSummary(pl) {
  const sports = Array.isArray(pl.sports) && pl.sports.length
    ? pl.sports
    : pl.top_sport
      ? [{ sport: pl.top_sport, count: pl.count }]
      : [];
  if (!sports.length) return "";
  if (sports.length === 1) return sports[0].sport;
  return sports.map((s) => `${s.sport} (${s.count})`).join(", ");
}

function mergePlacesByName(places) {
  if (!Array.isArray(places) || places.length <= 1) return places || [];
  const merged = [];
  for (const raw of places) {
    const pl = {
      ...raw,
      sports: Array.isArray(raw.sports)
        ? raw.sports.map((s) => ({ ...s }))
        : raw.top_sport
          ? [{ sport: raw.top_sport, count: raw.count, distance_km: raw.distance_km }]
          : [],
      activity_ids: Array.isArray(raw.activity_ids) ? [...raw.activity_ids] : [],
      bounds: Array.isArray(raw.bounds) ? [...raw.bounds] : [raw.lat, raw.lng, raw.lat, raw.lng],
    };
    const normName = pl.place_name ? pl.place_name.trim().toLowerCase() : null;
    let target = null;
    if (normName) {
      target = merged.find(
        (ex) =>
          ex.place_name &&
          ex.place_name.trim().toLowerCase() === normName &&
          haversineKm(pl.lat, pl.lng, ex.lat, ex.lng) <= 80.0
      );
    }
    if (!target) {
      merged.push(pl);
    } else {
      const totalCount = target.count + pl.count;
      target.lat = Number(((target.lat * target.count + pl.lat * pl.count) / totalCount).toFixed(5));
      target.lng = Number(((target.lng * target.count + pl.lng * pl.count) / totalCount).toFixed(5));
      target.count = totalCount;
      target.distance_km = Number((target.distance_km + pl.distance_km).toFixed(1));
      target.elevation_m = Math.round((target.elevation_m || 0) + (pl.elevation_m || 0));

      const sportMap = new Map();
      for (const s of [...target.sports, ...pl.sports]) {
        const cur = sportMap.get(s.sport) || { sport: s.sport, count: 0, distance_km: 0 };
        cur.count += s.count || 0;
        cur.distance_km = Number((cur.distance_km + (s.distance_km || 0)).toFixed(1));
        sportMap.set(s.sport, cur);
      }
      target.sports = Array.from(sportMap.values()).sort(
        (a, b) => b.count - a.count || b.distance_km - a.distance_km || a.sport.localeCompare(b.sport)
      );
      target.top_sport = target.sports[0]?.sport || target.top_sport;

      const seenIds = new Set(target.activity_ids);
      for (const aid of pl.activity_ids) {
        if (!seenIds.has(aid)) {
          seenIds.add(aid);
          target.activity_ids.push(aid);
        }
      }
      if (pl.first_date && (!target.first_date || pl.first_date < target.first_date)) {
        target.first_date = pl.first_date;
      }
      if (pl.last_date && (!target.last_date || pl.last_date > target.last_date)) {
        target.last_date = pl.last_date;
      }
      const lastYr = Number((target.last_date || "").slice(0, 4));
      if (lastYr) target.last_year = lastYr;

      target.bounds = [
        Math.min(target.bounds[0], pl.bounds[0]),
        Math.min(target.bounds[1], pl.bounds[1]),
        Math.max(target.bounds[2], pl.bounds[2]),
        Math.max(target.bounds[3], pl.bounds[3]),
      ];
    }
  }

  merged.sort((a, b) => b.count - a.count || b.distance_km - a.distance_km);
  const home = merged[0];
  merged.forEach((pl, idx) => {
    pl.rank = idx + 1;
    pl.distance_from_home_km = home
      ? Number(haversineKm(home.lat, home.lng, pl.lat, pl.lng).toFixed(1))
      : 0;
  });
  return merged;
}

function buildPlaceActivitiesPanel(pl, routesById) {
  const panel = document.createElement("div");
  panel.className = "place-activities-panel";
  panel.addEventListener("click", (ev) => ev.stopPropagation());

  const ids = Array.isArray(pl.activity_ids) ? pl.activity_ids : [];
  const allActs = ids
    .map((id) => routesById.get(id))
    .filter(Boolean)
    .sort((a, b) => (b.date || "").localeCompare(a.date || "") || b.id - a.id);

  if (!allActs.length) {
    panel.innerHTML = `<div class="muted place-act-empty">No mapped activities in this area.</div>`;
    return panel;
  }

  let activeSport = "All";
  let visibleCount = 15;

  const sports = Array.isArray(pl.sports) ? pl.sports : [];
  let filterBar = null;
  if (sports.length > 1) {
    filterBar = document.createElement("div");
    filterBar.className = "place-act-filters";
    panel.appendChild(filterBar);
  }

  const listWrap = document.createElement("div");
  listWrap.className = "place-act-list";
  panel.appendChild(listWrap);

  const renderRows = () => {
    if (filterBar) {
      filterBar.innerHTML = "";
      const allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.className = `place-act-filter-btn${activeSport === "All" ? " active" : ""}`;
      allBtn.textContent = `All (${allActs.length})`;
      allBtn.addEventListener("click", () => {
        activeSport = "All";
        visibleCount = 15;
        renderRows();
      });
      filterBar.appendChild(allBtn);

      sports.forEach((s) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `place-act-filter-btn${activeSport === s.sport ? " active" : ""}`;
        const col = SPORT_COLORS[s.sport] || "#f59e0b";
        btn.innerHTML = `<span class="place-sport-dot" style="background:${col}"></span>${escapeHtml(s.sport)} (${s.count})`;
        btn.addEventListener("click", () => {
          activeSport = s.sport;
          visibleCount = 15;
          renderRows();
        });
        filterBar.appendChild(btn);
      });
    }

    const filtered = activeSport === "All"
      ? allActs
      : allActs.filter((a) => a.sport === activeSport);
    const slice = filtered.slice(0, visibleCount);

    listWrap.innerHTML = slice
      .map((act) => {
        const col = SPORT_COLORS[act.sport] || "#f59e0b";
        return `
          <a href="#" class="place-act-row" data-open-activity="${act.id}">
            <span class="place-sport-dot" style="background:${col}"></span>
            <span class="place-act-main">
              <span class="place-act-name">${escapeHtml(act.name)}</span>
              <span class="place-act-sub">${escapeHtml(act.date || "")} • ${escapeHtml(act.sport)}</span>
            </span>
            <span class="place-act-dist">${fmtDist(act.distance_km, 1)}</span>
          </a>
        `;
      })
      .join("");

    if (filtered.length > visibleCount) {
      const moreBtn = document.createElement("button");
      moreBtn.type = "button";
      moreBtn.className = "place-act-more-btn";
      const remaining = filtered.length - visibleCount;
      moreBtn.textContent = `Show more (${remaining} remaining)`;
      moreBtn.addEventListener("click", () => {
        visibleCount += 25;
        renderRows();
      });
      listWrap.appendChild(moreBtn);
    }
  };

  renderRows();
  return panel;
}

function renderPlacesList(places) {
  document.getElementById("places-list-count").textContent = `${places.length} areas`;
  const box = document.getElementById("places-list");
  box.innerHTML = "";
  if (!places.length) {
    box.innerHTML = `<div class="muted" style="padding:12px;">No GPS activities found for these filters.</div>`;
    return;
  }

  const routesById = new Map();
  (state.mapData?.routes || []).forEach((rt) => routesById.set(rt.id, rt));

  places.forEach((pl) => {
    const el = document.createElement("div");
    el.className = "place-item";
    el.dataset.placeRank = String(pl.rank);
    const distTag = pl.rank === 1 ? "Home base" : `${fmtDist(pl.distance_from_home_km, 0)} away`;
    const displayLabel = pl.place_name || `${pl.lat.toFixed(2)}°N, ${pl.lng.toFixed(2)}°E`;
    const sports = Array.isArray(pl.sports) && pl.sports.length
      ? pl.sports
      : [{ sport: pl.top_sport, count: pl.count }];
    const multiSport = sports.length > 1;
    const sportPillsHtml = sports
      .map((s) => {
        const col = SPORT_COLORS[s.sport] || "#f59e0b";
        const label = multiSport ? `${escapeHtml(s.sport)} ${s.count}` : escapeHtml(s.sport);
        return `<span class="place-sport-pill"><span class="place-sport-dot" style="background:${col}"></span>${label}</span>`;
      })
      .join("");

    el.innerHTML = `
      <div class="place-item-top">
        <span class="place-item-title" data-place-title="${pl.rank}">#${pl.rank} ${escapeHtml(displayLabel)}</span>
        <span class="badge badge-sport">${pl.count}</span>
      </div>
      <div class="place-item-meta">
        <span>${fmtDist(pl.distance_km, 0)}</span>
        <span>${distTag}</span>
      </div>
      <div class="place-sports-row">${sportPillsHtml}</div>
      <div class="place-item-meta" style="margin-top:4px;">
        <span>${pl.lat.toFixed(3)}, ${pl.lng.toFixed(3)}</span>
        <span>${pl.first_date.slice(0, 7)} → ${pl.last_date.slice(0, 7)}</span>
      </div>
    `;
    el.addEventListener("click", () => {
      const wasActive = el.classList.contains("active");
      document.querySelectorAll(".place-item").forEach((n) => {
        n.classList.remove("active");
        const existingPanel = n.querySelector(".place-activities-panel");
        if (existingPanel) existingPanel.remove();
      });
      if (!wasActive) {
        el.classList.add("active");
        el.appendChild(buildPlaceActivitiesPanel(pl, routesById));
        if (state.placesMap) {
          if (
            Array.isArray(pl.bounds) &&
            pl.bounds.length === 4 &&
            haversineKm(pl.bounds[0], pl.bounds[1], pl.bounds[2], pl.bounds[3]) > 2.5
          ) {
            state.placesMap.flyToBounds(
              [[pl.bounds[0], pl.bounds[1]], [pl.bounds[2], pl.bounds[3]]],
              { padding: [48, 48], maxZoom: 13, duration: 0.85 }
            );
          } else {
            state.placesMap.flyTo([pl.lat, pl.lng], 13, { duration: 0.85 });
          }
        }
      }
    });
    box.appendChild(el);
  });
}

async function resolveMissingPlaceNames(places) {
  const runId = ++state.placeResolveRunId;
  const missing = places.filter((p) => !p.place_name);
  if (!missing.length) return;

  for (const pl of missing) {
    if (runId !== state.placeResolveRunId) return;
    try {
      const res = await apiPost("/api/map/resolve-place", { lat: pl.lat, lng: pl.lng });
      if (runId !== state.placeResolveRunId) return;
      if (res && res.label) {
        const currentPlaces = state.mapData?.places || places;
        const targetPl = currentPlaces.find((p) => p.cell_key === pl.cell_key) || pl;
        targetPl.place_name = res.label;
        const merged = mergePlacesByName(currentPlaces);
        if (state.mapData && merged.length < currentPlaces.length) {
          state.mapData.places = merged;
          state.mapData.stats.places_count = merged.length;
          document.getElementById("p-kpi-places").textContent = fmtNumber(merged.length);
          renderPlacesList(merged);
          renderPlacesLayers(state.mapData, false);
        } else {
          const titleEl = document.querySelector(`[data-place-title="${targetPl.rank}"]`);
          if (titleEl) titleEl.textContent = `#${targetPl.rank} ${res.label}`;
          const marker = state.placeMarkersByRank[targetPl.rank];
          if (marker) {
            const sportsSummary = formatPlaceSportsSummary(targetPl);
            marker.setTooltipContent(
              `<strong>#${targetPl.rank} ${escapeHtml(res.label)}</strong><br/>${targetPl.count} activities • ${fmtDist(targetPl.distance_km, 0)}` +
              (sportsSummary ? `<br/>${escapeHtml(sportsSummary)}` : "")
            );
          }
        }
      }
      if (!res.cached) {
        await new Promise((r) => setTimeout(r, 1100));
      }
    } catch {
      // Skip if offline or rate-limited
      return;
    }
  }
}

// ---------- Activities List & Detail ----------

function syncDistanceSliderUI() {
  const minEl = document.getElementById("dist-min");
  const maxEl = document.getElementById("dist-max");
  const fillEl = document.getElementById("dist-range-fill");
  const minLbl = document.getElementById("dist-min-label");
  const maxLbl = document.getElementById("dist-max-label");
  const resetBtn = document.getElementById("dist-reset-btn");
  if (!minEl || !maxEl) return;

  const upper = Math.max(10, state.distAvailableMaxKm || 100);
  minEl.max = String(upper);
  maxEl.max = String(upper);

  const curMin = state.distMinKm !== null ? Math.min(state.distMinKm, upper) : 0;
  const curMax = state.distMaxKm !== null ? Math.min(state.distMaxKm, upper) : upper;
  minEl.value = String(curMin);
  maxEl.value = String(curMax);
  // Keep min handle accessible when both thumbs sit near the right end
  minEl.style.zIndex = curMin > upper * 0.85 ? "4" : "2";
  maxEl.style.zIndex = "3";

  const leftPct = (curMin / upper) * 100;
  const rightPct = (curMax / upper) * 100;
  fillEl.style.left = `${leftPct}%`;
  fillEl.style.width = `${Math.max(0, rightPct - leftPct)}%`;

  minLbl.textContent = `${Math.round(convDist(curMin))} ${distUnit()}`;
  maxLbl.textContent = `${Math.round(convDist(curMax))} ${distUnit()}`;
  const isFiltered = curMin > 0 || curMax < upper;
  resetBtn.classList.toggle("hidden", !isFiltered);
}

async function loadActivities() {
  const seq = ++state.reqSeq.activities;
  const params = new URLSearchParams({
    limit: String(state.pageSize),
    offset: String(state.page * state.pageSize),
    sort_by: state.sortBy,
    sort_dir: state.sortDir,
  });
  if (state.sport && state.sport !== "All") params.set("sport", state.sport);
  if (state.year) params.set("year", state.year);
  if (state.search.trim()) params.set("search", state.search.trim());
  if (state.racesOnly) params.set("races_only", "true");
  if (state.distMinKm !== null && state.distMinKm > 0) params.set("min_km", String(state.distMinKm));
  if (state.distMaxKm !== null && state.distMaxKm < state.distAvailableMaxKm) {
    params.set("max_km", String(state.distMaxKm));
  }

  updateActivitiesSortHeaders();
  const data = await apiGet(`/api/activities?${params.toString()}`);
  if (seq !== state.reqSeq.activities) return;
  if (data.max_available_km && data.max_available_km !== state.distAvailableMaxKm) {
    const wasAtMax = state.distMaxKm === null || state.distMaxKm >= state.distAvailableMaxKm;
    state.distAvailableMaxKm = data.max_available_km;
    if (wasAtMax) state.distMaxKm = null;
    if (state.distMinKm !== null && state.distMinKm > state.distAvailableMaxKm) {
      state.distMinKm = 0;
    }
  }
  syncDistanceSliderUI();
  document.getElementById("activities-total-label").textContent = `${fmtNumber(data.total)} activities`;

  const tbody = document.getElementById("activities-tbody");
  tbody.innerHTML = "";
  if (!data.items.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="muted" style="text-align:center;padding:24px;">No activities match your filters.</td></tr>`;
  } else {
    data.items.forEach((act) => {
      const tr = document.createElement("tr");
      tr.className = "clickable";
      const badges = [];
      if (act.has_details) badges.push(`<span class="badge badge-ok">Details</span>`);
      if (act.has_streams) badges.push(`<span class="badge badge-cyan">Telemetry</span>`);
      if (!badges.length) badges.push(`<span class="badge badge-idle">Summary</span>`);
      const cityCell = act.start_city
        ? escapeHtml(act.start_city)
        : (act.start_lat !== null && act.start_lat !== undefined ? "…" : "—");
      const cellKey = (act.start_lat !== null && act.start_lat !== undefined)
        ? `${act.start_lat.toFixed(2)},${act.start_lng.toFixed(2)}`
        : "";

      const raceTag = act.is_race ? `<span class="badge badge-race">Race</span>` : "";

      tr.innerHTML = `
        <td>${fmtDateShort(act.start_date_local)}</td>
        <td><strong>${escapeHtml(act.name || "Untitled")}</strong>${raceTag}</td>
        <td class="muted" data-city-cell="${cellKey}" title="${escapeHtml(act.start_place || "")}">${cityCell}</td>
        <td><span class="badge badge-sport">${escapeHtml(act.sport)}</span></td>
        <td class="num">${fmtDist(act.distance_km, 2)}</td>
        <td class="num">${fmtDuration(act.moving_time)}</td>
        <td class="num">${fmtPaceOrSpeed(act.average_speed, act.sport)}</td>
        <td class="num">${fmtElev(act.elevation_m)}</td>
        <td class="num">${act.average_heartrate ? `${act.average_heartrate} bpm` : "—"}</td>
        <td><div class="badge-group">${badges.join("")}</div></td>
      `;
      tr.addEventListener("click", () => openActivityFromView(act.id, "activities"));
      tbody.appendChild(tr);
    });
    resolveMissingActivityCities(data.items);
  }

  const totalPages = Math.max(1, Math.ceil(data.total / state.pageSize));
  document.getElementById("page-info").textContent = `Page ${state.page + 1} of ${totalPages}`;
  document.getElementById("page-prev").disabled = state.page === 0;
  document.getElementById("page-next").disabled = state.page + 1 >= totalPages;
}

function updateActivitiesSortHeaders() {
  document.querySelectorAll("#activities-thead-row th.sortable").forEach((th) => {
    th.classList.remove("sort-asc", "sort-desc");
    if (th.dataset.sort === state.sortBy) {
      th.classList.add(state.sortDir === "asc" ? "sort-asc" : "sort-desc");
    }
  });
}

function escapeHtml(text) {
  if (text === null || text === undefined) return "";
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function openActivityFromView(activityId, returnView = null) {
  const mainEl = document.querySelector(".main");
  const fromView = returnView || state.view || "activities";
  state.detailReturnView = fromView;
  state.detailReturnScrollTop = mainEl ? mainEl.scrollTop : window.scrollY || 0;
  if (state.view !== "activities") {
    switchView("activities", { skipActivitiesLoad: true });
  }
  openActivityDetail(activityId).catch(console.error);
}

function handleBackFromActivityDetail() {
  const targetView = state.detailReturnView || "activities";
  const savedScroll = state.detailReturnScrollTop || 0;
  closeActivityDetail();
  if (targetView !== "activities") {
    state.detailReturnView = "activities";
    switchView(targetView);
    requestAnimationFrame(() => {
      const mainEl = document.querySelector(".main");
      if (mainEl) mainEl.scrollTop = savedScroll;
      window.scrollTo(0, savedScroll);
    });
  } else {
    requestAnimationFrame(() => {
      const mainEl = document.querySelector(".main");
      if (mainEl) mainEl.scrollTop = savedScroll;
      window.scrollTo(0, savedScroll);
    });
  }
}

async function openActivityDetail(activityId) {
  document.getElementById("activities-list-panel").classList.add("hidden");
  document.getElementById("activity-detail-panel").classList.remove("hidden");

  // Update back button label to reflect origin view and scroll smoothly to top
  const backBtn = document.getElementById("back-to-activities");
  if (backBtn) {
    const labelMap = {
      monthly: "Training",
      records: "Records",
      photos: "Photos",
      places: "Places",
      overview: "Overview",
      activities: "Activities",
    };
    const destLabel = labelMap[state.detailReturnView] || "Activities";
    backBtn.innerHTML = `&larr; Back to ${destLabel}`;
  }
  const mainEl = document.querySelector(".main");
  if (mainEl) mainEl.scrollTop = 0;
  window.scrollTo(0, 0);

  const record = await apiGet(`/api/activities/${activityId}`);
  state.detailRecord = record;
  state.detailStreams = null;
  updateAskCoachButtonVisibility();

  document.getElementById("detail-name").textContent = record.name || "Untitled Activity";
  const detailParts = [record.sport];
  if (record.start_place) detailParts.push(record.start_place);
  if (record.start_date_local) detailParts.push(record.start_date_local);
  if (record.device_name) detailParts.push(record.device_name);
  document.getElementById("detail-meta").textContent = detailParts.join(" • ");
  if (!record.start_place && record.start_lat !== null && record.start_lat !== undefined) {
    apiPost("/api/map/resolve-place", { lat: record.start_lat, lng: record.start_lng })
      .then((res) => {
        if (res && res.label && state.detailRecord && state.detailRecord.id === record.id) {
          detailParts.splice(1, 0, res.label);
          document.getElementById("detail-meta").textContent = detailParts.join(" • ");
        }
      })
      .catch(() => {});
  }

  const kpis = [
    ["Distance", fmtDist((record.distance || 0) / 1000, 2)],
    ["Moving Time", fmtDuration(record.moving_time)],
    ["Pace / Speed", fmtPaceOrSpeed(record.average_speed, record.sport)],
    ["Elevation", fmtElev(record.total_elevation_gain || 0)],
    ["Avg / Max HR", record.average_heartrate ? `${Math.round(record.average_heartrate)} / ${Math.round(record.max_heartrate || 0)} bpm` : "—"],
    ["Calories / Gear", record.calories ? `${Math.round(record.calories)} kcal` : (record.gear_name || "—")],
  ];
  document.getElementById("detail-kpis").innerHTML = kpis
    .map(([label, value]) => `<div class="card kpi-card"><span class="kpi-label">${label}</span><strong class="kpi-value" style="font-size:18px;">${escapeHtml(value)}</strong></div>`)
    .join("");

  document.getElementById("detail-extra-info").textContent = record.gear_name ? `Gear: ${record.gear_name}` : "";
  renderDetailTable();

  let streams = null;
  try {
    streams = await apiGet(`/api/activities/${activityId}/streams`);
    state.detailStreams = streams;
  } catch {
    state.detailStreams = null;
  }

  renderDetailMap(record, streams);
  renderTelemetryChart(streams, record);
}

function closeActivityDetail() {
  document.getElementById("activity-detail-panel").classList.add("hidden");
  document.getElementById("activities-list-panel").classList.remove("hidden");
  state.detailRecord = null;
  updateAskCoachButtonVisibility();
}

function renderDetailMap(record, streams) {
  if (typeof window.L === "undefined") {
    document.getElementById("detail-map-hint").textContent = "Map library unavailable offline";
    return;
  }
  const mapEl = document.getElementById("detail-map");
  let coords = streams && streams.coords && streams.coords.length ? streams.coords : [];
  let sourceLabel = "Per-second GPS";
  if (!coords.length) {
    coords = decodePolyline(record.map_polyline || record.map_summary_polyline);
    sourceLabel = coords.length ? "Summary polyline" : "No GPS track available";
  }
  document.getElementById("detail-map-hint").textContent = sourceLabel;

  if (!state.map) {
    state.map = L.map(mapEl, { zoomControl: true });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap",
      maxZoom: 18,
    }).addTo(state.map);
  }
  if (state.mapLayer) {
    state.map.removeLayer(state.mapLayer);
    state.mapLayer = null;
  }

  if (coords.length) {
    state.mapLayer = L.polyline(coords, { color: "#fc4c02", weight: 3.5, opacity: 0.9 }).addTo(state.map);
    state.map.fitBounds(state.mapLayer.getBounds(), { padding: [20, 20] });
  } else {
    state.map.setView([45.4642, 9.19], 5);
  }
  setTimeout(() => state.map.invalidateSize(), 80);
}

function renderTelemetryChart(streams, record) {
  const chart = getChart("detail-telemetry-chart");
  if (!chart) return;
  const c = getThemeColors();
  const hint = document.getElementById("detail-stream-hint");

  if (!streams || !streams.time || !streams.time.length) {
    hint.textContent = "Not yet synced — run Sync to fetch telemetry streams";
    chart.clear();
    chart.setOption({
      title: {
        text: "No per-second telemetry synced for this activity yet",
        left: "center",
        top: "middle",
        textStyle: { color: c.muted, fontSize: 13, fontWeight: 500 },
      },
    });
    return;
  }

  hint.textContent = `${fmtNumber(streams.total_points)} per-second points (${fmtNumber(streams.sampled_points)} plotted)`;
  const du = distUnit();
  const eu = elevUnit();
  const su = speedUnit();
  const xLabels = streams.distance.some((v) => v !== null)
    ? streams.distance.map((d) => (d !== null ? `${convDist(d).toFixed(2)} ${du}` : ""))
    : streams.time.map((t) => fmtDuration(t));

  const series = [];
  if (streams.heartrate.some((v) => v !== null)) {
    series.push({
      name: "Heart Rate (bpm)",
      type: "line",
      showSymbol: false,
      smooth: true,
      data: streams.heartrate,
      lineStyle: { color: c.cyan, width: 2 },
      itemStyle: { color: c.cyan },
    });
  }
  if (streams.velocity_smooth.some((v) => v !== null)) {
    series.push({
      name: `Speed (${su})`,
      type: "line",
      yAxisIndex: 1,
      showSymbol: false,
      smooth: true,
      data: streams.velocity_smooth.map((v) => (v !== null ? Number(convSpeedKmh(v * 3.6).toFixed(2)) : null)),
      lineStyle: { color: c.orange, width: 2 },
      itemStyle: { color: c.orange },
    });
  }
  if (streams.altitude.some((v) => v !== null)) {
    series.push({
      name: `Altitude (${eu})`,
      type: "line",
      yAxisIndex: 1,
      showSymbol: false,
      data: streams.altitude.map((a) => (a !== null ? Math.round(convElev(a)) : null)),
      lineStyle: { color: c.slate, width: 1.4, type: "dashed" },
      areaStyle: { color: "rgba(100,116,139,0.08)" },
      itemStyle: { color: c.slate },
    });
  }

  chart.clear();
  chart.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, type: "scroll", textStyle: { color: c.muted }, lineStyle: { type: "solid" } },
    grid: { left: 50, right: 54, top: 42, bottom: 32 },
    dataZoom: [{ type: "inside", xAxisIndex: 0 }],
    xAxis: {
      type: "category",
      data: xLabels,
      axisLabel: { color: c.muted, fontSize: 10 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: [
      {
        type: "value",
        name: "bpm",
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { lineStyle: { color: c.grid, type: "dashed" } },
      },
      {
        type: "value",
        name: `${su} / ${eu}`,
        nameTextStyle: { color: c.muted },
        axisLabel: { color: c.muted },
        splitLine: { show: false },
      },
    ],
    series,
  });
  requestAnimationFrame(() => chart.resize());
  setTimeout(() => chart.resize(), 120);
}

function renderDetailTable() {
  const rec = state.detailRecord;
  if (!rec) return;
  const thead = document.getElementById("detail-table-head");
  const tbody = document.getElementById("detail-table-body");

  if (state.detailTab === "laps") {
    thead.innerHTML = `<tr><th>#</th><th>Lap</th><th class="num">Distance</th><th class="num">Moving Time</th><th class="num">Pace / Speed</th><th class="num">Avg HR</th><th class="num">Elev.</th></tr>`;
    if (!rec.laps || !rec.laps.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:18px;">No laps stored (sync activity details to populate).</td></tr>`;
      return;
    }
    tbody.innerHTML = rec.laps
      .map(
        (lap) => `<tr>
          <td>${lap.lap_index}</td>
          <td>${escapeHtml(lap.name || `Lap ${lap.lap_index}`)}</td>
          <td class="num">${fmtDist((lap.distance || 0) / 1000, 2)}</td>
          <td class="num">${fmtDuration(lap.moving_time)}</td>
          <td class="num">${fmtPaceOrSpeed(lap.average_speed, rec.sport)}</td>
          <td class="num">${lap.average_heartrate ? `${Math.round(lap.average_heartrate)} bpm` : "—"}</td>
          <td class="num">${fmtElev(lap.total_elevation_gain || 0)}</td>
        </tr>`
      )
      .join("");
  } else {
    thead.innerHTML = `<tr><th>km</th><th class="num">Distance</th><th class="num">Moving Time</th><th class="num">Pace / Speed</th><th class="num">Elev. Diff</th><th class="num">Avg HR</th></tr>`;
    if (!rec.splits_metric || !rec.splits_metric.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:18px;">No metric splits stored.</td></tr>`;
      return;
    }
    tbody.innerHTML = rec.splits_metric
      .map(
        (sp) => `<tr>
          <td>${sp.split}</td>
          <td class="num">${fmtDist((sp.distance || 0) / 1000, 2)}</td>
          <td class="num">${fmtDuration(sp.moving_time)}</td>
          <td class="num">${fmtPaceOrSpeed(sp.average_speed, rec.sport)}</td>
          <td class="num">${sp.elevation_difference !== null ? `${sp.elevation_difference > 0 ? "+" : ""}${Math.round(convElev(sp.elevation_difference))} ${elevUnit()}` : "—"}</td>
          <td class="num">${sp.average_heartrate ? `${Math.round(sp.average_heartrate)} bpm` : "—"}</td>
        </tr>`
      )
      .join("");
  }
}

// ---------- Sync & API Control Panel ----------

async function loadStatus() {
  const data = await apiGet("/api/status");
  renderStatus(data);
}

function setMeter(fillId, pct) {
  const el = document.getElementById(fillId);
  const clamped = Math.min(100, Math.max(0, pct));
  el.style.width = `${clamped}%`;
  el.classList.remove("fill-green", "fill-amber", "fill-red");
  if (clamped >= 90) el.classList.add("fill-red");
  else if (clamped >= 70) el.classList.add("fill-amber");
  else el.classList.add("fill-green");
}

function renderStatus(data) {
  const { archive, auth, sync } = data;
  const rl = sync.rate_limit || { short_usage: 0, short_limit: 100, daily_usage: 0, daily_limit: 1000 };

  // Sidebar sync status dot
  const dot = document.getElementById("nav-sync-dot");
  dot.className = "status-dot " + (sync.running ? "running" : sync.phase === "error" ? "err" : sync.phase === "rate_limited" ? "warn" : "ok");

  // Sync hero
  const badge = document.getElementById("sync-badge");
  badge.textContent = sync.running ? sync.phase.toUpperCase() : (sync.phase || "IDLE").toUpperCase();
  badge.className = "badge " + (sync.running ? "badge-cyan" : sync.phase === "error" ? "badge-err" : sync.phase === "rate_limited" ? "badge-warn" : sync.phase === "completed" ? "badge-ok" : "badge-idle");

  document.getElementById("sync-message").textContent = sync.message || "Ready";
  const tsParts = [];
  if (sync.last_started_at) tsParts.push(`Last started: ${sync.last_started_at.replace("T", " ").slice(0, 19)} UTC`);
  if (sync.last_finished_at) tsParts.push(`Finished: ${sync.last_finished_at.replace("T", " ").slice(0, 19)} UTC`);
  document.getElementById("sync-timestamps").textContent = tsParts.length ? tsParts.join("  •  ") : "No sync executed in this session yet.";

  const countdown = document.getElementById("sync-countdown");
  if (sync.waiting_seconds && sync.waiting_seconds > 0) {
    countdown.textContent = `Next quota reset in ${fmtDuration(sync.waiting_seconds)}`;
    countdown.classList.remove("hidden");
  } else {
    countdown.classList.add("hidden");
  }

  // Buttons
  document.getElementById("btn-sync-delta").disabled = sync.running;
  document.getElementById("btn-sync-batch").disabled = sync.running;
  document.getElementById("btn-sync-summary").disabled = sync.running;
  const syncHealthBtn = document.getElementById("btn-sync-health");
  if (syncHealthBtn) syncHealthBtn.disabled = sync.running;
  const importStartBtn = document.getElementById("btn-import-start");
  if (importStartBtn) importStartBtn.disabled = sync.running || !state.selectedImportFile || state.importUploading;
  const importChooseBtn = document.getElementById("btn-import-choose");
  if (importChooseBtn) importChooseBtn.disabled = sync.running || state.importUploading;
  document.getElementById("btn-sync-stop").classList.toggle("hidden", !sync.running);

  // Progress
  const pct = sync.total > 0 ? Math.round((sync.current / sync.total) * 100) : (sync.phase === "completed" ? 100 : 0);
  document.getElementById("sync-progress-fill").style.width = `${pct}%`;
  document.getElementById("sync-progress-label").textContent = sync.total > 0 ? `${sync.current}/${sync.total} (${pct}%)` : `${pct}%`;

  // API Quota gauges
  document.getElementById("quota-15m-text").textContent = `${rl.short_usage} / ${rl.short_limit}`;
  setMeter("quota-15m-fill", rl.short_limit ? (rl.short_usage / rl.short_limit) * 100 : 0);
  document.getElementById("quota-daily-text").textContent = `${rl.daily_usage} / ${rl.daily_limit}`;
  setMeter("quota-daily-fill", rl.daily_limit ? (rl.daily_usage / rl.daily_limit) * 100 : 0);

  // Auth
  const authBadge = document.getElementById("auth-status-badge");
  const hasLocalArchive = (archive.total_activities || 0) > 0;
  if (auth.authenticated) {
    authBadge.textContent = "Connected";
    authBadge.className = "badge badge-ok";
    document.getElementById("auth-athlete").textContent = auth.athlete_name || String(auth.athlete_id || "Athlete");
    document.getElementById("auth-expiry").textContent = auth.expires_at ? auth.expires_at.replace("T", " ").slice(0, 19) + " UTC" : "—";
  } else if (hasLocalArchive) {
    authBadge.textContent = "Offline Archive";
    authBadge.className = "badge badge-idle";
    document.getElementById("auth-athlete").textContent = "ZIP import active · API optional in Settings";
    document.getElementById("auth-expiry").textContent = "—";
  } else {
    authBadge.textContent = "Not Connected";
    authBadge.className = "badge badge-idle";
    document.getElementById("auth-athlete").textContent = "Import ZIP below or connect in Settings";
    document.getElementById("auth-expiry").textContent = "—";
  }
  if (data.data_dir) {
    document.getElementById("archive-dir").textContent = data.data_dir;
  }

  // Archive Health
  const total = archive.total_activities || 0;
  const detPct = total ? (archive.details_synced / total) * 100 : 0;
  const strPct = total ? (archive.streams_synced / total) * 100 : 0;
  document.getElementById("cov-details-text").textContent = `${archive.details_synced} / ${total} (${detPct.toFixed(1)}%)`;
  document.getElementById("cov-details-fill").style.width = `${detPct}%`;
  document.getElementById("cov-streams-text").textContent = `${archive.streams_synced} / ${total} (${strPct.toFixed(1)}%)`;
  document.getElementById("cov-streams-fill").style.width = `${strPct}%`;

  document.getElementById("archive-points").textContent = fmtNumber(archive.total_stream_points);
  const wDaysEl = document.getElementById("archive-wellness-days");
  if (wDaysEl) {
    const wd = archive.wellness_days || 0;
    wDaysEl.textContent = wd > 0 && archive.latest_wellness_date
      ? `${fmtNumber(wd)} (latest ${archive.latest_wellness_date})`
      : fmtNumber(wd);
  }
  document.getElementById("archive-laps-gear").textContent = `${fmtNumber(archive.laps_count)} / ${fmtNumber(archive.gear_count)}`;
  const photosBytes = archive.photos_bytes || 0;
  document.getElementById("archive-sizes").textContent = photosBytes > 0
    ? `${fmtBytes(archive.db_bytes)} / ${fmtBytes(archive.parquet_bytes)} / ${fmtBytes(photosBytes)}`
    : `${fmtBytes(archive.db_bytes)} / ${fmtBytes(archive.parquet_bytes)}`;
  document.getElementById("archive-total-size").textContent = `Total: ${fmtBytes((archive.db_bytes || 0) + (archive.parquet_bytes || 0) + photosBytes)}`;
  document.getElementById("archive-range").textContent = archive.oldest_activity
    ? `${fmtDateShort(archive.oldest_activity)} → ${fmtDateShort(archive.newest_activity)}`
    : "—";

  if (data.settings) {
    if (typeof data.settings.auto_sync_on_startup === "boolean") {
      state.settings.auto_sync_on_startup = data.settings.auto_sync_on_startup;
      const autoChk = document.getElementById("set-auto-sync");
      if (autoChk) autoChk.checked = data.settings.auto_sync_on_startup;
    }
    if (typeof data.settings.photos_enabled === "boolean" && state.settings.photos_enabled !== data.settings.photos_enabled) {
      state.settings.photos_enabled = data.settings.photos_enabled;
      const phChk = document.getElementById("set-photos-enabled");
      if (phChk) phChk.checked = state.settings.photos_enabled;
      updatePhotosNavVisibility();
    }
  }

  state.syncRunning = Boolean(sync.running);
  state.syncPhase = sync.phase || "idle";
  state.syncMessage = sync.message || "";
  if (state.view === "photos") {
    updatePhotosSyncBanner();
  }

  // Auto-refresh active dashboard view when a background sync finishes
  if (state.wasSyncRunning && !sync.running) {
    state.loadedMapFilterKey = null;
    if (state.view === "monthly") loadMonthly().catch(console.error);
    else if (state.view === "overview") loadOverview().catch(console.error);
    else if (state.view === "places") loadPlacesMap().catch(console.error);
    else if (state.view === "activities") loadActivities().catch(console.error);
    else if (state.view === "photos") loadPhotos().catch(console.error);
    else if (state.view === "records") loadRecords().catch(console.error);
    else if (state.view === "health") loadHealth().catch(console.error);
    else if (state.view === "insights") loadInsights().catch(console.error);
  }
  state.wasSyncRunning = Boolean(sync.running);

  // Live logs
  if (sync.logs && sync.logs.length) {
    const box = document.getElementById("sync-log-console");
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.innerHTML = sync.logs
      .map((l) => `<div class="log-line log-${l.level}">[${l.timestamp.slice(11, 19)}] ${escapeHtml(l.text)}</div>`)
      .join("");
    if (atBottom) box.scrollTop = box.scrollHeight;
  }
}

function connectSyncEvents() {
  if (state.syncEventSource) state.syncEventSource.close();
  const es = new EventSource("/api/sync/events");
  es.onmessage = (ev) => {
    try {
      const payload = JSON.parse(ev.data);
      renderStatus(payload);
    } catch {
      // Ignore malformed chunk
    }
  };
  state.syncEventSource = es;
}

async function triggerSync(mode, limit = null, { wellnessOnly = false } = {}) {
  const wait = document.getElementById("opt-wait-limit").checked;
  try {
    await apiPost("/api/sync/start", {
      mode,
      limit,
      wait_on_short_limit: wait,
      wellness_only: wellnessOnly,
    });
    switchView("sync");
  } catch (err) {
    alert(err.message);
  }
}

function setImportStatus(text, tone = "info") {
  const el = document.getElementById("import-status-msg");
  if (!el) return;
  if (!text) {
    el.textContent = "";
    el.className = "int-msg hidden";
    return;
  }
  el.textContent = text;
  el.className = `int-msg int-msg-${tone}`;
}

function selectImportFile(file) {
  const dropzone = document.getElementById("import-dropzone");
  const titleEl = document.getElementById("import-dropzone-title");
  const subEl = document.getElementById("import-dropzone-sub");
  const startBtn = document.getElementById("btn-import-start");

  if (!file) {
    state.selectedImportFile = null;
    if (dropzone) dropzone.classList.remove("has-file");
    if (titleEl) titleEl.innerHTML = "Drop your Strava <code>export_*.zip</code> here, or click to browse";
    if (subEl) subEl.innerHTML = "Supports <code>activities.csv</code> with <code>.fit.gz</code>, <code>.gpx</code>, <code>.tcx</code> telemetry and <code>media/</code> photos";
    if (startBtn) startBtn.disabled = true;
    return;
  }

  if (!file.name.toLowerCase().endsWith(".zip")) {
    setImportStatus("Please select a .zip archive exported from Strava.", "err");
    return;
  }

  state.selectedImportFile = file;
  setImportStatus("", "info");
  if (dropzone) dropzone.classList.add("has-file");
  if (titleEl) titleEl.textContent = file.name;
  if (subEl) subEl.textContent = `Ready to import (${fmtBytes(file.size)})`;
  if (startBtn) startBtn.disabled = state.syncRunning || state.importUploading;
}

function startStravaZipImport() {
  const file = state.selectedImportFile;
  if (!file || state.syncRunning || state.importUploading) return;

  const overwrite = Boolean(document.getElementById("opt-import-overwrite")?.checked);
  const importPhotos = Boolean(document.getElementById("opt-import-photos")?.checked);
  const startBtn = document.getElementById("btn-import-start");
  const chooseBtn = document.getElementById("btn-import-choose");

  state.importUploading = true;
  if (startBtn) startBtn.disabled = true;
  if (chooseBtn) chooseBtn.disabled = true;
  setImportStatus(`Uploading ${file.name} (0%)...`, "info");

  const params = new URLSearchParams({
    filename: file.name,
    overwrite: String(overwrite),
    import_photos: String(importPhotos),
  });

  const xhr = new XMLHttpRequest();
  xhr.open("POST", `/api/import/strava-zip?${params.toString()}`, true);
  xhr.setRequestHeader("Content-Type", "application/zip");

  xhr.upload.onprogress = (ev) => {
    if (ev.lengthComputable && ev.total > 0) {
      const pct = Math.min(100, Math.round((ev.loaded / ev.total) * 100));
      setImportStatus(
        pct < 100
          ? `Uploading ${file.name} (${pct}%)...`
          : `Upload complete. Starting archive import...`,
        "info"
      );
    }
  };

  xhr.onload = () => {
    state.importUploading = false;
    let body = {};
    try {
      body = JSON.parse(xhr.responseText || "{}");
    } catch {
      body = {};
    }
    if (xhr.status >= 200 && xhr.status < 300) {
      setImportStatus(body.message || "Strava export import started. Follow progress above.", "ok");
      selectImportFile(null);
      const inputEl = document.getElementById("import-zip-input");
      if (inputEl) inputEl.value = "";
      loadStatus().catch(console.error);
    } else {
      setImportStatus(body.detail || `Import failed (HTTP ${xhr.status}).`, "err");
      if (startBtn) startBtn.disabled = state.syncRunning || !state.selectedImportFile;
      if (chooseBtn) chooseBtn.disabled = state.syncRunning;
    }
  };

  xhr.onerror = () => {
    state.importUploading = false;
    setImportStatus("Upload failed: could not reach local PeakPulse server.", "err");
    if (startBtn) startBtn.disabled = state.syncRunning || !state.selectedImportFile;
    if (chooseBtn) chooseBtn.disabled = state.syncRunning;
  };

  xhr.send(file);
}

function initStravaImportUI() {
  const dropzone = document.getElementById("import-dropzone");
  const fileInput = document.getElementById("import-zip-input");
  const chooseBtn = document.getElementById("btn-import-choose");
  const startBtn = document.getElementById("btn-import-start");
  if (!dropzone || !fileInput) return;

  const openPicker = () => {
    if (state.syncRunning || state.importUploading) return;
    fileInput.click();
  };

  dropzone.addEventListener("click", openPicker);
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      openPicker();
    }
  });
  if (chooseBtn) chooseBtn.addEventListener("click", openPicker);
  if (startBtn) startBtn.addEventListener("click", startStravaZipImport);

  fileInput.addEventListener("change", () => {
    const file = fileInput.files && fileInput.files[0];
    if (file) selectImportFile(file);
  });

  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => {
    dropzone.classList.remove("dragover");
  });
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) selectImportFile(file);
  });
}

// ---------- Health Tab (Garmin Connect Personal API) ----------

function fmtHealthDelta(delta, unit = "", { invertGood = false, decimals = 1 } = {}) {
  if (delta === null || delta === undefined || Number.isNaN(delta)) return "";
  const sign = delta > 0 ? "+" : "";
  const good = invertGood ? delta <= 0 : delta >= 0;
  const cls = delta === 0 ? "muted" : (good ? "health-delta-good" : "health-delta-warn");
  return `<span class="${cls}">${sign}${fmtNumber(delta, decimals)}${unit}</span> vs 30d`;
}

function fmtSleepHours(hours) {
  if (hours === null || hours === undefined || Number.isNaN(hours)) return "—";
  const totalMin = Math.round(Number(hours) * 60);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return `${h}h ${String(m).padStart(2, "0")}m`;
}

async function loadHealth() {
  const seq = ++state.reqSeq.health;
  const days = Number(state.healthDays ?? 30);
  const data = await apiGet(`/api/wellness?days=${encodeURIComponent(days)}`);
  if (seq !== state.reqSeq.health) return;
  state.healthData = data;
  renderHealth(data);
}

function renderHealth(data) {
  const cov = data?.coverage || { total_days: 0 };
  const emptyEl = document.getElementById("health-empty-state");
  const contentEl = document.getElementById("health-content");
  if (!cov.total_days) {
    if (emptyEl) emptyEl.classList.remove("hidden");
    if (contentEl) contentEl.classList.add("hidden");
    return;
  }
  if (emptyEl) emptyEl.classList.add("hidden");
  if (contentEl) contentEl.classList.remove("hidden");

  const k = data.kpis || {};
  const hrv = k.hrv || {};
  const rhr = k.resting_hr || {};
  const slp = k.sleep_hours || {};
  const slpSc = k.sleep_score || {};
  const ready = k.readiness || {};
  const tsb = k.tsb || {};

  document.getElementById("h-kpi-hrv").textContent =
    hrv.avg_7d !== null && hrv.avg_7d !== undefined
      ? `${fmtNumber(hrv.avg_7d, 1)} ms`
      : (hrv.latest !== null && hrv.latest !== undefined ? `${fmtNumber(hrv.latest, 1)} ms` : "—");
  document.getElementById("h-kpi-hrv-meta").innerHTML = hrv.delta_7d_vs_30d !== null && hrv.delta_7d_vs_30d !== undefined
    ? `Latest: ${fmtNumber(hrv.latest, 1)} ms · ${fmtHealthDelta(hrv.delta_7d_vs_30d, " ms", { decimals: 1 })}`
    : (hrv.latest_date ? `Latest: ${hrv.latest_date}` : "No HRV data");

  document.getElementById("h-kpi-rhr").textContent =
    rhr.avg_7d !== null && rhr.avg_7d !== undefined
      ? `${fmtNumber(rhr.avg_7d, 1)} bpm`
      : (rhr.latest !== null && rhr.latest !== undefined ? `${fmtNumber(rhr.latest, 1)} bpm` : "—");
  document.getElementById("h-kpi-rhr-meta").innerHTML = rhr.delta_7d_vs_30d !== null && rhr.delta_7d_vs_30d !== undefined
    ? `Latest: ${fmtNumber(rhr.latest, 1)} bpm · ${fmtHealthDelta(rhr.delta_7d_vs_30d, " bpm", { invertGood: true, decimals: 1 })}`
    : (rhr.latest_date ? `Latest: ${rhr.latest_date}` : "No Resting HR data");

  document.getElementById("h-kpi-sleep").textContent =
    slp.avg_7d !== null && slp.avg_7d !== undefined
      ? fmtSleepHours(slp.avg_7d)
      : (slp.latest !== null && slp.latest !== undefined ? fmtSleepHours(slp.latest) : "—");
  const scorePart = slpSc.avg_7d !== null && slpSc.avg_7d !== undefined
    ? `Score 7d: ${fmtNumber(slpSc.avg_7d, 0)}/100`
    : (slp.delta_7d_vs_30d !== null && slp.delta_7d_vs_30d !== undefined
        ? fmtHealthDelta(slp.delta_7d_vs_30d, "h", { decimals: 2 })
        : "No sleep data");
  document.getElementById("h-kpi-sleep-meta").innerHTML = slp.latest !== null && slp.latest !== undefined
    ? `Last night: ${fmtSleepHours(slp.latest)} · ${scorePart}`
    : scorePart;

  const hasBodyBattery = ready.latest !== null && ready.latest !== undefined;
  const stressKpi = k.stress || {};
  const fourthLabel = document.getElementById("h-kpi-fourth-label");
  const fourthVal = document.getElementById("h-kpi-fourth");
  const fourthMeta = document.getElementById("h-kpi-fourth-meta");
  if (hasBodyBattery) {
    fourthLabel.textContent = "Body Battery";
    fourthVal.textContent = `${fmtNumber(ready.avg_7d ?? ready.latest, 0)} / 100`;
    fourthMeta.innerHTML = ready.delta_7d_vs_30d !== null && ready.delta_7d_vs_30d !== undefined
      ? `Latest peak: ${fmtNumber(ready.latest, 0)} · ${fmtHealthDelta(ready.delta_7d_vs_30d, "", { decimals: 0 })}`
      : `Latest peak: ${fmtNumber(ready.latest, 0)}`;
  } else {
    fourthLabel.textContent = "Avg Stress";
    fourthVal.textContent = stressKpi.avg_7d !== null && stressKpi.avg_7d !== undefined
      ? `${fmtNumber(stressKpi.avg_7d, 0)} / 100`
      : (stressKpi.latest !== null && stressKpi.latest !== undefined ? `${fmtNumber(stressKpi.latest, 0)} / 100` : "—");
    fourthMeta.innerHTML = stressKpi.delta_7d_vs_30d !== null && stressKpi.delta_7d_vs_30d !== undefined
      ? `Latest: ${fmtNumber(stressKpi.latest, 0)} · ${fmtHealthDelta(stressKpi.delta_7d_vs_30d, "", { invertGood: true, decimals: 0 })}`
      : "No Body Battery / Stress data";
  }

  const covHint = document.getElementById("health-coverage-hint");
  if (covHint) {
    covHint.textContent = `${fmtNumber(cov.total_days)} days archived (${cov.oldest_date} → ${cov.newest_date})`;
  }

  // 5th KPI: VO2 Max
  const vo2 = k.vo2_max || {};
  const vo2Cyc = k.vo2_max_cycling || {};
  const vo2ValEl = document.getElementById("h-kpi-vo2");
  const vo2MetaEl = document.getElementById("h-kpi-vo2-meta");
  if (vo2ValEl && vo2MetaEl) {
    const primaryVo2 = vo2.latest ?? vo2Cyc.latest;
    if (primaryVo2 !== null && primaryVo2 !== undefined) {
      vo2ValEl.textContent = `${fmtNumber(primaryVo2, 1)}`;
      const parts = [];
      if (vo2.latest !== null && vo2.latest !== undefined && vo2Cyc.latest !== null && vo2Cyc.latest !== undefined) {
        parts.push(`Cycling: ${fmtNumber(vo2Cyc.latest, 1)}`);
      }
      if (vo2.delta_7d_vs_30d !== null && vo2.delta_7d_vs_30d !== undefined) {
        parts.push(fmtHealthDelta(vo2.delta_7d_vs_30d, "", { decimals: 1 }));
      } else if (vo2.latest_date || vo2Cyc.latest_date) {
        parts.push(`Latest: ${escapeHtml(vo2.latest_date || vo2Cyc.latest_date)}`);
      }
      vo2MetaEl.innerHTML = parts.join(" · ") || "ml/kg/min";
    } else {
      vo2ValEl.textContent = "—";
      vo2MetaEl.textContent = "No VO2 Max data yet";
    }
  }

  renderHealthCharts(data);
}

function renderHealthCharts(data) {
  const s = data?.series || {};
  const dates = s.dates || [];
  if (!dates.length) return;
  const c = getThemeColors();

  // 1. Recovery Trends: HRV (bars + 7d avg) & Resting HR (right axis)
  const chRec = getChart("chart-health-recovery");
  chRec.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, textStyle: { color: c.muted, fontSize: 12 } },
    grid: { left: 48, right: 52, top: 38, bottom: 28 },
    xAxis: {
      type: "category",
      data: dates,
      axisLabel: { color: c.muted, fontSize: 11 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: [
      {
        type: "value",
        name: "HRV (ms)",
        nameTextStyle: { color: c.muted, fontSize: 11 },
        scale: true,
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { lineStyle: { color: c.grid } },
      },
      {
        type: "value",
        name: "RHR (bpm)",
        nameTextStyle: { color: c.muted, fontSize: 11 },
        scale: true,
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: "HRV (ms)",
        type: "bar",
        yAxisIndex: 0,
        data: s.hrv,
        barMaxWidth: 22,
        itemStyle: { color: c.cyan, opacity: 0.35, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: "HRV 7d Avg",
        type: "line",
        yAxisIndex: 0,
        data: s.hrv_7d,
        smooth: true,
        showSymbol: false,
        lineStyle: { color: c.cyan, width: 2.5 },
        itemStyle: { color: c.cyan },
      },
      {
        name: "Resting HR (bpm)",
        type: "line",
        yAxisIndex: 1,
        data: s.resting_hr,
        smooth: true,
        showSymbol: false,
        connectNulls: true,
        lineStyle: { color: c.orange, width: 2 },
        itemStyle: { color: c.orange },
      },
    ],
  }, true);

  // 2. Sleep Stages & Sleep Score
  const chSleep = getChart("chart-health-sleep");
  const hasStages =
    (s.sleep_deep_hours || []).some((v) => v !== null && v > 0) ||
    (s.sleep_rem_hours || []).some((v) => v !== null && v > 0) ||
    (s.sleep_light_hours || []).some((v) => v !== null && v > 0);
  const sleepSeries = [];
  if (hasStages) {
    sleepSeries.push(
      {
        name: "Deep (h)",
        type: "bar",
        stack: "sleep",
        yAxisIndex: 0,
        data: s.sleep_deep_hours,
        barMaxWidth: 22,
        itemStyle: { color: c.dark ? "#0284c7" : "#0369a1", opacity: 0.85 },
      },
      {
        name: "REM (h)",
        type: "bar",
        stack: "sleep",
        yAxisIndex: 0,
        data: s.sleep_rem_hours,
        barMaxWidth: 22,
        itemStyle: { color: c.cyan, opacity: 0.78 },
      },
      {
        name: "Light (h)",
        type: "bar",
        stack: "sleep",
        yAxisIndex: 0,
        data: s.sleep_light_hours,
        barMaxWidth: 22,
        itemStyle: { color: c.cyan, opacity: 0.30, borderRadius: [4, 4, 0, 0] },
      }
    );
  } else {
    sleepSeries.push({
      name: "Sleep (h)",
      type: "bar",
      yAxisIndex: 0,
      data: s.sleep_hours,
      barMaxWidth: 22,
      itemStyle: { color: c.cyan, opacity: 0.38, borderRadius: [4, 4, 0, 0] },
    });
  }
  if ((s.sleep_score || []).some((v) => v !== null)) {
    sleepSeries.push({
      name: "Sleep Score",
      type: "line",
      yAxisIndex: 1,
      data: s.sleep_score,
      smooth: true,
      showSymbol: false,
      connectNulls: true,
      lineStyle: { color: c.orange, width: 2.2 },
      itemStyle: { color: c.orange },
    });
  }
  chSleep.setOption({
    tooltip: axisTooltip(c),
    legend: { top: 0, textStyle: { color: c.muted, fontSize: 12 } },
    grid: { left: 46, right: 48, top: 38, bottom: 28 },
    xAxis: {
      type: "category",
      data: dates,
      axisLabel: { color: c.muted, fontSize: 11 },
      axisLine: { lineStyle: { color: c.grid } },
    },
    yAxis: [
      {
        type: "value",
        name: "Hours",
        nameTextStyle: { color: c.muted, fontSize: 11 },
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { lineStyle: { color: c.grid } },
      },
      {
        type: "value",
        name: "Score",
        min: 0,
        max: 100,
        nameTextStyle: { color: c.muted, fontSize: 11 },
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { show: false },
      },
    ],
    series: sleepSeries,
  }, true);

  // 3. Body Battery & Stress (shared 0-100 scale)
  const chStress = getChart("chart-health-stress");
  if (chStress) {
    const bbStressSeries = [];
    if ((s.readiness || []).some((v) => v !== null)) {
      bbStressSeries.push({
        name: "Body Battery",
        type: "bar",
        data: s.readiness,
        barMaxWidth: 22,
        itemStyle: { color: c.cyan, opacity: 0.42, borderRadius: [4, 4, 0, 0] },
      });
    }
    if ((s.stress || []).some((v) => v !== null)) {
      bbStressSeries.push({
        name: "Avg Stress",
        type: "line",
        data: s.stress,
        smooth: true,
        showSymbol: false,
        connectNulls: true,
        lineStyle: { color: c.orange, width: 2.2 },
        itemStyle: { color: c.orange },
      });
    }
    chStress.setOption({
      tooltip: axisTooltip(c),
      legend: { top: 0, textStyle: { color: c.muted, fontSize: 12 } },
      grid: { left: 46, right: 24, top: 38, bottom: 28 },
      xAxis: {
        type: "category",
        data: dates,
        axisLabel: { color: c.muted, fontSize: 11 },
        axisLine: { lineStyle: { color: c.grid } },
      },
      yAxis: {
        type: "value",
        name: "0–100",
        min: 0,
        max: 100,
        nameTextStyle: { color: c.muted, fontSize: 11 },
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { lineStyle: { color: c.grid } },
      },
      series: bbStressSeries,
    }, true);
  }

  // 4. VO2 Max & Intensity Minutes (same row as Daily Steps & Goal)
  const hasVo2 = (s.vo2_max || []).some((v) => v !== null);
  const hasVo2Cyc = (s.vo2_max_cycling || []).some((v) => v !== null);
  const hasVigMins = (s.vigorous_intensity_mins || []).some((v) => v !== null && v > 0);
  const hasModMins = (s.moderate_intensity_mins || []).some((v) => v !== null && v > 0);
  const hasIntensityMins = hasVigMins || hasModMins;
  const chVo2 = getChart("chart-health-vo2");
  if (chVo2) {
    const vo2Series = [];
    if (hasIntensityMins) {
      vo2Series.push(
        {
          name: "Vigorous (min)",
          type: "bar",
          stack: "intensity",
          yAxisIndex: 1,
          data: s.vigorous_intensity_mins,
          barMaxWidth: 22,
          itemStyle: { color: c.dark ? "#0284c7" : "#0369a1", opacity: 0.85 },
        },
        {
          name: "Moderate (min)",
          type: "bar",
          stack: "intensity",
          yAxisIndex: 1,
          data: s.moderate_intensity_mins,
          barMaxWidth: 22,
          itemStyle: { color: c.cyan, opacity: 0.36, borderRadius: [4, 4, 0, 0] },
        }
      );
    }
    if (hasVo2) {
      vo2Series.push({
        name: "VO2 Max",
        type: "line",
        yAxisIndex: 0,
        data: s.vo2_max,
        smooth: true,
        showSymbol: false,
        connectNulls: true,
        lineStyle: { color: c.orange, width: 2.5 },
        itemStyle: { color: c.orange },
      });
    }
    if (hasVo2Cyc) {
      vo2Series.push({
        name: "VO2 Max (Cycling)",
        type: "line",
        yAxisIndex: 0,
        data: s.vo2_max_cycling,
        smooth: true,
        showSymbol: false,
        connectNulls: true,
        lineStyle: { color: c.cyan, width: 2.2 },
        itemStyle: { color: c.cyan },
      });
    }
    const vo2YAxes = [
      {
        type: "value",
        name: "ml/kg/min",
        scale: true,
        nameTextStyle: { color: c.muted, fontSize: 11 },
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { lineStyle: { color: c.grid } },
      },
    ];
    if (hasIntensityMins) {
      vo2YAxes.push({
        type: "value",
        name: "Minutes",
        min: 0,
        nameTextStyle: { color: c.muted, fontSize: 11 },
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { show: false },
      });
    }
    chVo2.setOption({
      tooltip: axisTooltip(c),
      legend: { top: 0, textStyle: { color: c.muted, fontSize: 12 } },
      grid: { left: 48, right: hasIntensityMins ? 48 : 24, top: 38, bottom: 28 },
      xAxis: {
        type: "category",
        data: dates,
        axisLabel: { color: c.muted, fontSize: 11 },
        axisLine: { lineStyle: { color: c.grid } },
      },
      yAxis: vo2YAxes,
      series: vo2Series,
    }, true);
  }

  // 5. Daily Steps & Step Goal Target Line
  const chSteps = getChart("chart-health-steps");
  if (chSteps) {
    const stepsSeries = [
      {
        name: "Steps",
        type: "bar",
        data: s.steps,
        barMaxWidth: 22,
        itemStyle: { color: c.cyan, opacity: 0.45, borderRadius: [4, 4, 0, 0] },
      },
    ];
    if ((s.step_goal || []).some((v) => v !== null)) {
      stepsSeries.push({
        name: "Step Goal",
        type: "line",
        data: s.step_goal,
        step: "middle",
        showSymbol: false,
        connectNulls: true,
        lineStyle: { color: c.orange, width: 2, type: "dashed" },
        itemStyle: { color: c.orange },
      });
    }
    chSteps.setOption({
      tooltip: axisTooltip(c),
      legend: { top: 0, textStyle: { color: c.muted, fontSize: 12 }, lineStyle: { type: "solid" } },
      grid: { left: 54, right: 24, top: 38, bottom: 28 },
      xAxis: {
        type: "category",
        data: dates,
        axisLabel: { color: c.muted, fontSize: 11 },
        axisLine: { lineStyle: { color: c.grid } },
      },
      yAxis: {
        type: "value",
        name: "Steps",
        nameTextStyle: { color: c.muted, fontSize: 11 },
        axisLabel: { color: c.muted, fontSize: 11 },
        splitLine: { lineStyle: { color: c.grid } },
      },
      series: stepsSeries,
    }, true);
  }
}

// ---------- Photos Gallery ----------

function fmtPhotoDayHeader(dayKey) {
  if (!dayKey || dayKey === "unknown") return "Unknown date";
  const parts = dayKey.split("-").map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return dayKey;
  const dt = new Date(parts[0], parts[1] - 1, parts[2]);
  const currentYear = new Date().getFullYear();
  const opts = parts[0] === currentYear
    ? { weekday: "short", month: "short", day: "numeric" }
    : { weekday: "short", month: "short", day: "numeric", year: "numeric" };
  return dt.toLocaleDateString("en-US", opts);
}

function cityOnly(label) {
  if (!label) return "";
  return String(label).split(",")[0].trim();
}

async function loadPhotos() {
  const seq = ++state.reqSeq.photos;
  const params = new URLSearchParams();
  if (state.sport && state.sport !== "All") params.set("sport", state.sport);
  if (state.year) params.set("year", state.year);

  const data = await apiGet(`/api/photos?${params.toString()}`);
  if (seq !== state.reqSeq.photos) return;
  state.photosData = data;
  state.photosItems = data.items || [];
  renderPhotosGallery(data);
  resolveMissingPhotoCities(state.photosItems, seq).catch(console.error);
}

function updatePhotosSyncBanner() {
  const data = state.photosData;
  const items = data ? (data.items || []) : [];
  const pending = data ? (data.pending_activities || 0) : 0;
  const banner = document.getElementById("photos-pending-banner");
  const bannerText = document.getElementById("photos-pending-text");
  const syncDot = document.getElementById("photos-sync-dot");
  const bannerBtn = document.getElementById("btn-photos-sync-now");
  const emptyBtn = document.getElementById("btn-photos-empty-sync");
  const emptyDesc = document.getElementById("photos-empty-desc");
  if (!banner || !bannerText || !bannerBtn) return;

  if (state.syncRunning && (pending > 0 || state.syncPhase === "photos" || !items.length)) {
    banner.classList.remove("hidden");
    banner.classList.add("syncing");
    if (syncDot) syncDot.classList.remove("hidden");
    bannerText.textContent = state.syncPhase === "photos" && state.syncMessage
      ? `Sync in progress — ${state.syncMessage}`
      : "Sync in progress — downloading Strava data & photos...";
    bannerBtn.textContent = "Sync in progress";
    bannerBtn.disabled = true;
    bannerBtn.classList.remove("btn-primary");
    bannerBtn.classList.add("btn-secondary");
    if (emptyBtn) {
      emptyBtn.textContent = "Sync in progress...";
      emptyBtn.disabled = true;
    }
    if (emptyDesc && !items.length) {
      emptyDesc.textContent = "Sync is currently running in the background. Downloaded photos will appear here as soon as it finishes.";
    }
    return;
  }

  banner.classList.remove("syncing");
  if (syncDot) syncDot.classList.add("hidden");
  bannerBtn.textContent = "Sync Now";
  bannerBtn.disabled = false;
  bannerBtn.classList.add("btn-primary");
  bannerBtn.classList.remove("btn-secondary");
  if (emptyBtn) {
    emptyBtn.textContent = "Sync Now";
    emptyBtn.disabled = false;
  }

  if (pending > 0 && items.length > 0) {
    bannerText.textContent = `${pending} ${pending === 1 ? "activity has" : "activities have"} photos ready to download.`;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
}

function photoGroupKey(item) {
  const dayKey = item.day_key || "unknown";
  const city = cityOnly(item.city);
  if (city) return `${dayKey}|city:${city.toLowerCase()}`;
  if (item.lat !== null && item.lng !== null && item.lat !== undefined && item.lng !== undefined) {
    return `${dayKey}|cell:${Number(item.lat).toFixed(2)},${Number(item.lng).toFixed(2)}`;
  }
  return `${dayKey}|none`;
}

function renderPhotosGallery(data) {
  const allItems = data.items || [];
  const pending = data.pending_activities || 0;
  const query = (state.photosSearch || "").trim().toLowerCase();
  const items = query
    ? allItems.filter((item) => {
        const haystack = [cityOnly(item.city), item.activity_name, item.caption]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        return haystack.includes(query);
      })
    : allItems;
  state.photosItems = items;

  const galleryEl = document.getElementById("photos-gallery");
  const emptyEl = document.getElementById("photos-empty");
  const toolbarEl = document.getElementById("photos-toolbar");
  const summaryCount = document.getElementById("photos-summary-count");
  const emptyTitle = emptyEl ? emptyEl.querySelector("h3") : null;
  const emptyBtn = document.getElementById("btn-photos-empty-sync");

  updatePhotosSyncBanner();

  if (!allItems.length) {
    galleryEl.innerHTML = "";
    if (toolbarEl) toolbarEl.classList.add("hidden");
    if (emptyTitle) emptyTitle.textContent = "No photos saved locally yet";
    if (emptyBtn) emptyBtn.classList.remove("hidden");
    const emptyDesc = document.getElementById("photos-empty-desc");
    if (state.syncRunning) {
      emptyDesc.textContent = "Sync is currently running in the background. Downloaded photos will appear here as soon as it finishes.";
    } else if (pending > 0) {
      emptyDesc.textContent = `${pending} ${pending === 1 ? "activity in your archive has" : "activities in your archive have"} Strava photos ready to download. Run a sync to save them locally.`;
    } else {
      emptyDesc.textContent = "Run a Strava sync to download photos attached to your activities and view them offline here.";
    }
    emptyEl.classList.remove("hidden");
    return;
  }

  if (toolbarEl) toolbarEl.classList.remove("hidden");
  summaryCount.textContent = query
    ? `${fmtNumber(items.length)} of ${fmtNumber(allItems.length)} ${allItems.length === 1 ? "photo" : "photos"}`
    : `${fmtNumber(items.length)} ${items.length === 1 ? "photo" : "photos"}`;

  if (!items.length) {
    galleryEl.innerHTML = "";
    if (emptyTitle) emptyTitle.textContent = "No matching photos";
    const emptyDesc = document.getElementById("photos-empty-desc");
    emptyDesc.textContent = `No photos match "${state.photosSearch.trim()}". Try another city or clear the search filter.`;
    if (emptyBtn) emptyBtn.classList.add("hidden");
    emptyEl.classList.remove("hidden");
    return;
  }

  emptyEl.classList.add("hidden");

  // Group by day + place so different places on the same day appear as separate groups
  const groups = [];
  const groupByKey = new Map();
  items.forEach((item, globalIndex) => {
    const dayKey = item.day_key || "unknown";
    const key = photoGroupKey(item);
    let grp = groupByKey.get(key);
    if (!grp) {
      grp = { groupKey: key, dayKey, city: item.city || "", coords: null, entries: [] };
      groupByKey.set(key, grp);
      groups.push(grp);
    }
    if (!grp.city && item.city) grp.city = item.city;
    if (!grp.coords && item.lat !== null && item.lng !== null && item.lat !== undefined && item.lng !== undefined) {
      grp.coords = { lat: item.lat, lng: item.lng };
    }
    grp.entries.push({ item, globalIndex });
  });

  galleryEl.innerHTML = groups
    .map((grp) => {
      const dateLabel = fmtPhotoDayHeader(grp.dayKey);
      const cityText = cityOnly(grp.city);
      const tilesHtml = grp.entries
        .map(({ item, globalIndex }) => {
          const alt = escapeHtml(item.caption || item.activity_name || "Activity photo");
          const thumbSrc = escapeHtml(item.thumb_url || item.url);
          return `
            <button type="button" class="photo-tile" data-photo-idx="${globalIndex}" title="${alt}">
              <img src="${thumbSrc}" alt="${alt}" loading="lazy" decoding="async" />
            </button>
          `;
        })
        .join("");
      return `
        <div class="photo-day-group" data-group-key="${escapeHtml(grp.groupKey)}">
          <div class="photo-day-header">
            <span class="photo-day-date">${escapeHtml(dateLabel)}</span>
            <span class="photo-day-city" data-group-city="${escapeHtml(grp.groupKey)}">${escapeHtml(cityText)}</span>
          </div>
          <div class="photo-day-strip">${tilesHtml}</div>
        </div>
      `;
    })
    .join("");

  galleryEl.querySelectorAll(".photo-tile").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.photoIdx);
      if (!Number.isNaN(idx)) openPhotoLightbox(idx);
    });
  });
}

async function resolveMissingPhotoCities(items, seq) {
  // Collect unique rounded coordinate cells for groups that don't yet have a cached city
  const pendingByCell = new Map();
  items.forEach((item) => {
    if (item.city || item.lat === null || item.lng === null || item.lat === undefined || item.lng === undefined) {
      return;
    }
    const cell = `${Number(item.lat).toFixed(2)},${Number(item.lng).toFixed(2)}`;
    if (!pendingByCell.has(cell)) {
      pendingByCell.set(cell, { lat: item.lat, lng: item.lng, groupKeys: new Set(), items: [] });
    }
    const entry = pendingByCell.get(cell);
    entry.groupKeys.add(photoGroupKey(item));
    entry.items.push(item);
  });

  let resolvedCount = 0;
  for (const entry of pendingByCell.values()) {
    if (seq !== state.reqSeq.photos || state.view !== "photos") return;
    if (resolvedCount >= 12) break;
    try {
      const res = await apiPost("/api/map/resolve-place", { lat: entry.lat, lng: entry.lng });
      const city = cityOnly(res && res.label);
      if (city && !/^-?\d+\.\d+,\s*-?\d+\.\d+$/.test(city)) {
        entry.items.forEach((it) => { it.city = city; });
        entry.groupKeys.forEach((gk) => {
          const el = document.querySelector(`[data-group-city="${CSS.escape(gk)}"]`);
          if (el && !el.textContent) el.textContent = city;
        });
      }
      resolvedCount += 1;
      if (res && !res.cached) {
        await new Promise((r) => setTimeout(r, 1100));
      }
    } catch {
      break;
    }
  }
}

function openPhotoLightbox(index) {
  if (!state.photosItems.length) return;
  const clamped = (index + state.photosItems.length) % state.photosItems.length;
  state.lightboxIndex = clamped;
  const item = state.photosItems[clamped];

  document.getElementById("lightbox-img").src = item.url;
  document.getElementById("lightbox-img").alt = item.caption || item.activity_name || "Activity photo";
  document.getElementById("lightbox-date").textContent = fmtPhotoDayHeader(item.day_key);
  document.getElementById("lightbox-city").textContent = cityOnly(item.city);
  document.getElementById("lightbox-sport").textContent = item.sport || "";
  document.getElementById("lightbox-title").textContent = item.activity_name || "";

  const capEl = document.getElementById("lightbox-caption");
  if (item.caption) {
    capEl.textContent = item.caption;
    capEl.classList.remove("hidden");
  } else {
    capEl.textContent = "";
    capEl.classList.add("hidden");
  }

  const showNav = state.photosItems.length > 1;
  document.getElementById("lightbox-prev").classList.toggle("hidden", !showNav);
  document.getElementById("lightbox-next").classList.toggle("hidden", !showNav);
  document.getElementById("photo-lightbox").classList.remove("hidden");
}

function closePhotoLightbox() {
  state.lightboxIndex = -1;
  document.getElementById("photo-lightbox").classList.add("hidden");
  document.getElementById("lightbox-img").src = "";
}

// ---------- Personal Bests & Records ----------

function fmtDeltaSeconds(sec) {
  if (sec === null || sec === undefined) return "—";
  if (sec === 0) return "PR";
  const sign = sec > 0 ? "+" : "-";
  const abs = Math.abs(Math.round(sec));
  const h = Math.floor(abs / 3600);
  const m = Math.floor((abs % 3600) / 60);
  const s = abs % 60;
  if (h > 0) return `${sign}${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${sign}${m}:${String(s).padStart(2, "0")}`;
}

function populateRecordsSportDropdown(sports, selectedSport) {
  const sel = document.getElementById("records-sport");
  if (!sel) return;
  sel.innerHTML = "";
  (sports || []).forEach((sp) => {
    const opt = document.createElement("option");
    opt.value = sp;
    opt.textContent = sp;
    sel.appendChild(opt);
  });
  if (selectedSport && (sports || []).includes(selectedSport)) {
    state.recordsSport = selectedSport;
    sel.value = selectedSport;
  } else if (sports && sports.length > 0) {
    state.recordsSport = sports[0];
    sel.value = sports[0];
  }
}

async function loadRecords() {
  const seq = ++state.reqSeq.records;
  const params = new URLSearchParams();
  if (state.recordsSport) params.set("sport", state.recordsSport);
  if (state.year) params.set("year", state.year);

  const data = await apiGet(`/api/records?${params.toString()}`);
  if (seq !== state.reqSeq.records) return;
  state.recordsData = data;
  populateRecordsSportDropdown(data.filters.available_sports, data.filters.sport);
  populateFilterDropdowns(data.filters);
  renderRecordsCards(data);
  renderBestEffortsTable(data);
}

function renderRecordsCards(data) {
  const grid = document.getElementById("records-session-grid");
  if (!grid) return;
  const sr = data.session_records || {};
  const vr = data.volume_records || {};
  const cards = [];

  if (sr.longest_distance) {
    const r = sr.longest_distance;
    cards.push({
      label: "Longest Distance",
      badge: r.sport,
      value: fmtDist(r.distance_km, 2),
      accent: "accent-orange",
      sub: r.name,
      meta: `${r.date} · ${fmtDuration(r.moving_time)}`,
      actId: r.activity_id,
    });
  }
  if (sr.longest_duration) {
    const r = sr.longest_duration;
    cards.push({
      label: "Longest Duration",
      badge: r.sport,
      value: fmtDuration(r.moving_time),
      accent: "",
      sub: r.name,
      meta: `${r.date} · ${fmtDist(r.distance_km, 1)}`,
      actId: r.activity_id,
    });
  }
  if (sr.biggest_climb) {
    const r = sr.biggest_climb;
    cards.push({
      label: "Biggest Climb",
      badge: r.sport,
      value: fmtElev(r.elevation_m),
      accent: "",
      sub: r.name,
      meta: `${r.date} · ${fmtDist(r.distance_km, 1)}`,
      actId: r.activity_id,
    });
  }
  if (sr.fastest_session) {
    const r = sr.fastest_session;
    cards.push({
      label: "Fastest Session",
      badge: r.sport,
      value: fmtPaceOrSpeed(r.average_speed, r.sport),
      accent: "accent-cyan",
      sub: r.name,
      meta: `${r.date} · ${fmtDist(r.distance_km, 1)}`,
      actId: r.activity_id,
    });
  }
  if (sr.highest_effort) {
    const r = sr.highest_effort;
    cards.push({
      label: "Highest Relative Effort",
      badge: r.sport,
      value: fmtNumber(r.suffer_score, 0),
      accent: "accent-orange",
      sub: r.name,
      meta: `${r.date} · ${fmtDuration(r.moving_time)}`,
      actId: r.activity_id,
    });
  } else if (sr.highest_power) {
    const r = sr.highest_power;
    cards.push({
      label: "Highest Power",
      badge: r.sport,
      value: `${fmtNumber(r.watts, 0)} W`,
      accent: "accent-cyan",
      sub: r.name,
      meta: `${r.date} · ${fmtDuration(r.moving_time)}`,
      actId: r.activity_id,
    });
  }
  if (vr.best_month) {
    const m = vr.best_month;
    cards.push({
      label: "Best Month",
      badge: `${m.sessions} sess`,
      value: fmtDist(m.distance_km, 1),
      accent: "",
      sub: fmtMonthLabel(m.month),
      meta: `${fmtNumber(m.moving_hours, 1)} h · ${fmtElev(m.elevation_m)} elev`,
      actId: null,
    });
  }
  if (vr.best_week) {
    const w = vr.best_week;
    cards.push({
      label: "Best Week",
      badge: `${w.sessions} sess`,
      value: fmtDist(w.distance_km, 1),
      accent: "",
      sub: `Week of ${w.week_start}`,
      meta: `${fmtNumber(w.moving_hours, 1)} h moving time`,
      actId: null,
    });
  }
  if (vr.longest_streak) {
    const st = vr.longest_streak;
    cards.push({
      label: "Longest Streak",
      badge: "Days",
      value: `${st.days} ${st.days === 1 ? "day" : "days"}`,
      accent: "accent-cyan",
      sub: `${st.start_date} → ${st.end_date}`,
      meta: "Consecutive active days",
      actId: null,
    });
  }

  if (!cards.length) {
    grid.innerHTML = `<div class="card records-empty muted" style="grid-column:1/-1;">No activities found for this filter.</div>`;
    return;
  }

  grid.innerHTML = cards
    .map((c) => {
      const clickAttr = c.actId ? `data-open-activity="${c.actId}"` : "";
      const clickClass = c.actId ? "record-card-clickable" : "";
      return `
        <div class="card record-card ${clickClass}" ${clickAttr} ${c.actId ? 'title="Click to open activity telemetry"' : ""}>
          <div class="record-card-top">
            <span class="kpi-label">${escapeHtml(c.label)}</span>
            <span class="badge badge-idle">${escapeHtml(c.badge)}</span>
          </div>
          <strong class="record-card-val ${c.accent}">${escapeHtml(c.value)}</strong>
          <div class="record-card-sub">${escapeHtml(c.sub)}</div>
          <div class="record-card-meta">${escapeHtml(c.meta)}</div>
        </div>
      `;
    })
    .join("");
}

function renderBestEffortsTable(data) {
  const efforts = data.best_efforts || [];
  const hasYear = Boolean(data.filters?.year);
  const yearLabel = data.filters?.year ? String(data.filters.year) : "All-Time";

  const hint = document.getElementById("records-efforts-hint");
  const emptyEl = document.getElementById("records-efforts-empty");
  const wrapEl = document.getElementById("records-efforts-table-wrap");
  const thead = document.getElementById("records-efforts-thead");
  const tbody = document.getElementById("records-efforts-tbody");

  hint.textContent = hasYear
    ? `${yearLabel} best vs All-Time PR · Click a row to expand Top 3`
    : `All-Time PRs (${efforts.length} distances) · Click a row to expand Top 3`;

  if (!efforts.length) {
    emptyEl.classList.remove("hidden");
    wrapEl.classList.add("hidden");
    return;
  }
  emptyEl.classList.add("hidden");
  wrapEl.classList.remove("hidden");

  if (hasYear) {
    thead.innerHTML = `
      <th>Distance</th>
      <th class="num">${escapeHtml(yearLabel)} Best</th>
      <th class="num">Pace</th>
      <th class="num">All-Time PR</th>
      <th class="num">Gap</th>
      <th>Activity</th>
      <th>Date</th>
      <th class="num">Podium</th>
    `;
  } else {
    thead.innerHTML = `
      <th>Distance</th>
      <th class="num">All-Time PR</th>
      <th class="num">Pace</th>
      <th>Activity</th>
      <th>Date</th>
      <th class="num">Podium</th>
    `;
  }

  const colSpan = hasYear ? 8 : 6;
  const medals = ["#1", "#2", "#3"];
  const rows = [];

  efforts.forEach((ef) => {
    const key = ef.distance_name;
    const expanded = Boolean(state.recordsExpandedDists[key]);
    const pb = ef.period_best;
    const atb = ef.all_time_best;
    const active = pb || atb;
    const paceStr = pb ? fmtPaceOrSpeed(pb.speed_mps, pb.sport || "Run") : "—";

    let gapBadge = `<span class="muted">—</span>`;
    if (hasYear && pb) {
      if (ef.is_all_time_pr) {
        gapBadge = `<span class="badge badge-ok">ALL-TIME PR</span>`;
      } else {
        gapBadge = `<span class="badge badge-idle">${escapeHtml(fmtDeltaSeconds(ef.delta_sec))}</span>`;
      }
    }

    const actCell = pb
      ? `<a href="#" class="effort-link" data-open-activity="${pb.activity_id}">${escapeHtml(pb.activity_name)}</a>`
      : `<span class="muted">No effort in ${escapeHtml(yearLabel)}</span>`;
    const dateCell = pb ? escapeHtml(pb.date) : "—";

    const podiumSource = hasYear ? (ef.top3.length ? ef.top3 : ef.all_time_top3) : ef.all_time_top3;
    const btnLabel = expanded ? "Hide ▲" : `Top ${podiumSource.length} ▾`;

    if (hasYear) {
      rows.push(`
        <tr class="effort-main-row" data-toggle-effort="${escapeHtml(key)}">
          <td><strong>${escapeHtml(ef.distance_name)}</strong></td>
          <td class="num"><strong>${pb ? fmtDuration(pb.elapsed_time) : "—"}</strong></td>
          <td class="num">${escapeHtml(paceStr)}</td>
          <td class="num muted">${fmtDuration(atb.elapsed_time)}</td>
          <td class="num">${gapBadge}</td>
          <td>${actCell}</td>
          <td>${dateCell}</td>
          <td class="num"><button type="button" class="effort-expand-btn" data-toggle-effort="${escapeHtml(key)}">${btnLabel}</button></td>
        </tr>
      `);
    } else {
      rows.push(`
        <tr class="effort-main-row" data-toggle-effort="${escapeHtml(key)}">
          <td><strong>${escapeHtml(ef.distance_name)}</strong></td>
          <td class="num"><strong class="accent-orange">${fmtDuration(atb.elapsed_time)}</strong></td>
          <td class="num">${escapeHtml(fmtPaceOrSpeed(atb.speed_mps, atb.sport || "Run"))}</td>
          <td><a href="#" class="effort-link" data-open-activity="${atb.activity_id}">${escapeHtml(atb.activity_name)}</a></td>
          <td>${escapeHtml(atb.date)}</td>
          <td class="num"><button type="button" class="effort-expand-btn" data-toggle-effort="${escapeHtml(key)}">${btnLabel}</button></td>
        </tr>
      `);
    }

    if (expanded) {
      const podiumTitle = hasYear && !ef.top3.length ? `All-Time Top ${podiumSource.length}` : `${yearLabel} Top ${podiumSource.length}`;
      const itemsHtml = podiumSource
        .map(
          (p, idx) => `
          <div class="effort-podium-item">
            <div class="effort-podium-left">
              <span class="badge ${idx === 0 ? "badge-sport" : "badge-idle"} effort-medal">${medals[idx] || `#${idx + 1}`}</span>
              <span class="effort-podium-time">${fmtDuration(p.elapsed_time)}</span>
              <span class="effort-podium-pace">${escapeHtml(fmtPaceOrSpeed(p.speed_mps, p.sport || "Run"))}</span>
              <a href="#" class="effort-link" data-open-activity="${p.activity_id}">${escapeHtml(p.activity_name)}</a>
            </div>
            <div class="effort-podium-right">
              <span>${escapeHtml(p.date)}</span>
              ${p.activity_id === atb.activity_id ? '<span class="badge badge-ok">All-Time PR</span>' : ""}
            </div>
          </div>`
        )
        .join("");

      rows.push(`
        <tr class="effort-podium-row">
          <td colspan="${colSpan}">
            <div class="card-hint" style="margin-bottom:6px;">${escapeHtml(ef.distance_name)} · ${escapeHtml(podiumTitle)}</div>
            <div class="effort-podium-list">${itemsHtml}</div>
          </td>
        </tr>
      `);
    }
  });

  tbody.innerHTML = rows.join("");
  tbody.querySelectorAll("[data-toggle-effort]").forEach((el) => {
    el.addEventListener("click", (e) => {
      if (e.target.closest("[data-open-activity]")) return;
      e.stopPropagation();
      const dist = el.getAttribute("data-toggle-effort");
      if (!dist) return;
      state.recordsExpandedDists[dist] = !state.recordsExpandedDists[dist];
      renderBestEffortsTable(state.recordsData);
    });
  });
}

// ---------- AI Coach Insights ----------

function fmtDateTimeLocal(iso) {
  if (!iso) return "—";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso.slice(0, 16).replace("T", " ");
  return dt.toLocaleString("en-GB", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function populateInsightsSportDropdown(sports) {
  const sel = document.getElementById("insights-sport");
  if (!sel) return;
  sel.innerHTML = `<option value="All">All Sports</option>`;
  (sports || []).forEach((sp) => {
    const opt = document.createElement("option");
    opt.value = sp;
    opt.textContent = sp;
    sel.appendChild(opt);
  });
  if (state.insightsSport !== "All" && !(sports || []).includes(state.insightsSport)) {
    state.insightsSport = "All";
  }
  sel.value = state.insightsSport;
}

function renderInsightProviders(providers) {
  state.insightProviders = providers || [];
  const provSel = document.getElementById("insight-provider");
  const modelSel = document.getElementById("insight-model");
  const notice = document.getElementById("insight-provider-notice");
  const genBtn = document.getElementById("btn-insight-generate");

  const configured = state.insightProviders.filter((p) => p.configured);
  provSel.innerHTML = "";

  if (configured.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "AI not available (no key)";
    opt.disabled = true;
    opt.selected = true;
    provSel.appendChild(opt);
    provSel.disabled = true;

    modelSel.innerHTML = "";
    const mOpt = document.createElement("option");
    mOpt.value = "";
    mOpt.textContent = "—";
    mOpt.disabled = true;
    mOpt.selected = true;
    modelSel.appendChild(mOpt);
    modelSel.disabled = true;

    notice.innerHTML =
      "No AI provider configured yet. Add a <strong>Gemini</strong>, <strong>OpenAI</strong>, " +
      "<strong>Anthropic</strong> API key, or a <strong>Local AI (Ollama / LM Studio)</strong> endpoint in " +
      "<a href=\"#\" id=\"link-open-settings-ai\" class=\"effort-link\">Settings → Integrations</a> " +
      "to enable AI coaching.";
    const link = notice.querySelector("#link-open-settings-ai");
    if (link) {
      link.addEventListener("click", (e) => {
        e.preventDefault();
        switchView("settings");
      });
    }
    notice.classList.remove("hidden");
    genBtn.disabled = true;
    return;
  }

  provSel.disabled = false;
  configured.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.label;
    provSel.appendChild(opt);
  });

  const savedProv = safeStorageGet("peakpulse-insight-provider", "");
  const chosen = configured.find((p) => p.id === savedProv) || configured[0];
  provSel.value = chosen.id;
  syncInsightModelSelect();
}

function syncInsightModelSelect() {
  const provId = document.getElementById("insight-provider").value;
  const modelSel = document.getElementById("insight-model");
  const notice = document.getElementById("insight-provider-notice");
  const spec = state.insightProviders.find((p) => p.id === provId && p.configured);
  modelSel.innerHTML = "";
  if (!spec) {
    modelSel.disabled = true;
    updateGenerateButtonState();
    return;
  }

  const models = spec.models || [];
  if (models.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "No models found";
    opt.disabled = true;
    opt.selected = true;
    modelSel.appendChild(opt);
    modelSel.disabled = true;

    if (spec.id === "local") {
      const target = escapeHtml(spec.base_url || "local server");
      const reason = spec.reachable
        ? `Connected to <strong>${target}</strong>, but no local models are installed yet.`
        : `Local AI server at <strong>${target}</strong> is unreachable. Start Ollama / LM Studio and `;
      notice.innerHTML =
        `${reason}` +
        (spec.reachable ? " Pull/load a model and " : "") +
        `<a href="#" id="link-retry-local-models" class="effort-link">refresh</a> or check ` +
        `<a href="#" id="link-open-settings-ai" class="effort-link">Settings → Integrations</a>.`;
      const retryLink = notice.querySelector("#link-retry-local-models");
      if (retryLink) {
        retryLink.addEventListener("click", (e) => {
          e.preventDefault();
          loadInsights().catch(console.error);
        });
      }
      const settingsLink = notice.querySelector("#link-open-settings-ai");
      if (settingsLink) {
        settingsLink.addEventListener("click", (e) => {
          e.preventDefault();
          switchView("settings");
        });
      }
      notice.classList.remove("hidden");
    }
    updateGenerateButtonState();
    return;
  }

  notice.classList.add("hidden");
  modelSel.disabled = false;
  models.forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    modelSel.appendChild(opt);
  });
  const savedModel = safeStorageGet(`peakpulse-insight-model-${provId}`, "");
  modelSel.value = models.includes(savedModel) ? savedModel : (spec.default_model || models[0]);
  updateGenerateButtonState();
}

function updateGenerateButtonState() {
  const genBtn = document.getElementById("btn-insight-generate");
  const genLabel = document.getElementById("btn-insight-generate-label");
  const provId = document.getElementById("insight-provider").value;
  const modelVal = document.getElementById("insight-model").value;
  const hasConfigured = Boolean(provId) && state.insightProviders.some((p) => p.id === provId && p.configured);
  const hasModel = Boolean(modelVal);
  const hasActivities = (state.insightsData?.context?.total_activities_all_time || 0) > 0;
  genBtn.disabled = state.insightsGenerating || !hasConfigured || !hasModel || !hasActivities;
  const labelText = state.insightsGenerating ? "Analyzing..." : "Generate Coach Insight";
  if (genLabel) genLabel.textContent = labelText;
  else genBtn.textContent = labelText;
}

function renderInsightHorizons(context) {
  const sport = context.sport;
  const k7 = context.windows.last_7d.kpis;
  const k30 = context.windows.last_30d.kpis;
  const kPrev30 = context.windows.last_30d.prev_30d_kpis;
  const k365 = context.windows.last_365d.kpis;

  document.getElementById("ins-7d-sessions").textContent = `${k7.sessions} ${k7.sessions === 1 ? "session" : "sessions"}`;
  document.getElementById("ins-7d-dist").textContent = fmtDist(k7.distance_km, 1);
  document.getElementById("ins-7d-meta").textContent = `${fmtNumber(k7.moving_hours, 1)} h · ${fmtElev(k7.elevation_m)} elev`;
  document.getElementById("ins-7d-perf").textContent =
    `Pace/Speed: ${fmtPaceOrSpeed(k7.avg_speed_mps, sport)} · Avg HR: ${k7.avg_hr ? `${k7.avg_hr} bpm` : "—"}`;

  let delta30 = "—";
  if (kPrev30.distance_km > 0) {
    const pct = Math.round(((k30.distance_km - kPrev30.distance_km) / kPrev30.distance_km) * 100);
    delta30 = `${pct >= 0 ? "+" : ""}${pct}%`;
  } else if (k30.distance_km > 0) {
    delta30 = "new";
  }
  document.getElementById("ins-30d-sessions").textContent = `${k30.sessions} ${k30.sessions === 1 ? "session" : "sessions"}`;
  document.getElementById("ins-30d-dist").textContent = fmtDist(k30.distance_km, 1);
  document.getElementById("ins-30d-meta").textContent = `${fmtNumber(k30.moving_hours, 1)} h · ${fmtElev(k30.elevation_m)} elev`;
  document.getElementById("ins-30d-perf").textContent =
    `vs prev 30d: ${delta30} · Avg HR: ${k30.avg_hr ? `${k30.avg_hr} bpm` : "—"}`;

  document.getElementById("ins-365d-sessions").textContent = `${k365.sessions} ${k365.sessions === 1 ? "session" : "sessions"}`;
  document.getElementById("ins-365d-dist").textContent = fmtDist(k365.distance_km, 1);
  document.getElementById("ins-365d-meta").textContent = `${fmtNumber(k365.moving_hours, 1)} h · ${fmtElev(k365.elevation_m)} elev`;
  document.getElementById("ins-365d-perf").textContent =
    `Longest: ${k365.longest_km ? fmtDist(k365.longest_km, 1) : "—"} · Avg HR: ${k365.avg_hr ? `${k365.avg_hr} bpm` : "—"}`;
}

function renderInsightHistorySelect(history) {
  const sel = document.getElementById("insight-history-select");
  sel.innerHTML = "";
  (history || []).forEach((item, idx) => {
    const opt = document.createElement("option");
    opt.value = String(item.id);
    const latestTag = idx === 0 ? " (Latest)" : "";
    opt.textContent = `${fmtDateTimeLocal(item.generated_at)} · ${item.model}${latestTag}`;
    sel.appendChild(opt);
  });
  if (history && history.length > 0) {
    const exists = history.some((h) => h.id === state.insightsSelectedId);
    if (!exists) state.insightsSelectedId = history[0].id;
    sel.value = String(state.insightsSelectedId);
  } else {
    state.insightsSelectedId = null;
  }
}

function renderSelectedInsight() {
  const data = state.insightsData;
  const history = data?.history || [];
  const metaCard = document.getElementById("insight-meta-card");
  const emptyEl = document.getElementById("insight-empty-state");
  const bodyEl = document.getElementById("insight-report-body");

  if (!history.length) {
    metaCard.classList.add("hidden");
    bodyEl.classList.add("hidden");
    emptyEl.classList.toggle("hidden", state.insightsGenerating);
    return;
  }

  const item = history.find((h) => h.id === state.insightsSelectedId) || history[0];
  state.insightsSelectedId = item.id;
  document.getElementById("insight-history-select").value = String(item.id);

  metaCard.classList.remove("hidden");
  emptyEl.classList.add("hidden");
  bodyEl.classList.remove("hidden");

  // Stale badge if viewing latest and new activities arrived after generation
  const staleBadge = document.getElementById("insight-stale-badge");
  const isLatest = item.id === history[0].id;
  const newCount = data.new_activities_since_latest || 0;
  if (isLatest && newCount > 0) {
    staleBadge.textContent = `+${newCount} new ${newCount === 1 ? "activity" : "activities"} since this insight`;
    staleBadge.classList.remove("hidden");
  } else {
    staleBadge.classList.add("hidden");
  }

  // Metadata chips
  const ds = item.data_summary || {};
  const d7 = ds.last_7d || {};
  const d30 = ds.last_30d || {};
  const d365 = ds.last_365d || {};
  const providerDisplay = item.provider === "local" ? "Local AI" : item.provider;
  const chips = [
    `<span class="insight-chip">Generated <strong>${escapeHtml(fmtDateTimeLocal(item.generated_at))}</strong></span>`,
    `<span class="insight-chip">Model <strong>${escapeHtml(providerDisplay)} / ${escapeHtml(item.model)}</strong></span>`,
    `<span class="insight-chip">Data <strong>7d: ${fmtDist(d7.distance_km || 0, 1)} (${d7.sessions || 0}) · 30d: ${fmtDist(d30.distance_km || 0, 1)} (${d30.sessions || 0}) · 365d: ${fmtDist(d365.distance_km || 0, 1)} (${d365.sessions || 0})</strong></span>`,
  ];
  if (item.latest_activity_date) {
    chips.push(
      `<span class="insight-chip">Latest workout <strong>${escapeHtml(item.latest_activity_date)}</strong></span>`
    );
  }
  if (item.provider === "local") {
    chips.push(`<span class="insight-chip">Mode <strong>Offline · 0 cost</strong></span>`);
  } else if (item.input_tokens !== null && item.input_tokens !== undefined) {
    const outTok = item.output_tokens ?? 0;
    chips.push(
      `<span class="insight-chip">Tokens <strong>${fmtNumber(item.input_tokens)} in / ${fmtNumber(outTok)} out</strong></span>`
    );
  }
  document.getElementById("insight-meta-chips").innerHTML = chips.join("");

  // Structured Coach Report
  const rep = item.report || {};
  document.getElementById("ins-rep-headline").textContent = rep.headline || "Coach Analysis";
  const statusEl = document.getElementById("ins-rep-status");
  const tone = ["ok", "cyan", "warn", "err", "idle"].includes(rep.status_tone) ? rep.status_tone : "cyan";
  statusEl.className = `badge badge-${tone}`;
  statusEl.textContent = rep.status_label || "Analyzed";
  document.getElementById("ins-rep-summary").textContent = rep.summary || "";

  const goalUsedEl = document.getElementById("ins-rep-goal-used");
  if (item.goal) {
    goalUsedEl.innerHTML = `<strong>Goal context:</strong> ${escapeHtml(item.goal)}`;
    goalUsedEl.classList.remove("hidden");
  } else {
    goalUsedEl.classList.add("hidden");
  }

  // Week review
  const wk = rep.week_review || {};
  document.getElementById("ins-rep-week-summary").textContent = wk.summary || "";
  document.getElementById("ins-rep-week-highlights").innerHTML = (wk.highlights || [])
    .map((h) => `<li>${escapeHtml(h)}</li>`)
    .join("");

  // Trends
  const tr = rep.trends || {};
  document.getElementById("ins-rep-trends-summary").textContent = tr.summary || "";
  document.getElementById("ins-rep-trends-metrics").innerHTML = (tr.metrics || [])
    .map(
      (m) => `
      <div class="insight-metric-box">
        <span class="insight-metric-label">${escapeHtml(m.label || "")}</span>
        <strong class="insight-metric-val">${escapeHtml(m.value || "—")}</strong>
        <span class="insight-metric-note">${escapeHtml(m.note || "")}</span>
      </div>`
    )
    .join("");

  // Strengths & Watch-outs
  document.getElementById("ins-rep-strengths").innerHTML = (rep.strengths || [])
    .map((s) => `<li>${escapeHtml(s)}</li>`)
    .join("");
  document.getElementById("ins-rep-watchouts").innerHTML = (rep.watch_outs || [])
    .map((w) => `<li>${escapeHtml(w)}</li>`)
    .join("");

  // Actionable Next Steps
  const prioClass = { high: "badge-err", medium: "badge-warn", low: "badge-idle" };
  document.getElementById("ins-rep-steps").innerHTML = (rep.next_steps || [])
    .map(
      (step, idx) => `
      <div class="insight-step-item">
        <span class="insight-step-num">${idx + 1}</span>
        <div class="insight-step-content">
          <div class="insight-step-title-row">
            <span class="insight-step-title">${escapeHtml(step.title || "")}</span>
            <span class="badge ${prioClass[step.priority] || "badge-idle"}">${escapeHtml(step.priority || "medium")}</span>
          </div>
          ${step.detail ? `<div class="insight-step-detail">${escapeHtml(step.detail)}</div>` : ""}
        </div>
      </div>`
    )
    .join("");
}

function setInsightError(msg) {
  const el = document.getElementById("insight-error");
  if (!msg) {
    el.textContent = "";
    el.classList.add("hidden");
  } else {
    el.textContent = msg;
    el.classList.remove("hidden");
  }
}

async function loadInsights() {
  const seq = ++state.reqSeq.insights;
  setInsightError("");
  const params = new URLSearchParams();
  if (state.insightsSport && state.insightsSport !== "All") {
    params.set("sport", state.insightsSport);
  }
  const data = await apiGet(`/api/insights?${params.toString()}`);
  if (seq !== state.reqSeq.insights) return;
  state.insightsData = data;
  populateInsightsSportDropdown(data.context.available_sports);
  renderInsightHorizons(data.context);
  renderInsightProviders(data.providers);

  const goalInput = document.getElementById("insight-goal-input");
  if (document.activeElement !== goalInput) {
    goalInput.value = data.context.goal || "";
  }

  renderInsightHistorySelect(data.history);
  renderSelectedInsight();
  updateGenerateButtonState();
}

async function saveInsightGoal() {
  const goalInput = document.getElementById("insight-goal-input");
  const savedEl = document.getElementById("insight-goal-saved");
  const goal = goalInput.value.trim();
  if (state.insightsData && goal === (state.insightsData.context.goal || "")) {
    return;
  }
  await apiPost("/api/insights/goal", {
    sport: state.insightsSport || "All",
    goal,
  });
  if (state.insightsData) {
    state.insightsData.context.goal = goal;
  }
  savedEl.classList.remove("hidden");
  setTimeout(() => savedEl.classList.add("hidden"), 1800);
}

async function triggerGenerateInsight() {
  if (state.insightsGenerating) return;
  const provider = document.getElementById("insight-provider").value;
  const model = document.getElementById("insight-model").value;
  const language = document.getElementById("insight-language").value;
  const goal = document.getElementById("insight-goal-input").value.trim();

  setInsightError("");
  state.insightsGenerating = true;
  updateGenerateButtonState();
  document.getElementById("insight-loading-sub").textContent =
    `Using ${provider} / ${model} (${language === "it" ? "Italiano" : "English"})...`;
  document.getElementById("insight-loading-state").classList.remove("hidden");
  document.getElementById("insight-empty-state").classList.add("hidden");

  try {
    const res = await apiPost("/api/insights/generate", {
      sport: state.insightsSport || "All",
      provider,
      model,
      language,
      goal,
    });
    if (state.insightsData) {
      state.insightsData.context.goal = goal;
      state.insightsData.history = res.history || [];
      state.insightsData.new_activities_since_latest = res.new_activities_since_latest || 0;
    }
    state.insightsSelectedId = res.insight?.id || null;
    renderInsightHistorySelect(state.insightsData?.history || []);
    renderSelectedInsight();
  } catch (err) {
    setInsightError(err.message || "Failed to generate insight.");
    renderSelectedInsight();
  } finally {
    state.insightsGenerating = false;
    document.getElementById("insight-loading-state").classList.add("hidden");
    updateGenerateButtonState();
  }
}

async function deleteSelectedInsight() {
  if (!state.insightsSelectedId) return;
  const idToDelete = state.insightsSelectedId;
  setInsightError("");
  try {
    await apiDelete(`/api/insights/${idToDelete}`);
    state.insightsSelectedId = null;
    await loadInsights();
  } catch (err) {
    setInsightError(err.message || "Failed to delete insight.");
  }
}

// ---------- Update Notifier ----------

function applyUpdateStatus(info) {
  state.updateInfo = info || null;
  const btn = document.getElementById("sidebar-github-link");
  const label = document.getElementById("sidebar-github-label");
  if (!btn || !label) return;

  if (info && info.update_available) {
    const versionTag = info.latest_version ? `v${String(info.latest_version).replace(/^v/i, "")}` : "new version";
    btn.classList.add("update-available");
    label.textContent = "Update Available";
    btn.title = `Update available (${versionTag}) — Open release on GitHub`;
  } else {
    btn.classList.remove("update-available");
    label.textContent = "GitHub";
    btn.title = "Open PeakPulse on GitHub";
  }
}

async function checkForUpdates() {
  if (state.settings.update_check_enabled === false) {
    applyUpdateStatus(null);
    return;
  }
  try {
    const data = await apiGet("/api/update-check");
    applyUpdateStatus(data);
  } catch {
    // Offline or GitHub API unreachable — keep default GitHub button silently
  }
}

// ---------- Init ----------

// ---------- Ask Coach Interactive Chat Drawer ----------

function getActiveCoachChatParams() {
  if (state.view === "monthly") {
    const monthEl = document.getElementById("filter-month");
    return {
      scope: "training",
      sport: state.monthlySport || "All",
      month: monthEl && monthEl.value ? monthEl.value : "",
    };
  }
  if (state.view === "health") {
    const rangeEl = document.getElementById("health-range");
    const rawDays = rangeEl ? parseInt(rangeEl.value, 10) : 30;
    return {
      scope: "health",
      days: Number.isFinite(rawDays) ? rawDays : 30,
    };
  }
  if (state.view === "activities" && state.detailRecord && state.detailRecord.id) {
    return {
      scope: "activity",
      activity_id: state.detailRecord.id,
    };
  }
  return null;
}

function getCoachQuickPrompts(scope, lang) {
  const isIt = lang !== "en";
  if (scope === "health") {
    return isIt
      ? [
          "Come sta andando il mio recupero (HRV, sonno, FC a riposo) rispetto al carico di allenamento?",
          "Vedi segnali di fatica accumulata o sovrallenamento negli ultimi 30 giorni?",
          "Come dovrei calibrare l'intensità della prossima settimana in base ai miei dati Health?",
        ]
      : [
          "How is my recovery (HRV, sleep, resting HR) trending compared to my training load?",
          "Do you see any signs of accumulated fatigue or overreaching over the last 30 days?",
          "How should I adjust next week's training intensity based on my Health metrics?",
        ];
  }
  if (scope === "activity") {
    return isIt
      ? [
          "Analizza questa sessione: ritmo, gestione dei lap/split e deriva cardiaca.",
          "Come si inserisce questo allenamento rispetto al mio stato di recupero e carico recente?",
          "Cosa ha funzionato bene e cosa miglioreresti la prossima volta?",
        ]
      : [
          "Analyze this workout: pacing, lap/split execution, and cardiac drift.",
          "How does this session fit with my recent recovery state and training load?",
          "What went well and what would you adjust next time?",
        ];
  }
  return isIt
    ? [
        "Come sto gestendo il carico e il recupero in questo periodo?",
        "Quali sono i punti forti e le aree da migliorare negli ultimi 30 giorni?",
        "Che allenamenti mi consigli di prioritizzare nei prossimi 7 giorni?",
      ]
    : [
        "How am I balancing training load and recovery right now?",
        "What are my main strengths and watch-outs over the last 30 days?",
        "What workouts should I prioritize over the next 7 days?",
      ];
}

function renderSafeChatMarkdown(rawText) {
  const escaped = escapeHtml(String(rawText || ""));
  const lines = escaped.split(/\r?\n/);
  const out = [];
  let inList = false;

  const formatInline = (s) =>
    s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");

  for (const line of lines) {
    const trimmed = line.trim();
    const listMatch = trimmed.match(/^[-*•]\s+(.*)$/);
    if (listMatch) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      out.push(`<li>${formatInline(listMatch[1])}</li>`);
      continue;
    }
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
    if (!trimmed) {
      continue;
    }
    const headingMatch = trimmed.match(/^#{1,4}\s+(.*)$/);
    if (headingMatch) {
      out.push(`<p><strong>${formatInline(headingMatch[1])}</strong></p>`);
    } else {
      out.push(`<p>${formatInline(trimmed)}</p>`);
    }
  }
  if (inList) out.push("</ul>");
  return out.join("") || `<p>${escaped}</p>`;
}

function setCoachChatError(text) {
  const el = document.getElementById("coach-chat-error");
  if (!el) return;
  if (!text) {
    el.textContent = "";
    el.classList.add("hidden");
  } else {
    el.textContent = text;
    el.classList.remove("hidden");
  }
}

function renderCoachChatProviders(providers) {
  state.coachChatProviders = providers || [];
  const provSel = document.getElementById("coach-chat-provider");
  const modelSel = document.getElementById("coach-chat-model");
  if (!provSel || !modelSel) return;

  const configured = state.coachChatProviders.filter((p) => p.configured);
  provSel.innerHTML = "";
  if (configured.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "AI not available (no key)";
    opt.disabled = true;
    opt.selected = true;
    provSel.appendChild(opt);
    provSel.disabled = true;
    modelSel.innerHTML = "<option value=\"\" disabled selected>—</option>";
    modelSel.disabled = true;
    updateCoachChatSendState();
    return;
  }

  provSel.disabled = false;
  configured.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.label;
    provSel.appendChild(opt);
  });

  const savedProv = safeStorageGet("peakpulse-insight-provider", "");
  const chosen = configured.find((p) => p.id === savedProv) || configured[0];
  provSel.value = chosen.id;
  syncCoachChatModelSelect();
}

function syncCoachChatModelSelect() {
  const provSel = document.getElementById("coach-chat-provider");
  const modelSel = document.getElementById("coach-chat-model");
  if (!provSel || !modelSel) return;
  const provId = provSel.value;
  const spec = state.coachChatProviders.find((p) => p.id === provId && p.configured);
  modelSel.innerHTML = "";
  const models = spec && Array.isArray(spec.models) ? spec.models : [];
  if (!spec || models.length === 0) {
    modelSel.innerHTML = "<option value=\"\" disabled selected>No models found</option>";
    modelSel.disabled = true;
    updateCoachChatSendState();
    return;
  }
  modelSel.disabled = false;
  models.forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    modelSel.appendChild(opt);
  });
  const savedModel = safeStorageGet(`peakpulse-insight-model-${provId}`, "");
  modelSel.value = models.includes(savedModel) ? savedModel : (spec.default_model || models[0]);
  updateCoachChatSendState();
}

function updateCoachChatSendState() {
  const sendBtn = document.getElementById("btn-coach-chat-send");
  const inputEl = document.getElementById("coach-chat-input");
  const provVal = document.getElementById("coach-chat-provider")?.value || "";
  const modelVal = document.getElementById("coach-chat-model")?.value || "";
  const ready = Boolean(provVal) && Boolean(modelVal);
  if (sendBtn) {
    sendBtn.disabled = state.coachChatStreaming || !ready;
    sendBtn.textContent = state.coachChatStreaming ? "..." : "Send";
  }
  if (inputEl) {
    inputEl.disabled = state.coachChatStreaming || !ready;
  }
}

function renderCoachChatMessages() {
  const box = document.getElementById("coach-chat-messages");
  if (!box) return;
  const msgs = state.coachChatMessages || [];
  if (msgs.length === 0) {
    const lang = state.settings.coach_language || "it";
    const isIt = lang !== "en";
    const scope = state.coachChatScope || "training";
    const chips = getCoachQuickPrompts(scope, lang);
    const introSub =
      scope === "health"
        ? (isIt
            ? "Fai domande sui tuoi dati Health (HRV, sonno, FC a riposo, stress) integrati con le attività svolte (max ultimi 365 giorni)."
            : "Ask about your Health metrics (HRV, sleep, resting HR, stress) paired with your recent training overview (max 365 days).")
        : scope === "activity"
          ? (isIt
              ? "Fai domande su questa singola attività (ritmo, lap, split, FC) contestualizzata con il tuo recupero Health."
              : "Ask about this specific workout (pacing, laps, splits, HR) contextualized with your Health recovery state.")
          : (isIt
              ? "Fai domande sui tuoi allenamenti (max ultimi 365 giorni) integrati con una panoramica del tuo stato Health."
              : "Ask about your training progress (max 365 days) paired with an overview of your Health status.");
    box.innerHTML = `
      <div class="coach-chat-empty">
        <div class="coach-chat-empty-title">${isIt ? "Chiedi al tuo AI Coach" : "Ask your AI Coach"}</div>
        <div class="coach-chat-empty-sub">${escapeHtml(introSub)}</div>
        <div class="coach-chat-chips">
          ${chips
            .map(
              (q) =>
                `<button type="button" class="coach-chat-chip" data-prompt="${escapeHtml(q)}">${escapeHtml(q)}</button>`
            )
            .join("")}
        </div>
      </div>
    `;
    box.querySelectorAll(".coach-chat-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const prompt = chip.getAttribute("data-prompt") || "";
        if (prompt) sendCoachChatMessage(prompt).catch(console.error);
      });
    });
    return;
  }

  box.innerHTML = msgs
    .map((m) => {
      const isUser = m.role === "user";
      const bodyHtml = isUser ? escapeHtml(m.content || "") : renderSafeChatMarkdown(m.content || "");
      const metaParts = [];
      if (!isUser && m.model) {
        const provLabel = m.provider === "local" ? "Local AI" : (m.provider || "");
        metaParts.push(provLabel ? `${provLabel} · ${m.model}` : m.model);
      }
      if (m.created_at) {
        metaParts.push(fmtDateTimeLocal(m.created_at));
      }
      return `
        <div class="coach-msg ${isUser ? "user" : "assistant"}">
          <div class="coach-msg-bubble">${bodyHtml}</div>
          ${metaParts.length ? `<div class="coach-msg-meta">${escapeHtml(metaParts.join(" · "))}</div>` : ""}
        </div>
      `;
    })
    .join("");
  box.scrollTop = box.scrollHeight;
}

async function openCoachDrawer() {
  const params = getActiveCoachChatParams();
  if (!params || state.settings.ai_configured !== true) return;

  state.coachChatOpen = true;
  state.coachChatScope = params.scope;
  setCoachChatError("");

  document.getElementById("coach-drawer-backdrop")?.classList.remove("hidden");
  document.getElementById("coach-drawer")?.classList.remove("hidden");

  const qs = new URLSearchParams({ scope: params.scope });
  if (params.sport) qs.set("sport", params.sport);
  if (params.month) qs.set("month", params.month);
  if (params.days !== undefined) qs.set("days", String(params.days));
  if (params.activity_id) qs.set("activity_id", String(params.activity_id));

  const badgeEl = document.getElementById("coach-drawer-context-badge");
  if (badgeEl) badgeEl.textContent = "Loading context...";

  try {
    const data = await apiGet(`/api/coach/chat?${qs.toString()}`);
    state.coachChatContextKey = data.context_key;
    state.coachChatMessages = data.messages || [];
    if (badgeEl) badgeEl.textContent = data.context_badge || params.scope;
    renderCoachChatProviders(data.providers || []);
    renderCoachChatMessages();
    const inputEl = document.getElementById("coach-chat-input");
    if (inputEl && !inputEl.disabled) inputEl.focus();
  } catch (err) {
    setCoachChatError(err.message || "Could not load coach chat.");
  }
}

function closeCoachDrawer() {
  if (state.coachChatAbort) {
    try {
      state.coachChatAbort.abort();
    } catch {
      // ignore
    }
    state.coachChatAbort = null;
  }
  state.coachChatStreaming = false;
  state.coachChatOpen = false;
  document.getElementById("coach-drawer")?.classList.add("hidden");
  document.getElementById("coach-drawer-backdrop")?.classList.add("hidden");
  updateCoachChatSendState();
}

async function clearCoachChat() {
  const params = getActiveCoachChatParams();
  if (!params) return;
  if (state.coachChatStreaming) return;
  setCoachChatError("");
  const qs = new URLSearchParams({ scope: params.scope });
  if (params.sport) qs.set("sport", params.sport);
  if (params.activity_id) qs.set("activity_id", String(params.activity_id));
  try {
    await apiDelete(`/api/coach/chat?${qs.toString()}`);
    state.coachChatMessages = [];
    renderCoachChatMessages();
  } catch (err) {
    setCoachChatError(err.message || "Could not clear conversation.");
  }
}

async function sendCoachChatMessage(textOverride = null) {
  if (state.coachChatStreaming) return;
  const params = getActiveCoachChatParams();
  if (!params) return;

  const inputEl = document.getElementById("coach-chat-input");
  const rawText = textOverride !== null ? String(textOverride) : (inputEl ? inputEl.value : "");
  const message = rawText.trim();
  if (!message) return;

  const provider = document.getElementById("coach-chat-provider")?.value || "";
  const model = document.getElementById("coach-chat-model")?.value || "";
  if (!provider || !model) {
    setCoachChatError("Select a configured AI provider and model first.");
    return;
  }

  if (inputEl && textOverride === null) {
    inputEl.value = "";
    inputEl.style.height = "auto";
  }
  setCoachChatError("");
  state.coachChatStreaming = true;
  updateCoachChatSendState();

  const tempUserMsg = {
    role: "user",
    content: message,
    created_at: new Date().toISOString(),
  };
  state.coachChatMessages = [...(state.coachChatMessages || []), tempUserMsg];
  renderCoachChatMessages();

  // Append streaming assistant bubble
  const box = document.getElementById("coach-chat-messages");
  const streamEl = document.createElement("div");
  streamEl.className = "coach-msg assistant";
  const bubbleEl = document.createElement("div");
  bubbleEl.className = "coach-msg-bubble";
  bubbleEl.innerHTML = `<span class="coach-typing-cursor"></span>`;
  streamEl.appendChild(bubbleEl);
  if (box) {
    box.appendChild(streamEl);
    box.scrollTop = box.scrollHeight;
  }

  const controller = new AbortController();
  state.coachChatAbort = controller;
  let accumulated = "";
  let finalizedMessage = null;

  try {
    const body = {
      scope: params.scope,
      message,
      provider,
      model,
      language: state.settings.coach_language || "it",
    };
    if (params.sport) body.sport = params.sport;
    if (params.month) body.month = params.month;
    if (params.days !== undefined) body.days = params.days;
    if (params.activity_id) body.activity_id = params.activity_id;

    const res = await fetch("/api/coach/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(errBody.detail || res.statusText);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";

      for (const part of parts) {
        const line = part.trim();
        if (!line.startsWith("data:")) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        let ev;
        try {
          ev = JSON.parse(jsonStr);
        } catch {
          continue;
        }
        if (ev.type === "delta" && ev.text) {
          accumulated += ev.text;
          bubbleEl.innerHTML = `${renderSafeChatMarkdown(accumulated)}<span class="coach-typing-cursor"></span>`;
          if (box) box.scrollTop = box.scrollHeight;
        } else if (ev.type === "done" && ev.message) {
          finalizedMessage = ev.message;
        } else if (ev.type === "error") {
          throw new Error(ev.detail || "Coach chat streaming error.");
        }
      }
    }

    if (finalizedMessage) {
      state.coachChatMessages.push(finalizedMessage);
      renderCoachChatMessages();
    } else if (accumulated) {
      state.coachChatMessages.push({
        role: "assistant",
        content: accumulated,
        provider,
        model,
        created_at: new Date().toISOString(),
      });
      renderCoachChatMessages();
    } else {
      streamEl.remove();
    }
  } catch (err) {
    streamEl.remove();
    if (err.name !== "AbortError") {
      setCoachChatError(err.message || "Failed to get coach response.");
    }
  } finally {
    state.coachChatAbort = null;
    state.coachChatStreaming = false;
    updateCoachChatSendState();
    if (inputEl && !inputEl.disabled && state.coachChatOpen) {
      inputEl.focus();
    }
  }
}

function initCoachChatUI() {
  const askBtn = document.getElementById("btn-ask-coach");
  if (askBtn) {
    askBtn.addEventListener("click", () => {
      if (state.coachChatOpen) closeCoachDrawer();
      else openCoachDrawer().catch(console.error);
    });
  }
  document.getElementById("btn-coach-drawer-close")?.addEventListener("click", closeCoachDrawer);
  document.getElementById("coach-drawer-backdrop")?.addEventListener("click", closeCoachDrawer);
  document.getElementById("btn-coach-chat-clear")?.addEventListener("click", () => {
    clearCoachChat().catch(console.error);
  });

  document.getElementById("coach-chat-provider")?.addEventListener("change", (e) => {
    safeStorageSet("peakpulse-insight-provider", e.target.value);
    syncCoachChatModelSelect();
  });
  document.getElementById("coach-chat-model")?.addEventListener("change", (e) => {
    const prov = document.getElementById("coach-chat-provider")?.value || "";
    if (prov) safeStorageSet(`peakpulse-insight-model-${prov}`, e.target.value);
    updateCoachChatSendState();
  });

  const form = document.getElementById("coach-chat-form");
  const input = document.getElementById("coach-chat-input");
  if (form) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      sendCoachChatMessage().catch(console.error);
    });
  }
  if (input) {
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendCoachChatMessage().catch(console.error);
      }
    });
    input.addEventListener("input", () => {
      input.style.height = "auto";
      input.style.height = `${Math.min(120, input.scrollHeight)}px`;
    });
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.coachChatOpen) {
      closeCoachDrawer();
    }
  });
}

function initApp() {
  // Attach all UI handlers first so navigation and buttons always work
  const openExternalGithub = (url) => {
    const targetUrl = url || "https://github.com/carloaugx/peakpulse";
    apiPost("/api/open-repo", { url: targetUrl }).catch(() => {
      window.open(targetUrl, "_blank", "noopener,noreferrer");
    });
  };
  const brandLink = document.getElementById("brand-link");
  if (brandLink) {
    brandLink.addEventListener("click", (e) => {
      e.preventDefault();
      openExternalGithub("https://github.com/carloaugx/peakpulse");
    });
  }
  const sidebarGithubLink = document.getElementById("sidebar-github-link");
  if (sidebarGithubLink) {
    sidebarGithubLink.addEventListener("click", (e) => {
      e.preventDefault();
      const releaseUrl =
        state.updateInfo && state.updateInfo.update_available && state.updateInfo.release_url
          ? state.updateInfo.release_url
          : "https://github.com/carloaugx/peakpulse";
      openExternalGithub(releaseUrl);
    });
  }

  if (window.matchMedia) {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onSystemThemeChange = () => {
      if (state.settings.color_scheme === "auto") {
        state.settings.system_theme = mq.matches ? "dark" : "light";
        applyTheme("auto");
      }
    };
    if (mq.addEventListener) mq.addEventListener("change", onSystemThemeChange);
  }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.getElementById("filter-sport").addEventListener("change", (e) => {
    state.sport = e.target.value;
    state.page = 0;
    if (state.view === "overview") loadOverview().catch(console.error);
    if (state.view === "places") loadPlacesMap().catch(console.error);
    if (state.view === "activities") loadActivities().catch(console.error);
    if (state.view === "photos") loadPhotos().catch(console.error);
    if (state.view === "records") loadRecords().catch(console.error);
  });

  document.getElementById("monthly-sport").addEventListener("change", (e) => {
    state.monthlySport = e.target.value;
    loadMonthly().catch(console.error);
  });

  document.getElementById("insights-sport").addEventListener("change", (e) => {
    state.insightsSport = e.target.value;
    state.insightsSelectedId = null;
    loadInsights().catch(console.error);
  });

  document.getElementById("records-sport").addEventListener("change", (e) => {
    state.recordsSport = e.target.value;
    state.recordsExpandedDists = {};
    loadRecords().catch(console.error);
  });

  document.getElementById("insight-provider").addEventListener("change", () => {
    syncInsightModelSelect();
    safeStorageSet("peakpulse-insight-provider", document.getElementById("insight-provider").value);
  });

  document.getElementById("insight-model").addEventListener("change", (e) => {
    safeStorageSet(`peakpulse-insight-model-${document.getElementById("insight-provider").value}`, e.target.value);
  });

  document.getElementById("insight-language").addEventListener("change", (e) => {
    const lang = e.target.value;
    state.settings.coach_language = lang;
    safeStorageSet("peakpulse-insight-lang", lang);
    apiPost("/api/settings", { coach_language: lang }).catch(console.error);
  });

  document.getElementById("insight-goal-input").addEventListener("blur", () => {
    saveInsightGoal().catch(console.error);
  });

  document.getElementById("insight-history-select").addEventListener("change", (e) => {
    state.insightsSelectedId = Number(e.target.value) || null;
    renderSelectedInsight();
  });

  document.getElementById("btn-insight-generate").addEventListener("click", () => {
    triggerGenerateInsight().catch(console.error);
  });

  document.getElementById("btn-insight-delete").addEventListener("click", () => {
    deleteSelectedInsight().catch(console.error);
  });

  document.getElementById("filter-month").addEventListener("change", (e) => {
    state.month = e.target.value;
    loadMonthly().catch(console.error);
  });

  document.getElementById("monthly-compare-mode").addEventListener("change", (e) => {
    state.monthlyCompare = e.target.value;
    if (state.monthlyData) {
      renderMonthlyKpis(state.monthlyData);
      renderMonthlyCharts(state.monthlyData);
    }
  });

  document.getElementById("month-prev").addEventListener("click", () => {
    const idx = state.availableMonths.indexOf(state.month);
    if (idx >= 0 && idx < state.availableMonths.length - 1) {
      state.month = state.availableMonths[idx + 1];
      loadMonthly().catch(console.error);
    }
  });

  document.getElementById("month-next").addEventListener("click", () => {
    const idx = state.availableMonths.indexOf(state.month);
    if (idx > 0) {
      state.month = state.availableMonths[idx - 1];
      loadMonthly().catch(console.error);
    }
  });

  document.getElementById("filter-year").addEventListener("change", (e) => {
    state.year = e.target.value;
    state.page = 0;
    if (state.view === "overview") loadOverview().catch(console.error);
    if (state.view === "places") loadPlacesMap().catch(console.error);
    if (state.view === "activities") loadActivities().catch(console.error);
    if (state.view === "photos") loadPhotos().catch(console.error);
    if (state.view === "records") loadRecords().catch(console.error);
  });

  // Places & Heatmap controls
  document.querySelectorAll("#map-mode-group .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mapMode = btn.dataset.mode;
      document.querySelectorAll("#map-mode-group .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.mapData) renderPlacesLayers(state.mapData, false);
    });
  });

  document.getElementById("map-basemap").addEventListener("change", (e) => {
    setPlacesBasemap(e.target.value);
  });

  document.getElementById("map-colorby").addEventListener("change", (e) => {
    state.mapColorBy = e.target.value;
    if (state.mapData) renderPlacesLayers(state.mapData, false);
  });

  document.getElementById("btn-map-home").addEventListener("click", flyToHomeBase);
  document.getElementById("btn-map-fit").addEventListener("click", fitAllPlaces);

  document.addEventListener("click", (e) => {
    const link = e.target.closest("[data-open-activity]");
    if (!link) return;
    e.preventDefault();
    const actId = Number(link.getAttribute("data-open-activity"));
    if (actId) {
      openActivityFromView(actId, state.view);
    }
  });

  let searchTimer = null;
  document.getElementById("activity-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.search = e.target.value;
      state.page = 0;
      loadActivities().catch(console.error);
    }, 250);
  });

  document.getElementById("filter-races-only").addEventListener("change", (e) => {
    state.racesOnly = e.target.checked;
    state.page = 0;
    loadActivities().catch(console.error);
  });

  // Dual-handle distance slider
  let distTimer = null;
  const onDistInput = (changed) => {
    const minEl = document.getElementById("dist-min");
    const maxEl = document.getElementById("dist-max");
    let vMin = Number(minEl.value);
    let vMax = Number(maxEl.value);
    if (vMin > vMax) {
      if (changed === "min") vMin = vMax;
      else vMax = vMin;
    }
    state.distMinKm = vMin > 0 ? vMin : null;
    state.distMaxKm = vMax < state.distAvailableMaxKm ? vMax : null;
    syncDistanceSliderUI();
    clearTimeout(distTimer);
    distTimer = setTimeout(() => {
      state.page = 0;
      loadActivities().catch(console.error);
    }, 180);
  };
  document.getElementById("dist-min").addEventListener("input", () => onDistInput("min"));
  document.getElementById("dist-max").addEventListener("input", () => onDistInput("max"));
  document.getElementById("dist-reset-btn").addEventListener("click", () => {
    state.distMinKm = null;
    state.distMaxKm = null;
    state.page = 0;
    syncDistanceSliderUI();
    loadActivities().catch(console.error);
  });

  document.querySelectorAll("#activities-thead-row th.sortable").forEach((th) => {
    th.addEventListener("click", () => {
      const col = th.dataset.sort;
      if (state.sortBy === col) {
        state.sortDir = state.sortDir === "desc" ? "asc" : "desc";
      } else {
        state.sortBy = col;
        state.sortDir = (col === "name" || col === "city" || col === "sport") ? "asc" : "desc";
      }
      state.page = 0;
      loadActivities().catch(console.error);
    });
  });

  document.getElementById("page-prev").addEventListener("click", () => {
    if (state.page > 0) {
      state.page--;
      loadActivities().catch(console.error);
    }
  });
  document.getElementById("page-next").addEventListener("click", () => {
    state.page++;
    loadActivities().catch(console.error);
  });

  document.getElementById("back-to-activities").addEventListener("click", handleBackFromActivityDetail);

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.detailTab = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderDetailTable();
    });
  });

  // Settings tab controls
  document.querySelectorAll("#set-color-scheme .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const scheme = btn.dataset.scheme;
      state.settings.color_scheme = scheme;
      applyTheme(scheme);
      renderSettingsControls();
      persistSettings({ color_scheme: scheme }).catch((err) => alert(err.message));
    });
  });

  document.querySelectorAll("#set-unit-system .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const unit = btn.dataset.unit;
      state.settings.unit_system = unit;
      renderSettingsControls();
      rerenderActiveViewForUnits();
      persistSettings({ unit_system: unit }).catch((err) => alert(err.message));
    });
  });

  document.getElementById("set-default-sport").addEventListener("change", (e) => {
    const sport = e.target.value || "All";
    state.settings.default_sport = sport;
    applyDefaultSport(sport);
    persistSettings({ default_sport: sport }).catch((err) => alert(err.message));
  });

  document.getElementById("set-photos-enabled").addEventListener("change", (e) => {
    const enabled = e.target.checked;
    state.settings.photos_enabled = enabled;
    applyPhotosVisibility();
    persistSettings({ photos_enabled: enabled }).catch((err) => alert(err.message));
  });

  // Integrations controls in Settings
  document.getElementById("btn-toggle-strava-panel").addEventListener("click", () => {
    setIntegrationPanelOpen("strava", !intPanelState.stravaOpen);
  });
  document.getElementById("btn-toggle-garmin-panel").addEventListener("click", () => {
    setIntegrationPanelOpen("garmin", !intPanelState.garminOpen);
  });
  document.getElementById("btn-toggle-ai-panel").addEventListener("click", () => {
    setIntegrationPanelOpen("ai", !intPanelState.aiOpen);
  });
  document.getElementById("btn-toggle-local-ai-panel").addEventListener("click", () => {
    setIntegrationPanelOpen("localAi", !intPanelState.localAiOpen);
  });
  document.getElementById("btn-int-save-garmin").addEventListener("click", () => {
    saveGarminCredentials().catch((err) => setGarminIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-int-test-garmin").addEventListener("click", () => {
    testGarminConnection().catch((err) => setGarminIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-clear-garmin").addEventListener("click", () => {
    clearGarminCredentials().catch((err) => setGarminIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-int-save-strava").addEventListener("click", () => {
    saveStravaCredentials().catch((err) => setStravaIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-int-connect-strava").addEventListener("click", () => {
    startStravaOAuth().catch((err) => setStravaIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-int-cancel-strava").addEventListener("click", () => {
    apiPost("/api/integrations/strava/cancel")
      .then(() => apiGet("/api/integrations"))
      .then((res) => {
        renderIntegrations(res);
        setStravaIntegrationMessage("Authorization cancelled.", "info");
      })
      .catch((err) => setStravaIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-int-disconnect-strava").addEventListener("click", () => {
    apiPost("/api/integrations/strava/disconnect")
      .then((res) => {
        renderIntegrations(res);
        setStravaIntegrationMessage("Strava account disconnected.", "info");
        loadStatus().catch(() => {});
      })
      .catch((err) => setStravaIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-int-save-ai").addEventListener("click", () => {
    saveAiKeys().catch((err) => alert(err.message));
  });
  document.getElementById("btn-clear-gemini").addEventListener("click", () => {
    clearAiKey("gemini").catch((err) => alert(err.message));
  });
  document.getElementById("btn-clear-openai").addEventListener("click", () => {
    clearAiKey("openai").catch((err) => alert(err.message));
  });
  document.getElementById("btn-clear-anthropic").addEventListener("click", () => {
    clearAiKey("anthropic").catch((err) => alert(err.message));
  });
  document.getElementById("btn-int-save-local-ai").addEventListener("click", () => {
    saveLocalAiConfig().catch((err) => setLocalAiIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-int-test-local-ai").addEventListener("click", () => {
    testLocalAiConnection().catch((err) => setLocalAiIntegrationMessage(err.message, "err"));
  });
  document.getElementById("btn-clear-local-ai").addEventListener("click", () => {
    clearLocalAiConfig().catch((err) => setLocalAiIntegrationMessage(err.message, "err"));
  });

  document.getElementById("btn-photos-sync-now").addEventListener("click", () => triggerSync("delta"));
  document.getElementById("btn-photos-empty-sync").addEventListener("click", () => triggerSync("delta"));

  let photosSearchTimer = null;
  const photosSearchEl = document.getElementById("photos-search");
  if (photosSearchEl) {
    photosSearchEl.addEventListener("input", (e) => {
      clearTimeout(photosSearchTimer);
      photosSearchTimer = setTimeout(() => {
        state.photosSearch = e.target.value || "";
        if (state.photosData) renderPhotosGallery(state.photosData);
      }, 160);
    });
  }

  document.getElementById("lightbox-close").addEventListener("click", closePhotoLightbox);
  document.getElementById("lightbox-prev").addEventListener("click", () => {
    if (state.lightboxIndex >= 0) openPhotoLightbox(state.lightboxIndex - 1);
  });
  document.getElementById("lightbox-next").addEventListener("click", () => {
    if (state.lightboxIndex >= 0) openPhotoLightbox(state.lightboxIndex + 1);
  });
  document.getElementById("lightbox-open-activity").addEventListener("click", () => {
    const item = state.photosItems[state.lightboxIndex];
    if (!item) return;
    closePhotoLightbox();
    openActivityFromView(item.activity_id, "photos");
  });
  document.getElementById("photo-lightbox").addEventListener("click", (e) => {
    if (e.target.id === "photo-lightbox" || e.target.classList.contains("lightbox-stage")) {
      closePhotoLightbox();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (state.lightboxIndex < 0) return;
    if (e.key === "Escape") closePhotoLightbox();
    else if (e.key === "ArrowLeft") openPhotoLightbox(state.lightboxIndex - 1);
    else if (e.key === "ArrowRight") openPhotoLightbox(state.lightboxIndex + 1);
  });

  document.getElementById("health-range").addEventListener("change", (e) => {
    state.healthDays = Number(e.target.value);
    loadHealth().catch(console.error);
  });
  document.getElementById("btn-health-empty-sync").addEventListener("click", () => {
    triggerSync("delta", null, { wellnessOnly: true });
  });

  document.getElementById("set-ai-cloud-timeout").addEventListener("change", (e) => {
    const raw = parseInt(e.target.value, 10);
    const val = Number.isFinite(raw) ? Math.max(15, Math.min(1800, raw)) : 150;
    e.target.value = String(val);
    state.settings.ai_cloud_timeout_sec = val;
    apiPost("/api/settings", { ai_cloud_timeout_sec: val })
      .then((res) => {
        applyLoadedSettings(res);
        flashIntegrationsSaved();
      })
      .catch((err) => alert(err.message));
  });

  document.getElementById("set-ai-local-timeout").addEventListener("change", (e) => {
    const raw = parseInt(e.target.value, 10);
    const val = Number.isFinite(raw) ? Math.max(30, Math.min(3600, raw)) : 600;
    e.target.value = String(val);
    state.settings.ai_local_timeout_sec = val;
    apiPost("/api/settings", { ai_local_timeout_sec: val })
      .then((res) => {
        applyLoadedSettings(res);
        flashIntegrationsSaved();
      })
      .catch((err) => alert(err.message));
  });

  document.getElementById("set-update-check-enabled").addEventListener("change", (e) => {
    const enabled = e.target.checked;
    state.settings.update_check_enabled = enabled;
    if (!enabled) {
      applyUpdateStatus(null);
    }
    persistSettings({ update_check_enabled: enabled })
      .then(() => {
        if (enabled) checkForUpdates();
      })
      .catch((err) => alert(err.message));
  });

  document.getElementById("set-auto-sync").addEventListener("change", (e) => {
    const enabled = e.target.checked;
    state.settings.auto_sync_on_startup = enabled;
    persistSettings({ auto_sync_on_startup: enabled }).catch((err) => alert(err.message));
  });

  document.getElementById("btn-sync-delta").addEventListener("click", () => triggerSync("delta"));
  document.getElementById("btn-sync-batch").addEventListener("click", () => triggerSync("delta", 25));
  document.getElementById("btn-sync-summary").addEventListener("click", () => triggerSync("summary_only"));
  document.getElementById("btn-sync-health").addEventListener("click", () => triggerSync("delta", null, { wellnessOnly: true }));
  document.getElementById("btn-sync-stop").addEventListener("click", async () => {
    try {
      await apiPost("/api/sync/stop");
    } catch (err) {
      alert(err.message);
    }
  });

  // Strava Bulk Export ZIP import UI
  initStravaImportUI();

  // Ask Coach Chat Drawer UI
  initCoachChatUI();

  const cachedScheme = safeStorageGet("peakpulse-theme", "auto");
  applyTheme(cachedScheme);

  document.getElementById("monthly-topbar-controls").style.display = "flex";
  document.getElementById("insights-topbar-controls").style.display = "none";
  document.getElementById("records-topbar-controls").style.display = "none";
  document.getElementById("filter-sport").style.display = "none";
  document.getElementById("filter-year").style.display = "none";

  // Load persisted settings from SQLite before initial dashboard load
  apiGet("/api/settings")
    .then((cfg) => {
      applyLoadedSettings(cfg, { applySport: true });
    })
    .catch(() => {
      const savedLang = safeStorageGet("peakpulse-insight-lang", "it");
      const langEl = document.getElementById("insight-language");
      if (langEl && (savedLang === "it" || savedLang === "en")) {
        langEl.value = savedLang;
      }
    })
    .finally(() => {
      loadMonthly().catch(console.error);
      // Preload global year/sport filter options in background for other tabs
      apiGet("/api/overview")
        .then((d) => {
          state.overviewData = d;
          populateFilterDropdowns(d.filters);
        })
        .catch(() => {});
      loadStatus().catch(console.error);
      connectSyncEvents();
      checkForUpdates();
    });
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initApp);
} else {
  initApp();
}
