import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

// Маркеры и пароль учебного стенда не должны попасть в архив трассировки.
test.use({ trace: "off" });

test("@a11y оплата через nginx и API с потерей первого ответа", async ({
  page,
}) => {
  const keys = [];
  const statuses = [];
  await page.route("**/api/v1/payment-attempts", async (route) => {
    keys.push(route.request().headers()["idempotency-key"]);
    const response = await route.fetch();
    statuses.push(response.status());
    if (keys.length === 1) await route.abort("failed");
    else await route.fulfill({ response });
  });
  const html = await page.goto("/");
  expect(html.headers()["content-security-policy"]).toContain(
    "frame-ancestors 'none'",
  );
  expect(html.headers()["x-content-type-options"]).toBe("nosniff");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Электронная почта")).toBeFocused();
  await page.keyboard.type("resident@example.test");
  await page.keyboard.press("Tab");
  await page.keyboard.type(process.env.LAB_DEMO_PASSWORD);
  await page.keyboard.press("Enter");
  await expect(page.getByText("Лицевой счёт 101")).toBeVisible();
  const calculate = page.getByRole("button", { name: "Рассчитать оплату" });
  await expect(calculate).toBeVisible();
  for (let i = 0; i < 5; i++) await page.keyboard.press("Tab");
  await expect(calculate).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("checkbox")).toBeFocused();
  await expect(page.getByText("Получатель Учебная УО")).toBeVisible();
  await page.keyboard.press("Space");
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Начать тестовую оплату" }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  const retry = page.getByRole("button", { name: "Повторить" });
  await expect(retry).toBeVisible();
  await expect(calculate).toBeDisabled();
  await retry.press("Enter");
  await expect(page.getByText("Ожидает подтверждения")).toBeVisible();
  expect(statuses).toEqual([202, 202]);
  expect(keys[0]).toMatch(/^[a-f0-9-]{36}$/);
  expect(keys[1]).toBe(keys[0]);
  await expect(
    page.getByRole("button", { name: "Проверить статус" }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByText("Ожидает подтверждения")).toBeVisible();
  await page.getByRole("button", { name: "История оплат" }).press("Enter");
  await expect(page.getByText("2026-11 · Учебная УО")).toBeVisible();
  await expect(page.getByText("Ожидает подтверждения")).toHaveCount(1);
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(audit.violations).toEqual([]);
  const logout = page.waitForResponse(
    (r) =>
      r.request().method() === "DELETE" &&
      r.url().endsWith("/sessions/current"),
  );
  await page.getByRole("button", { name: "Выйти" }).press("Enter");
  expect((await logout).status()).toBe(204);
  await expect(page.getByLabel("Электронная почта")).toBeFocused();
});
