"""Offline CSS/JS assets for the Stage 8 report package."""

from __future__ import annotations

CSS = r"""
:root {
  --bg: #0f141a;
  --bg-soft: #141b22;
  --panel: #1a222b;
  --panel-2: #202a34;
  --line: #2b3744;
  --text: #dce5ef;
  --muted: #93a4b7;
  --faint: #6e7f91;
  --accent: #79b8e6;
  --accent-2: #9ccfa7;
  --warn: #e4b86d;
  --danger: #df8484;
  --sev1: #7fb3a8;
  --sev2: #88a9d6;
  --sev3: #e0b36b;
  --sev4: #e28f6f;
  --sev5: #df6f6f;
  --radius: 10px;
  --sans: "Segoe UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
  --serif: "Cambria", "Georgia", "Noto Serif CJK SC", "Songti SC", serif;
  --mono: "Cascadia Code", "Consolas", "SFMono-Regular", monospace;
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: var(--bg); color: var(--text); font-family: var(--sans); font-size: 15px; line-height: 1.55; }
button, input, select { font: inherit; }
button { cursor: pointer; }
code { font-family: var(--mono); font-size: .88em; color: #b9cbe0; }
a { color: #8fc8ef; text-decoration: none; }
a:hover { text-decoration: underline; }
.hidden { display: none !important; }
.topbar { position: sticky; top: 0; z-index: 20; display: flex; justify-content: space-between; gap: 18px; align-items: flex-start; padding: 16px 22px 12px; background: linear-gradient(180deg, #18212b, #11171e); border-bottom: 1px solid var(--line); }
.title h1 { margin: 0 0 2px; font-size: 22px; letter-spacing: .2px; }
.subtitle { margin: 0; color: var(--muted); font-size: 13px; }
.warning { margin: 7px 0 0; color: var(--warn); font-size: 12px; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; align-items: center; }
.btn { background: var(--panel-2); border: 1px solid var(--line); color: var(--text); border-radius: 8px; padding: 7px 11px; }
.btn:hover { background: #283645; border-color: #40546a; }
.btn.primary { background: #2d5f84; border-color: #3e7da8; }
.badge { display: inline-block; border-radius: 999px; padding: 2px 8px; font-size: 11px; border: 1px solid var(--line); color: var(--muted); white-space: nowrap; }
.badge.warn { color: #f0c982; border-color: #6b552f; background: #2b2418; }
.badge.ok { color: #a8d7b4; border-color: #3c6449; background: #1d2a21; }
.badge.err { color: #efb0b0; border-color: #6d3c3c; background: #2d1d1d; }
.tabs { display: flex; gap: 6px; flex-wrap: wrap; padding: 10px 22px 0; border-bottom: 1px solid var(--line); background: #11171e; }
.tab { background: transparent; color: var(--muted); border: 1px solid transparent; border-bottom: none; border-radius: 8px 8px 0 0; padding: 8px 13px; }
.tab.active { background: var(--panel); color: var(--text); border-color: var(--line); }
.tab-note { margin-left: auto; align-self: center; color: var(--faint); font-size: 11px; padding: 0 4px 8px 0; }
.tab-panel { display: none; padding: 18px 22px 40px; }
.tab-panel.active { display: block; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 14px; }
.stat { background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); padding: 10px 12px; }
.stat .k { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .6px; }
.stat .v { font-size: 23px; font-weight: 650; margin-top: 2px; }
.stat .d { color: var(--faint); font-size: 11px; margin-top: 2px; overflow-wrap: anywhere; }
.stat.accent { border-color: #34536d; background: #172331; }
.stat.good { border-color: #365a43; background: #17231b; }
.stat.warn { border-color: #6b552f; background: #2b2418; }
.grid-2 { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
.panel { background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); padding: 13px 14px; margin-bottom: 12px; }
.panel h2, .panel h3 { margin: 0 0 9px; font-size: 14px; color: #bacbdd; letter-spacing: .4px; }
.panel h2 { font-size: 16px; }
.panel .hint { color: var(--faint); font-size: 11px; margin-top: 5px; }
.bar-row { display: grid; grid-template-columns: minmax(140px, 190px) 1fr 46px; gap: 8px; align-items: center; margin: 4px 0; font-size: 12px; color: var(--muted); }
.bar-row > span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11px; }
.bar { height: 8px; background: #121922; border: 1px solid #273440; border-radius: 999px; overflow: hidden; }
.bar span { display: block; height: 100%; background: linear-gradient(90deg, #4c86b4, #79b8e6); }
.bar-row .num { text-align: right; font-family: var(--mono); font-size: 11px; color: var(--faint); }
.issue-layout { display: grid; grid-template-columns: minmax(320px, 390px) minmax(0, 1fr); gap: 0; border: 1px solid var(--line); border-radius: var(--radius); overflow: hidden; background: var(--bg-soft); }
.filters { padding: 11px; border-bottom: 1px solid var(--line); display: flex; flex-direction: column; gap: 8px; }
.filters input, .filters select { width: 100%; background: #121922; color: var(--text); border: 1px solid var(--line); border-radius: 8px; padding: 7px 9px; outline: none; }
.filters input:focus, .filters select:focus { border-color: var(--accent); box-shadow: 0 0 0 2px rgba(121,184,230,.14); }
.filter-row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.check-row { display: flex; flex-wrap: wrap; gap: 7px 12px; color: var(--muted); font-size: 11px; }
.check-row label { display: inline-flex; gap: 4px; align-items: center; white-space: nowrap; }
.list-meta { display: flex; justify-content: space-between; color: var(--faint); font-size: 11px; }
.issue-list { max-height: calc(100vh - 290px); overflow-y: auto; }
.issue-item { padding: 9px 11px; border-bottom: 1px solid #222d39; cursor: pointer; }
.issue-item:hover { background: #1b2530; }
.issue-item.active { background: #223140; border-left: 3px solid var(--accent); padding-left: 8px; }
.issue-item .row1 { display: flex; gap: 7px; align-items: center; flex-wrap: wrap; }
.issue-item .id { font-family: var(--mono); font-size: 11px; color: #9dc4e4; }
.issue-item .chapter { color: var(--faint); font-size: 11px; }
.issue-item .summary { color: var(--muted); font-size: 12px; margin-top: 3px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.issue-item .row2 { display: flex; gap: 5px; align-items: center; flex-wrap: wrap; margin-top: 4px; }
.sev { font-family: var(--mono); font-size: 11px; border-radius: 5px; padding: 1px 6px; border: 1px solid var(--line); }
.sev-1 { color: var(--sev1); border-color: #355c53; }
.sev-2 { color: var(--sev2); border-color: #36527a; }
.sev-3 { color: var(--sev3); border-color: #6c5730; }
.sev-4 { color: var(--sev4); border-color: #704532; }
.sev-5 { color: var(--sev5); border-color: #753a3a; }
.cat { color: var(--faint); font-size: 10px; }
.detail { min-width: 0; padding: 16px 18px 34px; overflow-x: hidden; }
.issue-detail { display: none; }
.issue-detail.active { display: block; }
.detail-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; border-bottom: 1px solid var(--line); padding-bottom: 11px; margin-bottom: 13px; }
.detail-head h2 { margin: 0 0 4px; font-size: 18px; font-family: var(--mono); }
.detail-meta { display: flex; gap: 7px; flex-wrap: wrap; align-items: center; color: var(--muted); font-size: 11px; }
.detail-actions { display: flex; gap: 6px; flex-wrap: wrap; }
.compare { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 11px; }
.text-card { background: #141b23; border: 1px solid var(--line); border-radius: 9px; padding: 10px 11px; min-width: 0; }
.text-card.source { border-top: 3px solid #5f8fbb; }
.text-card.target { border-top: 3px solid #8aa87a; }
.text-head { display: flex; justify-content: space-between; gap: 8px; align-items: center; margin-bottom: 6px; }
.text-head .label { font-size: 11px; color: #a9c3d9; font-weight: 600; letter-spacing: .4px; }
.pid { font-family: var(--mono); font-size: 10px; color: var(--faint); }
.text-block { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 14px; line-height: 1.7; max-height: 330px; overflow-y: auto; padding-right: 3px; }
.text-block.english { font-family: var(--serif); font-size: 14.5px; }
.text-block.poetry { border-left: 2px solid #4b6075; padding-left: 9px; }
mark { background: #5a4a1f; color: #ffe6a3; border-radius: 3px; padding: 0 2px; }
.locator { color: var(--faint); font-size: 10px; font-family: var(--mono); margin-top: 6px; overflow-wrap: anywhere; }
.context { margin-top: 8px; border-top: 1px dashed var(--line); padding-top: 6px; }
.context summary { cursor: pointer; color: var(--faint); font-size: 10px; text-transform: uppercase; letter-spacing: .5px; }
.context-item { color: var(--muted); font-size: 12px; margin-top: 4px; }
.context-item .pid { margin-right: 5px; }
.absent { background: #2b2119; border: 1px solid #6b4f2e; color: #f0c982; border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; font-size: 13px; }
.suggestion { background: #17231d; border: 1px solid #35513e; border-radius: 8px; padding: 10px 12px; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 14px; line-height: 1.7; }
.missing { color: var(--warn); font-size: 13px; }
.ai-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 9px; }
.ai-item { background: #151d25; border: 1px solid #26333f; border-radius: 8px; padding: 8px 10px; }
.ai-item .k { color: var(--faint); font-size: 10px; text-transform: uppercase; letter-spacing: .5px; }
.ai-item .v { margin-top: 2px; font-size: 12.5px; }
.tag { display: inline-block; margin: 2px 4px 2px 0; padding: 1px 6px; border-radius: 5px; border: 1px solid var(--line); color: var(--muted); font-size: 10px; font-family: var(--mono); }
.table-view { width: 100%; border-collapse: collapse; margin-top: 5px; font-size: 12px; }
.table-view th, .table-view td { border: 1px solid var(--line); padding: 5px 6px; text-align: left; vertical-align: top; }
.table-view th { background: #1d2732; color: var(--muted); }
.table-view td:first-child { color: var(--faint); font-family: var(--mono); width: 34px; }
.pattern-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }
.pattern-card { background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); padding: 12px; }
.pattern-card h3 { margin: 0 0 5px; font-size: 14px; }
.pattern-card .meta { color: var(--faint); font-size: 11px; }
.term-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.term-table th, .term-table td { border: 1px solid var(--line); padding: 6px 7px; text-align: left; vertical-align: top; }
.term-table th { background: #1d2732; color: var(--muted); position: sticky; top: 0; }
.term-table tr:nth-child(even) { background: #151d25; }
.risk-HIGH { color: #efb0b0; }
.risk-MEDIUM { color: #f0c982; }
.risk-LOW { color: #a8d7b4; }
.callout { background: #172331; border: 1px solid #34536d; border-radius: 8px; padding: 10px 12px; color: var(--muted); font-size: 12px; margin-bottom: 12px; }
.callout.warn { background: #2b2418; border-color: #6b552f; color: #f0c982; }
.list { margin: 6px 0 0; padding-left: 20px; color: var(--muted); font-size: 12px; }
.list li { margin: 3px 0; }
.footer { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 12px 22px; border-top: 1px solid var(--line); color: var(--faint); font-size: 11px; background: #0d1217; }
.copy-btn { background: transparent; border: 1px solid var(--line); border-radius: 6px; color: var(--muted); padding: 2px 6px; font-size: 10px; }
.copy-btn:hover { color: var(--text); border-color: #40546a; }
.sort-select { width: auto; }
@media (max-width: 1000px) {
  .issue-layout { grid-template-columns: 1fr; }
  .issue-list { max-height: 360px; }
  .compare, .grid-2, .ai-grid { grid-template-columns: 1fr; }
  .topbar { flex-direction: column; }
  .actions { justify-content: flex-start; }
  .tab-note { display: none; }
}
@media (max-width: 620px) {
  .tab-panel { padding: 14px 12px 30px; }
  .filter-row { grid-template-columns: 1fr; }
  .detail { padding: 13px 12px 28px; }
}
@media print {
  :root { --bg: #fff; --bg-soft: #fff; --panel: #fff; --panel-2: #fff; --line: #bbb; --text: #111; --muted: #333; --faint: #555; }
  body { background: #fff; color: #111; }
  .topbar, .tabs, .filters, .detail-actions, .copy-btn, .footer, .actions { display: none !important; }
  .tab-panel { display: block !important; padding: 0; }
  .issue-layout { display: block; border: none; }
  .issue-list { display: none; }
  .issue-detail { display: block !important; page-break-inside: avoid; }
  .text-block { max-height: none; overflow: visible; }
  .panel, .text-card, .pattern-card, .stat { break-inside: avoid; }
}
"""

JS = r"""
(function () {
  "use strict";
  const tabs = Array.from(document.querySelectorAll(".tab"));
  const panels = Array.from(document.querySelectorAll(".tab-panel"));
  function showTab(name) {
    tabs.forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === name));
    panels.forEach((panel) => panel.classList.toggle("active", panel.id === "tab-" + name));
    const issuePanel = document.getElementById("tab-issues");
    if (issuePanel && name === "issues") {
      const visible = visibleIssues();
      if (visible.length && !document.querySelector(".issue-item.active")) selectIssue(visible[0].dataset.issueId);
    }
  }
  tabs.forEach((tab) => tab.addEventListener("click", () => showTab(tab.dataset.tab)));

  const list = document.getElementById("issueList");
  const detailRoot = document.getElementById("issueDetailRoot");
  const count = document.getElementById("issueCount");
  const search = document.getElementById("issueSearch");
  const chapter = document.getElementById("chapterFilter");
  const severity = document.getElementById("severityFilter");
  const category = document.getElementById("categoryFilter");
  const pattern = document.getElementById("patternFilter");
  const sort = document.getElementById("sortSelect");
  const high = document.getElementById("onlyHigh");
  const omission = document.getElementById("onlyOmission");
  const addition = document.getElementById("onlyAddition");
  const terminology = document.getElementById("onlyTerminology");
  const intervention = document.getElementById("onlyIntervention");
  const human = document.getElementById("humanFilter");

  function items() { return Array.from(document.querySelectorAll(".issue-item")); }
  function details() { return Array.from(document.querySelectorAll(".issue-detail")); }

  function sortItems() {
    const mode = sort ? sort.value : "severity";
    const parent = list;
    const sorted = items().sort((a, b) => {
      if (mode === "chapter") {
        return (a.dataset.chapter + a.dataset.issueId).localeCompare(b.dataset.chapter + b.dataset.issueId);
      }
      if (mode === "category") {
        return (a.dataset.category + a.dataset.issueId).localeCompare(b.dataset.category + b.dataset.issueId);
      }
      return Number(b.dataset.severity) - Number(a.dataset.severity)
        || a.dataset.chapter.localeCompare(b.dataset.chapter)
        || a.dataset.issueId.localeCompare(b.dataset.issueId);
    });
    sorted.forEach((node) => parent.appendChild(node));
  }

  function visibleIssues() {
    return items().filter((item) => !item.hidden);
  }

  function applyFilters() {
    const q = (search && search.value || "").trim().toLowerCase();
    items().forEach((item) => {
      let ok = true;
      if (q && !(item.dataset.search || "").includes(q)) ok = false;
      if (chapter && chapter.value !== "all" && item.dataset.chapter !== chapter.value) ok = false;
      if (severity && severity.value !== "all" && item.dataset.severity !== severity.value) ok = false;
      if (category && category.value !== "all" && item.dataset.category !== category.value) ok = false;
      if (pattern && pattern.value !== "all" && !(item.dataset.patterns || "").split(" ").includes(pattern.value)) ok = false;
      if (human && human.value !== "all" && item.dataset.human !== human.value) ok = false;
      if (high && high.checked && Number(item.dataset.severity) < 3) ok = false;
      if (omission && omission.checked && item.dataset.omission !== "1") ok = false;
      if (addition && addition.checked && item.dataset.addition !== "1") ok = false;
      if (terminology && terminology.checked && item.dataset.terminology !== "1") ok = false;
      if (intervention && intervention.checked && item.dataset.intervention !== "1") ok = false;
      item.hidden = !ok;
    });
    const visible = visibleIssues();
    if (count) count.textContent = visible.length + " / " + items().length;
    const active = document.querySelector(".issue-item.active");
    if (!active || active.hidden) {
      if (visible.length) selectIssue(visible[0].dataset.issueId);
      else details().forEach((node) => node.classList.remove("active"));
    }
  }

  function selectIssue(id) {
    if (!id) return;
    items().forEach((item) => item.classList.toggle("active", item.dataset.issueId === id));
    details().forEach((node) => node.classList.toggle("active", node.dataset.issueId === id));
    const activeItem = document.querySelector('.issue-item[data-issue-id="' + id + '"]');
    if (activeItem) {
      /* Keep the list position stable; explicit issue links scroll the item themselves. */
    }
    if (history.replaceState) {
      try { history.replaceState(null, "", "#" + id); } catch (error) {}
    }
  }

  function move(delta) {
    const visible = visibleIssues();
    if (!visible.length) return;
    const active = document.querySelector(".issue-item.active");
    let index = active ? visible.indexOf(active) : 0;
    if (index < 0) index = 0;
    index = (index + delta + visible.length) % visible.length;
    selectIssue(visible[index].dataset.issueId);
  }

  if (list) {
    list.addEventListener("click", (event) => {
      const item = event.target.closest(".issue-item");
      if (item) selectIssue(item.dataset.issueId);
    });
  }
  if (detailRoot) {
    detailRoot.addEventListener("click", (event) => {
      const action = event.target.getAttribute("data-action");
      if (action === "prev") move(-1);
      if (action === "next") move(1);
      const copyTarget = event.target.getAttribute("data-copy-target");
      if (copyTarget) {
        const node = document.getElementById(copyTarget);
        if (node) {
          const text = node.textContent || "";
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(() => {
              const old = event.target.textContent;
              event.target.textContent = "已复制";
              setTimeout(() => { event.target.textContent = old; }, 1200);
            });
          } else {
            const area = document.createElement("textarea");
            area.value = text;
            document.body.appendChild(area);
            area.select();
            try { document.execCommand("copy"); } catch (error) {}
            area.remove();
          }
        }
      }
    });
  }
  [search, chapter, severity, category, pattern, human, high, omission, addition, terminology, intervention, sort]
    .filter(Boolean)
    .forEach((node) => {
      node.addEventListener("input", () => { if (node === sort) sortItems(); applyFilters(); });
      node.addEventListener("change", () => { if (node === sort) sortItems(); applyFilters(); });
    });
  document.querySelectorAll("[data-issue-link]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      const id = link.getAttribute("data-issue-link");
      showTab("issues");
      const item = document.querySelector('.issue-item[data-issue-id="' + id + '"]');
      if (item) {
        item.hidden = false;
        selectIssue(id);
        item.scrollIntoView({ block: "center" });
      }
    });
  });
  document.querySelectorAll("[data-tab-link]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      showTab(link.getAttribute("data-tab-link"));
    });
  });
  const printButton = document.getElementById("printButton");
  if (printButton) printButton.addEventListener("click", () => window.print());
  const initial = location.hash ? location.hash.slice(1) : null;
  if (initial && document.querySelector('.issue-item[data-issue-id="' + initial + '"]')) {
    showTab("issues");
    selectIssue(initial);
  } else {
    const first = items()[0];
    if (first) selectIssue(first.dataset.issueId);
  }
  sortItems();
  applyFilters();
})();
"""
