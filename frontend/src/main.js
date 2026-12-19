import { api } from "./api.js";
import "./styles.css";

const main = document.querySelector("main");
const signOut = document.querySelector("#sign-out");
const currency = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
});
const statuses = {
  created: "Ожидает отправки",
  pending: "Ожидает подтверждения",
  succeeded: "Оплачено",
  rejected: "Отклонено",
};
let account;
let viewEpoch = 0;

function element(tag, text = "", className = "") {
  const result = document.createElement(tag);
  result.textContent = text;
  if (className) result.className = className;
  return result;
}

function button(text, handler, className = "") {
  const result = element("button", text, className);
  result.type = "button";
  result.addEventListener("click", handler);
  return result;
}

const money = (kopecks) => currency.format(kopecks / 100);
const formatStatus = (value) =>
  Object.hasOwn(statuses, value) ? statuses[value] : "Неизвестное состояние";

function showError(container, error, retry = null) {
  container.replaceChildren();
  const text = element("p", error.message, "error");
  text.setAttribute("role", "alert");
  container.append(text);
  if (error.requestId)
    container.append(
      element("p", "Номер обращения " + error.requestId, "muted"),
    );
  if (error.retryable && retry) container.append(button("Повторить", retry));
  if (error.status === 401 && !signOut.hidden) {
    container.append(button("Войти снова", renderLogin));
  }
}

function showFieldError(form, error, fallback) {
  let first;
  for (const issue of Array.isArray(error.fields) ? error.fields : []) {
    if (typeof issue?.pointer !== "string") continue;
    const control = form.elements.namedItem(issue.pointer.split("/").at(-1));
    if (!(control instanceof HTMLInputElement)) continue;
    first ??= control;
    control.setCustomValidity("Проверьте это поле.");
    control.setAttribute("aria-invalid", "true");
    control.addEventListener(
      "input",
      () => {
        control.setCustomValidity("");
        control.removeAttribute("aria-invalid");
      },
      {
        once: true,
      },
    );
  }
  first?.reportValidity();
  showError(fallback, error, () => form.requestSubmit());
}

function renderLogin() {
  viewEpoch += 1;
  account = undefined;
  main.replaceChildren(
    document.querySelector("#login-template").content.cloneNode(true),
  );
  signOut.hidden = true;
  const form = document.querySelector("#login");
  const notice = form.parentElement.querySelector(".notice");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const control = form.querySelector("button");
    if (control.disabled) return;
    control.disabled = true;
    notice.textContent = "Выполняю вход…";
    const values = new FormData(form);
    try {
      await api.login(values.get("email"), values.get("password"));
      signOut.hidden = false;
      await openAccount();
    } catch (error) {
      showFieldError(form, error, notice);
    } finally {
      control.disabled = false;
    }
  });
}

async function openAccount() {
  const epoch = ++viewEpoch;
  const panel = element("section", "", "panel");
  panel.append(element("h1", "Личный кабинет"), element("p", "Загружаю счёт…"));
  main.replaceChildren(panel);
  try {
    const found = await api.call("currentAccount", "/v1/accounts/current");
    if (epoch !== viewEpoch) return;
    account = found;
    renderAccount();
  } catch (error) {
    if (epoch !== viewEpoch) return;
    if (error.status === 404) renderMembership();
    else {
      panel.replaceChildren(element("h1", "Личный кабинет"));
      showError(panel.appendChild(element("div")), error, openAccount);
    }
  }
}

function renderMembership() {
  const section = element("section", "", "panel membership");
  section.append(element("h1", "Привязка лицевого счёта"));
  section.append(
    element("p", "Введите код приглашения от управляющей организации."),
  );
  const form = element("form");
  const label = element("label", "Код приглашения");
  label.htmlFor = "code";
  const input = element("input");
  Object.assign(input, {
    id: "code",
    name: "code",
    required: true,
    maxLength: 200,
  });
  const send = element("button", "Привязать счёт", "primary");
  const notice = element("div", "", "notice");
  notice.setAttribute("aria-live", "polite");
  form.append(label, input, send);
  section.append(form, notice);
  main.replaceChildren(section);
  input.focus();
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (send.disabled) return;
    send.disabled = true;
    notice.textContent = "Проверяю код…";
    const epoch = viewEpoch;
    try {
      await api.call("acceptInvitation", "/v1/memberships", {
        method: "POST",
        body: { code: input.value },
      });
      if (epoch === viewEpoch) await openAccount();
    } catch (error) {
      if (epoch === viewEpoch) showFieldError(form, error, notice);
    } finally {
      send.disabled = false;
    }
  });
}

function renderAccount() {
  main.replaceChildren(
    document.querySelector("#account-template").content.cloneNode(true),
  );
  document.querySelector("#account-number").textContent =
    "Лицевой счёт " + account.number;
  const tabs = [...main.querySelectorAll("[data-section]")];
  for (const tab of tabs)
    tab.addEventListener("click", () => {
      for (const item of tabs)
        item.setAttribute("aria-pressed", String(item === tab));
      void loadSection(tab.dataset.section);
    });
  main.focus();
  void loadSection("charges");
}

const sections = {
  charges: [
    "Начисления",
    "listCharges",
    () => "/v1/accounts/" + account.id + "/charges",
    "Опубликованных начислений пока нет.",
    showCharges,
  ],
  reports: [
    "Расходы дома",
    "listReports",
    () => "/v1/houses/" + account.house_id + "/expense-reports",
    "Управляющая организация ещё не опубликовала отчёты.",
    showReports,
  ],
  history: [
    "История оплат",
    "listAttempts",
    () =>
      "/v1/accounts/" + account.id + "/payment-attempts?include_details=true",
    "История оплат пуста.",
    showHistory,
  ],
};

async function loadSection(name, cursor = null) {
  const epoch = ++viewEpoch;
  const [title, operation, path, empty, render] = sections[name];
  const panel = document.querySelector("#workspace");
  const heading = element("h2", title);
  heading.id = "view-title";
  const content = element("div");
  panel.replaceChildren(heading, content);
  content.setAttribute("aria-busy", "true");
  content.append(element("p", "Загружаю…"));
  try {
    const data = await api.call(
      operation,
      path() + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""),
    );
    if (epoch !== viewEpoch) return;
    content.replaceChildren();
    if ((Array.isArray(data) ? data : data.items).length === 0) {
      content.append(
        element("p", empty),
        button("Обновить", () => loadSection(name)),
      );
    } else {
      render(content, data);
    }
  } catch (error) {
    if (epoch === viewEpoch)
      showError(content, error, () => loadSection(name, cursor));
  } finally {
    content.removeAttribute("aria-busy");
  }
}

function rows(container, data, render) {
  const list = element("ul", "", "entries");
  for (const record of data) {
    const item = element("li", "", "entry");
    render(item, record);
    list.append(item);
  }
  container.append(list);
}

function titleRow(item, title, amount) {
  const top = element("div", "", "row");
  top.append(element("h3", title), element("strong", money(amount)));
  item.append(top);
}

function showCharges(container, charges) {
  rows(container, charges, (item, charge) => {
    titleRow(item, charge.period, charge.amount_minor);
    const list = element("ul");
    for (const line of charge.lines) {
      list.append(
        element(
          "li",
          line.service + " · " + line.basis + " · " + money(line.amount_minor),
        ),
      );
    }
    const details = element("details");
    details.append(element("summary", "Состав начисления"), list);
    const offer = element("div");
    const open = button(
      "Рассчитать оплату",
      () => showQuote(charge.id, offer, open),
      "primary",
    );
    item.append(details, element("div", " "), open, offer);
  });
}

function showReports(container, reports) {
  rows(container, reports, (item, report) => {
    titleRow(item, report.period, report.amount_minor);
    if (!report.categories.length)
      item.append(element("p", "Отчёт без расходов."));
    else {
      const list = element("ul");
      for (const category of report.categories) {
        list.append(
          element("li", category.name + " · " + money(category.amount_minor)),
        );
      }
      item.append(list);
    }
  });
}

function showHistory(container, page) {
  rows(container, page.items, (item, attempt) => {
    titleRow(item, formatStatus(attempt.status), attempt.total_minor);
    if (attempt.charge_period && attempt.recipient)
      item.append(
        element("p", attempt.charge_period + " · " + attempt.recipient),
      );
    item.append(
      element("p", new Date(attempt.created_at).toLocaleString("ru-RU")),
    );
    if (attempt.reconciliation_required)
      item.append(
        element("p", "Платёж проходит дополнительную сверку.", "muted"),
      );
  });
  if (page.next_cursor)
    container.append(
      button("Следующая страница", () =>
        loadSection("history", page.next_cursor),
      ),
    );
}

async function showQuote(id, offer, control) {
  control.disabled = true;
  offer.replaceChildren(element("p", "Рассчитываю условия…", "notice"));
  try {
    const quote = await api.call(
      "createQuote",
      "/v1/charges/" + id + "/payment-quotes",
      { method: "POST" },
    );
    renderQuote(offer, quote, control);
  } catch (error) {
    showError(offer, error, () => showQuote(id, offer, control));
  } finally {
    control.disabled = false;
  }
}

function renderQuote(offer, quote, calculate) {
  const box = element("div", "", "terms");
  const summary = element(
    "p",
    "Начисление " +
      money(quote.amount_minor) +
      " · Комиссия " +
      money(quote.fee_minor) +
      " · Итого " +
      money(quote.total_minor),
  );
  const form = element("form");
  const label = element("label");
  const agree = element("input");
  Object.assign(agree, { type: "checkbox", name: "consent", required: true });
  label.append(agree, " Подтверждаю сумму и получателя");
  const send = element("button", "Начать тестовую оплату", "primary");
  const result = element("div", "", "notice");
  result.setAttribute("aria-live", "polite");
  form.append(label, send);
  box.append(
    element("h3", "Условия оплаты"),
    summary,
    element("p", "Получатель " + quote.recipient),
    form,
    result,
  );
  offer.replaceChildren(box);
  agree.focus();
  let key;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (send.disabled) return;
    send.disabled = true;
    calculate.disabled = true;
    key ||= globalThis.crypto.randomUUID();
    result.replaceChildren(element("p", "Отправляю…"));
    try {
      const payment = await api.call("createAttempt", "/v1/payment-attempts", {
        method: "POST",
        key,
        body: { quote_id: quote.id, consent: agree.checked },
      });
      form.hidden = true;
      renderAttempt(result, payment);
    } catch (error) {
      showFieldError(form, error, result);
      send.disabled = false;
      if (!error.retryable) calculate.disabled = false;
    }
  });
}

function renderAttempt(target, payment) {
  target.replaceChildren(element("p", formatStatus(payment.status)));
  if (payment.payment_url) {
    const url = URL.canParse(payment.payment_url)
      ? new URL(payment.payment_url)
      : null;
    if (
      url?.protocol === "https:" ||
      (url?.protocol === "http:" &&
        ["127.0.0.1", "localhost"].includes(url.hostname))
    ) {
      const link = element("a", "Открыть тестовую форму");
      link.href = url.href;
      link.rel = "noreferrer";
      target.append(link, " ");
    }
  }
  const refresh = async () => {
    target.replaceChildren(element("p", "Проверяю статус…"));
    try {
      const next = await api.call(
        "getAttempt",
        "/v1/payment-attempts/" + payment.id,
      );
      renderAttempt(target, next);
    } catch (error) {
      showError(target, error, refresh);
    }
  };
  const checkStatus = button("Проверить статус", refresh);
  target.append(checkStatus);
  checkStatus.focus();
}

signOut.addEventListener("click", () => {
  void api.logout().catch(() => undefined);
  renderLogin();
  main.querySelector("input")?.focus();
});
renderLogin();
