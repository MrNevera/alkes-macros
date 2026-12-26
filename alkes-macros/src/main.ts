import { invoke } from "@tauri-apps/api/core";
import { BLOCKS, BLOCK_MAP, validate, type Macro } from "./ir";

const groupNames: Record<string, string> = {
  input: "Ulaz (Input)",
  flow: "Tok (Flow)",
  sense: "Osjet (Sense)",
  app: "Aplikacija (App)",
};

let selectedTarget: { pid: number; title: string; exe: string; class: string } | null = null;
type Step = { id: string; params: Record<string, string>; body?: Step[]; then?: Step[]; else?: Step[] };
let steps: Step[] = [];

interface WinInfo {
  hwnd: number; pid: number; title: string; exe: string; class: string; visible: boolean;
}

async function listWindows() {
  return (await invoke("list_windows")) as WinInfo[];
}

function renderPalette() {
  const el = document.getElementById("palette")!;
  el.textContent = "";
  const groups = new Map<string, typeof BLOCKS>();
  for (const b of BLOCKS) groups.set(b.group, [...(groups.get(b.group) ?? []), b]);
  for (const [gname, items] of groups) {
    const g = document.createElement("div");
    g.className = "palette-group";
    g.innerHTML = `<div class="group-title">${escapeHtml(groupNames[gname] ?? gname)}</div>`;
    for (const b of items) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "block-chip";
      chip.textContent = b.label;
      chip.addEventListener("click", () => toggleBlock(b.id));
      g.appendChild(chip);
    }
    el.appendChild(g);
  }
}

function toggleBlock(id: string) {
  const s: Step = { id, params: {} };
  if (id === "repeat") s.body = [];
  if (id === "if") { s.then = []; s.else = []; }
  steps.push(s);
  renderSequence();
}

function renderSequence() {
  const el = document.getElementById("sequence")!;
  el.textContent = "";
  el.append(...renderSteps(steps, steps));
}

function renderSteps(list: Step[], root: Step[]): HTMLElement[] {
  return list.map((s, i) => {
    const b = BLOCK_MAP.get(s.id);
    const li = document.createElement("li");
    const head = document.createElement("div");
    head.className = "step-head";
    const label = document.createElement("span");
    label.textContent = b ? b.label : s.id;
    const up = document.createElement("button");
    up.type = "button";
    up.textContent = "↑";
    up.disabled = i === 0;
    up.addEventListener("click", () => moveIn(list, i, -1));
    const down = document.createElement("button");
    down.type = "button";
    down.textContent = "↓";
    down.disabled = i === list.length - 1;
    down.addEventListener("click", () => moveIn(list, i, 1));
    const del = document.createElement("button");
    del.type = "button";
    del.textContent = "×";
    del.addEventListener("click", () => {
      list.splice(i, 1);
      renderSequence();
    });
    head.append(label, up, down, del);
    li.appendChild(head);
    for (const p of b?.params ?? []) {
      const row = document.createElement("label");
      row.className = "param-row";
      row.textContent = p === "template" ? "Screenshot: " : `${p}: `;
      const input = document.createElement("input");
      if (p === "template") {
        // ponytail: stores basename only; runner loads runner/assets/<name>. Copy bytes when a save command exists.
        input.type = "file";
        input.accept = ".bmp,image/bmp";
        const picked = document.createElement("span");
        picked.textContent = s.params[p] ? ` ${s.params[p]}` : "";
        input.addEventListener("change", () => {
          const file = input.files?.[0];
          if (file) s.params[p] = file.name;
          else delete s.params[p];
          picked.textContent = file ? ` ${file.name}` : "";
        });
        row.append(input, picked);
      } else {
        input.value = s.params[p] ?? "";
        input.addEventListener("input", () => { s.params[p] = input.value; });
        row.appendChild(input);
      }
      li.appendChild(row);
    }
    for (const slot of ["body", "then", "else"] as const) {
      if (!s[slot]) continue;
      const nest = document.createElement("div");
      nest.className = "nest";
      const cap = document.createElement("div");
      cap.className = "group-title";
      cap.textContent = slot;
      const add = document.createElement("button");
      add.type = "button";
      add.textContent = "+";
      add.addEventListener("click", () => addNested(s[slot]!));
      const ol = document.createElement("ol");
      ol.className = "sequence";
      ol.append(...renderSteps(s[slot]!, root));
      nest.append(cap, add, ol);
      li.appendChild(nest);
    }
    return li;
  });
}

function addNested(list: Step[]) {
  const id = prompt("op id (wait, click, key, …)");
  if (!id || !BLOCK_MAP.has(id)) return;
  const s: Step = { id, params: {} };
  if (id === "repeat") s.body = [];
  if (id === "if") { s.then = []; s.else = []; }
  list.push(s);
  renderSequence();
}

function moveIn(list: Step[], i: number, dir: number) {
  const j = i + dir;
  [list[i], list[j]] = [list[j], list[i]];
  renderSequence();
}

function renderTarget() {
  const el = document.getElementById("target-list")!;
  el.textContent = "";
  listWindows().then((wins) => {
    for (const w of wins) {
      const li = document.createElement("li");
      li.innerHTML =
        `<span class="win-title">${escapeHtml(w.title || w.exe)}</span>
         <span class="win-exe">${escapeHtml(w.exe)}</span>`;
      li.addEventListener("click", () => {
        selectedTarget = { pid: w.pid, title: w.title, exe: w.exe, class: w.class };
        document.getElementById("target-picked")!.textContent =
          selectedTarget ? selectedTarget.title || selectedTarget.exe : "—";
      });
      el.appendChild(li);
    }
  });
}

function opToStep(s: Record<string, unknown>): Step {
  const params: Record<string, string> = {};
  for (const [k, v] of Object.entries(s)) {
    if (k === "op" || k === "body" || k === "then" || k === "else" || k === "when") continue;
    params[k] = typeof v === "string" ? v : JSON.stringify(v);
  }
  const step: Step = { id: String(s.op), params };
  if (Array.isArray(s.body)) step.body = (s.body as Record<string, unknown>[]).map(opToStep);
  if (Array.isArray(s.then)) step.then = (s.then as Record<string, unknown>[]).map(opToStep);
  if (Array.isArray(s.else)) step.else = (s.else as Record<string, unknown>[]).map(opToStep);
  return step;
}

function escapeHtml(s: string) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function stepToOp(s: Step): Record<string, unknown> {
  const step: Record<string, unknown> = { op: s.id };
  for (const [k, v] of Object.entries(s.params)) {
    const n = Number(v);
    step[k] = Number.isNaN(n) ? v : n;
  }
  if (s.id === "pixel" && step.x === undefined && step.template === undefined) {
    step.x = 0; step.y = 0; step.space = "client_dip";
  }
  if (s.id === "pixel" && step.rgb === undefined) { step.rgb = [0, 0, 0]; step.tol = 0; }
  if (s.id === "key" && step.combo === undefined) step.combo = "";
  if (s.id === "type_text" && step.text === undefined) step.text = "";
  if (s.id === "wait" && step.ms === undefined) step.ms = 0;
  if ((s.id === "image" || s.id === "image_on_screen") && step.space === undefined) step.space = "client_dip";
  if (s.body) step.body = s.body.map(stepToOp);
  if (s.then) step.then = s.then.map(stepToOp);
  if (s.else && s.else.length) step.else = s.else.map(stepToOp);
  if (s.id === "if" && step.when === undefined) step.when = { op: "window_foreground" };
  return step;
}

function buildMacro(): Macro {
  const body = steps.map(stepToOp) as unknown as Macro["body"];
  return {
    version: 1,
    name: "alkes-macro",
    target: {
      match: "process",
      exe: selectedTarget?.exe,
      title: selectedTarget?.title,
      class: selectedTarget?.class,
    },
    params: [],
    stop: { hotkey: "esc", on_target_lost: "abort", max_steps: 10000 },
    body,
  };
}

function saveMacro() {
  const blob = new Blob([JSON.stringify(buildMacro(), null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${buildMacro().name}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
}

async function loadMacro() {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".json";
  input.addEventListener("change", () => {
    const f = input.files?.[0];
    if (!f) return;
    const r = new FileReader();
    r.onload = () => {
      try {
        const m = JSON.parse(String(r.result));
        if (!Array.isArray(m.body)) throw new Error("ne valjan makro (no body)");
        selectedTarget = m.target?.exe
          ? { pid: -1, title: m.target.title ?? "", exe: m.target.exe, class: m.target.class ?? "" }
          : selectedTarget;
        steps = m.body.map(opToStep);
        renderSequence();
      } catch (e) {
        document.getElementById("status")!.textContent = `Učitavanje: ${e}`;
      }
    };
    r.readAsText(f);
  });
  input.click();
}

function runMacro() {
  const status = document.getElementById("status")!;
  if (!selectedTarget) {
    status.textContent = "Prvo odaberi ciljni prozor (pick a target window).";
    return;
  }
  if (steps.length === 0) {
    status.textContent = "Dodaj barem jedan blok (add at least one block).";
    return;
  }
  const macro = buildMacro();
  const errs = validate(macro);
  if (errs.length) {
    status.textContent = errs.join("; ");
    return;
  }
  const payload = { target: { pid: selectedTarget.pid, exe: selectedTarget.exe }, macro };
  status.textContent = "Pustim makro… (running)";
  invoke("run_macro", { payload })
    .then((res: unknown) => {
      const out = String(res);
      status.textContent = out.startsWith("STOP:") ? `Zavrseno: ${out}` : `Gotovo: ${out}`;
    })
    .catch((e: unknown) => {
      status.textContent = `Greška: ${String(e)}`;
    });
}

window.addEventListener("DOMContentLoaded", () => {
  renderPalette();
  renderSequence();
  renderTarget();
  document.getElementById("run-btn")!.addEventListener("click", runMacro);
  document.getElementById("save-btn")!.addEventListener("click", saveMacro);
  document.getElementById("load-btn")!.addEventListener("click", loadMacro);
});
