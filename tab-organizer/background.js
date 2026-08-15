// Tab Deck — service worker.
// Responsibilities:
//   1. Open/focus the single dashboard tab (toolbar click + keyboard command).
//   2. Capture & cache a thumbnail of the active tab as the user browses.
//   3. Answer thumbnail requests from the dashboard.

const DECK_URL = chrome.runtime.getURL("dashboard.html");
const THUMB_PREFIX = "thumb:"; // storage.session key prefix, keyed by tabId

// ---- Open / focus the deck (reuse its own tab, never duplicate) ----
async function openDeck() {
  const existing = await chrome.tabs.query({ url: DECK_URL });
  if (existing.length) {
    const tab = existing[0];
    await chrome.tabs.update(tab.id, { active: true });
    await chrome.windows.update(tab.windowId, { focused: true });
  } else {
    await chrome.tabs.create({ url: DECK_URL });
  }
}

chrome.action.onClicked.addListener(openDeck);
chrome.commands.onCommand.addListener((cmd) => {
  if (cmd === "open-deck") openDeck();
});

// ---- Thumbnail capture ----
// captureVisibleTab only works for the active tab of a window, so we snapshot
// whenever a tab becomes active or finishes loading, and cache it in session storage.
async function captureActive(windowId, tabId) {
  try {
    const dataUrl = await chrome.tabs.captureVisibleTab(windowId, {
      format: "jpeg",
      quality: 55,
    });
    if (dataUrl) {
      await chrome.storage.session.set({ [THUMB_PREFIX + tabId]: dataUrl });
    }
  } catch (e) {
    // Fails for chrome:// pages, the store, or when the tab isn't capturable — ignore.
  }
}

chrome.tabs.onActivated.addListener(({ tabId, windowId }) => {
  // Small delay so the page has painted before we snapshot.
  setTimeout(() => captureActive(windowId, tabId), 400);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === "complete" && tab.active) {
    setTimeout(() => captureActive(tab.windowId, tabId), 400);
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  chrome.storage.session.remove(THUMB_PREFIX + tabId);
});

// ---- Message bridge for the dashboard ----
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === "getThumbs") {
    chrome.storage.session.get(null).then((all) => {
      const thumbs = {};
      for (const [k, v] of Object.entries(all)) {
        if (k.startsWith(THUMB_PREFIX)) thumbs[k.slice(THUMB_PREFIX.length)] = v;
      }
      sendResponse(thumbs);
    });
    return true; // async
  }
});
