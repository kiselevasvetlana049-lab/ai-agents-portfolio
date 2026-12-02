/* Личный кабинет «ТрансЛогик»: фронтенд без фреймворков. */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function api(path, options = {}) {
  const opts = { headers: {}, ...options };
  if (opts.body && typeof opts.body !== "string") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, opts);
  if (resp.status === 401) { showLogin(); throw new Error("Требуется вход"); }
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  return resp.json();
}

const fmtMoney = (v) => new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", maximumFractionDigits: 0 }).format(v || 0);
const fmtTime = (iso) => iso ? iso.replace("T", " ").slice(0, 16) : "—";

const STATUS_CLASS = {
  "Принят": "b-new", "В пути": "b-transit", "Прибыл на терминал": "b-terminal",
  "Доставляется": "b-delivering", "Доставлен": "b-done", "Задерживается": "b-delayed",
  "Отменён": "b-cancelled",
};
const ACTIVE_STATUSES = ["Принят", "В пути", "Прибыл на терминал", "Доставляется", "Задерживается"];

const state = {
  profile: null,
  orders: [],
  filter: "all",
  search: "",
  dialog: null,
  messages: [],
  chatOpen: false,
  pollTimer: null,
  seenMsgId: 0,
};

/* ---------------- Вход / выход ---------------- */

function showLogin() {
  $("#view-app").classList.remove("authed");
  $("#view-login").style.display = "flex";
  stopPolling();
}

async function loadLoginClients() {
  try {
    const data = await api("/api/auth/clients");
    const sel = $("#login-select");
    sel.innerHTML = data.clients.map(
      (c) => `<option value="${c.id}">${escapeHtml(c.name)} — ${escapeHtml(c.company || "частное лицо")}</option>`
    ).join("");
    if (sel.options.length) sel.selectedIndex = 0; // listbox не выбирает пункт сам
  } catch (_) { /* сервер ещё не готов */ }
}

$("#login-btn").addEventListener("click", async () => {
  const sel = $("#login-select");
  const clientId = parseInt(sel.value || (sel.options[0] && sel.options[0].value), 10);
  if (!clientId) return;
  await api("/api/auth/login", { method: "POST", body: { client_id: clientId } });
  location.reload();
});

$("#logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  location.reload();
});

/* ---------------- Навигация ---------------- */

const PAGE_TITLES = { orders: "Мои заказы", appeals: "Обращения", profile: "Профиль", settings: "Настройки" };

$$(".nav-item[data-page]").forEach((btn) => btn.addEventListener("click", () => {
  $$(".nav-item[data-page]").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  const page = btn.dataset.page;
  $$(".page").forEach((p) => p.classList.remove("active"));
  $(`#page-${page}`).classList.add("active");
  $("#page-title").textContent = PAGE_TITLES[page];
  if (page === "appeals") loadAppeals();
}));

/* ---------------- Заказы ---------------- */

async function loadOrders() {
  const data = await api("/api/orders");
  state.orders = data.orders;
  renderOrders();
}

function renderOrders() {
  const grid = $("#orders-grid");
  let list = state.orders;
  if (state.filter === "active") list = list.filter((o) => ACTIVE_STATUSES.includes(o.status));
  else if (state.filter !== "all") list = list.filter((o) => o.status === state.filter);
  if (state.search) {
    const q = state.search.toLowerCase();
    list = list.filter((o) => [o.number, o.from_city, o.to_city, o.cargo, o.status].some(
      (v) => String(v || "").toLowerCase().includes(q)));
  }
  $("#orders-empty").style.display = list.length ? "none" : "block";
  grid.innerHTML = list.map((o) => `
    <div class="order-card ${o.status === "Задерживается" ? "delayed" : ""}" data-id="${o.id}">
      <div class="row1">
        <span class="num">№ ${escapeHtml(o.number)}</span>
        <span class="badge ${STATUS_CLASS[o.status] || "b-new"}">${escapeHtml(o.status)}</span>
      </div>
      ${o.status === "Задерживается" && o.status_comment ? `<div class="delay-note">⚠ ${escapeHtml(o.status_comment)}</div>` : ""}
      <div class="route"><b>${escapeHtml(o.from_city)}</b> → <b>${escapeHtml(o.to_city)}</b></div>
      <div class="props">
        <span>Груз: <b>${escapeHtml(o.cargo)}</b></span>
        <span>Вес: <b>${o.weight_kg} кг</b></span>
        <span>План: <b>${escapeHtml(o.planned_date)}</b></span>
      </div>
      <div class="card-cta">
        <span class="price">${fmtMoney(o.price)}</span>
        ${o.status === "Задерживается"
          ? `<button class="btn btn-warn btn-sm ask-assistant" data-id="${o.id}">Спросить ассистента</button>`
          : `<span style="color:var(--muted);font-size:12.5px">обновлен ${fmtTime(o.updated_at)}</span>`}
      </div>
    </div>`).join("");

  grid.querySelectorAll(".order-card").forEach((card) => card.addEventListener("click", (e) => {
    if (e.target.closest(".ask-assistant")) return;
    openOrderModal(parseInt(card.dataset.id, 10));
  }));
  grid.querySelectorAll(".ask-assistant").forEach((btn) => btn.addEventListener("click", (e) => {
    e.stopPropagation();
    openChat(parseInt(btn.dataset.id, 10), "Почему задерживается мой заказ?");
  }));
}

$("#order-search").addEventListener("input", (e) => { state.search = e.target.value.trim(); renderOrders(); });
$$(".chip[data-filter]").forEach((chip) => chip.addEventListener("click", () => {
  $$(".chip[data-filter]").forEach((c) => c.classList.remove("active"));
  chip.classList.add("active");
  state.filter = chip.dataset.filter;
  renderOrders();
}));

async function openOrderModal(orderId) {
  const data = await api(`/api/orders/${orderId}`);
  const o = data.order;
  $("#order-modal-body").innerHTML = `
    <button class="modal-close" id="modal-close">✕</button>
    <h3>Заказ № ${escapeHtml(o.number)}</h3>
    <div class="muted">Создан ${fmtTime(o.created_at)} · статус обновлен ${fmtTime(o.status_changed_at)}</div>
    ${o.status === "Задерживается" && o.status_comment ? `<div class="delay-note">⚠ ${escapeHtml(o.status_comment)}</div>` : ""}
    <div class="info-grid">
      <div><div class="lbl">Статус</div><div class="val"><span class="badge ${STATUS_CLASS[o.status] || "b-new"}">${escapeHtml(o.status)}</span></div></div>
      <div><div class="lbl">Маршрут</div><div class="val">${escapeHtml(o.from_city)} → ${escapeHtml(o.to_city)}</div></div>
      <div><div class="lbl">Груз</div><div class="val">${escapeHtml(o.cargo)}</div></div>
      <div><div class="lbl">Вес</div><div class="val">${o.weight_kg} кг</div></div>
      <div><div class="lbl">Плановая доставка</div><div class="val">${escapeHtml(o.planned_date)}</div></div>
      <div><div class="lbl">Стоимость</div><div class="val">${fmtMoney(o.price)}</div></div>
    </div>
    <h3 style="font-size:15px">История статусов</h3>
    <div class="timeline">
      ${[...data.history].reverse().map((h) => `
        <div class="tl-item"><span class="dot"></span>
          <span>${h.old_status ? `${escapeHtml(h.old_status)} → ` : ""}<b>${escapeHtml(h.new_status)}</b> <span style="color:var(--muted)">· ${escapeHtml(h.source || "1С:ТМС")}</span></span>
          <span class="when">${fmtTime(h.changed_at)}</span>
        </div>`).join("")}
    </div>
    ${o.status !== "Доставлен" && o.status !== "Отменён"
      ? `<button class="btn btn-primary" id="modal-ask">🤖 Спросить ассистента по этому заказу</button>` : ""}
  `;
  $("#order-modal").classList.add("open");
  $("#modal-close").addEventListener("click", () => $("#order-modal").classList.remove("open"));
  const ask = $("#modal-ask");
  if (ask) ask.addEventListener("click", () => {
    $("#order-modal").classList.remove("open");
    openChat(o.id, null);
  });
}

$("#order-modal").addEventListener("click", (e) => {
  if (e.target === e.currentTarget) e.currentTarget.classList.remove("open");
});

/* ---------------- Профиль и настройки ---------------- */

function fillProfile() {
  const p = state.profile;
  $("#pf-name").value = p.name || "";
  $("#pf-company").value = p.company || "";
  $("#pf-contract").value = p.contract_number || "";
  $("#pf-phone").value = p.phone || "";
  $("#pf-email").value = p.email || "";
  $("#st-email").checked = !!p.notify_email;
  $("#st-sms").checked = !!p.notify_sms;
}

$("#pf-save").addEventListener("click", async () => {
  await api("/api/profile", { method: "PUT", body: {
    phone: $("#pf-phone").value.trim(), email: $("#pf-email").value.trim(),
  }});
  $("#pf-note").textContent = "Сохранено ✓";
  setTimeout(() => ($("#pf-note").textContent = ""), 2500);
});

$("#st-save").addEventListener("click", async () => {
  await api("/api/profile", { method: "PUT", body: {
    notify_email: $("#st-email").checked, notify_sms: $("#st-sms").checked,
  }});
  $("#st-note").textContent = "Сохранено ✓";
  setTimeout(() => ($("#st-note").textContent = ""), 2500);
});

/* ---------------- Обращения ---------------- */

async function loadAppeals() {
  const data = await api("/api/chat/history");
  const items = data.items || [];
  $("#appeals-empty").style.display = items.length ? "none" : "block";
  const statusName = { active: "Открыт", escalated: "Передан оператору", in_progress: "Отвечает оператор", closed: "Закрыт" };
  const statusCls = { active: "b-transit", escalated: "b-delayed", in_progress: "b-delivering", closed: "b-done" };
  $("#appeals-list").innerHTML = items.map((it) => {
    const d = it.dialog;
    const last = it.messages[it.messages.length - 1];
    return `
    <div class="appeal-card" data-dialog="${d.id}">
      <div class="appeal-head">
        <span class="id">Обращение №${d.id}</span>
        ${d.order_number ? `<span style="color:var(--muted);font-size:13px">по заказу ${escapeHtml(d.order_number)}</span>` : ""}
        <span class="badge ${statusCls[d.status] || "b-new"}">${statusName[d.status] || d.status}</span>
        <span class="date">${fmtTime(d.created_at)}</span>
      </div>
      <div class="appeal-preview">${last ? `Последнее сообщение (${last.role === "user" ? "клиент" : last.role === "assistant" ? "ассистент" : last.role === "operator" ? "оператор" : "система"}): ${escapeHtml(last.content.slice(0, 120))}${last.content.length > 120 ? "…" : ""}` : "Сообщений нет"}</div>
      <button class="btn btn-ghost btn-sm appeal-toggle">Показать переписку (${it.messages.length})</button>
      <div class="appeal-msgs">
        ${it.messages.map((m) => `
          <div class="msg-line ${m.role}">
            <span class="who">${m.role === "user" ? "клиент" : m.role === "assistant" ? "ассистент" : m.role === "operator" ? "оператор" : "система"}</span>
            <span>${escapeHtml(m.content)}</span>
          </div>`).join("")}
      </div>
    </div>`;
  }).join("");
  $$(".appeal-toggle").forEach((btn) => btn.addEventListener("click", () => {
    const card = btn.closest(".appeal-card");
    card.classList.toggle("open");
    btn.textContent = card.classList.contains("open")
      ? btn.textContent.replace("Показать", "Скрыть")
      : btn.textContent.replace("Скрыть", "Показать");
  }));
}

/* ---------------- Чат «Умного ассистента» ---------------- */

function renderChatMessages() {
  const box = $("#chat-msgs");
  box.innerHTML = state.messages.map((m) => {
    if (m.role === "system") return `<div class="bubble system">${escapeHtml(m.content)}</div>`;
    const who = m.role; // user | assistant | operator
    let meta = "";
    if (who === "assistant" && m.meta) {
      const conf = Math.round((m.meta.confidence ?? 0) * 100);
      const scripts = (m.meta.matched_scripts || []).join(", ");
      meta = `<span class="meta-line">уверенность ${conf}%${scripts ? ` · скрипты: ${escapeHtml(scripts)}` : ""}${m.meta.source === "stub" ? " · демо-режим по скриптам" : ""}</span>`;
    }
    return `<div class="bubble ${who}">${escapeHtml(m.content)}${meta}</div>`;
  }).join("");
  box.scrollTop = box.scrollHeight;

  const d = state.dialog;
  const st = $("#chat-status");
  if (d && d.status === "escalated") { st.textContent = "Диалог передан оператору — ожидаем подключения"; st.classList.add("op"); }
  else if (d && d.status === "in_progress") { st.textContent = `В чате оператор: ${d.operator_name || "контакт-центр"}`; st.classList.add("op"); }
  else { st.textContent = "Онлайн · отвечаю по данным вашего заказа"; st.classList.remove("op"); }

  const last = state.messages[state.messages.length - 1];
  const hasNews = last && ["operator", "system"].includes(last.role) && last.id > state.seenMsgId && !state.chatOpen;
  $("#chat-launcher").classList.toggle("has-news", !!hasNews);
}

async function openChat(orderId = null, prefill = null) {
  const body = orderId ? { order_id: orderId } : {};
  const data = await api("/api/chat/dialog", { method: "POST", body });
  state.dialog = data.dialog;
  state.messages = data.messages;
  state.chatOpen = true;
  $("#chat-panel").classList.add("open");
  renderChatMessages();
  const input = $("#chat-input");
  if (prefill) { input.value = prefill; input.focus(); }
  else input.focus();
  startPolling();
}

function closeChat() {
  state.chatOpen = false;
  $("#chat-panel").classList.remove("open");
}

function startPolling() {
  stopPolling();
  state.pollTimer = setInterval(pollDialog, 4000);
}

function stopPolling() {
  if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
}

async function pollDialog() {
  if (!state.dialog) return stopPolling();
  try {
    const data = await api(`/api/chat/messages?dialog_id=${state.dialog.id}`);
    const prevIds = new Set(state.messages.map((m) => m.id));
    state.dialog = data.dialog;
    state.messages = data.messages;
    if (data.messages.some((m) => !prevIds.has(m.id))) renderChatMessages();
    if (data.dialog.status === "closed") { stopPolling(); renderChatMessages(); }
  } catch (_) { stopPolling(); }
}

async function sendMessage(text) {
  text = (text || "").trim();
  if (!text || !state.dialog) return;
  const dialogId = state.dialog.id;
  $("#chat-input").value = "";

  state.messages.push({ id: -Date.now(), role: "user", content: text, created_at: new Date().toISOString() });
  renderChatMessages();
  const typing = document.createElement("div");
  typing.className = "typing";
  typing.innerHTML = "Ассистент печатает <i>·</i><i>·</i><i>·</i>";
  $("#chat-msgs").appendChild(typing);
  $("#chat-msgs").scrollTop = 1e9;

  try {
    const resp = await api("/api/chat/message", { method: "POST", body: { dialog_id: dialogId, text } });
    typing.remove();
    if (resp.answer) {
      state.messages.push({
        id: -Date.now() - 1, role: "assistant", content: resp.answer,
        meta: { confidence: resp.confidence, matched_scripts: resp.matched_scripts, source: resp.source },
      });
    }
    if (resp.handoff || resp.escalated || (resp.dialog_status && resp.dialog_status !== "active")) {
      state.messages.push({
        id: -Date.now() - 2, role: "system",
        content: "Диалог передан оператору контакт-центра. Оператор увидит всю историю переписки.",
      });
    }
    if (state.dialog) state.dialog.status = resp.dialog_status || state.dialog.status;
    renderChatMessages();
  } catch (err) {
    typing.remove();
    state.messages.push({ id: -Date.now() - 3, role: "system", content: "Ошибка: " + err.message });
    renderChatMessages();
  }
}

$("#chat-launcher").addEventListener("click", () => {
  if (state.chatOpen) closeChat();
  else openChat();
});
$("#chat-close").addEventListener("click", closeChat);
$("#chat-send").addEventListener("click", () => sendMessage($("#chat-input").value));
$("#chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); sendMessage($("#chat-input").value); }
});
$$("#chat-chips .chat-chip").forEach((chip) => chip.addEventListener("click", () => sendMessage(chip.dataset.q)));
$("#chat-operator").addEventListener("click", async () => {
  if (!state.dialog) return;
  await api("/api/chat/escalate", { method: "POST", body: { dialog_id: state.dialog.id } });
  const data = await api(`/api/chat/messages?dialog_id=${state.dialog.id}`);
  state.dialog = data.dialog;
  state.messages = data.messages;
  renderChatMessages();
});

/* ---------------- Синхронизация ---------------- */

async function refreshSyncInfo() {
  try {
    const s = await api("/api/sync/status");
    $("#sync-last").textContent = s.last_sync_at ? `обновлено ${fmtTime(s.last_sync_at)}` : "ещё не выполнялась";
    $("#sync-int").textContent = s.interval_minutes;
  } catch (_) {}
}

$("#sync-run").addEventListener("click", async (e) => {
  e.preventDefault();
  $("#sync-last").textContent = "синхронизация…";
  try {
    await api("/api/sync/run", { method: "POST" });
    await Promise.all([refreshSyncInfo(), loadOrders()]);
  } catch (err) { alert("Ошибка синхронизации: " + err.message); }
});

/* ---------------- Старт ---------------- */

(async function init() {
  await loadLoginClients();
  try {
    const p = await api("/api/profile");
    state.profile = p.profile;
  } catch (_) { return; } // не авторизован — показываем экран входа

  $("#view-login").style.display = "none";
  $("#view-app").classList.add("authed");
  $("#user-name").textContent = state.profile.name;
  $("#user-avatar").textContent = (state.profile.name || "К").trim()[0].toUpperCase();
  fillProfile();
  await loadOrders();
  await refreshSyncInfo();
  setInterval(refreshSyncInfo, 60000);
  setInterval(() => { if (!state.chatOpen) loadOrders().catch(() => {}); }, 60000);
})();
