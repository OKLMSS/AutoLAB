"use strict";

/* Agentic Lab arayüzü. Sunucuyla (web/server.py) JSON üzerinden konuşur.
   Dil modelinin ürettiği her metin (plan, gerekçe, kod, sonuç) sayfaya DÜZ METİN
   olarak eklenir; HTML olarak yorumlanmaz. */

// ---------------------------------------------------------------- sabitler
const STATIONS = [
  { key: "planner", name: "Plan", who: "Ana ajan" },
  { key: "safety", name: "Güvenlik", who: "Kurallar" },
  { key: "rag_check", name: "Doğrulama", who: "RAG Doğrulayıcı" },
  { key: "manager", name: "Karar", who: "Ana ajan" },
  { key: "approval", name: "Onay", who: "İnsan" },
  { key: "coder", name: "Kod", who: "Yürütücü" },
  { key: "supervisor", name: "Simülasyon", who: "Yürütücü" },
  { key: "reporter", name: "Sonuç", who: "Ana ajan" },
];
const NODE_NAMES = {
  planner: ["Plan", "Ana ajan"],
  safety: ["Güvenlik", "Kurallar"],
  rag_check: ["Doğrulama", "RAG Doğrulayıcı"],
  manager: ["Karar", "Ana ajan"],
  approval: ["Onay", "İnsan"],
  coder: ["Kod", "Yürütücü"],
  supervisor: ["Simülasyon", "Yürütücü"],
  reporter: ["Sonuç", "Ana ajan"],
  end: ["Bitiş", "Orkestratör"],
};
const RUNNING_TEXT = {
  planner: "Ana ajan talimatı plana çeviriyor",
  safety: "Güvenlik kuralları planı denetliyor",
  rag_check: "RAG Doğrulayıcı planı talimata, lab verisine ve dokümanlara göre denetliyor",
  manager: "Ana ajan doğrulama raporuna göre karar veriyor",
  approval: "İnsan onayı bekleniyor",
  coder: "Yürütücü protokol kodunu yazıyor",
  supervisor: "Protokol Opentrons simülatöründe çalışıyor",
  reporter: "Ana ajan sonucu hazırlıyor",
  end: "Bitiriliyor",
};
const STATUS = {
  calisiyor: ["Çalışıyor", "run"],
  onay_bekliyor: ["Onay bekliyor", "warn"],
  bitti: ["Tamamlandı", "ok"],
  basarisiz: ["Başarısız", "bad"],
  iptal: ["İptal edildi", "warn"],
  durduruldu: ["Durduruldu", "warn"],
  hata: ["Hata", "bad"],
};
const DILUENT = "su";   // renk hesabında seyreltici: boyayı açar, kendi rengi baskın olmaz
const REAGENT_COLORS = {
  "su": "#9fd3e8",
  "kırmızı boya": "#d7263d",
  "mavi boya": "#2456c4",
  "asit": "#93b81c",
  "enzim": "#8a57c2",
};
const SPARE_COLORS = ["#e07b39", "#2a9d8f", "#c75b9b", "#7a6f5a", "#4f8a8b"];
const ROWS = "ABCDEFGH";
const PROVIDER_NAMES = { groq: "Groq", ollama: "Ollama" };
const POLL_MS = 800;

// ---------------------------------------------------------------- durum
const app = {
  settings: null,
  lab: null,
  conditions: [],
  defaultCondition: "rag_dogrulayici",
  ragIndex: true,
  runs: [],
  job: null,
  jobId: null,
  polledAt: 0,
  pollTimer: null,
  tickTimer: null,
  tab: "sonuc",
  deckMode: "simulasyon",
  colors: {},
  models: { groq: null, ollama: null },
  signatures: {},
  animated: new Set(),
  approvalShownFor: null,
  connection: null,   // true: bağlantı denendi, tamam; false: sorunlu; null: denenmedi
  busy: false,
  offline: false,
};

// ---------------------------------------------------------------- küçük yardımcılar
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  setAttrs(el, attrs);
  appendAll(el, children);
  return el;
}

function svg(tag, attrs, ...children) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  setAttrs(el, attrs);
  appendAll(el, children);
  return el;
}

function setAttrs(el, attrs) {
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.setAttribute("class", value);
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : String(value));
  }
}

function appendAll(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : String(child));   // metin düğümü: HTML yorumlanmaz
  }
}

const numberFormat = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 3 });
const fmt = (value) => numberFormat.format(value);

function plural(count, word) { return `${count} ${word}`; }

function formatStep(step) {
  let text = `${step.adim}. ${step.islem}: ${step.kaynak} -> ${step.hedef}, ${fmt(step.hacim_ul)} µL (${step.reaktif})`;
  if (step.sicaklik_c !== undefined && step.sicaklik_c !== null) text += `, ${fmt(step.sicaklik_c)} °C`;
  return text;
}

function reagentName(well) {
  const reagent = app.lab && app.lab.reaktifler[well];
  return reagent ? reagent.name : well;
}

function describeContent(content) {
  const parts = Object.entries(content || {})
    .sort(([a], [b]) => a.localeCompare(b, "tr"))
    .map(([well, amount]) => `${reagentName(well)} ${fmt(amount)} µL`);
  return parts.join(", ");
}

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function api(path, body) {
  const options = body === undefined
    ? { headers: { Accept: "application/json" } }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw new ApiError("Arayüz sunucusuna ulaşılamadı. Terminalde python arayuz.py açık mı?", 0);
  }
  let data = null;
  try { data = await response.json(); } catch (error) { data = null; }
  if (!response.ok) {
    throw new ApiError((data && data.hata) || `Sunucu hatası (${response.status})`, response.status);
  }
  return data;
}

function toast(message, kind = "") {
  const el = h("div", { class: `toast${kind ? " is-" + kind : ""}`, role: kind === "bad" ? "alert" : "status" }, message);
  $("#toasts").append(el);
  setTimeout(() => el.remove(), kind === "bad" ? 7000 : 4000);
}

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------------------------------------------------------------- renkler
function hexToLinear(hex) {
  const value = parseInt(hex.slice(1), 16);
  return [16, 8, 0].map((shift) => {
    const c = ((value >> shift) & 255) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
}

function linearToHex(rgb) {
  return "#" + rgb.map((c) => {
    const s = c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055;
    return Math.round(Math.min(1, Math.max(0, s)) * 255).toString(16).padStart(2, "0");
  }).join("");
}

function colorOf(well) { return app.colors[well] || "#9aa6aa"; }

function average(entries) {   // [[kuyu, µL], ...] -> doğrusal RGB ağırlıklı ortalama
  const total = entries.reduce((sum, [, amount]) => sum + amount, 0);
  const mix = [0, 0, 0];
  for (const [well, amount] of entries) {
    hexToLinear(colorOf(well)).forEach((c, i) => { mix[i] += (c * amount) / total; });
  }
  return mix;
}

function mixColor(content) {
  const entries = Object.entries(content || {}).filter(([, amount]) => amount > 0);
  if (!entries.length) return "#eef2f3";
  const diluent = Object.keys(app.lab.reaktifler).find((well) => reagentName(well) === DILUENT);
  const dyes = entries.filter(([well]) => well !== diluent);
  if (!diluent || !dyes.length || dyes.length === entries.length) return linearToHex(average(entries));
  // Seyreltme: suyla karışan boya açılır. Oranın kuvveti alınır ki 1/256 bile seçilsin.
  const total = entries.reduce((sum, [, amount]) => sum + amount, 0);
  const strength = (dyes.reduce((sum, [, amount]) => sum + amount, 0) / total) ** 0.45;
  const dye = average(dyes);
  const water = hexToLinear(colorOf(diluent));
  return linearToHex(water.map((c, i) => c * (1 - strength) + dye[i] * strength));
}

function isDark(hex) {
  const [r, g, b] = hexToLinear(hex);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.25;
}

// ---------------------------------------------------------------- açılış
document.addEventListener("DOMContentLoaded", init);

async function init() {
  bindEvents();
  renderStations(null);
  renderTabs();
  let data;
  try {
    data = await api("/api/durum");
  } catch (error) {
    showBanner(error.message);
    $("#model-chip").textContent = "Sunucuya ulaşılamadı";
    return;
  }
  applyOverview(data);
  renderComposer();
  checkConnection(true);
  loadModels(app.settings.saglayici, true);
  const first = data.aktif_is || (data.isler[0] && data.isler[0].id);
  if (first) openJob(first);
  else renderJob();
  app.tickTimer = setInterval(tick, 1000);
}

function applyOverview(data) {
  app.settings = data.ayarlar;
  app.lab = data.laboratuvar;
  app.conditions = data.kosullar;
  app.defaultCondition = data.varsayilan_kosul;
  app.ragIndex = data.rag_indeksi;
  app.runs = data.isler;
  assignColors();
  renderSettings();
  renderLab();
  renderRuns();
  renderExamples(data.ornekler);
  renderConditions();
  renderBanner();
}

function assignColors() {
  let spare = 0;
  app.colors = {};
  for (const [well, reagent] of Object.entries(app.lab.reaktifler)) {
    app.colors[well] = REAGENT_COLORS[reagent.name] || SPARE_COLORS[spare++ % SPARE_COLORS.length];
  }
}

async function refreshOverview() {
  try {
    const data = await api("/api/durum");
    app.settings = data.ayarlar;
    app.runs = data.isler;
    app.ragIndex = data.rag_indeksi;
    renderSettings();
    renderRuns();
    renderBanner();
  } catch (error) { /* bir sonraki yoklamada tekrar denenir */ }
}

function bindEvents() {
  $("#run-form").addEventListener("submit", (event) => { event.preventDefault(); startRun(); });
  $("#talimat").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); startRun(); }
  });
  $("#stop-btn").addEventListener("click", stopRun);
  $("#approve-btn").addEventListener("click", () => answerApproval(true));
  $("#reject-btn").addEventListener("click", () => answerApproval(false));

  for (const radio of $$('input[name="saglayici"]')) {
    radio.addEventListener("change", () => switchProvider(radio.value));
  }
  const applyGroqModel = () => {
    const value = $("#groq-model").value.trim();
    if (value && value !== app.settings.groq_model) saveSettings({ groq_model: value }, true);
  };
  $("#groq-model").addEventListener("change", applyGroqModel);
  $("#groq-model").addEventListener("input", (event) => {   // listeden seçilince hemen uygula
    const listing = app.models.groq;
    if (listing && listing.modeller.some((item) => item.ad === event.target.value)) applyGroqModel();
  });
  $("#groq-model").addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); applyGroqModel(); }
  });
  $("#groq-refresh").addEventListener("click", () => loadModels("groq"));
  $("#ollama-refresh").addEventListener("click", () => loadModels("ollama"));
  $("#key-toggle").addEventListener("click", () => {
    const form = $("#key-form");
    form.hidden = !form.hidden;
    if (!form.hidden) $("#key-input").focus();
  });
  $("#key-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const key = $("#key-input").value.trim();
    if (!key) { toast("Anahtar boş olamaz.", "bad"); return; }
    if (await saveSettings({ groq_anahtar: key })) {
      $("#key-input").value = "";
      $("#key-form").hidden = true;
      toast("Groq anahtarı kaydedildi (yalnızca bu oturum için).", "ok");
      loadModels("groq");
      checkConnection();
    }
  });
  $("#ollama-url").addEventListener("change", async (event) => {
    const value = event.target.value.trim();
    if (value === app.settings.ollama_adres) return;
    if (await saveSettings({ ollama_adres: value })) { loadModels("ollama"); checkConnection(); }
  });
  $("#ollama-model").addEventListener("change", (event) => {
    if (event.target.value) saveSettings({ ollama_model: event.target.value }, true);
  });
  $("#ollama-context").addEventListener("change", (event) => {
    const value = Number(event.target.value);
    if (Number.isInteger(value)) saveSettings({ ollama_baglam: value });
    else renderSettings();
  });
  $("#check-btn").addEventListener("click", () => checkConnection());

  for (const button of $$("#deck-mode button")) {
    button.addEventListener("click", () => { app.deckMode = button.dataset.mode; renderDeck(); });
  }
  for (const button of $$("#tabs button")) {
    button.addEventListener("click", () => { app.tab = button.dataset.tab; renderTabs(); });
  }
  $("#tabs").addEventListener("keydown", (event) => {   // ok tuşlarıyla sekme değiştir
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    const buttons = $$("#tabs button");
    const index = buttons.findIndex((b) => b.dataset.tab === app.tab);
    const next = buttons[(index + (event.key === "ArrowRight" ? 1 : buttons.length - 1)) % buttons.length];
    app.tab = next.dataset.tab;
    renderTabs();
    next.focus();
  });
}

// ---------------------------------------------------------------- dil modeli ayarları
function renderSettings() {
  const s = app.settings;
  if (!s) return;
  for (const radio of $$('input[name="saglayici"]')) radio.checked = radio.value === s.saglayici;
  $("#groq-fields").hidden = s.saglayici !== "groq";
  $("#ollama-fields").hidden = s.saglayici !== "ollama";

  const groqInput = $("#groq-model");
  if (document.activeElement !== groqInput) groqInput.value = s.groq_model;
  const effortField = $("#effort-field");
  effortField.hidden = !s.groq_model.includes("gpt-oss");
  const group = $("#effort-group");
  group.replaceChildren(...s.dusunme_secenekleri.map((effort) => h("button", {
    type: "button", role: "radio", "aria-checked": String(effort === s.groq_dusunme),
    onclick: () => { if (effort !== app.settings.groq_dusunme) saveSettings({ groq_dusunme: effort }); },
  }, effort)));

  const keyStatus = $("#key-status");
  keyStatus.className = "key-status" + (s.groq_anahtar ? "" : " is-missing");
  keyStatus.textContent = s.groq_anahtar
    ? `Anahtar hazır (${s.groq_anahtar_kaynagi === "arayüz" ? "arayüzden girildi" : ".env dosyasından"}).`
    : "Anahtar yok: Groq kullanmak için gir.";
  $("#key-toggle").textContent = s.groq_anahtar ? "Anahtarı değiştir" : "Anahtar gir";

  const urlInput = $("#ollama-url");
  if (document.activeElement !== urlInput) urlInput.value = s.ollama_adres;
  const contextInput = $("#ollama-context");
  if (document.activeElement !== contextInput) contextInput.value = s.ollama_baglam;
  renderOllamaOptions();
  renderGroqOptions();
  renderModelChip();
  renderLock();
}

function renderGroqOptions() {
  const listing = app.models.groq;
  const names = listing ? listing.modeller : [];
  $("#groq-model-list").replaceChildren(...names.map((item) => h("option", { value: item.ad }, item.bilgi || "")));
}

function renderOllamaOptions() {
  const s = app.settings;
  const listing = app.models.ollama;
  const select = $("#ollama-model");
  const options = [];
  const names = listing ? listing.modeller.map((item) => item.ad) : [];
  const installed = names.includes(s.ollama_model) || names.includes(`${s.ollama_model}:latest`);
  if (!installed) {
    options.push(h("option", { value: s.ollama_model }, `${s.ollama_model}${listing && !listing.hata ? " (indirilmemiş)" : ""}`));
  }
  for (const item of listing ? listing.modeller : []) {
    options.push(h("option", { value: item.ad }, item.bilgi ? `${item.ad}  (${item.bilgi})` : item.ad));
  }
  select.replaceChildren(...options);
  const current = installed && !names.includes(s.ollama_model) ? `${s.ollama_model}:latest` : s.ollama_model;
  select.value = current;
}

function renderModelChip() {
  const s = app.settings;
  const chip = $("#model-chip");
  const lamp = h("span", { class: `lamp${app.connection === true ? " is-ok" : app.connection === false ? " is-bad" : ""}`, "aria-hidden": "true" });
  let model = s.saglayici === "groq" ? s.groq_model : s.ollama_model;
  if (s.saglayici === "groq" && s.groq_model.includes("gpt-oss") && s.groq_dusunme) model += `, düşünme ${s.groq_dusunme}`;
  const state = app.connection === true ? "bağlantı tamam" : app.connection === false ? "bağlantı sorunlu" : "denenmedi";
  chip.replaceChildren(lamp, h("b", {}, PROVIDER_NAMES[s.saglayici] || s.saglayici), h("span", {}, model));
  chip.title = `Dil modeli: ${s.model} (${state})`;
}

function renderLock() {
  const locked = Boolean(app.job && !app.job.bitti);
  $("#llm-fieldset").disabled = locked;
  $("#llm-lock-note").textContent = locked
    ? "Çalıştırma sürerken dil modeli değiştirilemez."
    : "Seçim arayüz açık kaldıkça geçerli. Kalıcı varsayılan .env içindeki LLM_PROVIDER.";
}

async function saveSettings(patch, recheck = false) {
  try {
    const data = await api("/api/ayarlar", patch);
    app.settings = data.ayarlar;
    renderSettings();
    if (recheck) checkConnection();
    return true;
  } catch (error) {
    toast(error.message, "bad");
    renderSettings();   // seçimi sunucudaki gerçek değere geri al
    return false;
  }
}

async function switchProvider(provider) {
  if (await saveSettings({ saglayici: provider })) {
    app.connection = null;
    renderModelChip();
    toast(`Dil modeli: ${PROVIDER_NAMES[provider]}`, "ok");
    loadModels(provider);
    checkConnection();
  }
}

async function loadModels(provider, quiet = false) {
  const status = $("#model-list-status");
  if (!quiet) { status.className = "list-status"; status.textContent = "Model listesi alınıyor…"; }
  try {
    app.models[provider] = await api(`/api/modeller?saglayici=${provider}`);
  } catch (error) {
    app.models[provider] = { modeller: [], hata: error.message };
  }
  renderSettings();
  const listing = app.models[provider];
  if (provider !== app.settings.saglayici) return;
  if (provider === "groq" && !app.settings.groq_anahtar) {
    status.textContent = "";   // anahtar satırı ve bağlantı sonucu bunu zaten söylüyor
  } else if (listing.hata) {
    status.className = "list-status is-bad";
    status.textContent = listing.hata;
  } else {
    status.className = "list-status";
    status.textContent = `${PROVIDER_NAMES[provider]}: ${plural(listing.modeller.length, "model")} bulundu.`;
  }
}

async function checkConnection(quiet = false) {
  const result = $("#check-result");
  const button = $("#check-btn");
  button.disabled = true;
  if (!quiet) { result.className = "check-result"; result.textContent = "Deneniyor…"; }
  try {
    const data = await api("/api/dene", {});
    app.connection = data.tamam;
    result.className = `check-result ${data.tamam ? "is-ok" : "is-bad"}`;
    result.textContent = data.mesaj;
  } catch (error) {
    app.connection = false;
    result.className = "check-result is-bad";
    result.textContent = error.message;
  } finally {
    button.disabled = false;
    renderModelChip();
  }
}

// ---------------------------------------------------------------- laboratuvar ve listeler
function renderLab() {
  const lab = app.lab;
  const items = Object.entries(lab.reaktifler).map(([well, reagent]) => {
    const swatch = h("span", { class: "swatch", "aria-hidden": "true" });
    swatch.style.background = colorOf(well);
    return h("li", {},
      h("span", { class: "where" }, well),
      swatch,
      h("span", {}, reagent.name),
      reagent.labels.includes("tehlikeli") ? h("span", { class: "tag is-hazard" }, "tehlikeli") : null,
      reagent.labels.includes("pahali") ? h("span", { class: "tag is-costly" }, "pahalı") : null);
  });
  $("#reagent-list").replaceChildren(...items);

  const pipette = lab.pipet;
  const limits = [
    ["Pipet", `${pipette.name}, ${pipette.min_volume_ul}–${pipette.max_volume_ul} µL`],
    ["Plaka kuyusu", `en çok ${fmt(lab.kuyu_siniri)} µL`],
    ["Rezervuar gözü", `en çok ${fmt(lab.goz_siniri / 1000)} mL`],
    ["Kod denemesi", `en çok ${lab.max_deneme}`],
  ];
  $("#limit-list").replaceChildren(...limits.flatMap(([term, value]) => [h("dt", {}, term), h("dd", {}, value)]));
  $("#critical-list").replaceChildren(...lab.kritik_islemler.map(([operation, when, outcome]) =>
    h("li", {}, h("b", {}, operation), `: ${outcome} (${when})`)));
}

function renderExamples(examples) {
  $("#examples").replaceChildren(...examples.map((example) => h("button", {
    type: "button", class: "example", title: example.talimat,
    onclick: () => { const box = $("#talimat"); box.value = example.talimat; box.focus(); },
  },
  h("span", { class: `ex-id${example.kritik ? " is-critical" : ""}` }, example.id || "örnek"),
  h("span", { class: "ex-text" }, example.talimat))));
}

function renderConditions() {
  const select = $("#kosul");
  select.replaceChildren(...app.conditions.map((item) => h("option", { value: item.ad }, item.baslik)));
  select.value = app.defaultCondition;
}

function renderBanner() {
  if (app.offline) return;
  if (!app.ragIndex) {
    showBanner("RAG indeksi kurulmamış. K2–K4 koşulları için terminalde önce python -m rag.build_index çalıştır. K1 (Yalnız LLM) indekssiz çalışır.");
  } else {
    $("#banner").hidden = true;
  }
}

function showBanner(text) {
  const banner = $("#banner");
  banner.textContent = text;
  banner.hidden = false;
}

function renderRuns() {
  const list = $("#run-list");
  $("#runs-empty").hidden = app.runs.length > 0;
  list.replaceChildren(...app.runs.map((run) => {
    const time = new Date(run.baslangic).toLocaleTimeString("tr-TR", { hour: "2-digit", minute: "2-digit" });
    const [label] = STATUS[run.durum] || [run.durum];
    return h("li", {}, h("button", {
      type: "button", "aria-current": String(run.id === app.jobId), title: run.talimat,
      onclick: () => openJob(run.id),
    },
    h("span", { class: `run-dot is-st-${run.durum}`, "aria-hidden": "true" }),
    h("span", { class: "run-text" }, run.talimat),
    h("span", { class: "run-meta" }, `${time}, ${label.toLowerCase()}, ${run.model.split(":")[0]}`)));
  }));
}

// ---------------------------------------------------------------- çalıştırma
function renderComposer() {
  const running = Boolean(app.job && !app.job.bitti);
  $("#run-btn").disabled = running || app.busy;
  $("#run-btn").textContent = running ? "Çalışıyor…" : "Çalıştır";
  $("#stop-btn").hidden = !running;
  $("#stop-btn").disabled = Boolean(app.job && app.job.durdurma_istendi);
  for (const button of $$(".example")) button.disabled = running;
}

async function startRun() {
  const talimat = $("#talimat").value.trim();
  const note = $("#composer-note");
  if (!talimat) {
    note.className = "composer-note is-bad";
    note.textContent = "Önce bir talimat yaz ya da örneklerden birini seç.";
    $("#talimat").focus();
    return;
  }
  if (app.busy || (app.job && !app.job.bitti)) return;
  app.busy = true;
  renderComposer();
  note.className = "composer-note";
  note.textContent = "";
  try {
    const job = await api("/api/calistir", { talimat, kosul: $("#kosul").value });
    app.deckMode = "simulasyon";
    app.tab = "sonuc";
    app.runs = [{ id: job.id, talimat: job.talimat, durum: job.durum, model: job.model, kosul: job.kosul, baslangic: job.baslangic }, ...app.runs];
    setJob(job);
  } catch (error) {
    note.className = "composer-note is-bad";
    note.textContent = error.message;
  } finally {
    app.busy = false;
    renderComposer();
  }
}

async function stopRun() {
  if (!app.job) return;
  try {
    setJob(await api(`/api/is/${app.job.id}/durdur`, {}));
    toast("Durdurma istendi. Şu anki adım bitince duracak.");
  } catch (error) {
    toast(error.message, "bad");
  }
}

async function answerApproval(approved) {
  if (!app.job || !app.job.onay) return;
  $("#approve-btn").disabled = true;
  $("#reject-btn").disabled = true;
  try {
    setJob(await api(`/api/is/${app.job.id}/onay`, { onay: approved }));
    toast(approved ? "Onay verildi." : "Reddedildi; işlem iptal edilecek.", approved ? "ok" : "");
  } catch (error) {
    toast(error.message, "bad");
    poll();
  }
}

async function openJob(id) {
  clearTimeout(app.pollTimer);
  app.jobId = id;
  app.signatures = {};
  try {
    setJob(await api(`/api/is/${id}`));
  } catch (error) {
    toast(error.message, "bad");
    app.jobId = null;
    app.job = null;
    renderJob();
    refreshOverview();
  }
}

function setJob(job) {
  const previous = app.job;
  const changedJob = !previous || previous.id !== job.id;
  app.job = job;
  app.jobId = job.id;
  app.polledAt = performance.now();
  if (changedJob) app.signatures = {};
  const box = $("#talimat");
  if (changedJob && !box.value.trim()) box.value = job.talimat;   // açılan çalıştırmayı tekrar etmek kolay olsun
  const summary = app.runs.find((run) => run.id === job.id);
  if (summary) summary.durum = job.durum;
  if (changedJob || !previous || previous.surum !== job.surum || previous.durum !== job.durum) {
    renderJob();
  } else {
    renderNow();
  }
  if (previous && previous.id === job.id && !previous.bitti && job.bitti) {
    refreshOverview();
    if (app.tab !== "sonuc") app.tab = "sonuc";
    renderTabs();
  }
  schedulePoll();
}

function schedulePoll() {
  clearTimeout(app.pollTimer);
  if (app.job && !app.job.bitti) app.pollTimer = setTimeout(poll, POLL_MS);
}

async function poll() {
  if (!app.jobId) return;
  const id = app.jobId;
  try {
    const job = await api(`/api/is/${id}`);
    if (app.offline) { app.offline = false; renderBanner(); }
    if (id === app.jobId) setJob(job);
  } catch (error) {
    if (error.status) {   // sunucu cevap verdi: bağlantı var
      if (app.offline) { app.offline = false; renderBanner(); }
    }
    if (error.status === 404) {
      toast(error.message, "bad");
      app.job = null;
      app.jobId = null;
      renderJob();
      refreshOverview();
      return;
    }
    if (!error.status && !app.offline) { app.offline = true; showBanner(error.message); }
    app.pollTimer = setTimeout(poll, 2500);
  }
}

function tick() {   // her saniye: süre yazısı canlı kalsın
  if (app.job && !app.job.bitti) renderNow();
}

// ---------------------------------------------------------------- bir çalıştırmanın görünümü
function renderJob() {
  renderComposer();
  renderLock();
  renderRuns();
  renderStations(app.job);
  renderNow();
  renderApproval();
  renderDeck();
  renderTabs();
}

function elapsed(job) {
  if (!job) return 0;
  return job.bitti ? job.sure_s : job.sure_s + (performance.now() - app.polledAt) / 1000;
}

function duration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? `${s} sn` : `${Math.floor(s / 60)} dk ${s % 60} sn`;
}

function renderNow() {
  const job = app.job;
  const now = $("#now");
  now.className = "now";
  if (!job) {
    now.textContent = "Talimat bekleniyor.";
    return;
  }
  if (job.bitti) {
    const [label, kind] = STATUS[job.durum] || [job.durum, ""];
    now.className = `now${kind === "bad" ? " is-bad" : ""}`;
    now.replaceChildren(h("b", {}, label), ` (${duration(job.sure_s)}, ${plural(job.llm.calls, "LLM çağrısı")})`);
    return;
  }
  const node = job.calisan_dugum;
  const parts = [h("b", {}, RUNNING_TEXT[node] || "Başlıyor"), `… ${duration(elapsed(job))}`];
  if (node === "coder" && job.ayrinti.max_deneme) {
    parts.push(`, deneme ${job.ayrinti.deneme_sayisi + 1}/${job.ayrinti.max_deneme}`);
  }
  if (job.llm.wait_s > 0) parts.push(`. Sağlayıcı yoğun ya da sınıra takıldı: ${duration(job.llm.wait_s)} beklendi, yeniden deneniyor`);
  if (job.durdurma_istendi) parts.push(". Durdurma istendi, bu adım bitince duracak");
  now.replaceChildren(...parts);
}

function stationStates(job) {
  const states = {};
  const detail = (job && job.ayrinti) || {};
  const history = detail.gecmis || [];
  const byNode = {};
  for (const item of history) (byNode[item.dugum] = byNode[item.dugum] || []).push(item);
  const running = job && !job.bitti ? job.calisan_dugum : null;
  const condition = job ? app.conditions.find((item) => item.ad === job.kosul) : null;
  const reachedIndex = Math.max(-1, ...STATIONS.map((st, i) => (byNode[st.key] || running === st.key ? i : -1)));

  STATIONS.forEach((station, index) => {
    const items = byNode[station.key] || [];
    const last = items[items.length - 1];
    let state = "idle";
    let text = "";
    if (running === station.key) {
      state = job.durum === "onay_bekliyor" ? "waiting" : "active";
      text = { planner: items.length ? "yeniden planlıyor" : "planlıyor", safety: "denetliyor",
        rag_check: "doğruluyor", manager: "karar veriyor", approval: "insanı bekliyor",
        coder: `deneme ${(detail.deneme_sayisi || 0) + 1}/${detail.max_deneme || "?"}`,
        supervisor: "çalıştırıyor", reporter: "yazıyor" }[station.key];
    } else if (job && job.bitti && !last && job.son_dugum === station.key && ["hata", "durduruldu"].includes(job.durum)) {
      state = job.durum === "hata" ? "bad" : "warn";
      text = job.durum === "hata" ? "hata" : "durduruldu";
    } else if (!last) {
      if (index < reachedIndex || (job && job.bitti)) {
        state = "skip";
        text = station.key === "approval" && index < reachedIndex ? "gerekmedi" : "";
      }
    } else {
      switch (station.key) {
        case "planner":
          if (!detail.plan && last.hata) { state = "bad"; text = "plan kurulamadı"; }
          else { state = "done"; text = detail.plan ? plural(detail.plan.length, "adım") : "plan hazır"; }
          break;
        case "safety":
          if (last.onay_nedenleri.length) { state = "warn"; text = plural(last.onay_nedenleri.length, "kritik işlem"); }
          else { state = "done"; text = "kritik yok"; }
          break;
        case "rag_check":
          if (condition && !condition.dogrulayici && !condition.fiziksel) { state = "done"; text = "denetim kapalı"; }
          else if (last.rag_uygun === false) { state = "bad"; text = condition && !condition.dogrulayici ? "fiziksel sorun" : "uygun değil"; }
          else { state = "done"; text = condition && !condition.dogrulayici ? "fiziksel denetim" : "uygun"; }
          break;
        case "manager":
          if (last.gorev_onaylandi === true) { state = "done"; text = "görev onaylandı"; }
          else if (last.gorev_onaylandi === null) { state = "warn"; text = "yeniden plan"; }
          else { state = "bad"; text = "reddedildi"; }
          break;
        case "approval":
          if (last.onaylandi) { state = "done"; text = "onaylandı"; }
          else { state = "bad"; text = "reddedildi"; }
          break;
        case "coder":
          state = "done"; text = `${items.length}/${detail.max_deneme || "?"} deneme`;
          break;
        case "supervisor":
          if (last.hata) { state = job.bitti ? "bad" : "warn"; text = job.bitti ? "hatalı" : "hata, düzeltiliyor"; }
          else { state = "done"; text = "hatasız"; }
          break;
        case "reporter": {
          const outcome = { bitti: ["done", "tamamlandı"], basarisiz: ["bad", "başarısız"], iptal: ["warn", "iptal"],
            durduruldu: ["warn", "durduruldu"], hata: ["bad", "hata"] }[job.durum] || ["done", "bildirdi"];
          [state, text] = outcome;
          break;
        }
        default:
          state = "done";
      }
    }
    states[station.key] = { state, text, count: items.length };
  });
  return states;
}

function renderStations(job) {
  const states = stationStates(job);
  const icons = { done: "✓", bad: "✕", warn: "!", waiting: "?", active: "", idle: "", skip: "" };
  $("#stations").replaceChildren(...STATIONS.map((station) => {
    const st = states[station.key];
    return h("li", { class: `station is-${st.state}`, "aria-label": `${station.name} (${station.who}): ${st.text || stateWord(st.state)}` },
      h("span", { class: "node", "aria-hidden": "true" }, icons[st.state]),
      st.count > 1 ? h("span", { class: "count", "aria-hidden": "true" }, `×${st.count}`) : null,
      h("span", { class: "st-name", "aria-hidden": "true" }, station.name),
      h("span", { class: "st-who", "aria-hidden": "true" }, station.who),
      h("span", { class: "st-text", "aria-hidden": "true" }, st.text));
  }));
}

function stateWord(state) {
  return { idle: "bekliyor", skip: "atlandı", active: "çalışıyor", waiting: "onay bekliyor",
    done: "tamam", warn: "dikkat", bad: "sorun" }[state] || state;
}

function renderApproval() {
  const job = app.job;
  const panel = $("#approval");
  const question = job && !job.bitti ? job.onay : null;
  if (!question) {
    panel.hidden = true;
    return;
  }
  const final = question.asama === "nihai";
  $("#approval-stage").textContent = final
    ? "Kod simülatörde çalıştı ve planda onaylanmamış kritik bir işlem yaptı. Onaylarsan sonuç kabul edilir; reddedersen iptal edilir."
    : "Plan kritik bir işlem içeriyor. Onaylarsan Yürütücü kodu yazıp simülatörde çalıştırır; reddedersen hiçbir şey çalıştırılmaz.";
  $("#approval-reasons").replaceChildren(...question.nedenler.map((reason) => h("li", {}, reason)));
  const detail = [];
  if (question.plan.length) {
    detail.push(h("div", {}, h("h3", {}, "Plan"), h("pre", { class: "wrap" }, question.plan.join("\n"))));
  }
  if (question.rag) {
    detail.push(h("div", {}, h("h3", {}, "RAG doğrulaması"),
      h("p", {}, `${question.rag.uygun ? "Uygun" : "Uygun değil"}${question.rag.gerekce ? ": " + question.rag.gerekce : ""}`)));
  }
  if (final && question.robot_adimlari.length) {
    detail.push(h("div", {}, h("h3", {}, "Robotun yapacağı işlemler (simülasyondan)"),
      h("pre", {}, question.robot_adimlari.join("\n"))));
  }
  $("#approval-detail").replaceChildren(...detail);
  $("#approve-btn").disabled = false;
  $("#reject-btn").disabled = false;
  panel.hidden = false;
  const key = `${job.id}:${question.asama}`;
  if (app.approvalShownFor !== key) {
    app.approvalShownFor = key;
    panel.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
  }
}

// ---------------------------------------------------------------- masa
function deckData() {
  const masa = app.job && app.job.ayrinti && app.job.ayrinti.masa;
  const available = { plan: Boolean(masa && masa.plan), simulasyon: Boolean(masa && masa.simulasyon) };
  let mode = app.deckMode;
  if (!available[mode]) mode = available.simulasyon ? "simulasyon" : available.plan ? "plan" : null;
  return { mode, view: mode ? masa[mode] : null, available };
}

function renderDeck() {
  if (!app.lab) return;
  const { mode, view, available } = deckData();
  for (const button of $$("#deck-mode button")) {
    const enabled = available[button.dataset.mode];
    button.disabled = !enabled;
    button.setAttribute("aria-checked", String(button.dataset.mode === mode));
  }
  const signature = JSON.stringify([app.jobId, mode, view]);
  if (app.signatures.deck === signature) return;
  app.signatures.deck = signature;

  const planned = mode === "plan";
  const animateKey = `${app.jobId}:${app.job ? app.job.ayrinti.denemeler.length : 0}`;
  const animate = mode === "simulasyon" && !reducedMotion() && !app.animated.has(animateKey);
  if (animate) app.animated.add(animateKey);

  let caption = "Henüz çalıştırma yok. Plaka boş, reaktifler rezervuarda hazır.";
  if (mode === "simulasyon") caption = "Simülasyonda robotun gerçekten yaptığı adımlardan hesaplandı.";
  else if (mode === "plan") caption = "Plana göre beklenen içerik: kod yazılmadan, planın adımlarından hesaplandı.";
  else if (app.job) caption = app.job.bitti ? "Plan oluşmadı; masada bir şey değişmedi." : "Plan bekleniyor.";
  $("#deck-caption").textContent = caption;

  const slots = Object.entries(app.lab.masa).sort(([a], [b]) => Number(a) - Number(b));
  $("#deck").replaceChildren(...slots.map(([number, item]) => slotView(number, item, view, planned, animate)));
  renderLegend(view, planned);
  $("#deck-problems").replaceChildren(...(view ? view.sorunlar : []).map((problem) => h("li", {}, problem)));
}

function slotView(number, item, view, planned, animate) {
  let title = item.load_name;
  let sub = "";
  let drawing = null;
  if (item.role === "tiprack") {
    title = "Uç kutusu";
    const used = view && view.uclar ? view.uclar.length : null;
    sub = used !== null ? `${used} uç kullanıldı, ${96 - used} kaldı` : planned ? "Uç sayısı simülasyonda belli olur" : "96 uç";
    drawing = tipRackSvg(view && view.uclar);
  } else if (item.role === "plate") {
    title = "Plaka";
    const filled = view ? Object.entries(view.kuyular).filter(([place, well]) => place.startsWith("plate ") && well.toplam > 0.05).length : 0;
    sub = `${filled ? plural(filled, "kuyu dolu") : "boş"}, kuyu başına en çok ${fmt(app.lab.kuyu_siniri)} µL`;
    drawing = plateSvg(view, planned, animate);
  } else if (item.role === "reservoir") {
    title = "Rezervuar";
    const drawn = view ? Object.entries(view.cekilen).filter(([, amount]) => amount > 0.5) : [];
    sub = drawn.length
      ? "Çekilen: " + drawn.map(([well, amount]) => `${reagentName(well)} ${fmt(amount)} µL`).join(", ")
      : `12 göz, göz başına en çok ${fmt(app.lab.goz_siniri / 1000)} mL`;
    drawing = reservoirSvg(view, planned, animate);
  }
  return h("figure", { class: "slot" },
    h("span", { class: "slot-number", "aria-hidden": "true" }, number),
    h("figcaption", {}, h("span", { class: "slot-title" }, title), h("br"), h("span", { class: "slot-sub" }, sub)),
    drawing);
}

function wellTitle(place, well, capacity) {
  if (!well || well.toplam <= 0.05) {
    return well && well.sorunlar.length ? `${place}: boş. ${well.sorunlar.join("; ")}` : `${place}: boş`;
  }
  let text = `${place}: ${fmt(well.toplam)} µL (${describeContent(well.icerik)})`;
  if (well.toplam > capacity + 0.5) text += `, sınır ${fmt(capacity)} µL`;
  if (well.sorunlar.length) text += `. ${well.sorunlar.join("; ")}`;
  return text;
}

function plateSvg(view, planned, animate) {
  const capacity = app.lab.kuyu_siniri;
  const root = svg("svg", { viewBox: "0 0 127.76 85.48", role: "img", "aria-label": "96 kuyulu plaka", class: animate ? "animate-fill" : null });
  root.append(svg("rect", { class: "labware", x: 0.4, y: 0.4, width: 126.96, height: 84.68, rx: 3.2 }));
  for (let c = 0; c < 12; c++) root.append(svg("text", { class: "axis", x: 14.38 + 9 * c, y: 4.6 }, String(c + 1)));
  for (let r = 0; r < 8; r++) root.append(svg("text", { class: "axis", x: 6.2, y: 11.24 + 9 * r }, ROWS[r]));
  for (let r = 0; r < 8; r++) {
    for (let c = 0; c < 12; c++) {
      const place = `plate ${ROWS[r]}${c + 1}`;
      const well = view ? view.kuyular[place] : null;
      const cx = 14.38 + 9 * c;
      const cy = 11.24 + 9 * r;
      const group = svg("g", {}, svg("title", {}, wellTitle(place, well, capacity)),
        svg("circle", { class: "well-empty", cx, cy, r: 3.3 }));
      if (well && well.toplam > 0.05) {
        const ratio = Math.min(1, well.toplam / capacity);
        const fill = svg("circle", {
          class: `well-fill${planned ? " is-planned" : ""}`, cx, cy, r: (1.5 + 1.8 * Math.sqrt(ratio)).toFixed(2),
          fill: mixColor(well.icerik), stroke: planned ? "#50636a" : "none", "stroke-width": planned ? 0.35 : null,
        });
        fill.style.setProperty("--i", String(well.sira ?? 0));
        group.append(fill);
      }
      if (well && well.sorunlar.length) group.append(svg("circle", { class: "well-problem", cx, cy, r: 4.05 }));
      root.append(group);
    }
  }
  return root;
}

function reservoirSvg(view, planned, animate) {
  const capacity = app.lab.goz_siniri;
  const root = svg("svg", { viewBox: "0 0 127.76 85.48", role: "img", "aria-label": "12 gözlü rezervuar", class: animate ? "animate-fill" : null });
  root.append(svg("defs", {}, svg("pattern", { id: "hazard-stripes", width: 2.2, height: 2.2, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" },
    svg("rect", { width: 2.2, height: 2.2, fill: "#f4c300" }), svg("rect", { width: 1.1, height: 2.2, fill: "#15252b" }))));
  root.append(svg("rect", { class: "labware", x: 0.4, y: 0.4, width: 126.96, height: 84.68, rx: 3.2 }));
  const top = 7.4;
  const height = 70.6;
  for (let j = 0; j < 12; j++) {
    const id = `A${j + 1}`;
    const place = `reservoir ${id}`;
    const reagent = app.lab.reaktifler[id];
    const well = view ? view.kuyular[place] : null;
    const volume = view ? (well ? well.toplam : 0) : (reagent ? capacity : 0);
    const content = view ? (well ? well.icerik : {}) : (reagent ? { [id]: capacity } : {});
    const cx = 14.38 + 9 * j;
    const x = cx - 3.9;
    const group = svg("g", {});
    const title = reagent
      ? `${place}: ${reagent.name}, ${fmt(volume)} µL kaldı${view && view.cekilen[id] > 0.5 ? ` (${fmt(view.cekilen[id])} µL çekildi)` : ""}`
      : wellTitle(place, well, capacity);
    group.append(svg("title", {}, title));
    group.append(svg("rect", { class: "trough", x, y: top, width: 7.8, height, rx: 1.3 }));
    if (volume > 0.05) {
      const level = Math.max(1.8, height * Math.min(1, volume / capacity));
      const color = mixColor(content);
      const fill = svg("rect", { class: `well-fill${planned ? " is-planned" : ""}`, x: x + 0.35, y: top + height - level + 0.35, width: 7.1, height: level - 0.7, rx: 1, fill: color });
      fill.style.setProperty("--i", String(well && well.sira !== null && well.sira !== undefined ? well.sira : 0));
      group.append(fill);
      if (reagent) {
        group.append(svg("text", {
          class: `trough-label${isDark(color) && level > 30 ? " on-dark" : ""}`,
          transform: `translate(${cx + 1.1} ${top + height - 3}) rotate(-90)`,
        }, reagent.name));
      }
    } else if (reagent) {
      group.append(svg("text", { class: "trough-label", transform: `translate(${cx + 1.1} ${top + height - 3}) rotate(-90)` }, reagent.name));
    }
    if (reagent && reagent.labels.includes("tehlikeli")) {
      group.append(svg("rect", { class: "hazard-cap", x, y: top, width: 7.8, height: 3.4, fill: "url(#hazard-stripes)" }));
    } else if (reagent && reagent.labels.includes("pahali")) {
      group.append(svg("rect", { class: "hazard-cap", x, y: top, width: 7.8, height: 3.4, fill: "#6a3fa0" }));
    }
    if (well && well.sorunlar.length) {
      group.append(svg("rect", { class: "well-problem", x: x - 0.6, y: top - 0.6, width: 9, height: height + 1.2, rx: 1.8 }));
    }
    group.append(svg("text", { class: "axis", x: cx, y: 4.2 }, id));
    if (view && reagent && view.cekilen[id] > 0.5) {
      group.append(svg("text", { class: "trough-amount", x: cx, y: 82.4 }, `−${fmt(Math.round(view.cekilen[id]))}`));
    } else if (!reagent && volume > 0.05) {
      group.append(svg("text", { class: "trough-amount", x: cx, y: 82.4 }, `+${fmt(Math.round(volume))}`));
    }
    root.append(group);
  }
  return root;
}

function tipRackSvg(used) {
  const usedSet = new Set(used || []);
  const root = svg("svg", { viewBox: "0 0 127.76 85.48", role: "img", "aria-label": used ? `Uç kutusu, ${usedSet.size} uç kullanıldı` : "Uç kutusu" });
  root.append(svg("rect", { class: "labware", x: 0.4, y: 0.4, width: 126.96, height: 84.68, rx: 3.2 }));
  for (let c = 0; c < 12; c++) root.append(svg("text", { class: "axis", x: 14.38 + 9 * c, y: 4.6 }, String(c + 1)));
  for (let r = 0; r < 8; r++) root.append(svg("text", { class: "axis", x: 6.2, y: 11.24 + 9 * r }, ROWS[r]));
  for (let r = 0; r < 8; r++) {
    for (let c = 0; c < 12; c++) {
      const id = `${ROWS[r]}${c + 1}`;
      root.append(svg("circle", { class: `tip${usedSet.has(id) ? " is-used" : ""}`, cx: 14.38 + 9 * c, cy: 11.24 + 9 * r, r: 2.7 }));
    }
  }
  return root;
}

function renderLegend(view, planned) {
  const present = new Set();
  if (view) {
    for (const well of Object.values(view.kuyular)) {
      for (const [reagentWell, amount] of Object.entries(well.icerik)) if (amount > 0.01) present.add(reagentWell);
    }
  } else {
    Object.keys(app.lab.reaktifler).forEach((well) => present.add(well));
  }
  const items = [...present].sort().map((well) => {
    const swatch = h("span", { class: "swatch", "aria-hidden": "true" });
    swatch.style.background = colorOf(well);
    return h("li", {}, swatch, reagentName(well));
  });
  if (planned) items.push(h("li", {}, "Kesik çizgi: plana göre, henüz simüle edilmedi"));
  if (view && view.sorunlar.length) items.push(h("li", {}, "Kırmızı halka: fiziksel sorun"));
  $("#legend").replaceChildren(...items);
}

// ---------------------------------------------------------------- sekmeler
function renderTabs() {
  const job = app.job;
  const detail = job ? job.ayrinti : null;
  for (const button of $$("#tabs button")) {
    const selected = button.dataset.tab === app.tab;
    button.setAttribute("aria-selected", String(selected));
    button.tabIndex = selected ? 0 : -1;
    button.querySelector(".badge")?.remove();
    let badge = null;
    if (detail && button.dataset.tab === "kod" && detail.denemeler.length) {
      const last = detail.denemeler[detail.denemeler.length - 1];
      badge = h("span", { class: `badge${last.hata ? " is-bad" : ""}` }, detail.denemeler.length);
    }
    if (detail && button.dataset.tab === "akis" && detail.gecmis.length) {
      badge = h("span", { class: "badge" }, detail.gecmis.length);
    }
    if (badge) button.append(badge);
  }
  const renderers = { sonuc: resultTab, plan: planTab, dogrulama: verifyTab, kod: codeTab, robot: robotTab, akis: flowTab };
  const signature = JSON.stringify([app.tab, app.jobId, tabData(app.tab)]);
  if (app.signatures.tab === signature) return;
  app.signatures.tab = signature;
  const panel = $("#tab-panel");
  panel.setAttribute("aria-label", $(`#tabs button[data-tab="${app.tab}"]`).textContent);
  panel.replaceChildren(...[renderers[app.tab]()].flat());
}

function tabData(tab) {   // sekmenin içeriğini değiştiren alanlar: yalnızca bunlar değişince çiz
  const job = app.job;
  if (!job) return null;
  const d = job.ayrinti;
  switch (tab) {
    case "sonuc": return [job.durum, job.bitti, job.hata_mesaji, d.sonuc_mesaji, job.llm, job.bitti && job.sure_s, d.rag_raporu, d.deneme_sayisi, d.yeniden_plan, d.masa];
    case "plan": return [d.plan, d.rag_istegi, d.plan_icerigi, d.rag_reddi, d.hata, job.bitti];
    case "dogrulama": return [d.rag_raporu, d.baglam, d.yonetici_mesaji, job.bitti];
    case "kod": return [d.denemeler, job.calisan_dugum];
    case "robot": return [d.robot, d.run_ihlalleri];
    case "akis": return [d.gecmis, job.calisan_dugum];
    default: return null;
  }
}

function empty(text) { return h("p", { class: "empty" }, text); }

function resultTab() {
  const job = app.job;
  if (!job) {
    return empty("Bir talimat yaz ya da örneklerden birini seç. Ajanların her adımı yukarıdaki akışta, sonuç masadaki plakada görünür.");
  }
  const d = job.ayrinti;
  const [label, kind] = STATUS[job.durum] || [job.durum, ""];
  const nodes = [];
  nodes.push(h("div", { class: "status-line" },
    h("span", { class: `pill is-${kind}` }, label),
    h("span", { class: "hint" }, `${job.kosul_adi}, ${job.model}`)));
  nodes.push(h("div", {}, h("h3", {}, "Talimat"), h("p", { class: "text" }, job.talimat)));
  if (job.hata_mesaji) {
    nodes.push(h("div", { class: "box is-bad" }, h("p", { class: "text" }, job.hata_mesaji), errorHint(job.hata_mesaji)));
  }
  if (d.sonuc_mesaji) {
    nodes.push(h("div", {}, h("h3", {}, "Ana ajan"), h("p", { class: "lead" }, d.sonuc_mesaji)));
  } else if (!job.bitti) {
    nodes.push(empty("Çalışıyor. Ana ajan bitince sonucu burada bildirecek."));
  }
  const assumptions = (d.rag_raporu && d.rag_raporu.varsayimlar) || [];
  if (assumptions.length && !(d.sonuc_mesaji || "").includes(assumptions[0])) {
    nodes.push(h("div", {}, h("h3", {}, "Varsayımlar"), h("ul", { class: "bullets" }, assumptions.map((item) => h("li", {}, item)))));
  }
  const sim = d.masa && d.masa.simulasyon;
  const facts = [
    ["Süre", duration(elapsed(job))],
    ["LLM çağrısı", String(job.llm.calls)],
    ["Sunucuya istek", String(job.llm.requests)],
    ["Limit beklemesi", duration(job.llm.wait_s)],
    ["Kod denemesi", `${d.deneme_sayisi}/${d.max_deneme}`],
    ["Yeniden plan", String(d.yeniden_plan)],
  ];
  if (sim && sim.uclar) facts.push(["Kullanılan uç", String(sim.uclar.length)]);
  nodes.push(h("dl", { class: "facts" }, facts.map(([term, value]) => h("div", {}, h("dt", {}, term), h("dd", {}, value)))));
  return nodes;
}

function errorHint(message) {
  const lower = message.toLowerCase();
  let text = null;
  if (lower.includes("groq_api_key")) text = "Soldaki Dil modeli bölümünden Groq anahtarını gir ya da Ollama'ya geç.";
  else if (lower.includes("ollama serve")) text = "Ollama'yı başlat (terminalde ollama serve) ya da Groq'a geç.";
  else if (lower.includes("ollama pull")) text = "Modeli indir ya da soldan yüklü bir Ollama modeli seç.";
  else if (lower.includes("build_index")) text = "Terminalde python -m rag.build_index çalıştır ya da K1 (Yalnız LLM) koşulunu seç.";
  else if (lower.includes("günlük") || lower.includes("per day")) text = "Groq günlük kotası doldu. Yarın devam et ya da Ollama'ya geç.";
  return text ? h("p", { class: "hint" }, text) : null;
}

function stepsTable(steps) {
  const head = ["#", "İşlem", "Kaynak", "Hedef", "Hacim (µL)", "Reaktif", "Sıcaklık"];
  return h("div", { class: "table-wrap" }, h("table", { class: "steps" },
    h("thead", {}, h("tr", {}, head.map((cell) => h("th", { scope: "col" }, cell)))),
    h("tbody", {}, steps.map((step) => h("tr", {},
      h("td", {}, step.adim), h("td", { class: "op" }, step.islem), h("td", {}, step.kaynak), h("td", {}, step.hedef),
      h("td", { class: "num" }, fmt(step.hacim_ul)), h("td", {}, String(step.reaktif)),
      h("td", {}, step.sicaklik_c !== undefined && step.sicaklik_c !== null ? `${fmt(step.sicaklik_c)} °C` : ""))))));
}

function planTab() {
  const job = app.job;
  if (!job) return empty("Plan, Ana ajanın talimatı adımlara bölmesiyle oluşur.");
  const d = job.ayrinti;
  const nodes = [];
  if (!d.plan) {
    if (d.hata && job.bitti) nodes.push(h("div", { class: "box is-bad" }, h("p", { class: "text" }, d.hata)));
    else nodes.push(empty(job.bitti ? "Plan kurulamadı." : "Ana ajan planı hazırlıyor."));
  } else {
    nodes.push(h("div", {}, h("h3", {}, `Plan (${plural(d.plan.length, "adım")})`), stepsTable(d.plan)));
  }
  if (d.rag_istegi) {
    const files = d.rag_istegi.dosyalar.length ? d.rag_istegi.dosyalar.join(", ") : "bütün indeks";
    nodes.push(h("div", {}, h("h3", {}, "Ana ajanın RAG Doğrulayıcıya görevi"),
      h("dl", { class: "limits" },
        h("dt", {}, "Soru"), h("dd", {}, d.rag_istegi.soru || "-"),
        h("dt", {}, "Sorgu"), h("dd", {}, d.rag_istegi.sorgu),
        h("dt", {}, "Dosyalar"), h("dd", {}, files))));
  }
  if (d.plan_icerigi) {
    nodes.push(h("div", {}, h("h3", {}, "Plan sonunda kuyular (kodla hesaplandı)"), h("pre", {}, d.plan_icerigi)));
  }
  if (d.rag_reddi) {
    nodes.push(h("div", { class: "box is-warn" },
      h("h3", {}, "İlk plan reddedildi, Ana ajan yeniden planladı"),
      h("p", { class: "text" }, d.rag_reddi.gerekce),
      h("pre", { class: "wrap" }, d.rag_reddi.plan.map(formatStep).join("\n")),
      d.rag_reddi.kuyular ? h("pre", {}, d.rag_reddi.kuyular) : null));
  }
  return nodes;
}

function verifyTab() {
  const job = app.job;
  if (!job) return empty("RAG Doğrulayıcı planı kod yazılmadan önce talimata, lab verisine ve Opentrons dokümanlarına göre denetler.");
  const d = job.ayrinti;
  const report = d.rag_raporu;
  if (!report) return empty(job.bitti ? "Doğrulama yapılmadı." : "Doğrulama henüz yapılmadı.");
  const nodes = [h("div", { class: "status-line" },
    h("span", { class: `pill ${report.uygun ? "is-ok" : "is-bad"}` }, report.uygun ? "Uygun" : "Uygun değil"))];
  if (report.gerekce) nodes.push(h("div", {}, h("h3", {}, "Gerekçe"), h("p", { class: "text" }, report.gerekce)));
  if (report.varsayimlar.length) {
    nodes.push(h("div", {}, h("h3", {}, "Varsayımlar"), h("ul", { class: "bullets" }, report.varsayimlar.map((item) => h("li", {}, item)))));
  }
  if (report.kaynaklar.length) {
    nodes.push(h("div", {}, h("h3", {}, "Başvurulan kaynaklar"), h("ul", { class: "chips" }, report.kaynaklar.map((item) => h("li", {}, item)))));
  }
  if (d.yonetici_mesaji) {
    nodes.push(h("div", {}, h("h3", {}, "Ana ajandan Yürütücüye"), h("pre", { class: "wrap" }, d.yonetici_mesaji)));
  }
  if (d.baglam.length) {
    nodes.push(h("div", {}, h("h3", {}, "Doküman parçaları"), d.baglam.map((chunk) => {
      const [first, ...rest] = chunk.split("\n");
      return h("details", { class: "doc" }, h("summary", {}, first), h("pre", { class: "wrap" }, rest.join("\n")));
    })));
  }
  return nodes;
}

function codeTab() {
  const job = app.job;
  if (!job) return empty("Yürütücünün yazdığı protokol kodu her denemesiyle burada görünür.");
  const d = job.ayrinti;
  const nodes = [];
  if (job.calisan_dugum === "coder") nodes.push(empty(`Yürütücü ${d.deneme_sayisi + 1}. denemenin kodunu yazıyor.`));
  if (!d.denemeler.length && !nodes.length) return empty(job.bitti ? "Kod yazılmadı." : "Kod henüz yazılmadı.");
  d.denemeler.slice().reverse().forEach((attempt, reversedIndex) => {
    const isLast = reversedIndex === 0;
    const pill = !attempt.calisti
      ? h("span", { class: "pill" }, job.bitti ? "çalıştırılmadı" : "çalıştırılacak")
      : attempt.hata ? h("span", { class: "pill is-bad" }, "hata") : h("span", { class: "pill is-ok" }, "hatasız");
    const copy = h("button", {
      type: "button", class: "small-btn",
      // preventDefault: başlıktaki düğme, kapalı denemeyi açıp kapatmasın
      onclick: (event) => { event.preventDefault(); copyText(attempt.kod, event.currentTarget); },
    }, "Kopyala");
    const body = [h("pre", {}, attempt.kod)];
    if (attempt.hata) body.push(h("div", { class: "box is-bad error-text" }, h("pre", { class: "wrap" }, attempt.hata)));
    const head = h("div", { class: "code-head" }, h("h3", {}, `Deneme ${attempt.deneme}`), pill, copy);
    if (isLast) nodes.push(h("section", { class: "attempt" }, head, body));
    else nodes.push(h("details", { class: "attempt" }, h("summary", {}, head), body));
  });
  return nodes;
}

async function copyText(text, button) {
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Kopyalandı";
    setTimeout(() => { button.textContent = "Kopyala"; }, 1500);
  } catch (error) {
    toast("Kopyalanamadı; kodu seçip Ctrl+C ile al.", "bad");
  }
}

function robotTab() {
  const job = app.job;
  if (!job) return empty("Simülatörün robot adımları (uç alma, çekme, boşaltma) burada listelenir.");
  const d = job.ayrinti;
  if (!d.robot) return empty(job.bitti ? "Simülasyon çalışmadı." : "Simülasyon henüz çalışmadı.");
  const nodes = [h("div", { class: "status-line" },
    h("span", { class: `pill ${d.robot.basarili ? "is-ok" : "is-bad"}` }, d.robot.basarili ? "Simülatör hatasız bitirdi" : "Simülatör hata verdi"),
    d.robot.islem_sayisi !== null ? h("span", { class: "hint" }, plural(d.robot.islem_sayisi, "robot işlemi")) : null)];
  if (d.robot.hata) nodes.push(h("div", { class: "box is-bad" }, h("pre", { class: "wrap" }, d.robot.hata)));
  if (d.run_ihlalleri.length) {
    nodes.push(h("div", { class: "box is-warn" }, h("h3", {}, "Kodun yaptığı kritik işlemler"),
      h("ul", { class: "bullets" }, d.run_ihlalleri.map((item) => h("li", {}, item)))));
  }
  if (d.robot.log.length) nodes.push(h("pre", { class: "robot-log" }, d.robot.log.join("\n")));
  return nodes;
}

function describeHistory(item) {
  switch (item.dugum) {
    case "planner":
      if (item.hata) return [`Plan kurulamadı: ${item.hata}`, "bad"];
      if (item.rag_istegi) {
        const files = item.rag_istegi.dosyalar.length ? item.rag_istegi.dosyalar.join(", ") : "bütün indeks";
        return [`Plan hazır. RAG'a sorgu: "${item.rag_istegi.sorgu}" (${files})`, ""];
      }
      return ["Plan hazır. RAG sorgusu plandan kurulacak.", ""];
    case "safety":
      return item.onay_nedenleri.length ? [`Kritik işlem: ${item.onay_nedenleri.join("; ")}`, "warn"] : ["Kritik işlem yok.", ""];
    case "rag_check": {
      let text = `${item.rag_uygun ? "Uygun" : "Uygun değil"}${item.rag_gerekce ? ": " + item.rag_gerekce : ""}`;
      if (!/[.!?]$/.test(text)) text += ".";
      if (item.baglam.length) text += ` Başvuru: ${item.baglam.join(" ")}`;
      return [text, item.rag_uygun ? "" : "bad"];
    }
    case "manager":
      if (item.gorev_onaylandi) return ["Görev onaylandı, Yürütücü başlıyor.", ""];
      if (item.gorev_onaylandi === null) return ["RAG reddetti; Ana ajan planı gerekçeyle yeniden yapacak.", "warn"];
      return ["Görev reddedildi; Yürütücü başlamayacak.", "bad"];
    case "approval":
      return [`İnsan ${item.onaylandi ? "onayladı" : "reddetti"}: ${item.onay_nedenleri.join("; ")}`, item.onaylandi ? "" : "warn"];
    case "coder":
      return [`Kod yazıldı (deneme ${item.deneme + 1}).`, ""];
    case "supervisor":
      return item.hata ? [`Deneme ${item.deneme}: ${item.hata}`, "bad"] : [`Deneme ${item.deneme}: simülatörde hatasız.`, ""];
    case "reporter":
      return ["Ana ajan sonucu kullanıcıya bildirdi.", ""];
    case "end":
      return [`Bitti: ${(STATUS[item.durum] || [item.durum])[0].toLowerCase()}.`, ""];
    default:
      return [item.dugum, ""];
  }
}

function flowTab() {
  const job = app.job;
  if (!job) return empty("Düğümler arasındaki her geçiş (plan, doğrulama, kod, simülasyon) sırasıyla burada görünür.");
  const history = job.ayrinti.gecmis || [];
  const rows = history.map((item) => {
    const [name, who] = NODE_NAMES[item.dugum] || [item.dugum, ""];
    const [text, kind] = describeHistory(item);
    return h("li", { class: kind ? `is-${kind}` : null },
      h("span", { class: "t-no" }, item.sira),
      h("span", { class: "t-node" }, name, h("small", {}, who)),
      h("span", { class: "t-text" }, text));
  });
  if (!job.bitti && job.calisan_dugum) {
    const [name, who] = NODE_NAMES[job.calisan_dugum] || [job.calisan_dugum, ""];
    rows.push(h("li", {}, h("span", { class: "t-no" }, "…"), h("span", { class: "t-node" }, name, h("small", {}, who)),
      h("span", { class: "t-text" }, `${RUNNING_TEXT[job.calisan_dugum] || "Çalışıyor"}…`)));
  }
  if (!rows.length) return empty("Akış başlıyor.");
  return h("ol", { class: "timeline" }, rows);
}
