// What happens to changes the user hasn't saved, by their setting (see UnsavedPref): autosave a moment after
// each edit, ask in our own dialog when they leave through the editor's links, or neither.
// Closing the tab, reloading or going back can only ever get the browser's own question; browsers allow no other.
import { $ } from "../common";
import { lastSaveFailed, save, saving } from "./edits";
import { saveRequest } from "./inkload";
import { drag, penLast } from "./input";
import { dirty } from "./state";
import { settingsLoaded, unsavedPref } from "./tools";

const AUTOSAVE_MS = 1500;
const RETRY_MS = 10000;
// While the pen hovers or writes, a pause is usually a breath between words, so the save waits for the pen
// to rest, up to PEN_WAIT_MAX_MS.
const PEN_REST_MS = 3000;
const PEN_WAIT_MAX_MS = 20000;
let waitingSince = 0;
// A request that outlives the page (keepalive) may carry at most 64 KB, shared by all such requests in flight.
const KEEPALIVE_MAX = 60000;

let timer = 0;
let leaving = false;

export function scheduleAutosave(ms = AUTOSAVE_MS) {
  if (settingsLoaded && unsavedPref() !== "autosave") return; // not loaded yet: autosave() decides
  clearTimeout(timer);
  timer = window.setTimeout(autosave, ms);
}

/** Saves until no edit is left unsaved: an edit made while a save is in flight needs one more. */
async function saveAll() {
  do {
    if (!(await save())) return false;
  } while (dirty);
  return true;
}

async function autosave() {
  const now = performance.now();
  waitingSince ||= now;
  const penBusy = now - penLast < PEN_REST_MS && now - waitingSince < PEN_WAIT_MAX_MS;
  if (!settingsLoaded || drag || penBusy) {
    // the user's choice isn't known yet; a move or resize is changing the ink until the pointer comes up; or
    // the pen is still at work
    scheduleAutosave(penBusy ? 500 : AUTOSAVE_MS);
    return;
  }
  waitingSince = 0;
  if (unsavedPref() !== "autosave" || !dirty) return; // the setting can arrive after the timer was set
  if (!(await saveAll())) scheduleAutosave(RETRY_MS);
}

/** Our dialog: resolves to "save", "discard" or "stay" (also for Escape). */
function ask(message: string): Promise<string> {
  const d = $<HTMLDialogElement>("#leavedlg");
  $("#leavemsg", d).textContent = message;
  d.returnValue = "";
  d.showModal();
  return new Promise((resolve) => {
    d.addEventListener("close", () => resolve(d.returnValue || "stay"), { once: true });
  });
}

/** Leaves the note for url, after saving or asking as the user's setting says. */
export async function leave(url: string) {
  const pref = unsavedPref();
  if (pref === "ask" && dirty) {
    const choice = await ask("This note has changes you haven't saved.");
    if (choice === "stay" || (choice === "save" && !(await saveAll()))) return;
  } else if (pref !== "discard") {
    clearTimeout(timer);
    if (!(await saveAll())) {
      // also waits for a save in flight, and saves edits made meanwhile
      const choice = await ask("Your latest changes couldn't be saved.");
      if (choice === "stay" || (choice === "save" && !(await saveAll()))) return;
    }
  }
  leaving = true;
  location.href = url;
}

/** A plain click on a link out of the note goes through leave(); a click that opens a new tab doesn't. */
export function guardLink(a: HTMLAnchorElement) {
  a.addEventListener("click", (e) => {
    if (e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    void leave(a.href);
  });
}

addEventListener("visibilitychange", () => {
  // switching away may be the last chance: a hidden tab can be discarded without any unload event
  if (document.visibilityState === "hidden" && dirty && unsavedPref() === "autosave" && !drag) {
    clearTimeout(timer);
    void saveAll();
  }
});

// back online: save what waited, instead of waiting for the next retry
addEventListener("online", () => {
  if (dirty && unsavedPref() === "autosave") scheduleAutosave(0);
});

addEventListener("beforeunload", (e) => {
  const pref = unsavedPref();
  if (leaving || pref === "discard" || !(dirty || saving)) return;
  if (pref === "autosave" && dirty && !saving && !lastSaveFailed && navigator.onLine) {
    // A small edit fits in a request that outlives the page. Nothing can confirm that it lands, so this is
    // only for a server that took the last save; after a failed save the browser asks. A big note can't be
    // sent now, so only the browser's question can keep it, for the second before the autosave would run.
    const request = saveRequest();
    if (new Blob([request.body]).size < KEEPALIVE_MAX) {
      void fetch("ink/pages", { ...request, keepalive: true });
      return;
    }
  }
  e.preventDefault();
  e.returnValue = "";
});
