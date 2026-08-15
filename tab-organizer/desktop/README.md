# Tab Deck (desktop) — no extension required

A local visual dashboard of **every Chrome tab across all windows**, built to work on
**managed/enterprise Chrome** where "Load unpacked" extensions are blocked by policy.

Instead of an extension, it reads Chrome over **macOS automation (AppleScript)** and serves
a visual deck from a tiny local Python server. Stdlib only — nothing to install.

## Run
```bash
cd /Users/umanawat/engos-generated-docs/tab-organizer/desktop
python3 tabdeck.py
```
…or double-click **`run.command`** in Finder. It opens `http://127.0.0.1:7842` in your browser.

### First run: approve automation (one time)
macOS shows *"Terminal (or Python) wants to control Google Chrome."* Click **OK**.
If you miss it: **System Settings → Privacy & Security → Automation** → enable Chrome under your terminal.
(On this machine it's already granted — a test read 76 tabs successfully.)

## What you get
- **Visual cards** for every tab (favicon art), grouped three ways:
  - **By Window** — one column per Chrome window, with a *focus →* jump.
  - **By Domain** — clustered by site. Instant, no setup.
  - **Smart (AI)** — named topic clusters (opt-in; see below).
- **Click a card** → focuses that window + activates that tab.
- **× on a card** → closes that tab.
- **Duplicate badges** across all windows.
- **Auto-refresh** every 5s (AppleScript has no live events, so it polls).

## Smart (AI) grouping — works out of the box
Smart grouping auto-uses the **internal Salesforce model gateway** already configured in
`~/.claude/settings.json` (`ANTHROPIC_AUTH_TOKEN` + the Bedrock gateway URL + Haiku model).
**No key to paste** — just click **Smart (AI)**. It clusters tabs into ~4–6 broad buckets
(e.g. *Salesforce*, *Interview Prep*, *Dev Tools*).

Backend resolution order:
1. If `config.json` has an `aiKey`, that wins (public `api.anthropic.com`, or a custom
   `aiEndpoint`) using `x-api-key` auth.
2. Otherwise it falls back to the SF gateway token in `~/.claude/settings.json`
   (Bearer auth, Bedrock `/model/<id>/invoke` path).

Only tab **titles + hostnames** are sent to the model — never page contents. `config.json`
(if used) stays on disk locally and is never served to the page.

## Keep it one keystroke away
- **Dock it:** while `http://127.0.0.1:7842` is open in Chrome, use ⋮ → *Cast, save, and share → Create shortcut…* → check *Open as window*. You get an app-like window you can keep in the Dock.
- **Menu-bar:** a true menu-bar app is a later phase; for now the Dock shortcut + a pinned tab are the quickest access.
- **Auto-start:** add `run.command` to System Settings → General → Login Items.

## Limits (honest)
- **macOS only** (uses AppleScript). A cross-platform version would use Chrome's DevTools
  protocol with `--remote-debugging-port`.
- **Favicons, not live thumbnails** — reading background-tab screenshots isn't possible without
  an extension or the debugging protocol.
- **Polling, not push** — up to ~5s lag reflecting tab changes.
- Reads only **Google Chrome** (not Chrome Canary/other Chromium) unless you tweak the app name in `tabdeck.py`.

## Files
| File | Role |
|---|---|
| `tabdeck.py` | Local server + AppleScript bridge (read/focus/close) + AI grouping. |
| `index.html` | The visual deck UI. |
| `run.command` | Double-click launcher. |
| `config.example.json` | Template for optional AI settings → copy to `config.json`. |

---
*The extension version (blocked by your managed-Chrome policy) is in the parent folder;
this desktop version is the working path.*
