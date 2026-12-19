import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const spec = JSON.parse(
  readFileSync(new URL("../../../docs/api/openapi.yaml", import.meta.url)),
);
const operations = Object.fromEntries(
  Object.values(spec.paths).flatMap((path) =>
    Object.values(path).map((op) => [op.operationId, op]),
  ),
);
const example = (name, status = "200") =>
  operations[name].responses[status].content["application/json"].example;

async function signIn(page) {
  await page.goto("/");
  await page.getByLabel("Электронная почта").fill("resident@example.test");
  await page.getByLabel("Пароль", { exact: true }).fill("local-password");
  await page.getByRole("button", { name: "Войти", exact: true }).click();
}

async function mockAccount(page, extra = () => false) {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (await extra(route, path)) return;
    if (path.endsWith("/sessions"))
      await route.fulfill({ status: 201, json: example("login", "201") });
    else if (path.endsWith("/accounts/current"))
      await route.fulfill({ json: example("currentAccount") });
    else if (path.endsWith("/charges"))
      await route.fulfill({ json: example("listCharges") });
    else if (path.endsWith("/expense-reports"))
      await route.fulfill({ json: [] });
    else if (path.endsWith("/payment-attempts"))
      await route.fulfill({ json: example("listAttempts") });
    else
      await route.fulfill({
        status: 404,
        json: { type: "urn:domprozrachno:problem:not-found" },
      });
  });
}

test("@a11y вход с клавиатуры и чтение начисления, пустых расходов и истории", async ({
  page,
}) => {
  await mockAccount(page);
  await page.goto("/");
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("link", { name: "К основному содержанию" }),
  ).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Электронная почта")).toBeFocused();
  await page.keyboard.type("resident@example.test");
  await page.keyboard.press("Tab");
  await page.keyboard.type("local-password");
  await page.keyboard.press("Enter");
  await expect(page.getByText("Лицевой счёт 101")).toBeVisible();
  await page.getByText("Состав начисления").click();
  await expect(page.getByText("Вода · Счётчик")).toBeVisible();
  await page.getByRole("button", { name: "Расходы дома" }).click();
  await expect(
    page.getByText("Управляющая организация ещё не опубликовала отчёты."),
  ).toBeVisible();
  await page.getByRole("button", { name: "История оплат" }).click();
  await expect(page.getByText("Ожидает подтверждения")).toBeVisible();
  const report = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(report.violations).toEqual([]);
});

test("двойное действие сохраняет один ключ и показывает статус", async ({
  page,
}) => {
  const keys = [];
  await mockAccount(page, async (route, path) => {
    if (path.endsWith("/payment-quotes")) {
      await route.fulfill({ status: 201, json: example("createQuote", "201") });
      return true;
    }
    if (
      path.endsWith("/payment-attempts") &&
      route.request().method() === "POST"
    ) {
      keys.push(route.request().headers()["idempotency-key"]);
      await new Promise((resolve) => setTimeout(resolve, 250));
      await route.fulfill({
        status: 202,
        json: example("createAttempt", "202"),
      });
      return true;
    }
    return false;
  });
  await signIn(page);
  await page.getByRole("button", { name: "Рассчитать оплату" }).click();
  await page
    .getByRole("checkbox", { name: "Подтверждаю сумму и получателя" })
    .check();
  await page.getByRole("button", { name: "Начать тестовую оплату" }).dblclick();
  await expect(page.getByText("Ожидает подтверждения")).toBeVisible();
  expect(keys).toHaveLength(1);
  expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/);
});

test("ошибка и повтор чтения показывают номер обращения", async ({ page }) => {
  let first = true;
  await mockAccount(page, async (route, path) => {
    if (!path.endsWith("/charges") || !first) return false;
    first = false;
    await route.fulfill({
      status: 503,
      headers: { "X-Request-Id": "lab-eight" },
      json: {},
    });
    return true;
  });
  await signIn(page);
  await expect(page.getByRole("alert")).toHaveText(
    "Сервис временно недоступен.",
  );
  await expect(page.getByText("Номер обращения lab-eight")).toBeVisible();
  await page.getByRole("button", { name: "Повторить" }).click();
  await expect(page.getByText("Состав начисления")).toBeVisible();
});

test.describe("Компоненты кабинета", () => {
  async function respond(page, suffix, reply) {
    await mockAccount(page, async (route, path) => {
      if (!path.endsWith(suffix)) return false;
      await route.fulfill(reply);
      return true;
    });
    await signIn(page);
  }

  test("загрузка завершается показом результата", async ({ page }) => {
    let release;
    const wait = new Promise((resolve) => {
      release = resolve;
    });
    await mockAccount(page, async (_, path) => {
      if (path.endsWith("/charges")) await wait;
      return false;
    });
    await signIn(page);
    try {
      await expect(page.getByText("Загружаю…")).toBeVisible();
    } finally {
      release();
    }
    await expect(page.getByText("Состав начисления")).toBeVisible();
  });

  for (const [suffix, section, json, message] of [
    ["/charges", "Начисления", [], "Опубликованных начислений пока нет."],
    [
      "/expense-reports",
      "Расходы дома",
      [],
      "Управляющая организация ещё не опубликовала отчёты.",
    ],
    [
      "/payment-attempts",
      "История оплат",
      { items: [], next_cursor: null },
      "История оплат пуста.",
    ],
  ]) {
    test(section + " — пустой результат и обновление", async ({ page }) => {
      await respond(page, suffix, { json });
      if (section !== "Начисления")
        await page.getByRole("button", { name: section }).click();
      await expect(page.getByText(message)).toBeVisible();
      await page.getByRole("button", { name: "Обновить" }).click();
      await expect(page.getByText(message)).toBeVisible();
      await expect(page.getByRole("alert")).toHaveCount(0);
    });
  }

  test("нулевой отчёт отличается от пустого списка", async ({ page }) => {
    await respond(page, "/expense-reports", {
      json: [{ ...example("listReports")[0], amount_minor: 0, categories: [] }],
    });
    await page.getByRole("button", { name: "Расходы дома" }).click();
    await expect(page.getByText("Отчёт без расходов.")).toBeVisible();
  });

  test("неизвестный статус сохраняет историю на экране", async ({ page }) => {
    const json = structuredClone(example("listAttempts"));
    json.items[0].status = "new-state";
    await respond(page, "/payment-attempts", { json });
    await page.getByRole("button", { name: "История оплат" }).click();
    await expect(page.getByText("Неизвестное состояние")).toBeVisible();
  });

  test("курсор следующей страницы сохраняет режим подробной истории", async ({
    page,
  }) => {
    const json = { ...example("listAttempts"), next_cursor: "next+/=" };
    await respond(page, "/payment-attempts", { json });
    await page.getByRole("button", { name: "История оплат" }).click();
    const next = page.waitForRequest((r) => r.url().includes("cursor="));
    await page.getByRole("button", { name: "Следующая страница" }).click();
    const query = new URL((await next).url()).searchParams;
    expect(query.get("cursor")).toBe("next+/=");
    expect(query.get("include_details")).toBe("true");
  });

  test("ошибка контракта вместо пустого экрана", async ({ page }) => {
    const { number, ...rest } = example("currentAccount");
    await respond(page, "/accounts/current", {
      json: { ...rest, account_number: number },
      headers: { "X-Request-Id": "request-8" },
    });
    await expect(page.getByRole("alert")).toContainText("неожиданном формате");
    await expect(page.getByText("Номер обращения request-8")).toBeVisible();
    await expect(page.getByRole("button", { name: "Повторить" })).toHaveCount(
      0,
    );
  });

  test("ошибка формы относится к полю пароля", async ({ page }) => {
    await respond(page, "/sessions", {
      status: 422,
      json: {
        type: "urn:domprozrachno:problem:invalid-request",
        request_id: "form-8",
        errors: [{ pointer: "/password" }],
      },
    });
    const password = page.getByLabel("Пароль", { exact: true });
    await expect(password).toHaveAttribute("aria-invalid", "true");
    await expect(page.getByText("Номер обращения form-8")).toBeVisible();
    await expect(page.getByRole("button", { name: "Повторить" })).toHaveCount(
      0,
    );
    await password.fill("corrected");
    await expect(password).not.toHaveAttribute("aria-invalid", "true");
  });

  test("отказ во входе не предлагает второй вход", async ({ page }) => {
    await respond(page, "/sessions", {
      status: 401,
      json: { type: "urn:domprozrachno:problem:bad-credentials" },
    });
    await expect(page.getByRole("alert")).toContainText(
      "Проверьте электронную почту",
    );
    await expect(page.getByRole("button", { name: "Войти снова" })).toHaveCount(
      0,
    );
  });

  test("посредник вернул HTML вместо ответа API", async ({ page }) => {
    await respond(page, "/sessions", {
      status: 502,
      contentType: "text/html",
      body: "<h1>Bad gateway</h1>",
    });
    await expect(page.getByRole("alert")).toHaveText(
      "Сервис временно недоступен.",
    );
    await expect(page.getByRole("button", { name: "Повторить" })).toBeVisible();
  });

  test("приглашение открывает привязанный счёт", async ({ page }) => {
    let bound = false;
    await mockAccount(page, async (route, path) => {
      if (path.endsWith("/accounts/current") && !bound)
        await route.fulfill({ status: 404, json: {} });
      else if (path.endsWith("/memberships")) {
        bound = true;
        await route.fulfill({
          status: 201,
          json: example("acceptInvitation", "201"),
        });
      } else return false;
      return true;
    });
    await signIn(page);
    await page.getByLabel("Код приглашения").fill("demo-code");
    await page.getByRole("button", { name: "Привязать счёт" }).click();
    await expect(page.getByText("Лицевой счёт 101")).toBeVisible();
  });

  test("сумму нельзя отправить без согласия", async ({ page }) => {
    await respond(page, "/payment-quotes", {
      status: 201,
      json: example("createQuote", "201"),
    });
    await page.getByRole("button", { name: "Рассчитать оплату" }).click();
    await page.getByRole("button", { name: "Начать тестовую оплату" }).click();
    await expect(page.getByRole("checkbox")).toBeFocused();
    await expect(page.getByRole("checkbox")).not.toBeChecked();
  });

  test("действующая попытка исключает повторную оплату", async ({ page }) => {
    await respond(page, "/payment-quotes", {
      status: 409,
      json: { type: "urn:domprozrachno:problem:active-payment" },
    });
    await page.getByRole("button", { name: "Рассчитать оплату" }).click();
    await expect(page.getByRole("alert")).toContainText("уже есть попытка");
    await expect(page.getByRole("checkbox")).toHaveCount(0);
  });

  test("данные отчёта отображаются как текст", async ({ page }) => {
    const report = structuredClone(example("listReports")[0]);
    report.categories[0].name = "<strong>Уборка</strong>";
    await respond(page, "/expense-reports", { json: [report] });
    await page.getByRole("button", { name: "Расходы дома" }).click();
    await expect(page.getByText("<strong>Уборка</strong>")).toBeVisible();
  });

  test("@a11y вход, начисления и подтверждение доступны с клавиатуры", async ({
    page,
  }) => {
    await mockAccount(page, async (route, path) => {
      if (!path.endsWith("/payment-quotes")) return false;
      await route.fulfill({ status: 201, json: example("createQuote", "201") });
      return true;
    });
    async function audit() {
      const report = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      expect(report.violations).toEqual([]);
    }
    await page.goto("/");
    await audit();
    await signIn(page);
    const calculate = page.getByRole("button", { name: "Рассчитать оплату" });
    await expect(calculate).toBeVisible();
    await audit();
    await calculate.press("Enter");
    await expect(page.getByRole("checkbox")).toBeFocused();
    await audit();
  });
});
