// Tab Deck — dashboard logic.
// Renders all tabs across all windows as visual cards, grouped three ways:
//   - window : one cluster per Chrome window
//   - domain : one cluster per site (instant, no AI)
//   - ai     : topic clusters produced by an LLM (opt-in, needs a key in Options)

let MODE = "window";
let TABS = [];
let THUMBS = {};
let AI_CACHE = null; // { signature, clusters: {tabId: label} }

const deck = document.getElementById("deck");
const stats = document.getElementById("stats");
const aiNote = document.getElementById("ai-note");

// ---------- data ----------
async function load() {
  TABS = await chrome.tabs.query({});
  THUMBS = await chrome.runtime.sendMessage({ type: "getThumbs" }).catch(() => ({}));
  render();
}

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); }
  catch { return "other"; }
}

function faviconFor(tab) {
  if (tab.favIconUrl && !tab.favIconUrl.startsWith("chrome://")) return tab.favIconUrl;
  // Fallback to Chrome's cached favicon service for the page.
  return `chrome-extension://${chrome.runtime.id}/_favicon/?pageUrl=${encodeURIComponent(tab.url || "")}&size=32`;
}

// duplicates = same normalized URL appears more than once
function dupeSet() {
  const seen = {}, dupes = new Set();
  for (const t of TABS) {
    const key = (t.url || "").split("#")[0];
    if (seen[key] != null) { dupes.add(t.id); dupes.add(seen[key]); }
    else seen[key] = t.id;
  }
  return dupes;
}

// ---------- grouping ----------
function clustersByWindow() {
  const byWin = new Map();
  for (const t of TABS) {
    if (!byWin.has(t.windowId)) byWin.set(t.windowId, []);
    byWin.get(t.windowId).push(t);
  }
  let i = 0;
  return [...byWin.entries()].map(([winId, tabs]) => ({
    id: winId, title: `Window ${++i}`, tabs, color: hue(winId), winId,
  }));
}

function clustersByDomain() {
  const byHost = new Map();
  for (const t of TABS) {
    const h = hostOf(t.url);
    if (!byHost.has(h)) byHost.set(h, []);
    byHost.get(h).push(t);
  }
  return [...byHost.entries()]
    .sort((a, b) => b[1].length - a[1].length)
    .map(([host, tabs]) => ({ id: host, title: host, tabs, color: hue(host) }));
}

function clustersByAI() {
  if (!AI_CACHE) return null;
  const byLabel = new Map();
  for (const t of TABS) {
    const label = AI_CACHE.clusters[t.id] || "Uncategorized";
    if (!byLabel.has(label)) byLabel.set(label, []);
    byLabel.get(label).push(t);
  }
  return [...byLabel.entries()]
    .sort((a, b) => b[1].length - a[1].length)
    .map(([label, tabs]) => ({ id: label, title: label, tabs, color: hue(label) }));
}

function hue(seed) {
  const s = String(seed);
  let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360;
  return `hsl(${h} 65% 60%)`;
}

// ---------- render ----------
function render() {
  const dupes = dupeSet();
  stats.textContent = `${TABS.length} tabs · ${new Set(TABS.map(t => t.windowId)).size} windows · ${dupes.size} duplicates`;

  let clusters;
  if (MODE === "window") clusters = clustersByWindow();
  else if (MODE === "domain") clusters = clustersByDomain();
  else clusters = clustersByAI();

  aiNote.textContent = "";
  if (MODE === "ai" && !clusters) {
    deck.innerHTML = `<div class="empty">No AI grouping yet. Click <b>Smart (AI)</b> again after adding a key in ⚙ Options,<br>or it will run now if a key is set.</div>`;
    maybeRunAI();
    return;
  }

  deck.innerHTML = "";
  for (const c of clusters) {
    const el = document.createElement("section");
    el.className = "cluster";
    el.innerHTML = `
      <div class="cluster-head">
        <span class="dot" style="background:${c.color}"></span>
        <span class="title"></span>
        <span class="count">${c.tabs.length}</span>
        ${c.winId != null ? `<span class="focuswin" data-win="${c.winId}">focus →</span>` : ""}
      </div>
      <div class="cards"></div>`;
    el.querySelector(".title").textContent = c.title;
    const cardsEl = el.querySelector(".cards");
    for (const t of c.tabs) cardsEl.appendChild(cardEl(t, dupes.has(t.id)));
    deck.appendChild(el);
  }
}

function cardEl(tab, isDupe) {
  const el = document.createElement("div");
  el.className = "card" + (tab.active ? " active" : "") + (isDupe ? " dupe" : "");
  const thumb = THUMBS[tab.id];
  const fav = faviconFor(tab);
  el.innerHTML = `
    ${isDupe ? `<span class="badge">dup</span>` : ""}
    <button class="close" title="Close tab">×</button>
    <div class="thumb" ${thumb ? `style="background-image:url('${thumb}')"` : ""}>
      ${thumb ? "" : `<img class="fav" src="${fav}">`}
    </div>
    <div class="meta"><img src="${fav}"><span class="t"></span></div>`;
  el.querySelector(".t").textContent = tab.title || hostOf(tab.url);
  el.title = tab.title + "\n" + tab.url;

  el.addEventListener("click", async () => {
    await chrome.tabs.update(tab.id, { active: true });
    await chrome.windows.update(tab.windowId, { focused: true });
  });
  el.querySelector(".close").addEventListener("click", async (e) => {
    e.stopPropagation();
    await chrome.tabs.remove(tab.id);
    load();
  });
  return el;
}

// ---------- actions ----------
async function dedupe() {
  const seen = {}, toClose = [];
  for (const t of TABS) {
    const key = (t.url || "").split("#")[0];
    if (seen[key]) toClose.push(t.id); else seen[key] = true;
  }
  if (toClose.length) await chrome.tabs.remove(toClose);
  load();
}

// ---------- AI grouping ----------
async function maybeRunAI() {
  const { aiKey, aiModel, aiEndpoint } = await chrome.storage.local.get(["aiKey", "aiModel", "aiEndpoint"]);
  if (!aiKey) {
    aiNote.innerHTML = `⚙ Add an API key in Options to enable Smart grouping. Domain grouping works with no setup.`;
    return;
  }
  const sig = TABS.map(t => t.id).sort().join(",");
  if (AI_CACHE && AI_CACHE.signature === sig) { render(); return; }

  aiNote.textContent = "Grouping with AI…";
  const items = TABS.map(t => ({ id: t.id, title: t.title, host: hostOf(t.url) }));
  try {
    const clusters = await callLLM(aiKey, aiModel, aiEndpoint, items);
    AI_CACHE = { signature: sig, clusters };
    render();
  } catch (e) {
    aiNote.textContent = "AI grouping failed: " + e.message + " — falling back to domain view.";
    MODE = "domain"; render();
  }
}

// Anthropic Messages API by default; endpoint/model overridable in Options.
async function callLLM(key, model, endpoint, items) {
  const url = endpoint || "https://api.anthropic.com/v1/messages";
  const prompt =
    "Group these browser tabs into 3-8 short topic labels (2-4 words each, e.g. \"Work: Auth\", \"Shopping\", \"Docs\"). " +
    "Return ONLY compact JSON: {\"<tabId>\":\"<label>\", ...} covering every id.\n\n" +
    JSON.stringify(items);
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-api-key": key,
      "anthropic-version": "2023-06-01",
      "anthropic-dangerous-direct-browser-access": "true",
    },
    body: JSON.stringify({
      model: model || "claude-haiku-4-5-20251001",
      max_tokens: 1024,
      messages: [{ role: "user", content: prompt }],
    }),
  });
  if (!res.ok) throw new Error("HTTP " + res.status);
  const data = await res.json();
  const text = (data.content?.[0]?.text || "").match(/\{[\s\S]*\}/)?.[0] || "{}";
  const raw = JSON.parse(text);
  const out = {};
  for (const [k, v] of Object.entries(raw)) out[Number(k)] = String(v);
  return out;
}

// ---------- wiring ----------
document.getElementById("mode").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-mode]"); if (!b) return;
  [...e.currentTarget.children].forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  MODE = b.dataset.mode;
  render();
});
document.getElementById("dedupe").addEventListener("click", dedupe);
document.getElementById("refresh").addEventListener("click", load);
document.getElementById("opts").addEventListener("click", () => chrome.runtime.openOptionsPage());
document.querySelector("#deck").addEventListener("click", (e) => {
  const f = e.target.closest(".focuswin"); if (!f) return;
  e.stopPropagation();
  chrome.windows.update(Number(f.dataset.win), { focused: true });
});

// live refresh as tabs change
for (const ev of ["onCreated", "onRemoved", "onUpdated", "onMoved", "onActivated"]) {
  chrome.tabs[ev].addListener(() => load());
}

load();
