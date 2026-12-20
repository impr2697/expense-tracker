const $ = s => document.querySelector(s);
const MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
const money = n => new Intl.NumberFormat("en-IN", {style:"currency", currency:"INR", maximumFractionDigits:2}).format(n);
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const pad = n => String(n).padStart(2, "0");

const now = new Date();
const S = {year: now.getFullYear(), month: now.getMonth() + 1, v: null, hidden: new Set(), mode: "login", editing: null};

async function api(path, {method = "GET", body} = {}) {
  const r = await fetch(path, {method, credentials: "same-origin",
    headers: {"Content-Type": "application/json"}, body: body ? JSON.stringify(body) : undefined});
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && !path.startsWith("/api/login")) showAuth();
  if (!r.ok) throw new Error(d.error || `Server returned ${r.status}. Open /api/health to see the cause.`);
  return d;
}
let toastT;
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), 2800);
}
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };

// ---------- auth ----------
function showAuth() { $("#app").hidden = true; $("#auth").hidden = false; }
function setMode(m) {
  S.mode = m;
  $("#tab-login").classList.toggle("on", m === "login");
  $("#tab-register").classList.toggle("on", m === "register");
  $("#a-submit").textContent = m === "login" ? "Log in" : "Create account";
  $("#a-pass").autocomplete = m === "login" ? "current-password" : "new-password";
}
$("#tab-login").onclick = () => setMode("login");
$("#tab-register").onclick = () => setMode("register");
$("#auth-form").onsubmit = guard(async e => {
  e.preventDefault();
  const r = await api("/api/" + S.mode, {method: "POST", body: {username: $("#a-user").value, password: $("#a-pass").value}});
  $("#a-pass").value = "";
  await enter(r.user);
});
$("#logout").onclick = guard(async () => { await api("/api/logout", {method: "POST"}); showAuth(); });

async function enter(user) {
  $("#auth").hidden = true; $("#app").hidden = false; $("#who").textContent = user;
  await refresh();
}

// ---------- data ----------
async function refresh() {
  S.v = await api(`/api/month?year=${S.year}&month=${S.month}`);
  render();
}
function shift(d) {
  S.month += d;
  if (S.month < 1) { S.month = 12; S.year--; }
  if (S.month > 12) { S.month = 1; S.year++; }
  S.hidden.clear();
  guard(refresh)();
}
$("#prev").onclick = () => shift(-1);
$("#next").onclick = () => shift(1);

// ---------- render ----------
function render() {
  const v = S.v;
  $("#period").textContent = `${MONTHS[S.month - 1]} ${S.year}`;
  $("#c-year").textContent = S.year;

  const over = v.categories.filter(c => c.status === "over");
  const near = v.categories.filter(c => c.status === "near");
  const al = $("#alert");
  al.hidden = !(over.length || near.length);
  al.className = "banner " + (over.length ? "over" : "near");
  al.textContent = over.length
    ? `Over limit: ${over.map(c => `${c.name} (${money(-c.remaining)} over)`).join(", ")}`
    : `Close to limit: ${near.map(c => `${c.name} (${money(c.remaining)} left)`).join(", ")}`;

  const left = v.totals.budget - v.totals.spent;
  $("#s-spent").textContent = money(v.totals.spent);
  $("#s-budget").textContent = v.totals.budget ? money(v.totals.budget) : "None";
  $("#s-left-k").textContent = left < 0 ? "Over by" : "Left";
  $("#s-left").textContent = v.totals.budget ? money(Math.abs(left)) : "-";
  $("#s-left").classList.toggle("neg", left < 0 && v.totals.budget > 0);

  $("#cats").innerHTML = v.categories.length ? v.categories.map(c => {
    const pct = c.threshold > 0 ? Math.min(100, c.spent / c.threshold * 100) : 0;
    const state = c.status === "over" ? `${money(-c.remaining)} over limit`
      : c.status === "near" ? `${money(c.remaining)} left, nearly at limit`
      : c.status === "ok" ? `${money(c.remaining)} left` : "No limit set";
    return `<li class="cat ${c.status}">
      <div class="cat-head"><span class="cat-name">${esc(c.name)}</span>
        <span class="cat-amt">${money(c.spent)}${c.threshold ? " of " + money(c.threshold) : ""}</span></div>
      <div class="bar"><i style="width:${pct}%"></i></div>
      <div class="cat-foot"><span class="state">${state}</span>
        <span class="cat-actions">
          <button class="link" data-edit="${c.id}">Edit limit</button>
          <button class="link danger" data-del="${c.id}">Remove</button></span></div></li>`;
  }).join("") : `<li class="empty">No categories for ${S.year} yet. Add one below.</li>`;

  const sel = $("#e-cat"), keep = sel.value;
  sel.innerHTML = v.categories.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  if (v.categories.some(c => c.id === keep)) sel.value = keep;
  sel.disabled = !v.categories.length;
  const dt = $("#e-date");
  dt.min = `${S.year}-${pad(S.month)}-01`;
  dt.max = `${S.year}-${pad(S.month)}-${pad(new Date(S.year, S.month, 0).getDate())}`;
  if (!dt.value || dt.value < dt.min || dt.value > dt.max) {
    const today = now.getFullYear() === S.year && now.getMonth() + 1 === S.month;
    dt.value = today ? `${S.year}-${pad(S.month)}-${pad(now.getDate())}` : dt.min;
  }
  fillPick();

  $("#filters").innerHTML = v.categories.length > 1 ? v.categories.map(c =>
    `<label class="chip"><input type="checkbox" data-f="${c.id}" ${S.hidden.has(c.id) ? "" : "checked"}>${esc(c.name)}</label>`).join("") : "";

  const list = v.expenses.filter(e => !S.hidden.has(e.category_id));
  $("#exps").innerHTML = list.length ? list.map(e => `<li class="exp">
      <span class="day">${+e.date.slice(8)}</span>
      <span class="what"><b>${esc(e.description || e.category_name)}</b>${e.description ? `<span>${esc(e.category_name)}</span>` : ""}</span>
      <span class="amt">${money(e.amount)}</span>
      <button class="del" data-x="${e.id}" aria-label="Delete expense">&times;</button></li>`).join("")
    : `<li class="empty">No expenses here yet.</li>`;
}
function fillPick() {
  const c = S.v.categories.find(c => c.id === $("#e-cat").value);
  const list = (c && S.v.suggestions[c.name.toLowerCase()]) || [];
  $("#e-pick").innerHTML = `<option value="">${list.length ? "Choose…" : "Nothing saved for this category yet"}</option>` +
    list.map(d => `<option>${esc(d)}</option>`).join("");
}
$("#e-cat").onchange = fillPick;
$("#e-pick").onchange = e => { if (e.target.value) $("#e-desc").value = e.target.value; };

// ---------- actions ----------
$("#exp-form").onsubmit = guard(async e => {
  e.preventDefault();
  await api("/api/expenses", {method: "POST", body: {
    amount: $("#e-amount").value, date: $("#e-date").value,
    category_id: $("#e-cat").value, description: $("#e-desc").value}});
  $("#e-amount").value = ""; $("#e-desc").value = "";
  await refresh(); toast("Expense added");
});
$("#cat-form").onsubmit = guard(async e => {
  e.preventDefault();
  await api("/api/categories", {method: "POST", body: {
    year: S.year, name: $("#c-name").value, threshold: $("#c-limit").value || 0}});
  $("#c-name").value = ""; $("#c-limit").value = "";
  await refresh(); toast(`Added to all months of ${S.year}`);
});
$("#cats").onclick = guard(async e => {
  const del = e.target.dataset.del, edit = e.target.dataset.edit;
  if (del) {
    const c = S.v.categories.find(c => c.id === del);
    if (!confirm(`Remove "${c.name}" from every month of ${S.year}? Its expenses for ${S.year} will be deleted too.`)) return;
    const r = await api(`/api/categories/${del}?year=${S.year}`, {method: "DELETE"});
    await refresh(); toast(`Removed. ${r.removed_expenses} expense(s) deleted.`);
  }
  if (edit) {
    const c = S.v.categories.find(c => c.id === edit);
    S.editing = c.id;
    $("#dlg-title").textContent = `${c.name}: limit for ${MONTHS[S.month - 1]}`;
    $("#d-limit").value = c.threshold; $("#d-all").checked = false; $("#d-year").textContent = S.year;
    $("#dlg").showModal();
  }
});
$("#dlg-form").onsubmit = guard(async e => {
  if (e.submitter && e.submitter.value !== "ok") return;
  await api("/api/categories/" + S.editing, {method: "PUT", body: {
    year: S.year, month: S.month, threshold: $("#d-limit").value, apply_all: $("#d-all").checked}});
  await refresh(); toast("Limit saved");
});
$("#exps").onclick = guard(async e => {
  const id = e.target.dataset.x;
  if (!id || !confirm("Delete this expense?")) return;
  await api("/api/expenses/" + id, {method: "DELETE"}); await refresh();
});
$("#filters").onchange = e => {
  const id = e.target.dataset.f;
  e.target.checked ? S.hidden.delete(id) : S.hidden.add(id);
  render();
};
$("#x-month").onclick = () => location.href = `/api/export?year=${S.year}&month=${S.month}`;
$("#x-year").onclick = () => location.href = `/api/export?year=${S.year}`;

// ---------- boot ----------
(async () => {
  try { const r = await api("/api/me"); await enter(r.user); } catch { showAuth(); }
})();
