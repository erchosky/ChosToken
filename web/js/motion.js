// Movimiento con datos: anillos, barras y gráfico. Solo se mueve lo que ha cambiado de valor, nunca las cifras.
import { state, css } from "./state.js";

const reduced = globalThis.matchMedia?.("(prefers-reduced-motion: reduce)");
export const canMove = () => Boolean(reduced) && !reduced.matches && !state.batterySaver && !document.hidden;
const duration = () => 1000 * parseFloat(css("--dur-slow")) || 250;

export function play(el, frames) {
  if (el && canMove()) el.animate(frames, { duration: duration(), easing: css("--ease") || "ease-out" });
}

// Las tarjetas se vuelven a crear enteras en cada lectura: se recuerda el nivel de cada cuota para partir de él.
const levels = new Map();
export function moveQuotas(root) {
  for (const el of root.querySelectorAll("[data-level-key]")) {
    const { levelKey, level, ring } = el.dataset;
    const before = levels.get(levelKey) ?? 0, now = Number(level);
    levels.set(levelKey, now);
    if (before === now) continue;
    play(el, ring ? { strokeDasharray: [before, now].map(v => `${ring * v / 100}px ${ring}px`) } : { width: [before + "%", now + "%"] });
  }
}

// Llama a `draw` con el avance (0 a 1) en cada fotograma. Devuelve cómo pararlo.
export function tween(draw) {
  if (!canMove()) { draw(1); return () => {}; }
  const total = duration();
  let start = null, frame = 0;
  const step = now => {
    start ??= now;
    const part = Math.min(1, (now - start) / total);
    draw(1 - (1 - part) ** 3);
    if (part < 1) frame = requestAnimationFrame(step);
  };
  frame = requestAnimationFrame(step);
  return () => cancelAnimationFrame(frame);
}
