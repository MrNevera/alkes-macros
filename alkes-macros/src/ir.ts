// Alkes macro IR v1 — the executable tree the Python runner interprets.
// Not Blockly workspace JSON: an executable, versioned, whitelist shape.

export type Space = "client_dip"; // the only space in v1

export interface ParamDef {
  name: string;
  type: "number" | "string" | "bool" | "keys" | "point" | "color" | "duration_ms" | "image";
  default?: unknown;
}

// Target identity bound at run time. NEVER store a raw PID.
export interface Target {
  match: "process" | "title" | "hwnd";
  exe?: string;      // lowercased Win32 path, e.g. "C:\...\notepad.exe"
  title?: string;    // non-unique, re-bind hint only
  class?: string;    // window class
}

export interface StopCond {
  hotkey: string;            // e.g. "esc" — checked between every step
  on_target_lost: "abort" | "pause";
  max_steps: number;         // required: a backward jump without this hangs
}

export type Value = string | number | boolean | ParamRef;

export interface ParamRef {
  "$param": string;
}

export interface Op {
  op: string;
}
export interface LabelOp extends Op { id: string }
export interface JumpOp extends Op { id: string }
export interface WaitOp extends Op { ms: number }
export interface WaitUntilOp extends Op { when: Op; timeout_ms: number; poll_ms?: number }
export interface RepeatOp extends Op { count?: number; until?: Op; max?: number; body: Op[] }
export interface IfOp extends Op { when: Op; then: Op[]; else?: Op[] }
export interface ClickOp extends Op { template?: string; x?: number; y?: number; region?: [number, number, number, number]; threshold?: number; space?: Space; button?: "left" | "right" }
export interface DoubleClickOp extends Op { template?: string; x?: number; y?: number; region?: [number, number, number, number]; threshold?: number; space?: Space; button?: "left" | "right" }
export interface KeyOp extends Op { combo: string | ParamRef }
export interface TypeOp extends Op { text: string | ParamRef }
export interface PixelOp extends Op { template?: string; x?: number; y?: number; space?: Space; rgb: [number, number, number]; tol: number }
export interface ImageOp extends Op { template: string; region?: [number, number, number, number]; space?: Space; threshold: number }
export interface ActivateOp extends Op {}
export interface FailIfMissingOp extends Op {}

export type Block =
  | LabelOp | JumpOp | WaitOp | WaitUntilOp | RepeatOp | IfOp
  | ClickOp | DoubleClickOp | KeyOp | TypeOp | PixelOp | ImageOp
  | ActivateOp | FailIfMissingOp;

export interface Macro {
  version: 1;
  name: string;
  target: Target;
  params: ParamDef[];
  stop: StopCond;
  body: Block[];
}

// --- Block catalog (the 12 MVP blocks) ---------------------------------
// id -> { label (hr), group, needs_target, params }
export interface BlockDef {
  id: string;
  label: string;
  group: "input" | "flow" | "sense" | "app";
  needs_target: boolean;
  params?: string[];
  later?: boolean;
}

export const BLOCKS: BlockDef[] = [
  { id: "click", label: "Klik (Click)", group: "input", needs_target: true, params: ["template", "button"] },
  { id: "double_click", label: "Dvostruki klik (Double click)", group: "input", needs_target: true, params: ["template", "button"] },
  { id: "key", label: "Tipka (Key)", group: "input", needs_target: true, params: ["combo"] },
  { id: "type_text", label: "Upiši tekst (Type text)", group: "input", needs_target: true, params: ["text"] },
  { id: "wait", label: "Čekaj (Wait)", group: "flow", needs_target: false, params: ["ms"] },
  { id: "repeat", label: "Ponovi N puta (Repeat)", group: "flow", needs_target: false, params: ["count"] },
  { id: "stop", label: "Stani (Stop)", group: "flow", needs_target: false },
  { id: "window_foreground", label: "Je li prozor aktivan? (Is window active?)", group: "sense", needs_target: true },
  { id: "pixel", label: "Boja piksela (Pixel color)", group: "sense", needs_target: true, params: ["template", "rgb", "tol"] },
  { id: "image_on_screen", label: "Slika u prozoru (Image in window)", group: "sense", needs_target: true, params: ["template", "region", "threshold"] },
  { id: "activate_target", label: "Aktiviraj ciljni prozor (Activate target)", group: "app", needs_target: true },
  { id: "fail_if_target_missing", label: "Prekini ako cilja nema (Fail if target missing)", group: "app", needs_target: true },
];

export const BLOCK_MAP = new Map(BLOCKS.map(b => [b.id, b]));

// A sample 4-step macro (activate, type, wait, fail-if-missing) demonstrating the IR.
export const SAMPLE_MACRO: Macro = {
  version: 1,
  name: "demo",
  target: { match: "process", exe: "notepad.exe" },
  params: [],
  stop: { hotkey: "esc", on_target_lost: "abort", max_steps: 10000 },
  body: [
    { op: "activate_target" },
    { op: "type_text", text: "Alkes macro: " },
    { op: "wait", ms: 200 },
    { op: "fail_if_target_missing" },
  ],
};

// --- IR validation / round-trip ----------------------------------------
// Runner is a whitelist interpreter: unknown ops abort. Unknown ids abort.
const KNOWN_OPS = new Set(["label", "jump", "wait", "wait_until", "repeat", "if",
  "click", "double_click", "key", "type_text", "pixel", "image",
  "activate_target", "fail_if_target_missing", "window_foreground", "stop",
  "image_on_screen"]);

export function validate(m: Macro): string[] {
  const errs: string[] = [];
  if (m.version !== 1) errs.push(`unsupported version ${m.version}`);
  if (!m.stop || !m.stop.max_steps) errs.push("stop.max_steps required (jump loops hang without it)");
  if (!m.body || m.body.length === 0) errs.push("empty body");
  walk(m.body, errs, 0);
  return errs;
}

function walk(blocks: Op[], errs: string[], depth: number) {
  if (depth > 512) { errs.push("nesting too deep"); return; }
  for (const b of blocks as Block[]) {
    if (!KNOWN_OPS.has(b.op)) { errs.push(`unknown op "${b.op}" at depth ${depth}`); continue; }
    // coordinate space: v1 is client_dip only
    const sp = (b as { space?: Space }).space;
    if (sp && sp !== "client_dip") errs.push(`op ${b.op}: space "${sp}" rejected (v1 is client_dip only)`);
    if ((b as RepeatOp).until && !(b as RepeatOp).max) errs.push("repeat.until requires max");
    if ("then" in b) walk((b as IfOp).then, errs, depth + 1);
    if ("else" in b && (b as IfOp).else) walk((b as IfOp).else!, errs, depth + 1);
    if ("body" in b) walk((b as RepeatOp).body, errs, depth + 1);
    if ("when" in b && (b as Op & { when: Op }).when) walk([(b as Op & { when: Op }).when], errs, depth + 1);
  }
}
