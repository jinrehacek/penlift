// Login, signup, email verification, password reset, the account page and settings. One page, routed by its path.
// Everything goes through django-allauth's JSON API for browsers; codes arrive by email and are typed in here,
// so an installed app never has to follow a link that opens in another browser. "Continue with Google" leaves
// for Google and comes back to /login, which finishes the login or says what went wrong.
import { $, clearCaches, csrf, formatBytes, logout, type Me, me, UNSAVED_DEFAULT, updateSettings } from "./common";
import { drop, keptIds, keptUsage } from "./offline";

const API = "/_allauth/browser/v1";

interface ApiError {
  message: string;
  code?: string;
  param?: string;
}
interface Flow {
  id: string;
  is_pending?: boolean;
}
interface ApiResponse {
  status: number;
  errors?: ApiError[];
  data?: {
    flows?: Flow[];
    user?: { email: string };
    account?: { is_open_for_signup?: boolean };
    socialaccount?: { providers?: { id: string }[] };
  };
  meta?: { is_authenticated?: boolean };
}

async function api(method: string, path: string, body?: object): Promise<ApiResponse> {
  const r = await fetch(API + path, {
    method,
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
    body: body ? JSON.stringify(body) : null,
  });
  if (r.status === 429) return { status: 429, errors: [{ message: "Too many attempts. Wait a few minutes." }] };
  try {
    return (await r.json()) as ApiResponse;
  } catch {
    return { status: r.status, errors: [{ message: "Something went wrong. Try again." }] };
  }
}

const pending = (r: ApiResponse, id: string): boolean => !!r.data?.flows?.some((f) => f.id === id && f.is_pending);
const loggedIn = (r: ApiResponse): boolean => r.status === 200 && !!r.meta?.is_authenticated;

// The server's login options; the login and signup pages both ask.
let config: Promise<ApiResponse> | undefined;
const getConfig = (): Promise<ApiResponse> => {
  config ??= api("GET", "/config");
  return config;
};
const hasGoogle = (c: ApiResponse): boolean => !!c.data?.socialaccount?.providers?.some((p) => p.id === "google");

// "Keep me logged in" has to survive the trip to Google and back.
const REMEMBER = "penlift.remember";
function stash(remember: boolean): void {
  try {
    sessionStorage.setItem(REMEMBER, remember ? "1" : "0");
  } catch {}
}
function unstash(): boolean {
  try {
    const value = sessionStorage.getItem(REMEMBER) === "1";
    sessionStorage.removeItem(REMEMBER);
    return value;
  } catch {
    return false;
  }
}

async function rememberLogin(remember: boolean): Promise<void> {
  await fetch("/api/account/remember", {
    method: "POST",
    headers: { "X-CSRFToken": csrf() },
    body: JSON.stringify({ remember }),
  });
}

const GOOGLE_ERRORS: Record<string, string> = {
  signup_closed: "This server isn't taking new accounts. Ask whoever runs it to open signups.",
  cancelled: "Google sign-in was cancelled.",
};

const G_LOGO = `<svg viewBox="0 0 48 48" width="18" height="18" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>`;

/** Adds "Continue with Google" above the page's form, when the server has it. Google comes back to /login. */
async function offerGoogle(remember?: HTMLInputElement): Promise<void> {
  if (!hasGoogle(await getConfig())) return;
  const form = $<HTMLFormElement>("#view form");
  const box = document.createElement("div");
  box.innerHTML = `<button class="google" type="button">${G_LOGO}<span>Continue with Google</span></button><div class="or"><span>or</span></div>`;
  form.before(box);
  $("button.google", box).onclick = () => {
    stash(remember?.checked ?? false);
    const back = new URLSearchParams({ next: next(), via: "google" });
    const post = document.createElement("form");
    post.method = "POST";
    post.action = `${API}/auth/provider/redirect`;
    const fields = {
      provider: "google",
      process: "login",
      callback_url: `/login?${back}`,
      csrfmiddlewaretoken: csrf(),
    };
    for (const [name, value] of Object.entries(fields)) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value;
      post.append(input);
    }
    document.body.append(post);
    post.submit();
  };
}

/** Back from Google: log in to where we were going, or say why it didn't work. Returns true when leaving. */
async function returnFromGoogle(): Promise<boolean> {
  const params = new URLSearchParams(location.search);
  if (params.get("via") !== "google") return false;
  const error = params.get("error");
  params.delete("via");
  params.delete("error");
  params.delete("error_process");
  history.replaceState(null, "", `/login${params.size ? `?${params}` : ""}`);
  const remember = unstash();
  if (!error && loggedIn(await api("GET", "/auth/session"))) {
    await rememberLogin(remember);
    location.href = next();
    return true;
  }
  message(GOOGLE_ERRORS[error ?? ""] ?? "Signing in with Google didn't work. Try again.");
  return false;
}

/** Where to go after logging in: the page that sent us here, if it is one of ours. */
function next(): string {
  // Resolve it the way the browser would (it drops tabs and newlines, so "/\t/evil.com" means "//evil.com")
  // and keep only the path of a same-origin URL.
  try {
    const u = new URL(new URLSearchParams(location.search).get("next") ?? "/", location.origin);
    return u.origin === location.origin ? u.pathname + u.search + u.hash : "/";
  } catch {
    return "/";
  }
}

function show(html: string): HTMLElement {
  const view = $("#view");
  view.innerHTML = html;
  return view;
}

function message(text: string, kind: "error" | "ok" = "error"): void {
  const m = $("#msg");
  m.className = `msg ${kind}`;
  m.textContent = text;
}

function errors(r: ApiResponse): void {
  message(r.errors?.map((e) => e.message).join(" ") || "Something went wrong. Try again.");
}

/** Wires a form: disables the button while the request runs, and shows errors the handler doesn't take. */
function onSubmit(handler: (data: FormData) => Promise<void>): void {
  const form = $<HTMLFormElement>("form");
  const button = $<HTMLButtonElement>("button.primary", form);
  form.onsubmit = async (e) => {
    e.preventDefault();
    message("");
    button.disabled = true;
    try {
      await handler(new FormData(form));
    } catch {
      message("No connection to the server. Try again.");
    } finally {
      button.disabled = false;
    }
  };
}

const field = (data: FormData, name: string): string => String(data.get(name) ?? "").trim();

function go(path: string): void {
  history.pushState(null, "", path);
  void route();
}

/** In-page links (data-go) switch views without a reload, keeping ?next=. */
function wireLinks(): void {
  for (const a of document.querySelectorAll<HTMLAnchorElement>("a[data-go]")) {
    a.onclick = (e) => {
      e.preventDefault();
      go(a.pathname + location.search);
    };
  }
}

async function login(): Promise<void> {
  document.title = "Log in · Penlift";
  show(`<h1>Log in</h1>
    <form>
      <label for="email">Email</label><input id="email" name="email" type="email" autocomplete="username" required autofocus>
      <label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required>
      <label class="check"><input type="checkbox" name="remember"> Keep me logged in on this device</label>
      <button class="primary">Log in</button>
      <p id="msg" class="msg"></p>
    </form>
    <div class="links"><a href="/reset" data-go>Forgot your password?</a><a href="/signup" data-go id="signup" hidden>Create an account</a></div>`);
  wireLinks();
  if (await returnFromGoogle()) return;
  void getConfig().then((c) => {
    if (c.data?.account?.is_open_for_signup) $("#signup").hidden = false;
  });
  void offerGoogle($<HTMLInputElement>("input[name=remember]"));
  onSubmit(async (data) => {
    const r = await api("POST", "/auth/login", { email: field(data, "email"), password: String(data.get("password")) });
    if (loggedIn(r) || r.status === 409) {
      await rememberLogin(data.get("remember") === "on");
      location.href = next();
    } else if (pending(r, "verify_email")) go(`/verify${location.search}`);
    else errors(r);
  });
}

async function signup(): Promise<void> {
  document.title = "Create an account · Penlift";
  show(`<h1>Create an account</h1>
    <p class="lead">We'll email you a code to confirm the address.</p>
    <form>
      <label for="email">Email</label><input id="email" name="email" type="email" autocomplete="email" required autofocus>
      <label for="password">Password</label><input id="password" name="password" type="password" autocomplete="new-password" minlength="10" required>
      <p class="small">At least 10 characters.</p>
      <button class="primary">Create account</button>
      <p id="msg" class="msg"></p>
    </form>
    <div class="links"><a href="/login" data-go>I have an account</a></div>`);
  wireLinks();
  void offerGoogle();
  onSubmit(async (data) => {
    const r = await api("POST", "/auth/signup", {
      email: field(data, "email"),
      password: String(data.get("password")),
    });
    if (r.status === 403) message("Signups are closed on this server.");
    else if (pending(r, "verify_email")) go("/verify");
    else if (loggedIn(r)) location.href = "/";
    else errors(r);
  });
}

async function verify(): Promise<void> {
  document.title = "Confirm your email · Penlift";
  const session = await api("GET", "/auth/session");
  if (!pending(session, "verify_email")) {
    show(`<h1>Confirm your email</h1>
      <p class="lead">There is no code waiting. Log in, and if your address still needs confirming, we'll send a new one.</p>
      <div class="links"><a href="/login" data-go>Log in</a></div>`);
    wireLinks();
    return;
  }
  show(`<h1>Confirm your email</h1>
    <p class="lead">We sent you a code. Type it here. It works for 15 minutes.</p>
    <form>
      <label for="code">Code</label><input id="code" name="code" class="code" type="text" autocomplete="one-time-code" required autofocus spellcheck="false">
      <button class="primary">Confirm</button>
      <p id="msg" class="msg"></p>
    </form>
    <div class="links"><button class="link" id="resend" type="button">Send a new code</button><a href="/login" data-go>Back to log in</a></div>`);
  wireLinks();
  $("#resend").onclick = async () => {
    const r = await api("POST", "/auth/email/verify/resend");
    if (r.status === 200) message("A new code is on its way.", "ok");
    else errors(r);
  };
  onSubmit(async (data) => {
    const r = await api("POST", "/auth/email/verify", { key: field(data, "code").toUpperCase() });
    if (loggedIn(r)) location.href = next();
    else if (r.status === 409) go("/login");
    else errors(r);
  });
}

async function reset(): Promise<void> {
  document.title = "Reset your password · Penlift";
  const session = await api("GET", "/auth/session");
  if (pending(session, "password_reset_by_code")) return resetWithCode();
  show(`<h1>Reset your password</h1>
    <p class="lead">We'll email you a code to set a new one.</p>
    <form>
      <label for="email">Email</label><input id="email" name="email" type="email" autocomplete="email" required autofocus>
      <button class="primary">Send code</button>
      <p id="msg" class="msg"></p>
    </form>
    <div class="links"><a href="/login" data-go>Back to log in</a></div>`);
  wireLinks();
  onSubmit(async (data) => {
    const r = await api("POST", "/auth/password/request", { email: field(data, "email") });
    if (pending(r, "password_reset_by_code") || r.status === 200) resetWithCode();
    else errors(r);
  });
}

function resetWithCode(): void {
  show(`<h1>Set a new password</h1>
    <p class="lead">If that address has an account, we sent it a code. It works for a few minutes.</p>
    <form>
      <label for="code">Code</label><input id="code" name="code" class="code" type="text" autocomplete="one-time-code" required autofocus spellcheck="false">
      <label for="password">New password</label><input id="password" name="password" type="password" autocomplete="new-password" minlength="10" required>
      <button class="primary">Set password</button>
      <p id="msg" class="msg"></p>
    </form>
    <div class="links"><a href="/login" data-go>Back to log in</a></div>`);
  wireLinks();
  onSubmit(async (data) => {
    const r = await api("POST", "/auth/password/reset", {
      key: field(data, "code").toUpperCase(),
      password: String(data.get("password")),
    });
    if (loggedIn(r)) location.href = "/";
    else if (r.status === 401) {
      history.pushState(null, "", "/login");
      await login();
      message("Password changed. Log in with the new one.", "ok");
    } else errors(r);
  });
}

const CLOSE =
  '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';

function preferences(section: string, signedIn: boolean) {
  const links = [["/settings", "Editor"], ...(signedIn ? [["/account", "Account"]] : []), ["/privacy", "Privacy"]];
  return `<div class="title"><h1>Settings</h1><a class="close" href="/" aria-label="Close settings" title="Close (Esc)">${CLOSE}</a></div>
    <nav aria-label="Settings">${links.map(([href, label]) => `<a href="${href}" data-go ${label === section ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav>`;
}

// One account lookup per page load: switching between the settings tabs shouldn't wait for it again.
let who: Promise<Me> | undefined;
const whoAmI = (): Promise<Me> => {
  who ??= me().catch((e) => {
    who = undefined;
    throw e;
  });
  return who;
};

async function privacy(): Promise<void> {
  document.title = "Privacy · Penlift";
  const info = await whoAmI();
  show(`${info.accounts && !info.user ? '<h1>Privacy</h1><a href="/login">Log in</a>' : preferences("Privacy", !!info.user)}
    <h2>Documents</h2>
    <p>This server stores your uploads, handwriting, images, folders and preferences. It processes documents to show pages and generate exports.</p>
    <p>${info.accounts ? "Deleting a note removes it from your library and deletes its stored files. Copies may remain in backups." : "Anyone with access to this library can open its notes. Deleted notes move to the server’s trash folder."}</p>
    ${
      info.accounts
        ? `<h2>Account</h2><p>Penlift stores your email address and a password hash. The server’s email provider delivers verification and reset codes.</p>
    <p>If you continue with Google, Google tells Penlift your email address and your Google account ID, and Penlift stores both. It asks Google for nothing else and never sees your Google password.</p>
    ${info.user ? '<a class="secondary" href="/api/account/archive" download>Download my data</a><p class="small">The ZIP includes your email, linked Google account, preferences, folder list, originals and ink. Keep it private.</p><p>Deleting your account on the <a href="/account" data-go>Account</a> page removes your notes, files, folders, settings and sign-in details at once. Copies may remain in backups.</p>' : ""}`
        : ""
    }
    <h2>This device</h2>
    <p>Penlift uses cookies for request verification and sign-in. Your browser stores the app interface and how you like the library shown: list or gallery, and the sort order.</p>
    <h2>Server records</h2>
    <p>Server logs may include IP addresses. Ask the server operator about hosting, log and backup retention.</p>`);
  wireLinks();
}

interface AgentToken {
  id: number;
  name: string;
  created: string;
  last_used: string | null;
}

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });

/** The account page's tokens: list, create (the key shows once) and revoke. */
async function wireTokens(): Promise<void> {
  const list = $("#tokens");
  const msg = $("#tokenmsg");
  const render = async () => {
    const r = await fetch("/api/account/tokens");
    if (!r.ok) return;
    list.replaceChildren();
    for (const t of (await r.json()) as AgentToken[]) {
      const row = document.createElement("div");
      row.className = "row";
      const label = document.createElement("span");
      label.innerHTML = "<b></b> <span class='small'></span>";
      $("b", label).textContent = t.name;
      $(".small", label).textContent =
        `made ${day(t.created)} · ${t.last_used ? `used ${day(t.last_used)}` : "never used"}`;
      const revoke = document.createElement("button");
      revoke.className = "link";
      revoke.type = "button";
      revoke.textContent = "Revoke";
      revoke.onclick = async () => {
        if (!confirm(`Revoke “${t.name}”? Agents using it lose access at once.`)) return;
        const done = await fetch(`/api/account/tokens/${t.id}/revoke`, {
          method: "POST",
          headers: { "X-CSRFToken": csrf() },
        });
        msg.textContent = done.ok ? "" : "Couldn't revoke it. Try again.";
        await render();
      };
      row.append(label, revoke);
      list.append(row);
    }
  };
  const form = $<HTMLFormElement>("#newtoken");
  form.onsubmit = async (e) => {
    e.preventDefault();
    msg.textContent = "";
    const r = await fetch("/api/account/tokens", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: JSON.stringify({ name: String(new FormData(form).get("name") ?? "") }),
    }).catch(() => null);
    const body = r ? ((await r.json().catch(() => ({}))) as { token?: string; error?: string }) : {};
    if (!r?.ok || !body.token) {
      msg.textContent = body.error ?? "Couldn't create a token. Try again.";
      return;
    }
    form.reset();
    const shown = $("#newkey");
    shown.hidden = false;
    $("code", shown).textContent = body.token;
    await render();
  };
  await render();
}

async function account(): Promise<void> {
  document.title = "Account · Penlift";
  const info = await whoAmI();
  if (!info.user) {
    location.href = "/login?next=/account";
    return;
  }
  const used = info.usage ?? 0;
  const quota = info.quota ?? 1;
  const hasPassword = info.user.password !== false;
  const google = info.user.providers?.includes("google")
    ? '<div class="row"><span class="small">Logs in with</span><b>Google</b></div>'
    : "";
  const view = show(`${preferences("Account", true)}
    <div class="row"><span class="small">Email</span><b id="email"></b></div>${google}
    <h2>Storage</h2>
    <div class="bar"><span></span></div>
    <div class="row small"><span id="used"></span><span id="quota"></span></div>
    <p class="small">Uploaded files and your ink count. Page images and exported PDFs don't.</p>
    <hr>
    ${
      hasPassword
        ? `<h2>Change password</h2>
    <form>
      <label for="current">Current password</label><input id="current" name="current" type="password" autocomplete="current-password" required>`
        : `<h2>Set a password</h2>
    <p class="small">You log in with Google. A password lets you log in with your email as well.</p>
    <form>`
    }
      <label for="password">New password</label><input id="password" name="password" type="password" autocomplete="new-password" minlength="10" required>
      <button class="primary">${hasPassword ? "Change password" : "Set password"}</button>
      <p id="msg" class="msg"></p>
    </form>
    <hr>
    <h2>Agent access</h2>
    <p class="small">A token lets an AI agent or a script read your notes: list them, see a page with its handwriting, read its printed text and search across notes. It can't change or delete anything. Paste it only into tools you trust.</p>
    <div id="tokens"></div>
    <form id="newtoken" class="tokenform">
      <input name="name" type="text" maxlength="80" placeholder="Name, e.g. Claude on my laptop" aria-label="Token name">
      <button class="secondary">Create token</button>
    </form>
    <div id="newkey" hidden><p class="small">Copy it now. It won't be shown again.</p><code></code></div>
    <p id="tokenmsg" class="msg error"></p>
    <hr>
    <div class="actions"><a href="/admin/" id="admin" hidden>Admin</a>
      <span style="flex:1"></span><button class="secondary" id="logout" type="button">Log out</button></div>
    <details id="leave"><summary>Delete account</summary>
    <p class="small">This deletes your notes, uploads, folders and settings from this server at once, and can't be undone. <a href="/api/account/archive" download>Download your data</a> first to keep a copy. Copies may stay in the server's backups for a while.</p>
    <form id="delete">
      ${
        hasPassword
          ? '<label for="confirm">Your password</label><input id="confirm" name="confirm" type="password" autocomplete="current-password" required>'
          : '<label for="confirm">Type your email address</label><input id="confirm" name="confirm" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" required>'
      }
      <button class="primary danger">Delete my account</button>
      <p id="leavemsg" class="msg error"></p>
    </form></details>`);
  wireLinks();
  void wireTokens();
  $("#email", view).textContent = info.user.email;
  $("#used", view).textContent = `${formatBytes(used)} used`;
  $("#quota", view).textContent = `of ${formatBytes(quota)}`;
  $<HTMLElement>(".bar span", view).style.width = `${Math.min(100, (100 * used) / quota)}%`;
  $(".bar", view).classList.toggle("full", used >= quota);
  $("#admin", view).hidden = !info.user.admin;
  $("#logout", view).onclick = () => void logout();
  wireDelete(hasPassword);
  onSubmit(async (data) => {
    const r = await api(
      "POST",
      "/account/password/change",
      hasPassword
        ? { current_password: String(data.get("current")), new_password: String(data.get("password")) }
        : { new_password: String(data.get("password")) },
    );
    if (r.status === 200 && hasPassword) {
      $<HTMLFormElement>("form").reset();
      message("Password changed.", "ok");
    } else if (r.status === 200) {
      who = undefined; // the page now shows "Change password"
      await account();
      message("Password set. You can log in with your email and this password too.", "ok");
    } else errors(r);
  });
}

/** The account page's last section. The server checks the password (or the typed email for Google-only
 * accounts), deletes everything and logs out; this page then clears its caches like a logout does. */
function wireDelete(hasPassword: boolean): void {
  const form = $<HTMLFormElement>("#delete");
  const button = $<HTMLButtonElement>("button", form);
  const msg = $("#leavemsg", form);
  form.onsubmit = async (e) => {
    e.preventDefault();
    msg.textContent = "";
    if (!confirm("Delete your account and all your notes? This can't be undone.")) return;
    const value = String(new FormData(form).get("confirm") ?? "");
    button.disabled = true;
    try {
      const r = await fetch("/api/account/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
        body: JSON.stringify(hasPassword ? { password: value } : { email: value }),
      });
      if (r.ok) {
        await clearCaches();
        location.href = "/login";
        return;
      }
      const body = (await r.json().catch(() => ({}))) as { error?: string };
      msg.textContent = body.error ?? "Something went wrong. Try again.";
    } catch {
      msg.textContent = "No connection to the server. Try again.";
    }
    button.disabled = false;
  };
}

async function settings(): Promise<void> {
  document.title = "Settings · Penlift";
  const [info, r] = await Promise.all([whoAmI(), fetch("/api/settings")]);
  if (!r.ok) {
    show(`<h1>Settings</h1><p class="msg error">Your settings couldn't be loaded. Reload to try again.</p>`);
    return;
  }
  const current = (await r.json()) as {
    unsaved?: string;
    markerHidesPaper?: boolean;
    writeLike?: string;
    scanDpi?: number;
    keys?: string;
    clearSides?: boolean;
    clearEnds?: boolean;
  };
  const view = show(`${preferences("Editor", !!info.user)}
    <p class="lead">These apply to all your notes${info.accounts ? ", on every device" : ""}.</p>
    <form>
      <h2>Unsaved changes in a note</h2>
      <label class="check"><input type="radio" name="unsaved" value="autosave"> Save automatically</label>
      <p class="small indent">A moment after each change. If you close a big note in that moment, the browser asks.</p>
      <label class="check"><input type="radio" name="unsaved" value="ask"> Ask when I leave the note</label>
      <p class="small indent">Penlift asks when you go back to the library. Closing the tab or reloading shows the browser's own question, because browsers allow no other.</p>
      <label class="check"><input type="radio" name="unsaved" value="discard"> Neither save nor ask</label>
      <p class="small indent">Changes you don't save with the Save button or Ctrl+S are lost.</p>
      <h2>Pen</h2>
      <label class="check"><input type="radio" name="writeLike" value="samsung"> Write like Samsung Notes</label>
      <p class="small indent">Pressure changes the width a lot: a light touch draws half as wide as a firm one.</p>
      <label class="check"><input type="radio" name="writeLike" value="concepts"> Write like Concepts</label>
      <p class="small indent">Pressure changes the width by at most 12% either way, so lines look even.</p>
      <p class="small indent">Applies to new strokes. Strokes already written, and strokes from Samsung Notes, keep their look.</p>
      <h2>Scanned PDFs</h2>
      <label class="check"><input type="radio" name="scanDpi" value="150"> Show a 150 DPI copy</label>
      <p class="small indent">Opens and turns pages fastest. Small print looks a little soft when you zoom in.</p>
      <label class="check"><input type="radio" name="scanDpi" value="200"> Show a 200 DPI copy</label>
      <p class="small indent">Sharper small print, for about one and a half times the download.</p>
      <label class="check"><input type="radio" name="scanDpi" value="0"> Show the original</label>
      <p class="small indent">Full resolution. Pages of a big scan can take seconds to appear.</p>
      <p class="small indent">Applies to notes made from scans. Penlift makes the copy the first time you open the note, so that first visit shows the original. Export and search always use the original.</p>
      <h2>Highlighter</h2>
      <label class="check"><input type="checkbox" name="markerHidesPaper"> Highlights cover the paper's dots and lines</label>
      <p class="small indent">Also in exported PDFs. Off: Samsung's look, the paper shows through.</p>
      <h2>Page and panels</h2>
      <label class="check"><input type="checkbox" name="clearSides"> Keep the page clear of side panels</label>
      <p class="small indent">Fit width and fit text fill the space between panels on the left and right. The chapters list pushes the page aside on windows at least 1000 px wide.</p>
      <label class="check"><input type="checkbox" name="clearEnds"> Keep the page clear of top and bottom panels</label>
      <p class="small indent">The page scrolls under a solid strip instead of showing through around the toolbar.</p>
      <h2>Keyboard</h2>
      <label class="check"><input type="radio" name="keys" value="standard"> Standard</label>
      <p class="small indent">Tools on their initials: V select, L lasso, P pen, H highlighter, E eraser. W, F and T fit width, page and text.</p>
      <label class="check"><input type="radio" name="keys" value="home"> Home row</label>
      <p class="small indent">Every key within reach of resting hands, and Shift does more of the same. Left hand: tools on Q W E R T, Z undo, X delete. Right hand: H J K L move like the arrow keys, − and = zoom, M fits. Press ? in a note for the full list.</p>
      <p id="msg" class="msg"></p>
    </form>
    <section id="kept" hidden><h2>On this device</h2>
      <div class="row"><span id="keptsize" class="small"></span><button class="secondary" id="dropall" type="button">Remove all</button></div>
      <p class="small">Notes you keep offline from a note's menu open here without a connection. Logging out removes them.</p>
    </section>`);
  wireLinks();
  void showKept();
  const form = $<HTMLFormElement>("form", view);
  const radio = form.querySelector<HTMLInputElement>(
    `input[name=unsaved][value="${current.unsaved ?? UNSAVED_DEFAULT}"]`,
  );
  if (radio) radio.checked = true;
  for (const name of ["markerHidesPaper", "clearSides", "clearEnds"] as const)
    $<HTMLInputElement>(`input[name=${name}]`, form).checked = current[name] !== false;
  $<HTMLInputElement>(
    `input[name=writeLike][value="${current.writeLike === "concepts" ? "concepts" : "samsung"}"]`,
    form,
  ).checked = true;
  const dpi = [150, 200, 0].includes(current.scanDpi ?? 150) ? (current.scanDpi ?? 150) : 150;
  $<HTMLInputElement>(`input[name=scanDpi][value="${dpi}"]`, form).checked = true;
  $<HTMLInputElement>(`input[name=keys][value="${current.keys === "home" ? "home" : "standard"}"]`, form).checked =
    true;
  form.onsubmit = (e) => e.preventDefault();
  form.onchange = async (e) => {
    const input = e.target as HTMLInputElement;
    const value =
      input.type === "checkbox" ? input.checked : input.name === "scanDpi" ? Number(input.value) : input.value;
    message("");
    if (await updateSettings({ [input.name]: value })) message("Saved.", "ok");
    else message("Couldn't save. Check your connection and try again.");
  };
}

/** The settings page's "On this device" section: how many notes are kept offline and their size. */
async function showKept(): Promise<void> {
  const { notes, bytes } = await keptUsage();
  const section = document.querySelector<HTMLElement>("#kept");
  if (!section || !notes) return;
  section.hidden = false;
  $("#keptsize", section).textContent = `${notes} note${notes === 1 ? "" : "s"} kept offline · ${formatBytes(bytes)}`;
  $("#dropall", section).onclick = async () => {
    for (const id of await keptIds()) await drop(id);
    section.hidden = true;
  };
}

async function route(): Promise<void> {
  const views: Record<string, () => Promise<void>> = {
    "/login": login,
    "/signup": signup,
    "/verify": verify,
    "/reset": reset,
    "/settings": settings,
    "/privacy": privacy,
  };
  const wide = ["/account", "/settings", "/privacy"].includes(location.pathname);
  $("main").classList.toggle("preferences", wide);
  $("#privacy-link").hidden = wide;
  const view = views[location.pathname] ?? account;
  // whoever lands on the login page is logged out: nothing cached from an earlier session should remain
  if (location.pathname === "/login") void clearCaches();
  await view();
}

addEventListener("popstate", () => void route());
// Esc leaves the settings pages, as it closes any other panel
addEventListener("keydown", (e) => {
  const target = e.target as HTMLElement;
  if (e.key === "Escape" && $("main").classList.contains("preferences") && !target.closest("input,textarea,select"))
    location.href = "/";
});
void route();
