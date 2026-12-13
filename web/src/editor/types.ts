// Shapes of the editor's data: the ink JSON from the server, its page records and settings.
import type { RenderTask } from "pdfjs-dist";
import type { UnsavedPref } from "../common";

/** A point in page units: [x, y, pressure] on strokes, [x, y] on lasso loops and cleaned paths. */
export type Pt = number[];

export type Tool = "select" | "lasso" | "pen" | "highlighter" | "eraser";
export type PenTool = "pen" | "highlighter";

/** One stroke of `ink.json`. */
export interface Stroke {
  id: string;
  tool: string;
  color: string;
  alpha: number;
  width: number;
  pts: Pt[];
  /** Width factor per point (same length as `pts` when present): Samsung's fountain pen, or a stroke written
   * here like Concepts. */
  wf?: number[];
}

/** An image placed on a page: a PNG in the note's note.images/ folder and its box in page units. */
export interface PlacedImage {
  id: string;
  file: string;
  /** [x0, y0, x1, y1] */
  bbox: number[];
}

export interface InkPage {
  strokes: Stroke[];
  /** Drawn above the highlights and under the pen ink. */
  images?: PlacedImage[];
  /** Paper colour of a Samsung paper note. */
  paper?: string;
}

/** Text snap mode: off, straight single-line highlights, or smart (experimental). `true` is the old "lines". */
export type SnapMode = false | "lines" | "smart";

export interface Ink {
  page_w: number;
  pages: InkPage[];
  snap?: SnapMode | true;
  [key: string]: unknown;
}

/** `ink/outline`: the note without its strokes. Pages carry only their paper; strokes come from `ink/pages`. */
export interface InkOutline {
  meta: Meta;
  ink: Pick<Ink, "page_w" | "snap"> & { pages: Pick<InkPage, "paper">[] };
  /** How many strokes use each colour. */
  colors: Record<string, number>;
  /** Per page, the top edge of each stroke in page units. */
  tops: number[][];
}

export interface Meta {
  name: string;
  /** Page boxes in PDF points: [x0, y0, x1, y1]. */
  sizes: number[][];
  library?: boolean;
  /** The background PDF's URL, with a version so a rebuilt file gets a new one. */
  bg: string;
  /** The ink's version on the server; a save names it (If-Match) so it can't overwrite newer ink. */
  version?: string;
  [key: string]: unknown;
}

/** One rendered page and the DOM it lives in. */
export interface Page {
  div: HTMLDivElement;
  svg: SVGSVGElement;
  gHl: SVGGElement;
  gImg: SVGGElement;
  gPen: SVGGElement;
  gUi: SVGGElement;
  /** Height in page units. */
  h: number;
  i: number;
  /** Resolution of the background image now shown. */
  dpi: number;
  /** Width in PDF points. */
  wpt: number;
  /** Within the IntersectionObserver's margin of the view. */
  near: boolean;
  under: SVGSVGElement;
  /** The background canvas (see pdf.ts). */
  img: HTMLCanvasElement;
  gPaper: SVGGElement | null;
  /** Resolution of the background being drawn, and its render. */
  loading?: number;
  task?: RenderTask | null;
  /** The ink bitmap shown while pinching, its context and scale. */
  shot?: HTMLCanvasElement | null;
  shotC?: CanvasRenderingContext2D | null;
  shotK?: number;
  /** An ink bitmap being drawn in idle time. */
  build?: ShotBuild | null;
}

export interface ShotBuild {
  cv: HTMLCanvasElement;
  c: CanvasRenderingContext2D;
  k: number;
  /** Index of the next `gPen` child to draw. */
  i: number;
}

export interface Selection {
  page: number;
  ids: Set<string>;
}

/** An undo step: one page's strokes and images as JSON, or every page's (`pi` -1) for snap and unsnap.
 * A pen stroke just drawn is cheaper to record: `add` (undo takes it off the page again), and its inverse
 * `readd` (redo puts it back at index `at`). */
export type UndoEntry =
  | { pi: number; data: string }
  | { pi: number; add: Stroke }
  | { pi: number; readd: Stroke; at: number };

/** Transform of the live canvas for the stroke being drawn. */
export interface LiveStroke {
  m: DOMMatrix;
  inv: DOMMatrix;
  k: number;
  drawn: number;
  hl: boolean;
  /** draws the line from the curve to the pen (pens only, not in ?ink=classic) */
  ahead: boolean;
  /** with a pen: extrapolates the reports a few ms ahead */
  predict: ((p: { x: number; y: number }, t: number) => { x: number; y: number }) | null;
  /** where the line ahead ends, in client px */
  at: { x: number; y: number };
  settle: number;
}

interface DragBase {
  pi: number;
  // set on every kind right after it starts
  id?: number;
  pen?: boolean;
  touch?: boolean;
  cx?: number;
  cy?: number;
}
export interface EraseDrag extends DragBase {
  kind: "erase";
  /** strokes erased so far */
  n: number;
}
export interface MoveDrag extends DragBase {
  kind: "move";
  x: number;
  y: number;
  dx: number;
  dy: number;
}
export interface ResizeDrag extends DragBase {
  kind: "resize";
  im: PlacedImage;
  /** the dragged corner, 0 top left, clockwise */
  corner: number;
  /** the box before the drag */
  b0: number[];
}
export interface BoxDrag extends DragBase {
  kind: "box";
  x: number;
  y: number;
  shape: SVGRectElement;
  x2?: number;
  y2?: number;
}
export interface LassoDrag extends DragBase {
  kind: "lasso";
  x: number;
  y: number;
  cx0: number;
  cy0: number;
  far: boolean;
  add: boolean;
  pts: Pt[];
  shape: SVGPathElement;
}
export interface DrawDrag extends DragBase {
  kind: "draw";
  s: Stroke;
  live: LiveStroke;
  /** the last pen position before smoothing, where a Concepts stroke ends */
  raw?: Pt;
}
/** The pointer interaction in progress. */
export type Drag = EraseDrag | MoveDrag | ResizeDrag | BoxDrag | LassoDrag | DrawDrag;

export interface XY {
  x: number;
  y: number;
}

/** A navigating finger, in client px. */
export interface TouchPoint extends XY {
  pi: number;
}

export interface Gesture extends XY {
  sx: number;
  sy: number;
  t0: number;
  moved: boolean;
  pinch?: { d0: number; k0: number } | null;
  last?: XY;
  samples?: (XY & { t: number })[];
}

/** A page and the fractional position of a client point on it. */
export interface Anchor {
  pg: Page;
  fx: number;
  fy: number;
  cx: number;
  cy: number;
}

export interface Pinch {
  k: number;
  a: Anchor;
  ox: number;
  oy: number;
  t: number;
  pl: number;
  pr: number;
  tx?: number;
  ty?: number;
}

export type FitMode = "width" | "page" | "text";

export interface Chapter {
  title: string;
  level: number;
  page: number;
  y?: number | null;
  index: number;
  path: string;
  row?: HTMLDivElement;
}

export interface Fav {
  tool: PenTool;
  color: string;
  width: number;
  el?: HTMLButtonElement;
}

export type Edge = "top" | "bottom" | "left" | "right";

export interface Layout {
  bar: Edge;
  dock: Edge;
}

/** Per-user settings, stored on the server and shared by all notes. */
export interface Settings {
  favorites?: Fav[];
  layout?: Layout;
  markerHidesPaper?: boolean;
  writeLike?: "samsung" | "concepts"; // how pressure sets the width of new pen strokes (default samsung)
  unsaved?: UnsavedPref;
  keys?: "standard" | "home";
  clearSides?: boolean; // the page keeps clear of side panels and the chapters list (default on)
  clearEnds?: boolean; // the page keeps clear of top and bottom panels (default on)
  [key: string]: unknown;
}

export interface Textbox {
  x0: number;
  x1: number;
}
