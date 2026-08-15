# Tab Deck

A clean **visual dashboard of every tab across all your Chrome windows** — no text search. Look at the deck, click a card, jump straight to that tab.

## Features (v1)
- **Visual cards** — page thumbnail (captured as you browse) or a large favicon until then.
- **Three grouping modes**, toggle in the header:
  - **By Window** — one column per Chrome window.
  - **By Domain** — clustered by site. Instant, zero setup.
  - **Smart (AI)** — topic clusters with named labels (opt-in; needs a key in Options).
- **Click a card** → focuses that window + activates that tab.
- **Duplicate detection** — dupes flagged with a badge; **Close duplicates** button clears them.
- **Live** — the deck updates as tabs open/close/move.
- Reuses its own tab (never opens duplicates of itself).

## Install (one time, ~1 min)
1. Open `chrome://extensions`.
2. Toggle **Developer mode** on (top-right).
3. Click **Load unpacked** → select this folder:
   `/Users/umanawat/engos-generated-docs/tab-organizer`
4. Open the puzzle-piece menu in Chrome's toolbar → **pin** "Tab Deck" so its icon stays visible.

## Open it
- Click the pinned toolbar icon, **or**
- Press **⌘⇧E** (Cmd+Shift+E) anywhere in Chrome.
- Tip: right-click the deck's tab → **Pin** to keep it as a permanent left-most tab.

## Smart (AI) grouping — optional
1. Click **⚙** in the deck (or Extensions → Tab Deck → Options).
2. Paste an API key. Default is the Anthropic Messages API with `claude-haiku-4-5-20251001`.
   - The **Endpoint** field lets you point at an internal gateway instead of the public API.
   - Key is stored in `chrome.storage.local` and sent only to that endpoint.
3. Back on the deck, click **Smart (AI)**. Results are cached until your tab set changes.

Only titles + hostnames are sent to the model — never page contents.

## Known limits (by Chrome design, not bugs)
- **Thumbnails fill in over time** — Chrome can only screenshot the *active* tab of a window, so a tab gets a real thumbnail the first time you view it; before that it shows its favicon.
- **No macOS menu-bar presence** — an extension page can't live in the Mac menu bar. The pinned toolbar icon + ⌘⇧E are the "always one click away" options. A true menu-bar app is a later phase (extension → local server → menu-bar shell).
- `chrome://` and the Web Store pages can't be thumbnailed.

## Files
| File | Role |
|---|---|
| `manifest.json` | MV3 config: permissions, toolbar action, ⌘⇧E command, options page. |
| `background.js` | Service worker: opens/focuses the deck, captures & caches thumbnails. |
| `dashboard.html` / `dashboard.js` | The deck UI + grouping/dedupe/AI logic. |
| `options.html` | Optional AI key/model/endpoint settings. |
| `icons/icon128.png` | Toolbar icon. |

## Possible v2
- Save/restore sessions (stash a group of tabs, reopen later).
- Push AI clusters into native Chrome tab groups.
- Drag cards between clusters; sort within a cluster by recency.
- Menu-bar desktop shell for out-of-Chrome visibility.
