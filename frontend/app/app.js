"use strict";
const $ = (id) => document.getElementById(id);
const escapeHTML = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const money = (kopecks) =>
  kopecks == null
    ? "—"
    : new Intl.NumberFormat("ru-RU", {
        style: "currency",
        currency: "RUB",
      }).format(kopecks / 100);
const date = (value) =>
  value ? new Date(value).toLocaleDateString("ru-RU") : "—";
const statuses = {
  processing: "Распознаётся",
  recognized: "Проверьте поля",
  submitted: "Отправлен",
  in_review: "На проверке",
  approved: "Одобрен",
  rejected: "Отклонён",
  in_registry: "В реестре",
  reimbursed: "Компенсирован",
  no_receipt: "Без чека",
};
const badge = (status) =>
  `<span class="badge ${escapeHTML(status)}">${escapeHTML(statuses[status] || status)}</span>`;
let token = sessionStorage.getItem("rddh-token"),
  user,
  expenses = [],
  categories = [],
  view = "expenses",
  noticeTimer;
function notice(message, error = false) {
  $("notice").textContent = message;
  $("notice").className = error ? "error" : "";
  $("notice").hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => ($("notice").hidden = true), 8000);
}
async function api(path, options = {}) {
  const headers = {
    ...options.headers,
    Authorization: `Bearer ${token || ""}`,
  };
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.json);
    delete options.json;
  }
  const response = await fetch(`/api${path}`, {
    ...options,
    headers,
    signal: AbortSignal.timeout(60000),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    if (response.status === 401 && path !== "/login") logout();
    throw new Error(
      typeof error.detail === "string"
        ? error.detail
        : "Проверьте поля и повторите запрос",
    );
  }
  return response;
}
async function json(path, options) {
  return (await api(path, options)).json();
}
async function busy(form, action) {
  const buttons = [...form.querySelectorAll("button")];
  const states = buttons.map((b) => b.disabled);
  buttons.forEach((b) => (b.disabled = true));
  try {
    await action();
  } catch (error) {
    notice(error.message || "Нет связи с сервером", true);
  } finally {
    buttons.forEach((b, i) => (b.disabled = states[i]));
  }
}
function logout() {
  token = null;
  user = null;
  sessionStorage.removeItem("rddh-token");
  $("workspace").hidden = true;
  $("login-screen").hidden = false;
  $("modal").close();
}
function modal(title, body) {
  $("modal-title").textContent = title;
  $("modal-content").innerHTML = body;
  if (!$("modal").open) $("modal").showModal();
}
function kopecks(value) {
  const match = String(value)
    .trim()
    .replace(/\s/g, "")
    .match(/^(\d+)(?:[.,](\d{1,2}))?$/);
  if (!match) throw new Error("Укажите сумму с точностью до копейки");
  const amount =
    Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0"));
  if (!Number.isSafeInteger(amount) || amount <= 0)
    throw new Error("Сумма должна быть положительной");
  return amount;
}
function options(selected) {
  return (
    `<option value="">Выберите категорию</option>` +
    categories
      .map(
        (c) =>
          `<option value="${c.id}" ${c.id === selected ? "selected" : ""}>${escapeHTML(c.name)}${c.is_reimbursable ? "" : " · вне программы"}</option>`,
      )
      .join("")
  );
}
async function enter() {
  user = await json("/me");
  categories = await json("/categories");
  $("user-name").textContent = user.full_name;
  $("avatar").textContent = user.full_name.slice(0, 1);
  const accountant = user.role === "accountant";
  $("user-role").textContent = accountant ? "Бухгалтер" : "Сотрудник";
  $("nav-label").textContent = accountant
    ? "Заявки сотрудников"
    : "Мои расходы";
  $("section-label").textContent = accountant
    ? "КАБИНЕТ БУХГАЛТЕРА"
    : "ЛИЧНЫЙ КАБИНЕТ";
  $("registry-nav").hidden = !accountant;
  $("add-expense").hidden = accountant;
  $("workspace").hidden = false;
  $("login-screen").hidden = true;
  view = "expenses";
  await refresh();
}
async function refresh() {
  if (!user) return;
  const accountant = user.role === "accountant";
  document
    .querySelectorAll("[data-view]")
    .forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $("filters").hidden = view !== "expenses";
  $("add-expense").hidden = accountant && view !== "registries";
  $("add-expense").textContent =
    view === "registries" ? "+ Создать реестр" : "+ Добавить чек";
  if (view === "registries") {
    $("page-title").textContent = "Реестры выплат";
    $("page-description").textContent =
      "Одобренные расходы за период. Все суммы — до копейки.";
    $("list-title").textContent = "Реестры";
    const regs = await json("/registries");
    $("count").textContent = `${regs.length} реестров`;
    $("summary").innerHTML =
      stat("Всего реестров", regs.length, "Сохранены в системе") +
      stat(
        "К выплате",
        money(regs.reduce((s, r) => s + r.total_kopecks, 0)),
        "По сформированным реестрам",
      ) +
      stat("Экспорт", "CSV", "Включённые и исключённые расходы");
    $("content").innerHTML = regs.length
      ? `<div class="table-scroll"><table><thead><tr><th>Реестр</th><th>Период</th><th>К выплате</th></tr></thead><tbody>${regs.map((r) => `<tr data-registry="${r.id}"><td>Реестр №${r.id}</td><td>${date(r.period_start)} — ${date(r.period_end)}</td><td class="money">${money(r.total_kopecks)}</td></tr>`).join("")}</tbody></table></div>`
      : empty(
          "Реестров пока нет",
          "Сначала одобрите расходы, затем сформируйте реестр за нужный период.",
        );
    return;
  }
  $("page-title").textContent = accountant
    ? "Заявки сотрудников"
    : "Мои расходы";
  $("page-description").textContent = accountant
    ? "Проверьте спорные расходы и подготовьте выплаты."
    : "Все ваши заявки и их статусы — в одном месте.";
  $("list-title").textContent = "Заявки на компенсацию";
  expenses = await json("/expenses");
  const awaiting = expenses.filter((e) =>
    ["in_review", "submitted"].includes(e.status),
  );
  $("summary").innerHTML =
    stat("Всего заявок", expenses.length, "В вашем рабочем пространстве") +
    stat("На проверке", awaiting.length, "Ожидают решения бухгалтера") +
    stat(
      "Одобрено",
      money(
        expenses
          .filter((e) =>
            ["approved", "in_registry", "reimbursed"].includes(e.status),
          )
          .reduce((s, e) => s + (e.amount_kopecks || 0), 0),
      ),
      "Общая сумма одобренных чеков",
    );
  renderExpenses();
}
function stat(label, value, hint) {
  return `<div class="stat"><small>${escapeHTML(label)}</small><strong>${escapeHTML(value)}</strong><p>${escapeHTML(hint)}</p></div>`;
}
function empty(title, hint) {
  return `<div class="empty"><strong>${escapeHTML(title)}</strong>${escapeHTML(hint)}</div>`;
}
function renderExpenses() {
  const rows = expenses.filter(
    (e) => !$("status-filter").value || e.status === $("status-filter").value,
  );
  $("count").textContent = `${rows.length} заявок`;
  $("content").innerHTML = rows.length
    ? `<div class="table-scroll"><table><thead><tr><th>Расход / категория</th><th>${user.role === "accountant" ? "Сотрудник" : "Дата покупки"}</th><th>Сумма</th><th>Статус</th><th></th></tr></thead><tbody>${rows.map((e) => `<tr data-expense="${e.id}"><td><strong>${escapeHTML(e.merchant_raw || "Чек загружен")}</strong><small>${escapeHTML(e.category || (e.status === "processing" ? "Распознаём документ…" : "Категория требует проверки"))}</small></td><td>${escapeHTML(user.role === "accountant" ? e.employee_name : date(e.purchased_at))}</td><td class="money">${money(e.amount_kopecks)}</td><td>${badge(e.status)}</td><td>↗</td></tr>`).join("")}</tbody></table></div>`
    : empty(
        "Заявок пока нет",
        user.role === "employee"
          ? "Добавьте фото или PDF чека, чтобы подать расход на компенсацию."
          : "Здесь появятся заявки сотрудников.",
      );
}
function addExpense() {
  modal(
    "Добавить расходы",
    `<form id="upload-form"><div class="dropzone"><label>Фото или PDF чека<input type="file" name="files" accept="image/jpeg,image/png,application/pdf" multiple required></label><span class="muted">До 5 МБ на файл. Каждый файл станет отдельной заявкой.</span></div><p class="upload-result" id="upload-result"></p><button class="primary" type="submit">Загрузить и распознать</button></form><div class="tabs"><button id="missing-receipt">Нет чека</button><p class="muted">Такие расходы сохраняются отдельно и не попадают в выплату.</p></div>`,
  );
  $("upload-form").onsubmit = (e) => {
    e.preventDefault();
    busy(e.target, async () => {
      const results = [];
      let failures = 0;
      for (const file of e.target.elements.files.files) {
        try {
          if (file.size > 5242880) throw new Error("Размер больше 5 МБ");
          const data = new FormData();
          data.append("file", file);
          const row = await json("/expenses", { method: "POST", body: data });
          results.push(`${file.name}: заявка №${row.id} принята`);
        } catch (error) {
          failures++;
          results.push(`${file.name}: ${error.message}`);
        }
        $("upload-result").textContent = results.join("\n");
      }
      await refresh();
      if (!failures) {
        $("modal").close();
        notice("Чеки приняты. Статусы обновятся автоматически.");
      }
    });
  };
  $("missing-receipt").onclick = () => {
    modal(
      "Расход без чека",
      `<form id="missing-form"><label>Сумма, ₽<input name="amount" inputmode="decimal" required></label><label>Дата покупки<input name="purchased_at" type="date" required></label><label>Что произошло<textarea name="employee_comment" required minlength="3" maxlength="1000"></textarea></label><button class="primary">Сохранить без компенсации</button></form>`,
    );
    $("missing-form").onsubmit = (e) => {
      e.preventDefault();
      busy(e.target, async () => {
        const f = new FormData(e.target);
        await json("/expenses/no-receipt", {
          method: "POST",
          json: {
            amount_kopecks: kopecks(f.get("amount")),
            purchased_at: f.get("purchased_at"),
            employee_comment: f.get("employee_comment"),
          },
        });
        $("modal").close();
        await refresh();
      });
    };
  };
}
async function openExpense(id) {
  modal("Заявка", empty("Загружаем…", ""));
  const e = await json(`/expenses/${id}`);
  let body = `${badge(e.status)}<div class="detail-amount">${money(e.amount_kopecks)}</div>`;
  if (e.review_reason)
    body += `<div class="callout">${escapeHTML(e.review_reason)}</div>`;
  if (e.status === "processing")
    body += `<p>Распознаём чек. Закройте окно: список обновится автоматически. После распознавания можно проверить и исправить поля.</p>`;
  if (user.role === "employee" && e.status === "recognized") {
    body += `<form id="confirm-form" class="form-grid"><label class="wide">Продавец<input name="merchant_raw" value="${escapeHTML(e.merchant_raw)}" required maxlength="200"></label><label>Сумма, ₽<input name="amount" inputmode="decimal" value="${e.amount_kopecks == null ? "" : (e.amount_kopecks / 100).toFixed(2)}" required></label><label>Дата покупки<input name="purchased_at" type="date" value="${escapeHTML(e.purchased_at?.slice(0, 10))}" required></label><label class="wide">Категория<select name="category_id" required>${options(e.category_id)}</select></label><label class="wide">Комментарий<textarea name="employee_comment" maxlength="1000">${escapeHTML(e.employee_comment)}</textarea></label><button class="primary wide" type="submit">Подтвердить и отправить</button></form>`;
  } else {
    body += `<p><b>Продавец:</b> ${escapeHTML(e.merchant_raw || "—")}<br><b>Дата:</b> ${date(e.purchased_at)}<br><b>Комментарий:</b> ${escapeHTML(e.employee_comment || "—")}</p>`;
  }
  if (e.files.length)
    body += `<button id="view-file">Открыть оригинал чека ↗</button>`;
  if (
    user.role === "accountant" &&
    ["submitted", "in_review", "no_receipt"].includes(e.status)
  ) {
    body += `<form id="decision-form" class="tabs"><label>Основание решения<textarea name="reason" required minlength="3" maxlength="1000" placeholder="Укажите причину одобрения или отказа"></textarea></label>${e.items.length ? `<fieldset><legend>Позиции к компенсации</legend>${e.items.map((i) => `<label class="item-label"><input type="checkbox" name="item" value="${i.id}" checked>${escapeHTML(i.name)} · ${money(i.amount_kopecks)}</label>`).join("")}</fieldset>` : ""}<div class="actions"><button class="primary" name="decision" value="approved" ${e.no_receipt ? "disabled" : ""}>Одобрить</button><button class="danger" name="decision" value="rejected">Отклонить</button></div></form>`;
  }
  body += `<h2 class="tabs">История заявки</h2><ul class="timeline">${e.history.map((h) => `<li><b>${escapeHTML(statuses[h.to_status] || h.to_status)}</b><small>${new Date(h.at).toLocaleString("ru-RU")} · ${escapeHTML({ employee: "Сотрудник", accountant: "Бухгалтер", system: "Система" }[h.actor_kind])}</small><p>${escapeHTML(h.comment)}</p></li>`).join("")}</ul>`;
  if (e.runs.length)
    body += `<p class="muted">Прогонов распознавания: ${e.runs.length}. Последний: ${e.runs.at(-1).t_total_ms} мс${e.runs.at(-1).degraded ? " · требуется ручная проверка" : ""}.</p>`;
  modal(`Заявка №${id}`, body);
  if ($("confirm-form"))
    $("confirm-form").onsubmit = (ev) => {
      ev.preventDefault();
      busy(ev.target, async () => {
        const f = new FormData(ev.target);
        await json(`/expenses/${id}/submit`, {
          method: "POST",
          json: {
            merchant_raw: f.get("merchant_raw"),
            amount_kopecks: kopecks(f.get("amount")),
            purchased_at: f.get("purchased_at"),
            category_id: Number(f.get("category_id")),
            employee_comment: f.get("employee_comment"),
          },
        });
        $("modal").close();
        notice("Заявка отправлена бухгалтеру");
        await refresh();
      });
    };
  if ($("decision-form"))
    $("decision-form").onsubmit = (ev) => {
      ev.preventDefault();
      const status = ev.submitter.value;
      busy(ev.target, async () => {
        const f = new FormData(ev.target);
        await json(`/expenses/${id}/decision`, {
          method: "POST",
          json: {
            status,
            reason: f.get("reason"),
            included_item_ids: e.items.length
              ? f.getAll("item").map(Number)
              : null,
          },
        });
        $("modal").close();
        notice("Решение сохранено");
        await refresh();
      });
    };
  if ($("view-file"))
    $("view-file").onclick = () =>
      busy($("modal-content"), async () => {
        const response = await api(`/expenses/${id}/file`);
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener";
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
      });
}
function createRegistry() {
  modal(
    "Новый реестр выплат",
    `<form id="registry-form" class="form-grid"><label>Начало периода<input name="period_start" type="date" required></label><label>Конец периода<input name="period_end" type="date" required></label><p class="wide muted">Включаются одобренные расходы по дате покупки. По остальным сохраняется причина исключения.</p><button class="primary wide">Сформировать реестр</button></form>`,
  );
  $("registry-form").onsubmit = (e) => {
    e.preventDefault();
    busy(e.target, async () => {
      const f = new FormData(e.target);
      if (f.get("period_start") > f.get("period_end"))
        throw new Error("Проверьте границы периода");
      const r = await json("/registries", {
        method: "POST",
        json: Object.fromEntries(f),
      });
      $("modal").close();
      await refresh();
      await openRegistry(r.id);
    });
  };
}
async function openRegistry(id) {
  const r = await json(`/registries/${id}`);
  modal(
    `Реестр №${id}`,
    `<p>${date(r.period_start)} — ${date(r.period_end)}</p><div class="detail-amount">${money(r.total_kopecks)}</div><div class="table-scroll"><table><thead><tr><th>Расход</th><th>Сумма</th><th>Решение</th></tr></thead><tbody>${r.items.map((i) => `<tr><td>${escapeHTML(i.full_name)}<small>${escapeHTML(i.merchant_raw)}</small></td><td>${money(i.amount_kopecks)}</td><td>${i.included ? "Включён" + (i.exclusion_reason ? "<small>" + escapeHTML(i.exclusion_reason) + "</small>" : "") : escapeHTML(i.exclusion_reason)}</td></tr>`).join("")}</tbody></table></div><button class="primary" id="download-csv">Скачать CSV ↓</button>`,
  );
  $("download-csv").onclick = () =>
    busy($("modal-content"), async () => {
      const res = await api(`/registries/${id}/csv`);
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = `registry-${id}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
}
$("login-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.target, async () => {
    const data = await json("/login", {
      method: "POST",
      json: Object.fromEntries(new FormData(e.target)),
    });
    token = data.token;
    sessionStorage.setItem("rddh-token", token);
    e.target.elements.password.value = "";
    await enter();
  });
};
$("logout").onclick = logout;
$("close-modal").onclick = () => $("modal").close();
$("refresh").onclick = () => busy($("workspace"), refresh);
$("add-expense").onclick = () =>
  view === "registries" ? createRegistry() : addExpense();
$("status-filter").onchange = renderExpenses;
document.querySelectorAll("[data-view]").forEach(
  (b) =>
    (b.onclick = () => {
      view = b.dataset.view;
      refresh().catch((e) => notice(e.message, true));
    }),
);
$("content").onclick = (e) => {
  const row = e.target.closest("[data-expense],[data-registry]");
  if (row)
    (row.dataset.expense
      ? openExpense(Number(row.dataset.expense))
      : openRegistry(Number(row.dataset.registry))
    ).catch((error) => notice(error.message, true));
};
setInterval(() => {
  if (
    user &&
    view === "expenses" &&
    expenses.some((e) => e.status === "processing")
  )
    refresh().catch((e) => notice(e.message, true));
}, 3000);
if (token)
  enter().catch((e) => {
    logout();
    notice(e.message, true);
  });
