// The last run as a stage list per source: fetch, ladder, extract, validate, store.
// Names and counts only; the server sends no page content.
import { $, api, el, requireFile } from "./dom.js";
import { t } from "./i18n.js";
import { chip } from "./ui.js";

const TONE = { ok: "ok", failed: "fail", skipped: "none" };
const state = { trace: null };

function stage(item) {
  const box = el("li");
  const label = `${t(`trace.stage.${item.name}`)}: ${t(`trace.status.${item.status}`)}`;
  box.append(chip(TONE[item.status] || "none", label));
  const facts = [item.count ? String(item.count) : "", item.seconds ? `${item.seconds.toFixed(2)} s` : "", item.outcome || ""];
  box.append(el("span", ` ${facts.filter(Boolean).join(" · ")}`, "muted"));
  return box;
}

export function renderTrace() {
  const out = $("trace-list");
  if (!state.trace || !state.trace.sources.length) {
    out.replaceChildren(el("p", t("trace.none"), "muted"));
    return;
  }
  const parts = [];
  for (const source of state.trace.sources) {
    const hash = source.recipe_hash ? ` · ${t("trace.recipe", { hash: source.recipe_hash.slice(0, 8) })}` : "";
    parts.push(el("h3", `${source.host}${source.path}${hash}`));
    const list = el("ul", undefined, "trace-stages");
    list.append(...source.stages.map(stage));
    parts.push(list);
  }
  out.replaceChildren(...parts);
}

export async function loadTrace() {
  try {
    state.trace = (await api("/api/trace", { file: requireFile() })).trace;
  } catch {
    state.trace = null;
  }
  renderTrace();
}
