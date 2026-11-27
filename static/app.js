"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const eur = (n, d = 0) => n == null ? "—" : Number(n).toLocaleString("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: d, minimumFractionDigits: d });
const eur2 = (n) => eur(n, 2);
const monthName = (k) => { const [y, m] = k.split("-"); return new Date(+y, +m - 1, 1).toLocaleDateString("fr-FR", { month: "short", year: "2-digit" }); };
const charts = {};
let CATEGORIES = [], ACCOUNTS = [], txOffset = 0;

async function api(path, opts = {}) {
  const init = { ...opts, headers: { ...(opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) } };
  if (init.body && typeof init.body !== "string" && !(init.body instanceof FormData)) init.body = JSON.stringify(init.body);
  const r = await fetch(path, init);
  if (r.status === 401) { location.href = "/connexion"; throw new Error("Connexion requise"); }
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(data?.detail || data || r.statusText);
  return data;
}
function toast(msg, error = false) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (error ? " error" : "");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), error ? 7000 : 3500);
}
async function withBusy(btn, fn) {
  btn.disabled = true;
  try { await fn(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
}
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const PALETTE = ["#2f6fed", "#1a9b5c", "#d9911a", "#d64545", "#8b5cf6", "#0ea5a5", "#e05fa0", "#7c8a2e", "#5b6b8c", "#c26b2f", "#3d9bd6", "#999"];
function chart(id, config) {
  charts[id]?.destroy();
  Chart.defaults.color = css("--muted"); Chart.defaults.borderColor = css("--border");
  config.options = { responsive: true, maintainAspectRatio: false, ...(config.options || {}) };
  charts[id] = new Chart(document.getElementById(id), config);
}

// ---------- Navigation ----------
const isPhone = () => window.matchMedia("(max-width: 700px)").matches;
const isStandalone = () => window.navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
function route() {
  const [tab, query] = (location.hash.slice(1) || (isPhone() || isStandalone() ? "accueil" : "tableau")).split("?");
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("hidden", s.id !== tab));
  document.querySelectorAll("#tabs a, #tabbar a").forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
  window.scrollTo(0, 0);
  const params = new URLSearchParams(query || "");
  if (params.get("erreur")) toast("Liaison échouée : " + params.get("erreur"), true);
  if (params.get("ok")) toast(`✅ ${params.get("ok")} compte(s) relié(s), ${params.get("nouvelles")} opérations importées`);
  if (query) history.replaceState(null, "", "#" + tab);
  ({ securite: loadSecurity, accueil: loadHome, tableau: loadDashboard, economies: loadInsights, operations: loadOperations, abonnements: loadRecurring, budgets: loadBudgets, comptes: loadAccounts })[tab]?.();
}
window.addEventListener("hashchange", route);

// ---------- Accueil : mes économies ----------
async function loadHome() {
  const s = await api("/api/savings");
  const m = s.month, hasData = m.average != null || m.spent > 0;
  $("#home-empty").classList.toggle("hidden", hasData);
  const monthLabel = new Date(m.key + "-01").toLocaleDateString("fr-FR", { month: "long" });
  let verdict = "";
  if (m.ahead != null) {
    verdict = m.ahead >= 0
      ? `<div class="verdict pos">👏 ${eur(m.ahead)} de moins que d'habitude au ${m.day} ${monthLabel}</div>`
      : `<div class="verdict neg">⚠️ ${eur(-m.ahead)} de plus que d'habitude au ${m.day} ${monthLabel}</div>`;
  }
  const max = Math.max(m.average || 0, m.spent, m.projected || 0) || 1;
  $("#home-month").innerHTML = `
    <div class="muted">Dépensé en ${monthLabel}</div>
    <div class="big">${eur(m.spent)}</div>${verdict}
    ${m.average ? `<div class="progress"><div class="fill ${m.spent > m.average ? "over" : ""}" style="width:${Math.min(100, 100 * m.spent / max)}%"></div>
      <div class="marker" style="left:${100 * m.average / max}%"></div></div>
      <div class="legend-row"><span>Habituellement : ${eur(m.average)}/mois</span><span>Fin de mois estimée : ${eur(m.projected)}</span></div>` : ""}`;
  $("#home-done").innerHTML = `<div class="label">✅ Économies réalisées</div>
    <div class="value pos">${eur(s.adopted_monthly)}<small>/mois</small></div>
    <div class="sub">${s.adopted.length ? `${eur(s.adopted_cumulated)} gagnés depuis le début · ${s.adopted.length} action(s)` : "Cochez les pistes que vous appliquez"}</div>`;
  $("#home-potential").innerHTML = `<div class="label">💡 Encore possible</div>
    <div class="value">${eur(s.potential_monthly)}<small>/mois</small></div>
    <div class="sub">soit ${eur(s.potential_yearly)} par an</div>`;
  $("#home-savings").innerHTML = `<h3>🐷 Mon épargne</h3>
    <div class="legend-row"><span>Sur mes livrets</span><b>${eur(s.savings_balance)}</b></div>
    <div class="legend-row"><span>Versé ce mois-ci</span><b class="pos">${eur(s.month.to_savings)}</b></div>
    <div class="legend-row"><span>Revenus − dépenses ce mois-ci</span><b class="${s.month.income - s.month.spent >= 0 ? "pos" : "neg"}">${eur(s.month.income - s.month.spent)}</b></div>`;
  const todo = s.insights.filter((i) => !i.adopted && i.monthly_saving > 0).slice(0, 4);
  $("#home-actions").innerHTML = todo.length ? todo.map(actionRow).join("") : `<p class="muted">Rien à signaler pour l'instant 👍</p>`;
  const h = s.history.filter((x) => x.month !== m.key);
  chart("chart-home", {
    type: "bar",
    data: { labels: h.map((x) => monthName(x.month)), datasets: [{ label: "Mis de côté", data: h.map((x) => x.net),
      backgroundColor: h.map((x) => x.net >= 0 ? css("--good") : css("--bad")), borderRadius: 6 }] },
    options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => eur(c.raw) } } }, scales: { y: { ticks: { callback: (v) => eur(v) } } } },
  });
  const ios = /iPhone|iPad/.test(navigator.userAgent);
  $("#install-hint").innerHTML = ios && !isStandalone() ? "📲 Pour installer l'appli : touchez <b>Partager</b> puis <b>« Sur l'écran d'accueil »</b>." : "";
}
function actionRow(i) {
  return `<div class="action"><div class="txt">${esc(i.title)}<br><small>−${eur(i.monthly_saving)}/mois</small></div>
    <button class="btn small" data-adopt="${esc(i.key)}">✓ Fait</button></div>`;
}
document.addEventListener("click", async (e) => {
  const key = e.target.dataset.adopt, undo = e.target.dataset.unadopt;
  if (!key && !undo) return;
  try {
    if (key) { await api("/api/savings/adopted", { method: "POST", body: { key } }); toast("🎉 Bravo ! Économie ajoutée à votre suivi"); }
    else { await api(`/api/savings/adopted/${encodeURIComponent(undo)}`, { method: "DELETE" }); toast("Retiré du suivi"); }
    route();
  } catch (err) { toast(err.message, true); }
});

// ---------- Tableau de bord ----------
async function loadDashboard() {
  const [ov, monthly, cats, ins, merch, trend] = await Promise.all([
    api("/api/overview"), api("/api/monthly?months=12"), api("/api/breakdown?months=3"),
    api("/api/insights"), api("/api/merchants?months=3"), api("/api/category-monthly?months=6"),
  ]);
  $("#empty-state").classList.toggle("hidden", ov.transaction_count > 0);
  const last = monthly.filter((m) => ov.reference_months.includes(m.month));
  const avgRate = last.length && ov.avg_monthly_income ? 100 * (ov.avg_monthly_income - ov.avg_monthly_expenses) / ov.avg_monthly_income : null;
  $("#kpis").innerHTML = [
    ["Solde total", eur(ov.total_balance), `${ov.accounts.length} compte(s)`],
    ["Dépenses ce mois-ci", eur(ov.current_month_expenses), ov.avg_monthly_expenses ? `moyenne : ${eur(ov.avg_monthly_expenses)}/mois` : ""],
    ["Revenus moyens", eur(ov.avg_monthly_income), "par mois"],
    ["Taux d'épargne", avgRate == null ? "—" : `<span class="${avgRate >= 0 ? "pos" : "neg"}">${avgRate.toFixed(0)} %</span>`, "derniers mois complets"],
    ["Économies possibles", `<span class="pos">${eur(ins.potential_monthly_saving)}</span>`, `soit ${eur(ins.potential_yearly_saving)}/an`],
  ].map(([l, v, s]) => `<div class="kpi"><div class="label">${l}</div><div class="value">${v}</div><div class="sub">${s}</div></div>`).join("");

  chart("chart-monthly", {
    type: "bar",
    data: { labels: monthly.map((m) => monthName(m.month)), datasets: [
      { label: "Revenus", data: monthly.map((m) => m.income), backgroundColor: css("--good") },
      { label: "Dépenses", data: monthly.map((m) => m.expenses), backgroundColor: css("--bad") },
      { label: "Solde du mois", type: "line", data: monthly.map((m) => m.net), borderColor: css("--primary"), tension: .3, pointRadius: 2 },
    ] },
    options: { plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label} : ${eur(c.raw)}` } } }, scales: { y: { ticks: { callback: (v) => eur(v) } } } },
  });
  const n = Math.max(ov.reference_months.length, 1);
  const top = cats.slice(0, 9), rest = cats.slice(9).reduce((s, c) => s + c.total, 0);
  const catLabels = top.map((c) => c.category).concat(rest ? ["Autres"] : []);
  chart("chart-cats", {
    type: "doughnut",
    data: { labels: catLabels, datasets: [{ data: top.map((c) => c.total / n).concat(rest ? [rest / n] : []), backgroundColor: PALETTE, borderColor: css("--card") }] },
    options: { plugins: { legend: { position: "right" }, tooltip: { callbacks: { label: (c) => `${c.label} : ${eur(c.raw)}/mois` } } } },
  });
  const series = Object.entries(trend.series).sort((a, b) => b[1].reduce((x, y) => x + y) - a[1].reduce((x, y) => x + y)).slice(0, 7);
  chart("chart-trend", {
    type: "line",
    data: { labels: trend.months.map(monthName), datasets: series.map(([cat, vals], i) => ({ label: cat, data: vals, borderColor: PALETTE[i], backgroundColor: PALETTE[i], tension: .3 })) },
    options: { plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label} : ${eur(c.raw)}` } } }, scales: { y: { ticks: { callback: (v) => eur(v) } } } },
  });
  const withSaving = ins.insights.filter((i) => i.monthly_saving > 0).slice(0, 5);
  $("#top-insights").innerHTML = withSaving.length ? withSaving.map((i) =>
    `<div class="mini-insight"><span>${esc(i.title)}</span><span class="pos">−${eur(i.monthly_saving)}/mois</span></div>`).join("")
    : `<p class="muted">Pas encore assez de données.</p>`;
  $("#merchants").innerHTML = `<tr><th>Commerçant</th><th>Catégorie</th><th class="num">Achats</th><th class="num">Total</th></tr>` +
    merch.slice(0, 10).map((m) => `<tr><td>${esc(m.merchant)}</td><td><span class="chip">${esc(m.category)}</span></td><td class="num">${m.count}</td><td class="num">${eur2(m.total)}</td></tr>`).join("");
}

// ---------- Économies ----------
async function loadInsights() {
  const [ins, ai] = await Promise.all([api("/api/insights"), api("/api/ai/status")]);
  $("#saving-hero").innerHTML = `<div class="muted">En suivant ces pistes, vous pourriez économiser jusqu'à</div>
    <div class="big">${eur(ins.potential_monthly_saving)} / mois</div>
    <div>soit <b>${eur(ins.potential_yearly_saving)}</b> par an</div>
    <p class="muted">Calculé sur ${ins.reference_months.length ? ins.reference_months.map(monthName).join(", ") : "le mois en cours"} —
    revenus moyens ${eur(ins.avg_income)}, dépenses moyennes ${eur(ins.avg_expenses)}.${ins.note ? " " + esc(ins.note) : ""}</p>`;
  $("#insights").innerHTML = ins.insights.length ? ins.insights.map((i) => `
    <div class="card insight p${i.priority} ${i.adopted ? "adopted" : ""}">
      <div class="head"><h3>${i.adopted ? "✅ " : ""}${esc(i.title)}</h3>${i.monthly_saving > 0 ? `<span class="save">−${eur(i.monthly_saving)}/mois · ${eur(i.yearly_saving)}/an</span>` : ""}</div>
      <div>${esc(i.detail)}</div>
      ${i.actions.length ? `<ul>${i.actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>` : ""}
      ${i.monthly_saving > 0 ? `<div class="row mt">${i.adopted
        ? `<span class="pos">Suivi dans « Économies réalisées »</span><button class="btn small" data-unadopt="${esc(i.key)}">Annuler</button>`
        : `<button class="btn small" data-adopt="${esc(i.key)}">✓ C'est fait, je l'applique</button>`}</div>` : ""}
    </div>`).join("") : `<div class="card muted">Aucune piste pour le moment : importez au moins un mois d'opérations.</div>`;
  $("#ai-status").textContent = ai.enabled ? `(activé — ${ai.model})` : "(désactivé : ajoutez ANTHROPIC_API_KEY dans .env)";
  $("#btn-ai").disabled = !ai.enabled;
}
$("#btn-ai").addEventListener("click", (e) => withBusy(e.target, async () => {
  $("#ai-result").innerHTML = `<p class="muted">Analyse en cours…</p>`;
  const r = await api("/api/ai/advice", { method: "POST", body: { question: $("#ai-question").value || null } });
  $("#ai-result").innerHTML = r.error ? `<p class="neg">${esc(r.error)}</p>` : markdown(r.text);
}));
function markdown(md) {
  const lines = esc(md).split("\n"); let html = "", inList = false, inTable = false;
  const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*(.+?)\*/g, "<i>$1</i>").replace(/`(.+?)`/g, "<code>$1</code>");
  for (const l of lines) {
    if (/^\s*\|/.test(l)) {
      if (/^\s*\|[\s:-]+\|/.test(l) && !/[a-z0-9]/i.test(l)) continue;
      if (!inTable) { html += "<table>"; inTable = true; }
      html += "<tr>" + l.trim().replace(/^\||\|$/g, "").split("|").map((c) => `<td>${inline(c.trim())}</td>`).join("") + "</tr>"; continue;
    } else if (inTable) { html += "</table>"; inTable = false; }
    if (/^\s*([-*]|\d+\.)\s+/.test(l)) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${inline(l.replace(/^\s*([-*]|\d+\.)\s+/, ""))}</li>`; continue; }
    if (inList) { html += "</ul>"; inList = false; }
    const h = l.match(/^(#{1,4})\s+(.*)/);
    if (h) html += `<h${h[1].length + 2}>${inline(h[2])}</h${h[1].length + 2}>`;
    else if (l.trim()) html += `<p>${inline(l)}</p>`;
  }
  return html + (inList ? "</ul>" : "") + (inTable ? "</table>" : "");
}

// ---------- Opérations ----------
async function loadOperations(append = false) {
  if (!append) txOffset = 0;
  const p = new URLSearchParams({ q: $("#f-q").value, category: $("#f-cat").value, account_id: $("#f-acc").value, month: $("#f-month").value, kind: $("#f-kind").value, limit: 100, offset: txOffset });
  if (!p.get("account_id")) p.delete("account_id");
  const r = await api("/api/transactions?" + p);
  $("#tx-summary").textContent = `${r.total} opération(s) — total ${eur2(r.sum)}`;
  const opts = (sel) => CATEGORIES.map((c) => `<option ${c === sel ? "selected" : ""}>${esc(c)}</option>`).join("");
  const rows = r.items.map((t) => `<tr data-id="${t.id}">
      <td>${new Date(t.date).toLocaleDateString("fr-FR")}</td>
      <td>${esc(t.label)}${t.pending ? ' <span class="chip">en cours</span>' : ""}<br><small class="muted">${esc(t.account_name)}</small></td>
      <td><select class="tx-cat">${opts(t.category)}</select></td>
      <td class="num ${t.amount < 0 ? "" : "pos"}">${eur2(t.amount)}</td></tr>`).join("");
  const table = $("#tx-table");
  if (!append) table.innerHTML = `<tr><th>Date</th><th>Libellé</th><th>Catégorie</th><th class="num">Montant</th></tr>` + rows;
  else table.insertAdjacentHTML("beforeend", rows);
  txOffset += r.items.length;
  $("#btn-more").classList.toggle("hidden", txOffset >= r.total);
  loadRules();
}
$("#tx-table").addEventListener("change", async (e) => {
  if (!e.target.classList.contains("tx-cat")) return;
  const id = e.target.closest("tr").dataset.id, label = e.target.closest("tr").children[1].firstChild.textContent;
  const rule = confirm(`Ranger aussi automatiquement les autres opérations similaires à « ${label.trim()} » dans « ${e.target.value} » ?`);
  try {
    const r = await api(`/api/transactions/${id}`, { method: "PATCH", body: { category: e.target.value, create_rule: rule } });
    toast(rule ? `Règle créée, ${r.updated} opération(s) mises à jour` : "Catégorie modifiée");
    if (rule) loadOperations();
  } catch (err) { toast(err.message, true); }
});
let debounce;
["#f-q", "#f-cat", "#f-acc", "#f-month", "#f-kind"].forEach((s) => $(s).addEventListener("input", () => { clearTimeout(debounce); debounce = setTimeout(() => loadOperations(), 250); }));
$("#btn-more").addEventListener("click", () => loadOperations(true));

async function loadRules() {
  const rules = await api("/api/rules");
  $("#rules").innerHTML = rules.length ? `<tr><th>Si le libellé contient</th><th>Catégorie</th><th></th></tr>` + rules.map((r) =>
    `<tr><td>${esc(r.pattern)}</td><td>${esc(r.category)}</td><td class="num"><button class="btn small" data-del-rule="${r.id}">Supprimer</button></td></tr>`).join("") : "";
}
$("#rules").addEventListener("click", async (e) => {
  const id = e.target.dataset.delRule; if (!id) return;
  await api(`/api/rules/${id}`, { method: "DELETE" }); toast("Règle supprimée"); loadOperations();
});
$("#btn-rule").addEventListener("click", (e) => withBusy(e.target, async () => {
  const pattern = $("#rule-pattern").value.trim(); if (!pattern) return;
  const r = await api("/api/rules", { method: "POST", body: { pattern, category: $("#rule-cat").value } });
  $("#rule-pattern").value = ""; toast(`Règle ajoutée, ${r.updated} opération(s) recatégorisées`); loadOperations();
}));

// ---------- Abonnements ----------
async function loadRecurring() {
  const rec = await api("/api/recurring");
  const active = rec.filter((r) => r.active), total = active.reduce((s, r) => s + r.monthly_cost, 0);
  $("#recurring").innerHTML = `<tr><th>Commerçant</th><th>Catégorie</th><th>Fréquence</th><th class="num">Montant</th><th class="num">Par an</th><th>Dernier</th></tr>` +
    rec.map((r) => `<tr class="${r.active ? "" : "muted"}"><td>${esc(r.merchant)}${r.active ? "" : ' <span class="chip">arrêté ?</span>'}${r.price_change > 0 ? ` <span class="chip neg">+${eur2(r.price_change)}</span>` : ""}</td>
      <td><span class="chip">${esc(r.category)}</span></td><td>${r.frequency}</td><td class="num">${eur2(r.amount)}</td>
      <td class="num">${eur(r.yearly_cost)}</td><td>${new Date(r.last_date).toLocaleDateString("fr-FR")}</td></tr>`).join("") +
    `<tr><th colspan="3">Total des paiements récurrents actifs</th><th class="num">${eur2(total)}/mois</th><th class="num">${eur(total * 12)}</th><th></th></tr>`;
}

// ---------- Budgets ----------
async function loadBudgets() {
  const b = await api("/api/budgets");
  const day = new Date().getDate(), days = new Date(new Date().getFullYear(), new Date().getMonth() + 1, 0).getDate();
  $("#budget-list").innerHTML = b.length ? b.map((x) => {
    const pct = Math.min(100, 100 * x.spent / x.monthly_limit), expected = 100 * day / days;
    const cls = pct >= 100 ? "over" : pct > expected * 1.1 ? "warn" : "";
    return `<div class="budget"><div class="row" style="justify-content:space-between"><b>${esc(x.category)}</b>
      <span>${eur(x.spent)} / ${eur(x.monthly_limit)} <button class="btn small" data-del-budget="${esc(x.category)}">✕</button></span></div>
      <div class="bar"><div class="${cls}" style="width:${pct}%"></div></div></div>`;
  }).join("") : `<p class="muted">Aucun budget défini.</p>`;
}
$("#btn-budget").addEventListener("click", (e) => withBusy(e.target, async () => {
  await api("/api/budgets", { method: "PUT", body: { category: $("#budget-cat").value, monthly_limit: +$("#budget-amount").value || 0 } });
  $("#budget-amount").value = ""; loadBudgets();
}));
$("#budget-list").addEventListener("click", async (e) => {
  const cat = e.target.dataset.delBudget; if (!cat) return;
  await api("/api/budgets", { method: "PUT", body: { category: cat, monthly_limit: 0 } }); loadBudgets();
});
$("#btn-suggest").addEventListener("click", (e) => withBusy(e.target, async () => {
  const s = await api("/api/budgets/suggest", { method: "POST" });
  $("#budget-suggest").innerHTML = `<h3 class="mt">Budgets suggérés</h3><p class="muted">Basés sur votre moyenne, −10 % sur les postes non essentiels.</p>
    <table class="table"><tr><th>Catégorie</th><th class="num">Moyenne</th><th class="num">Suggestion</th><th></th></tr>` +
    s.map((x) => `<tr><td>${esc(x.category)}</td><td class="num">${eur(x.average)}</td><td class="num">${eur(x.suggested)}</td>
      <td class="num"><button class="btn small" data-apply="${esc(x.category)}" data-amount="${x.suggested}">Appliquer</button></td></tr>`).join("") +
    `</table><div class="row mt"><button class="btn primary" id="btn-apply-all">Tout appliquer</button></div>`;
}));
$("#budget-suggest").addEventListener("click", async (e) => {
  const btns = e.target.id === "btn-apply-all" ? [...document.querySelectorAll("[data-apply]")] : e.target.dataset.apply ? [e.target] : [];
  for (const b of btns) await api("/api/budgets", { method: "PUT", body: { category: b.dataset.apply, monthly_limit: +b.dataset.amount } });
  if (btns.length) { toast("Budget(s) enregistré(s)"); loadBudgets(); }
});

// ---------- Comptes ----------
let banks = [];
async function loadAccounts() {
  const [accs, conns, providers] = await Promise.all([api("/api/accounts"), api("/api/connections"), api("/api/providers")]);
  ACCOUNTS = accs; fillAccountSelects();
  if (!$("#bank-presets").children.length) loadPresets();
  const sel = $("#provider"), current = sel.value;
  sel.innerHTML = providers.map((p) => `<option value="${p.name}">${esc(p.label)}${p.configured ? "" : " — à configurer"}</option>`).join("");
  sel.value = current || (providers.find((p) => p.configured && p.name !== "demo") || providers[0]).name;
  sel._providers = providers;
  $("#accounts").innerHTML = accs.length ? `<tr><th>Compte</th><th>Origine</th><th class="num">Opérations</th><th class="num">Solde</th><th></th></tr>` + accs.map((a) =>
    `<tr><td><b>${esc(a.name)}</b>${a.iban ? `<br><small class="muted">${esc(a.iban.replace(/(.{4})/g, "$1 "))}</small>` : ""}</td>
     <td>${esc(a.institution || (a.source === "import" ? "Import de fichier" : "Manuel"))}</td><td class="num">${a.tx_count}</td>
     <td class="num">${eur2(a.balance)}</td><td class="num"><button class="btn small" data-del-acc="${a.id}">Supprimer</button></td></tr>`).join("") : `<tr><td class="muted">Aucun compte.</td></tr>`;
  const st = { active: "✅ active", pending: "⏳ en attente", error: "⚠️ erreur", expired: "🔒 à renouveler" };
  $("#connections").innerHTML = conns.length ? `<tr><th>Banque</th><th>Via</th><th>État</th><th>Dernière synchro</th><th></th></tr>` + conns.map((c) =>
    `<tr><td>${esc(c.institution)}</td><td>${esc(c.provider)}</td><td>${st[c.status] || esc(c.status)}</td><td>${c.last_sync_at ? new Date(c.last_sync_at).toLocaleString("fr-FR") : "—"}</td>
     <td class="num"><button class="btn small" data-sync="${c.id}">Synchroniser</button> <button class="btn small" data-del-conn="${c.id}">Retirer</button></td></tr>`).join("") : `<tr><td class="muted">Aucune connexion.</td></tr>`;
  loadBanks();
}
async function loadPresets() {
  const presets = await api("/api/banks");
  $("#bank-presets").innerHTML = presets.map((b) => `<button class="bank-preset" data-preset="${b.id}">
    <span class="e">${b.emoji}</span><b>${esc(b.name)}</b><span class="chip">Relier</span></button>`).join("");
  $("#bank-presets")._presets = presets;
}
$("#bank-presets").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-preset]"); if (!btn) return;
  const bank = $("#bank-presets")._presets.find((b) => b.id === btn.dataset.preset);
  const out = $("#bank-preset-result");
  const csvHelp = `<p><b>Import du fichier :</b> ${esc(bank.csv_help)} Puis importez-le ci-dessous (« Importer un relevé ») : le format ${esc(bank.name)} est reconnu automatiquement.</p>`;
  out.innerHTML = `<div class="preset-panel"><p class="muted">Recherche de ${esc(bank.name)}…</p></div>`;
  try {
    const r = await api(`/api/banks/${bank.id}/institutions`);
    if (!r.institutions.length) throw new Error(`${bank.name} n'a pas été trouvée chez ce fournisseur.`);
    out.innerHTML = `<div class="preset-panel"><b>${esc(bank.name)}</b> ${bank.note ? `<p class="muted">${esc(bank.note)}</p>` : ""}
      <div class="banks">${r.institutions.map((i) => `<button class="bank" data-bank="${esc(i.id)}" data-name="${esc(i.name)}" data-provider="${esc(r.provider)}" data-country="${esc(r.country)}">
        ${i.logo ? `<img src="${esc(i.logo)}" alt="" loading="lazy">` : bank.emoji}<span>${esc(i.name)}</span></button>`).join("")}</div>
      <details class="mt"><summary>Ou importer le fichier CSV</summary>${csvHelp}</details></div>`;
  } catch (err) {
    out.innerHTML = `<div class="preset-panel"><p class="neg">${esc(err.message)}</p>${csvHelp}</div>`;
  }
});
$("#bank-preset-result").addEventListener("click", (e) => linkBank(e.target.closest("[data-bank]")));

const HELP = {
  enablebanking: `Gratuit pour relier <b>vos propres comptes</b>. Créez une application sur <a href="https://enablebanking.com/cp/" target="_blank" rel="noopener">enablebanking.com</a>, puis renseignez <code>ENABLEBANKING_APP_ID</code> et <code>ENABLEBANKING_KEY_PATH</code> dans <code>.env</code> (voir README).`,
  gocardless: `Nécessite des identifiants GoCardless Bank Account Data existants (<code>GOCARDLESS_SECRET_ID</code> / <code>GOCARDLESS_SECRET_KEY</code>).`,
  demo: `Banque fictive pour tester l'application.`,
};
async function loadBanks() {
  const p = $("#provider").value, prov = ($("#provider")._providers || []).find((x) => x.name === p);
  $("#provider-help").innerHTML = HELP[p] || "";
  $("#banks").innerHTML = "";
  if (!prov?.configured) return;
  $("#banks").innerHTML = `<p class="muted">Chargement des banques…</p>`;
  try { banks = await api(`/api/institutions?provider=${p}&country=${$("#country").value}`); renderBanks(); }
  catch (e) { $("#banks").innerHTML = `<p class="neg">${esc(e.message)}</p>`; }
}
function renderBanks() {
  const q = $("#bank-search").value.toLowerCase();
  $("#banks").innerHTML = banks.filter((b) => b.name.toLowerCase().includes(q)).slice(0, 120).map((b) =>
    `<button class="bank" data-bank="${esc(b.id)}" data-name="${esc(b.name)}">${b.logo ? `<img src="${esc(b.logo)}" alt="" loading="lazy">` : "🏦"}<span>${esc(b.name)}</span></button>`).join("") || `<p class="muted">Aucune banque trouvée.</p>`;
}
$("#provider").addEventListener("change", loadBanks);
$("#country").addEventListener("change", loadBanks);
$("#bank-search").addEventListener("input", renderBanks);
async function linkBank(b) {
  if (!b) return;
  try {
    const r = await api("/api/link", { method: "POST", body: { provider: b.dataset.provider || $("#provider").value, institution_id: b.dataset.bank,
      institution_name: b.dataset.name, country: b.dataset.country || $("#country").value } });
    toast("Redirection vers votre banque…"); location.href = r.url;
  } catch (err) { toast(err.message, true); }
}
$("#banks").addEventListener("click", (e) => linkBank(e.target.closest("[data-bank]")));
$("#btn-manual").addEventListener("click", (e) => withBusy(e.target, async () => {
  const r = await api("/api/link/complete", { method: "POST", body: { url: $("#manual-url").value } });
  toast(`✅ ${r.accounts} compte(s) relié(s), ${r.new_transactions} opérations`); loadAccounts();
}));
$("#import-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const btn = e.target.querySelector("button");
  await withBusy(btn, async () => {
    const fd = new FormData(e.target); if (!fd.get("account_id")) fd.delete("account_id");
    const r = await api("/api/import", { method: "POST", body: fd });
    toast(`${r.bank ? r.bank + " : " : ""}${r.added} opération(s) importée(s)${r.duplicates ? `, ${r.duplicates} doublon(s) ignoré(s)` : ""}`);
    e.target.reset(); loadAccounts();
  });
});
document.addEventListener("click", async (e) => {
  const d = e.target.dataset;
  try {
    if (d.delAcc && confirm("Supprimer ce compte et toutes ses opérations ?")) { await api(`/api/accounts/${d.delAcc}`, { method: "DELETE" }); loadAccounts(); }
    if (d.delConn && confirm("Retirer cette connexion bancaire (et ses comptes) ?")) { await api(`/api/connections/${d.delConn}`, { method: "DELETE" }); loadAccounts(); }
    if (d.sync) await withBusy(e.target, async () => { const r = await api(`/api/connections/${d.sync}/sync`, { method: "POST" }); toast(`${r.new_transactions} nouvelle(s) opération(s)` + (r.errors.length ? " — " + r.errors.join(" ; ") : ""), r.errors.length > 0); loadAccounts(); });
  } catch (err) { toast(err.message, true); }
});
async function demo(e) {
  await withBusy(e.target, async () => { const r = await api("/api/demo", { method: "POST" }); toast(`Démo chargée : ${r.new_transactions} opérations`); route(); });
}
$("#btn-demo").addEventListener("click", demo);
$("#btn-demo2").addEventListener("click", demo);
$("#btn-demo3").addEventListener("click", demo);
$("#btn-sync").addEventListener("click", (e) => withBusy(e.target, async () => {
  const r = await api("/api/sync", { method: "POST" });
  toast(`${r.new_transactions} nouvelle(s) opération(s)` + (r.errors.length ? " — " + r.errors.join(" ; ") : ""), r.errors.length > 0); route();
}));

function fillAccountSelects() {
  const o = ACCOUNTS.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("");
  const keep = (sel, first) => { const v = $(sel).value; $(sel).innerHTML = first + o; $(sel).value = v; };
  keep("#f-acc", `<option value="">Tous les comptes</option>`);
  keep("#import-account", `<option value="">➕ Nouveau compte</option>`);
}

// ---------- Sécurité ----------
const EVENT_LABELS = { connexion: "✅ Connexion", echec: "❌ Mot de passe incorrect", echec_2fa: "❌ Code 2FA incorrect",
  echec_api: "❌ Accès API refusé", bloque: "⛔ Tentative bloquée", deconnexion: "Déconnexion", revocation: "Appareil déconnecté",
  mot_de_passe: "🔑 Mot de passe", "2fa": "📱 Double authentification", csrf_bloque: "⛔ Requête d'un autre site bloquée" };
function deviceName(ua) {
  if (!ua) return "Appareil inconnu";
  if (/iPhone/.test(ua)) return "📱 iPhone"; if (/iPad/.test(ua)) return "📱 iPad"; if (/Android/.test(ua)) return "📱 Android";
  if (/Mac OS/.test(ua)) return "💻 Mac"; if (/Windows/.test(ua)) return "💻 PC Windows"; if (/Linux/.test(ua)) return "💻 Linux";
  return "🖥️ " + ua.slice(0, 30);
}
const dt = (s) => s ? new Date(s).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }) : "—";
async function loadSecurity() {
  const s = await api("/api/securite");
  $("#sec-warnings").innerHTML = s.warnings.length
    ? `<div class="card insight p2"><h3>À corriger</h3><ul>${s.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>`
    : `<div class="card insight p3"><h3>✅ Tout est en ordre</h3><div class="muted">Mot de passe, double authentification et connexion chiffrée sont en place.</div></div>`;
  $("#totp-box").innerHTML = s.totp_enabled
    ? `<p class="pos"><b>✅ Activée</b></p><form id="totp-off" class="row"><input type="password" name="password" placeholder="Mot de passe" required autocomplete="current-password">
       <input name="code" inputmode="numeric" placeholder="Code à 6 chiffres" required autocomplete="one-time-code"><button class="btn">Désactiver</button></form>`
    : `<button class="btn primary" id="btn-totp-start">Activer la double authentification</button><div id="totp-setup"></div>`;
  $("#sessions").innerHTML = `<tr><th>Appareil</th><th>Adresse</th><th>Dernière activité</th><th></th></tr>` + s.sessions.map((x) =>
    `<tr><td>${deviceName(x.user_agent)}${x.current ? ' <span class="chip">cet appareil</span>' : ""}<br><small class="muted">connecté le ${dt(x.created_at)}</small></td>
     <td>${esc(x.ip || "")}</td><td>${dt(x.last_seen)}</td>
     <td class="num">${x.current ? "" : `<button class="btn small" data-revoke="${x.id}">Déconnecter</button>`}</td></tr>`).join("");
  $("#sec-events").innerHTML = `<tr><th>Date</th><th>Événement</th><th>Adresse</th></tr>` + s.events.map((e) =>
    `<tr><td>${dt(e.at)}</td><td>${EVENT_LABELS[e.kind] || esc(e.kind)}<br><small class="muted">${esc(e.detail || "")} ${e.user_agent ? "· " + deviceName(e.user_agent) : ""}</small></td><td>${esc(e.ip || "")}</td></tr>`).join("");
}
document.addEventListener("click", async (e) => {
  try {
    if (e.target.id === "btn-totp-start") {
      const t = await api("/api/securite/2fa/preparer", { method: "POST" });
      $("#totp-setup").innerHTML = `<div class="preset-panel">
        <p><b>Sur l'iPhone :</b> <a href="${esc(t.uri)}">touchez ici</a> pour l'ajouter directement à l'app Mots de passe,
        ou scannez ce QR code avec l'appareil photo depuis l'ordinateur.</p>
        ${t.qr ? `<img src="${t.qr}" alt="QR code" width="200" height="200" class="qr">` : ""}
        <p class="muted">Clé à saisir à la main si besoin : <code>${esc(t.secret)}</code></p>
        <form id="totp-on" class="row"><input name="code" inputmode="numeric" autocomplete="one-time-code" placeholder="Code affiché (6 chiffres)" required>
        <button class="btn primary">Valider</button></form></div>`;
    }
    if (e.target.dataset.revoke) { await api(`/api/securite/sessions/${e.target.dataset.revoke}`, { method: "DELETE" }); toast("Appareil déconnecté"); loadSecurity(); }
    if (e.target.id === "btn-revoke-others") {
      if (!confirm("Déconnecter tous les autres appareils ? Ils devront se reconnecter avec le mot de passe.")) return;
      const r = await api("/api/securite/sessions/deconnecter-autres", { method: "POST" }); toast(`${r.revoked} appareil(s) déconnecté(s)`); loadSecurity();
    }
    if (e.target.classList.contains("logout-link") || e.target.id === "btn-logout") {
      e.preventDefault();  // efface aussi les données gardées hors connexion sur cet appareil
      if (window.caches) for (const k of await caches.keys()) await caches.delete(k);
      location.href = "/deconnexion";
    }
  } catch (err) { toast(err.message, true); }
});
document.addEventListener("submit", async (e) => {
  const f = e.target, data = Object.fromEntries(new FormData(f));
  try {
    if (f.id === "totp-on") { e.preventDefault(); await api("/api/securite/2fa/activer", { method: "POST", body: data }); toast("🔐 Double authentification activée"); loadSecurity(); }
    if (f.id === "totp-off") { e.preventDefault(); await api("/api/securite/2fa/desactiver", { method: "POST", body: data }); toast("Double authentification désactivée"); loadSecurity(); }
    if (f.id === "pw-form") { e.preventDefault(); const r = await api("/api/securite/mot-de-passe", { method: "POST", body: data }); f.reset(); toast(`Mot de passe changé (${r.revoked} autre(s) appareil(s) déconnecté(s))`); loadSecurity(); }
  } catch (err) { toast(err.message, true); }
});

if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});

(async function init() {
  CATEGORIES = await api("/api/categories");
  const catOpts = CATEGORIES.map((c) => `<option>${esc(c)}</option>`).join("");
  $("#f-cat").insertAdjacentHTML("beforeend", catOpts);
  $("#rule-cat").innerHTML = catOpts; $("#budget-cat").innerHTML = catOpts;
  ACCOUNTS = await api("/api/accounts"); fillAccountSelects();
  route();
})();
