// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $ } from "../common";
import { applyToSelection } from "./edits";
import { SUMMARY } from "./inkload";
import { placePop } from "./panels";
import { DEFAULT_COLORS } from "./state";
import { color, setColor } from "./tools";

// ---------- swatches: the note's most used colours ----------
export function buildSwatches() {
  // counted on the server: most pages' strokes haven't arrived yet
  const seen = new Map<string, number>(Object.entries(SUMMARY.colors));
  const cols = [...new Set([...[...seen].sort((a, b) => b[1] - a[1]).map((c) => c[0]), ...DEFAULT_COLORS])].slice(0, 6);
  USED = [...seen]
    .sort((a, b) => b[1] - a[1])
    .map((c) => c[0])
    .slice(0, 16);
  const box = $("#swatches");
  box.replaceChildren();
  for (const c of cols) {
    const b = document.createElement("button");
    b.className = "sw" + (c === color ? " on" : "");
    b.style.background = c;
    b.title = c;
    b.onclick = () => {
      setColor(c);
      applyToSelection((s) => {
        s.color = c;
      });
    };
    box.appendChild(b);
  }
}

// ---------- color popover ----------
let USED: string[] = [];
const PEN_COLORS = [
  "#000000",
  "#3a3a3a",
  "#001176",
  "#1f5fd6",
  "#138416",
  "#0d7a6f",
  "#d41111",
  "#e3620e",
  "#8e24aa",
  "#6d4c41",
  "#c2185b",
  "#b8860b",
  "#00838f",
  "#5c6bc0",
  "#7cb342",
  "#9e9e9e",
];
const HL_COLORS = [
  "#fcf519",
  "#ffe066",
  "#ff9e61",
  "#ffb3c7",
  "#ffb3fc",
  "#c9a7ff",
  "#9ecbff",
  "#8ef0ff",
  "#9eff66",
  "#c8f7a0",
  "#ffd6a5",
  "#e0e0e0",
];
const hex2rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
function rgb2hsv([r, g, b]: number[]): [number, number, number] {
  const mx = Math.max(r, g, b),
    mn = Math.min(r, g, b),
    d = mx - mn;
  let h = 0;
  if (d) h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [(h * 60 + 360) % 360, mx ? d / mx : 0, mx];
}
function hsv2hex(h: number, s: number, v: number) {
  const f = (n: number) => {
    const k = (n + h / 60) % 6;
    return v - v * s * Math.max(0, Math.min(k, 4 - k, 1));
  };
  return (
    "#" +
    [f(5), f(3), f(1)]
      .map((x) =>
        Math.round(x * 255)
          .toString(16)
          .padStart(2, "0"),
      )
      .join("")
  );
}
let HSV: [number, number, number] = [220, 1, 0.5];
function pickColor(c: string, commit: boolean) {
  setColor(c);
  if (commit)
    applyToSelection((s) => {
      s.color = c;
    });
}
function cpSync() {
  const pop = $("#cpop");
  document.documentElement.style.setProperty("--cur", color);
  for (const b of pop.querySelectorAll<HTMLElement>(".cp-row button")) b.classList.toggle("on", b.dataset.c === color);
  if (document.activeElement !== $("#cp-hex")) $<HTMLInputElement>("#cp-hex").value = color;
  $("#cp-sv").style.setProperty("--h", String(HSV[0]));
  $("#cp-svdot").style.left = HSV[1] * 100 + "%";
  $("#cp-svdot").style.top = (1 - HSV[2]) * 100 + "%";
  $("#cp-huedot").style.left = (HSV[0] / 360) * 100 + "%";
}
function cpFill() {
  for (const [id, list] of [
    ["cp-pens", PEN_COLORS],
    ["cp-hls", HL_COLORS],
    ["cp-used", USED],
  ] as [string, string[]][]) {
    const row = $("#" + id);
    row.replaceChildren();
    for (const c of list) {
      const b = document.createElement("button");
      b.style.background = c;
      b.dataset.c = c;
      b.title = c;
      b.onclick = () => {
        HSV = rgb2hsv(hex2rgb(c));
        pickColor(c, true);
        cpSync();
      };
      row.appendChild(b);
    }
  }
}
function openColors() {
  const pop = $("#cpop");
  if (pop.classList.contains("open")) {
    pop.classList.remove("open");
    return;
  }
  HSV = rgb2hsv(hex2rgb(color));
  cpFill();
  cpSync();
  const r = $("#colorbtn").getBoundingClientRect();
  pop.classList.add("open");
  placePop(pop, r);
}
function cpDrag(el: HTMLElement, onMove: (x: number, y: number) => void) {
  el.onpointerdown = (e) => {
    el.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => {
      const r = el.getBoundingClientRect();
      onMove(
        Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)),
        Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height)),
      );
    };
    move(e);
    el.onpointermove = move;
    el.onpointerup = () => {
      el.onpointermove = null;
      pickColor(color, true);
    }; // one undo step per drag
  };
}
export function bindColorPicker() {
  cpDrag($("#cp-sv"), (x, y) => {
    HSV[1] = x;
    HSV[2] = 1 - y;
    setColor(hsv2hex(...HSV));
    cpSync();
  });
  cpDrag($("#cp-hue"), (x) => {
    HSV[0] = x * 360;
    setColor(hsv2hex(...HSV));
    cpSync();
  });
  $("#cp-hex").oninput = () => {
    let v = $<HTMLInputElement>("#cp-hex").value.trim().toLowerCase();
    if (!v.startsWith("#")) v = "#" + v;
    if (/^#[0-9a-f]{6}$/.test(v)) {
      HSV = rgb2hsv(hex2rgb(v));
      pickColor(v, false);
      cpSync();
    }
  };
  $("#cp-hex").onchange = () => pickColor(color, true);
  $("#colorbtn").onclick = (e) => {
    e.stopPropagation();
    openColors();
  };
  addEventListener("pointerdown", (e) => {
    if (!(e.target as Element).closest("#cpop, #colorbtn")) $("#cpop").classList.remove("open");
  });
}
