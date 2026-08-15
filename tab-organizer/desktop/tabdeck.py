#!/usr/bin/env python3
"""
Tab Deck (desktop) — a local visual dashboard of every Chrome tab across all
windows, with NO browser extension required.

How it works:
  - Reads tabs via AppleScript (`osascript`) — works on managed Chrome, since it
    uses macOS automation, not an extension. First run triggers a one-time
    "allow automation" prompt you approve.
  - Serves a visual deck at http://127.0.0.1:7842
  - Click a card -> focuses that window + tab. Close button -> closes the tab.
  - Optional AI grouping runs server-side (key read from config.json, never
    exposed to the page).

Stdlib only. Run:  python3 tabdeck.py   (or ./run.command)
"""

import hashlib
import json
import os
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 7842
CONFIG_PATH = os.path.join(HERE, "config.json")
THUMB_DIR = os.path.join(HERE, ".thumbs")
os.makedirs(THUMB_DIR, exist_ok=True)
# Unique per server launch — the deck watches this and self-reloads when it changes,
# so running Tab Deck as a standalone app picks up new builds without a manual reload.
SERVER_START = str(int(time.time()))


# ----------------------------- AppleScript bridge -----------------------------
def _osa(script):
    """Run an AppleScript and return stdout (raises on error)."""
    p = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True, text=True,
    )
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "osascript failed")
    return p.stdout.strip()


# Delimiters unlikely to appear in titles/URLs.
UNIT = "\x1f"   # between fields
REC = "\x1e"    # between tabs

def list_tabs():
    """Return [{windowId, windowIndex, tabIndex, active, title, url}]."""
    script = f'''
    set out to ""
    tell application "Google Chrome"
      set winIndex to 0
      repeat with w in windows
        set winIndex to winIndex + 1
        set wid to id of w
        set activeIdx to active tab index of w
        set tabIndex to 0
        repeat with t in tabs of w
          set tabIndex to tabIndex + 1
          set isActive to (tabIndex = activeIdx)
          set out to out & wid & "{UNIT}" & winIndex & "{UNIT}" & tabIndex & "{UNIT}" & isActive & "{UNIT}" & (title of t) & "{UNIT}" & (URL of t) & "{REC}"
        end repeat
      end repeat
    end tell
    return out
    '''
    raw = _osa(script)
    tabs = []
    for rec in raw.split(REC):
        if not rec.strip():
            continue
        parts = rec.split(UNIT)
        if len(parts) < 6:
            continue
        wid, widx, tidx, active, title, url = parts[:6]
        tabs.append({
            "windowId": int(wid),
            "windowIndex": int(widx),
            "tabIndex": int(tidx),
            "active": active.strip().lower() == "true",
            "title": title,
            "url": url,
            "hasThumb": os.path.exists(_thumb_path(url)),
        })
    return tabs


def focus_tab(window_id, tab_index):
    _osa(f'''
    tell application "Google Chrome"
      set theWin to first window whose id is {window_id}
      set active tab index of theWin to {tab_index}
      set index of theWin to 1
      activate
    end tell
    ''')


def close_tab(window_id, tab_index):
    _osa(f'''
    tell application "Google Chrome"
      close tab {tab_index} of (first window whose id is {window_id})
    end tell
    ''')


def open_url(url):
    """Open a URL in a new Chrome tab (make new tab is reliable, unlike move)."""
    safe = url.replace('"', "%22")
    _osa(f'''
    tell application "Google Chrome"
      if (count of windows) is 0 then make new window
      set w to front window
      make new tab at end of tabs of w with properties {{URL:"{safe}"}}
      set active tab index of w to (count of tabs of w)
      set index of w to 1
      activate
    end tell
    ''')


# --------------------------- Other app windows -------------------------------
# Beyond Chrome tabs, the deck can track windows of other apps (VS Code, Slack,
# JetBrains, iTerm...). macOS exposes these as WINDOWS, one card each — it can't
# see terminal panes *inside* a single VS Code window (that's one Electron
# window). Focus works by raising the app and that specific window.
#
# Which apps to track is read from config.json ("apps": ["Code", "Slack", ...]);
# defaults below cover the common dev set. The name must be the macOS *process*
# name (e.g. VS Code's process is "Code"). AXENABLED (Accessibility permission)
# is required — the deck degrades to "no app windows" if it's not granted.
DEFAULT_APPS = ["Code", "iTerm2", "Terminal", "Slack", "jetbrains_client"]
# Friendly display names for process names that aren't obvious.
APP_DISPLAY = {"Code": "VS Code", "jetbrains_client": "JetBrains", "iTerm2": "iTerm"}


def tracked_apps():
    cfg = load_config()
    apps = cfg.get("apps")
    return apps if isinstance(apps, list) and apps else DEFAULT_APPS


def list_app_windows():
    """Return pseudo-tabs for tracked apps: one per window, focusable by title."""
    apps = tracked_apps()
    # Build an AppleScript that walks each app process and emits title records.
    app_list = ", ".join('"%s"' % a.replace('"', "") for a in apps)
    script = f'''
    set out to ""
    tell application "System Events"
      repeat with pn in {{{app_list}}}
        try
          tell (first application process whose name is (contents of pn))
            set widx to 0
            repeat with w in windows
              set widx to widx + 1
              set wn to ""
              try
                set wn to name of w
              end try
              if wn is not "" then
                set out to out & (contents of pn) & "{UNIT}" & widx & "{UNIT}" & wn & "{REC}"
              end if
            end repeat
          end tell
        end try
      end repeat
    end tell
    return out
    '''
    try:
        raw = _osa(script)
    except Exception:
        return []
    wins = []
    for rec in raw.split(REC):
        if not rec.strip():
            continue
        parts = rec.split(UNIT)
        if len(parts) < 3:
            continue
        proc, widx, wname = parts[0], parts[1], parts[2]
        wins.append({
            "source": "app",
            "app": proc,
            "appDisplay": APP_DISPLAY.get(proc, proc),
            "winIndex": int(widx),
            "title": wname,
            "url": "",            # not a web page
            "windowId": None,
            "tabIndex": None,
            "active": False,
            "hasThumb": False,
        })
    return wins


def focus_app_window(app, win_index):
    """Raise an app and bring its Nth window to the front."""
    safe_app = app.replace('"', "")
    _osa(f'''
    tell application "System Events"
      set proc to first application process whose name is "{safe_app}"
      set frontmost of proc to true
      try
        perform action "AXRaise" of (window {win_index} of proc)
      end try
    end tell
    ''')


# ------------------------- Live thumbnails (frontmost) ------------------------
# We can't screenshot background tabs without an extension. But we CAN screenshot
# the frontmost Chrome window's page region — silently, without raising/focusing
# anything — while Utkarsh browses. Each active tab's URL gets a real thumbnail
# the first time it's on top; the deck shows it thereafter. Non-disruptive:
# only fires when Chrome is the active app and the front tab isn't the deck.
def _thumb_path(url):
    key = hashlib.sha1((url or "").split("#")[0].encode()).hexdigest()[:16]
    return os.path.join(THUMB_DIR, key + ".png")


def _front_chrome():
    """Return (is_chrome_front, url, x, y, w, h) for the frontmost window, or None."""
    try:
        out = _osa('''
        tell application "System Events"
          set frontApp to name of first application process whose frontmost is true
        end tell
        if frontApp is not "Google Chrome" then return "no"
        tell application "Google Chrome"
          if (count of windows) is 0 then return "no"
          set w to front window
          set u to URL of active tab of w
          set b to bounds of w
        end tell
        return u & "\x1f" & (item 1 of b) & "\x1f" & (item 2 of b) & "\x1f" & (item 3 of b) & "\x1f" & (item 4 of b)
        ''')
    except Exception:
        return None
    if not out or out == "no":
        return None
    parts = out.split(UNIT)
    if len(parts) < 5:
        return None
    url, x1, y1, x2, y2 = parts[0], int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4])
    return (url, x1, y1, x2 - x1, y2 - y1)


def _capture_loop():
    """Background: snapshot the frontmost Chrome page region, ~every 2.5s."""
    CHROME_CHROME = 130  # px of toolbar/tabstrip to crop off the top of the window
    while True:
        time.sleep(2.5)
        try:
            info = _front_chrome()
            if not info:
                continue
            url, x, y, w, h = info
            # Skip the deck itself and empty/blank pages.
            if not url or "127.0.0.1:%d" % PORT in url or url.startswith("chrome://"):
                continue
            out = _thumb_path(url)
            # Refresh at most every 20s per URL to avoid churn.
            if os.path.exists(out) and (time.time() - os.path.getmtime(out)) < 20:
                continue
            top = y + CHROME_CHROME
            region = f"{x},{top},{max(w,1)},{max(h - CHROME_CHROME, 1)}"
            # -x silent (no sound), -R region, -o no shadow. Captures without raising.
            subprocess.run(["screencapture", "-x", "-o", "-R", region, out],
                           capture_output=True, timeout=8)
            # Downscale to keep the deck light (best-effort; sips ships with macOS).
            subprocess.run(["sips", "--resampleWidth", "480", out],
                           capture_output=True, timeout=8)
        except Exception:
            continue


# ------------------------------- AI grouping ---------------------------------
def load_config():
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


# ---- Persistent per-org store (nicknames + test-org creds) -------------------
# Kept in a 0600 file on THIS Mac so it survives browser restarts / clearing site
# data / switching between localhost and 127.0.0.1. The browser keeps a mirror as
# an offline fallback but this file is the source of truth. Local-only server, so
# nothing leaves the machine; still test-org creds only (plaintext on disk).
STORE_PATH = os.path.join(HERE, "orgstore.json")


def load_store():
    try:
        with open(STORE_PATH) as f:
            d = json.load(f)
            return {"nicks": d.get("nicks", {}), "creds": d.get("creds", {})}
    except Exception:
        return {"nicks": {}, "creds": {}}


def save_store(store):
    nicks = store.get("nicks", {}) if isinstance(store, dict) else {}
    creds = store.get("creds", {}) if isinstance(store, dict) else {}
    data = json.dumps({"nicks": nicks, "creds": creds}, indent=2).encode()
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STORE_PATH)          # atomic; never a half-written file
    return {"nicks": nicks, "creds": creds}


CLAUDE_SETTINGS = os.path.expanduser("~/.claude/settings.json")


def _claude_settings():
    """Read the whole Claude Code settings.json (env + top-level keys)."""
    try:
        with open(CLAUDE_SETTINGS) as f:
            return json.load(f)
    except Exception:
        return {}


def _claude_env():
    """Read the Claude Code model-gateway env (token, URLs, model IDs)."""
    return _claude_settings().get("env", {})


def _api_key_helper_token(settings):
    """
    Mint a gateway token by running the configured `apiKeyHelper` command
    (e.g. devbar). Claude Code itself auths the gateway this way — there is no
    static token in settings.json anymore. Returns the token or None.
    """
    helper = settings.get("apiKeyHelper")
    if not helper:
        return None
    try:
        import shlex, subprocess
        out = subprocess.check_output(shlex.split(helper), timeout=20,
                                      stderr=subprocess.DEVNULL)
        tok = out.decode().strip()
        return tok or None
    except Exception:
        return None


def ai_settings():
    """
    Resolve which backend to use for Smart grouping.
    Priority:
      1. config.json aiKey (public Anthropic API or a custom endpoint), else
      2. the internal SF model gateway (Anthropic-native /v1/messages), authed
         by a token minted from `apiKeyHelper` — this is how Claude Code itself
         talks to the gateway, else
      3. the legacy Bedrock gateway (static ANTHROPIC_AUTH_TOKEN), for compat.
    Returns a dict describing the call, or None if nothing is available.
    """
    cfg = load_config()
    if cfg.get("aiKey"):
        return {
            "mode": "anthropic",
            "key": cfg["aiKey"],
            "model": cfg.get("aiModel", "claude-haiku-4-5-20251001"),
            "endpoint": cfg.get("aiEndpoint", "https://api.anthropic.com/v1/messages"),
            "ca": None,
        }

    settings = _claude_settings()
    env = settings.get("env", {})

    # (2) Current SF gateway: Anthropic-native endpoint + apiKeyHelper token.
    base = env.get("ANTHROPIC_BASE_URL")
    if base:
        tok = _api_key_helper_token(settings)
        if tok:
            ca = env.get("NODE_EXTRA_CA_CERTS")
            return {
                "mode": "anthropic",
                "key": tok,
                "model": env.get("ANTHROPIC_DEFAULT_HAIKU_MODEL",
                                 "claude-haiku-4-5-20251001"),
                "endpoint": base.rstrip("/") + "/v1/messages",
                "ca": ca if ca and os.path.exists(ca) else None,
            }

    # (3) Legacy Bedrock gateway with a static token.
    tok = env.get("ANTHROPIC_AUTH_TOKEN")
    bedrock = env.get("ANTHROPIC_BEDROCK_BASE_URL")
    model = env.get("ANTHROPIC_DEFAULT_HAIKU_MODEL")
    if tok and bedrock and model:
        return {"mode": "bedrock", "key": tok, "model": model,
                "endpoint": bedrock, "ca": None}
    return None


# ---- Deterministic host -> category (stable hosts never go to the AI) --------
# Keeps related tabs together every time (mail+calendar, all GitHub, all SF docs)
# and stops the model from splitting or conflating them. (host_suffix, label).
# Longest/most-specific suffixes should come first within a group.
HOST_CATEGORY = [
    # Google Workspace — mail & calendar ALWAYS land in one bucket.
    ("mail.google.com", "📬 Mail & Calendar"),
    ("calendar.google.com", "📬 Mail & Calendar"),
    ("meet.google.com", "📬 Mail & Calendar"),
    ("contacts.google.com", "📬 Mail & Calendar"),
    # Google Docs/Drive suite.
    ("docs.google.com", "📄 Docs & Drive"),
    ("drive.google.com", "📄 Docs & Drive"),
    ("sheets.google.com", "📄 Docs & Drive"),
    ("slides.google.com", "📄 Docs & Drive"),
    ("quip.com", "📄 Docs & Drive"),
    # Code hosting & reviews (incl. internal GitHub Enterprise).
    ("gitcore.soma.salesforce.com", "👀 Code & Reviews"),
    ("git.soma.salesforce.com", "👀 Code & Reviews"),
    ("github.com", "👀 Code & Reviews"),
    ("bitbucket.org", "👀 Code & Reviews"),
    # Salesforce docs / learning / architecture.
    ("developer.salesforce.com", "📚 SF Docs & Learn"),
    ("help.salesforce.com", "📚 SF Docs & Learn"),
    ("architect.salesforce.com", "📚 SF Docs & Learn"),
    ("trailhead.salesforce.com", "📚 SF Docs & Learn"),
    ("resources.docs.salesforce.com", "📚 SF Docs & Learn"),
    # Internal dev tools / observability / CI.
    ("splunk", "🛠 Dev Tools"),
    ("argus", "🛠 Dev Tools"),
    ("jenkins", "🛠 Dev Tools"),
    ("grafana", "🛠 Dev Tools"),
    ("stackoverflow.com", "🛠 Dev Tools"),
    ("developer.mozilla.org", "🛠 Dev Tools"),
    # Chat.
    ("app.slack.com", "💬 Chat"),
    ("slack.com", "💬 Chat"),
    ("teams.microsoft.com", "💬 Chat"),
    # Personal / media.
    ("youtube.com", "🍿 Personal"),
    ("netflix.com", "🍿 Personal"),
    ("amazon.", "🍿 Personal"),
    # Interview prep.
    ("leetcode.com", "🧠 Interview Prep"),
    ("hackerrank.com", "🧠 Interview Prep"),
    ("glassdoor.com", "🧠 Interview Prep"),
]

# Closed taxonomy the AI must choose from for anything not matched above. A FIXED
# set (not free-form) stops label drift ("SF Docs" vs "Salesforce Docs") and
# cross-run instability.
AI_TAXONOMY = [
    "📚 SF Docs & Learn", "👀 Code & Reviews", "🛠 Dev Tools",
    "📬 Mail & Calendar", "📄 Docs & Drive", "💬 Chat",
    "🧠 Interview Prep", "🍿 Personal",
]


def host_category(host):
    """Return a fixed category for a well-known host, else None."""
    h = (host or "").lower()
    for suf, label in HOST_CATEGORY:
        if suf in h:  # substring match handles 'splunk'/'argus' style infixes too
            return label
    return None


def ai_group(tabs):
    """
    Return {index_in_list: label}. Layered, stable strategy:
      1. Salesforce orgs + GUS -> deterministic (URL-encoded, exact).
      2. Well-known hosts (mail, calendar, github, SF docs...) -> deterministic
         host_category map. Related tabs ALWAYS group together, no AI variance.
      3. Only the true remainder goes to the AI, which must pick from a FIXED
         taxonomy (no invented labels) at temperature 0 (no run-to-run drift).
    """
    labels = {}
    leftover = []  # (original_index, tab)
    for i, t in enumerate(tabs):
        host = _host(t.get("url", ""))
        kind, val = sf_identity(host)
        if kind == "gus":
            labels[i] = "🎯 GUS Tracker"
        elif kind == "org":
            labels[i] = org_label(val)
        elif host_category(host):
            labels[i] = host_category(host)
        else:
            leftover.append((i, t))

    if not leftover:
        return labels  # everything matched deterministically — no AI call needed

    s = ai_settings()
    if not s:
        raise RuntimeError("no AI backend: add aiKey to config.json or a gateway token to ~/.claude/settings.json")

    items = [{"i": i, "title": t.get("title", ""), "host": _host(t.get("url", ""))}
             for i, t in leftover]
    tax = "\n".join("  - " + t for t in AI_TAXONOMY)
    prompt = (
        "You classify Utkarsh's leftover browser tabs. Utkarsh is a Salesforce "
        "engineer (team Auto-Avengers; GUS work items look like W-1234567).\n"
        "Assign EACH tab to EXACTLY ONE label from this FIXED list — do not invent "
        "new labels, do not change the wording/emoji:\n" + tax + "\n"
        "Guidance:\n"
        "- Anything Salesforce developer/help/architecture/release-notes -> \"📚 SF Docs & Learn\".\n"
        "- Pull requests, diffs, repos, code review -> \"👀 Code & Reviews\".\n"
        "- Dashboards, logs, CI, Q&A/dev references, internal eng tools -> \"🛠 Dev Tools\".\n"
        "- A tab referencing a W-####### work item -> \"🍿 Personal\" ONLY if nothing "
        "else fits; prefer \"🛠 Dev Tools\".\n"
        "- If genuinely unsure, use \"🍿 Personal\". Never output a label outside the list.\n"
        'Return ONLY compact JSON mapping id to label: {"<i>":"<label>", ...}\n\n'
        + json.dumps(items)
    )

    if s["mode"] == "bedrock":
        # Internal SF gateway: Bedrock invoke path + Bearer auth.
        from urllib.parse import quote
        url = f"{s['endpoint']}/model/{quote(s['model'], safe='')}/invoke"
        body = json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": 1024,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        headers = {"content-type": "application/json",
                   "Authorization": f"Bearer {s['key']}"}
    else:
        # Public Anthropic Messages API (or custom endpoint) + x-api-key.
        url = s["endpoint"]
        body = json.dumps({
            "model": s["model"],
            "max_tokens": 1024,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        headers = {"content-type": "application/json",
                   "x-api-key": s["key"],
                   "anthropic-version": "2023-06-01"}

    req = urllib.request.Request(url, data=body, headers=headers)
    # The SF gateway uses a custom CA bundle; honor it if present.
    ctx = None
    if s.get("ca"):
        import ssl
        ctx = ssl.create_default_context(cafile=s["ca"])
    with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
        data = json.load(r)
    text = data["content"][0]["text"]
    start, end = text.find("{"), text.rfind("}")
    raw = json.loads(text[start:end + 1])
    tax = set(AI_TAXONOMY)
    for k, v in raw.items():
        v = str(v)
        # Clamp any off-taxonomy label the model invents anyway to a safe default.
        labels[int(k)] = v if v in tax else "🍿 Personal"
    # Any leftover the model skipped entirely -> Personal, so every tab is labeled.
    for i, _ in leftover:
        labels.setdefault(i, "🍿 Personal")
    return labels


def _host(url):
    try:
        from urllib.parse import urlparse
        return (urlparse(url).hostname or "other").replace("www.", "")
    except Exception:
        return "other"


# ---- Salesforce-aware structural grouping (deterministic, no AI guesswork) ----
# The org identity is the LEFTMOST DNS label; it's stable across every Salesforce
# surface (app, setup, VF, sandbox) even when instance segments like
# ".test1.my.pc-rnd." sit in the middle. So we detect by ROOT domain, not by a
# fixed full-suffix list — that also catches setup domains like
# "orgfarm-x.test1.my.pc-rnd.salesforce-setup.com".
SF_ROOT_DOMAINS = (
    "salesforce.com", "force.com", "salesforce-setup.com",
    "visualforce.com", "cloudforce.com", "database.com",
)
# Leftmost labels that are apps/login pages, not a user's org.
_SF_RESERVED = {"login", "test", "help", "developer", "trailhead",
                "appexchange", "trailblazer", "success", "ideas", "www"}


# Internal Salesforce corp domains — GitHub Enterprise, wikis, dashboards, etc.
# These live under salesforce.com but are NOT customer/dev orgs, so exclude them
# from org detection and let the AI theme them (Dev Tools, etc.).
SF_INTERNAL_DOMAINS = (
    "soma.salesforce.com", "internal.salesforce.com", "sfdc.net",
)


def _is_sf_host(h):
    if any(h == d or h.endswith("." + d) for d in SF_INTERNAL_DOMAINS):
        return False
    return any(h == d or h.endswith("." + d) for d in SF_ROOT_DOMAINS)


def sf_identity(host):
    """
    Classify a Salesforce host by its leftmost DNS label.
      ('gus', 'GUS')        -> GUS (our tracker; a SF org but treated on its own)
      ('org', '<subdomain>')-> a specific org/instance
      (None, None)          -> not a recognized Salesforce org host
    """
    h = (host or "").lower()
    if not _is_sf_host(h):
        return (None, None)
    org = h.split(".")[0]
    if not org or org in _SF_RESERVED:
        return (None, None)
    if org == "gus":
        return ("gus", "GUS")
    return ("org", org)


def org_label(sub):
    """Funky cluster title for an org (sandboxes are base--sandboxname)."""
    if "--" in sub:
        base, sandbox = sub.split("--", 1)
        return f"🛸 Org · {base} ({sandbox})"
    return f"🛸 Org · {sub}"


# ------------------------------- HTTP server ---------------------------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        line = fmt % args
        # Log everything except the frequent tab-polling GET, so the log stays readable.
        if "/api/tabs" not in line:
            print("[req]", line)

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/index"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api/tabs":
            try:
                tabs = list_tabs()
                for t in tabs:
                    t["source"] = "chrome"
                tabs.extend(list_app_windows())  # other tracked app windows
                return self._send(200, json.dumps({"tabs": tabs}))
            except Exception as e:
                return self._send(500, json.dumps({"error": str(e)}))
        if self.path.startswith("/thumb"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            u = (q.get("u") or [""])[0]
            p = _thumb_path(u)
            if u and os.path.exists(p):
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "image/png")
            return self._send(404, json.dumps({"error": "no thumb"}))
        if self.path.startswith("/api/ping"):
            print("[ping]", self.path)
            return self._send(200, json.dumps({"ok": True}))
        if self.path == "/api/config":
            s = ai_settings()
            return self._send(200, json.dumps({
                "hasKey": bool(s),
                "backend": (s or {}).get("mode"),
            }))
        if self.path == "/api/version":
            # Bumps every server launch; the deck reloads itself when it changes.
            return self._send(200, json.dumps({"version": SERVER_START}))
        if self.path == "/api/store":
            # Durable per-org nicknames + creds (survives browser restarts).
            return self._send(200, json.dumps(load_store()))
        return self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or "{}")
        try:
            if self.path == "/api/focus":
                focus_tab(int(payload["windowId"]), int(payload["tabIndex"]))
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/close":
                close_tab(int(payload["windowId"]), int(payload["tabIndex"]))
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/focus-app":
                focus_app_window(str(payload["app"]), int(payload["winIndex"]))
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/open":
                open_url(str(payload["url"]))
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/ai":
                labels = ai_group(payload.get("tabs", []))
                return self._send(200, json.dumps({"labels": labels}))
            if self.path == "/api/store":
                # Full-replace save of the per-org store from the deck.
                saved = save_store(payload)
                return self._send(200, json.dumps(saved))
        except Exception as e:
            return self._send(500, json.dumps({"error": str(e)}))
        return self._send(404, json.dumps({"error": "not found"}))


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print(f"Tab Deck running at {url}  (Ctrl-C to stop)")
    # Live thumbnail capture of the frontmost Chrome page (non-disruptive).
    threading.Thread(target=_capture_loop, daemon=True).start()
    try:
        subprocess.Popen(["open", url])  # open in default browser
    except Exception:
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
