import test from "node:test";
import assert from "node:assert/strict";
import { validate } from "../../src/api.js";

const base = process.env.LAB_FRONTEND_URL;
const password = process.env.LAB_DEMO_PASSWORD;
if (!base || !password)
  throw Error(
    "Задайте LAB_FRONTEND_URL и LAB_DEMO_PASSWORD для учебного стенда.",
  );

test("ответы поставщика соответствуют схемам и требованиям кабинета жителя", async () => {
  let access;
  async function request(operation, path, status, body) {
    const method = operation === "logout" ? "DELETE" : body ? "POST" : "GET";
    const headers = {};
    if (body) headers["Content-Type"] = "application/json";
    if (access) headers.Authorization = "Bearer " + access;
    const response = await fetch(base + "/api/v1/" + path, {
      method,
      headers,
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(10000),
    });
    assert.equal(response.status, status, operation);
    assert.ok(response.headers.get("x-request-id"), operation);
    if (status === 204) return;
    return validate(operation, await response.json());
  }
  const login = await request("login", "sessions", 201, {
    email: "resident@example.test",
    password,
  });
  const fresh = await request("refresh", "sessions/refreshes", 201, {
    refresh_token: login.refresh_token,
  });
  assert.ok(fresh.refresh_token !== login.refresh_token);
  access = fresh.access_token;
  const account = await request("currentAccount", "accounts/current", 200);
  assert.equal(account.number, "101");
  const accountPath = "accounts/" + account.id;
  const charges = await request("listCharges", accountPath + "/charges", 200);
  assert.equal(charges[0].lines[0].service, "Вода");
  assert.equal(charges[0].amount_minor, 30000);
  assert.deepEqual(
    await request(
      "listReports",
      "houses/" + account.house_id + "/expense-reports",
      200,
    ),
    [],
  );
  const path = accountPath + "/payment-attempts";
  const history = await request(
    "listAttempts",
    path + "?include_details=true",
    200,
  );
  assert.equal(history.items.length, 1);
  assert.equal(history.next_cursor, null);
  const [payment] = history.items;
  assert.equal(payment.charge_period, charges[0].period);
  assert.equal(payment.recipient, "Учебная УО");
  assert.equal(payment.status, "pending");
  assert.equal(payment.total_minor, 30300);
  const basic = await request("listAttempts", path, 200);
  assert.equal(basic.items[0].id, payment.id);
  assert.ok(
    !("recipient" in basic.items[0]) && !("charge_period" in basic.items[0]),
  );
  assert.deepEqual(
    await request("getAttempt", "payment-attempts/" + payment.id, 200),
    basic.items[0],
  );
  await request("logout", "sessions/current", 204);
});
