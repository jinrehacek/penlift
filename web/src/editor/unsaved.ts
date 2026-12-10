// What happens to changes the user hasn't saved, by their setting (see UnsavedPref): autosave a moment after
// each edit, ask in our own dialog when they leave through the editor's links, or neither.
// Closing the tab, reloading or going back can only ever get the browser's own question; browsers allow no other.
import { $, csrf } from "../common";
import { save, saving } from "./edits";
import { drag } from "./input";
import { dirty, S } from "./state";
import { unsavedPref } from "./tools";

const AUTOSAVE_MS = 1500;
const RETRY_MS = 10000;
// A request that outlives the page (keepalive) may carry at most 64 KB, shared by all such requests in flight.
const KEEPALIVE_MAX = 60000;

let timer = 0;
let leaving = false;

export function scheduleAutosave(ms = AUTOSAVE_MS) {
  if (unsavedPref() !== "autosave") return;
  clearTimeout(timer);
  timer = window.setTimeout(autosave, ms);
}

async function autosave() {
  if (drag) {
    // a move or resize changes the ink until the pointer comes up; saving now would store half of it
    scheduleAutosave();
    return;
  }
  if (dirty && !(await save())) scheduleAutosave(RETRY_MS);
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
  if (pref !== "discard") {
    if (!dirty)
      await save(); // a save in flight: wait for it
    else if (pref === "autosave") {
      clearTimeout(timer);
      if (!(await save())) {
        const choice = await ask("Your latest changes couldn't be saved.");
        if (choice === "stay" || (choice === "save" && !(await save()))) return;
      }
    } else {
      const choice = await ask("This note has changes you haven't saved.");
      if (choice === "stay" || (choice === "save" && !(await save()))) return;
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
    void save();
  }
});

addEventListener("beforeunload", (e) => {
  const pref = unsavedPref();
  if (leaving || pref === "discard" || !(dirty || saving)) return;
  if (pref === "autosave" && dirty && !saving) {
    // A small note fits in a request that outlives the page. A big one can't be sent now, so only the
    // browser's question can keep it, and only for the second before the autosave would have run.
    const body = JSON.stringify(S.INK);
    if (body.length < KEEPALIVE_MAX) {
      void fetch("ink", { method: "POST", body, keepalive: true, headers: { "X-CSRFToken": csrf() } });
      return;
    }
  }
  e.preventDefault();
  e.returnValue = "";
});
