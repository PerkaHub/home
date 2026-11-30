import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createApi, validate } from "../src/api.js";

const spec = JSON.parse(
  readFileSync(new URL("../../docs/api/openapi.yaml", import.meta.url)),
);
const operations = Object.fromEntries(
  Object.values(spec.paths).flatMap((path) =>
    Object.values(path).map((op) => [op.operationId, op]),
  ),
);
const example = (name, status = "200") =>
  operations[name].responses[status].content["application/json"].example;
const send = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), { status, headers });
const pair = {
  access_token: "a1",
  refresh_token: "r1",
  token_type: "bearer",
  expires_in: 900,
};
const next = { ...pair, access_token: "a2", refresh_token: "r2" };
const unauthorized = { type: "urn:domprozrachno:problem:unauthorized" };
const call = (client) => client.call("currentAccount", "/v1/accounts/current");

for (const [operation, status] of [
  ["login", "201"],
  ["refresh", "201"],
  ["currentAccount", "200"],
  ["acceptInvitation", "201"],
  ["listCharges", "200"],
  ["listReports", "200"],
  ["listAttempts", "200"],
  ["getAttempt", "200"],
  ["createQuote", "201"],
  ["createAttempt", "202"],
]) {
  test("пример контракта " + operation, () => {
    const value = example(operation, status);
    assert.deepEqual(validate(operation, value), value);
  });
}

test("переименование номера счёта нарушает контракт", () => {
  const body = { ...example("currentAccount") };
  body.account_number = body.number;
  delete body.number;
  assert.throws(() => validate("currentAccount", body), { kind: "contract" });
});

test("неизвестное состояние оплаты допустимо", () => {
  assert.equal(
    validate("getAttempt", { ...example("getAttempt"), status: "future" })
      .status,
    "future",
  );
});

test("пустой список расходов допустим", () =>
  assert.deepEqual(validate("listReports", []), []));

test("сбой сети сохраняет возможность повторить запрос", async () => {
  const client = createApi({
    fetcher: async () => {
      throw new TypeError("network");
    },
  });
  await assert.rejects(call(client), { kind: "network", retryable: true });
});

test("посредник без JSON даёт понятный 504", async () => {
  const client = createApi({
    fetcher: async () => new Response("Gateway timeout", { status: 504 }),
  });
  await assert.rejects(call(client), { status: 504, retryable: true });
});

test("номер обращения сохраняется при несовпадении схемы", async () => {
  const client = createApi({
    fetcher: async () => send({}, 200, { "X-Request-Id": "test-12" }),
  });
  await assert.rejects(call(client), {
    requestId: "test-12",
    kind: "contract",
  });
});

test("параллельные ответы 401 используют одно обновление", async () => {
  let refreshes = 0;
  const client = createApi({
    fetcher: async (url, options) => {
      if (url.endsWith("/refreshes")) {
        refreshes += 1;
        return send(next, 201);
      }
      if (url.endsWith("/sessions")) return send(pair, 201);
      if (options.headers.Authorization === "Bearer a1")
        return send(unauthorized, 401);
      assert.equal(options.headers.Authorization, "Bearer a2");
      return send(example("currentAccount"));
    },
  });
  await client.login("resident@example.test", "demo");
  await Promise.all([call(client), call(client), call(client)]);
  assert.equal(refreshes, 1);
});

test("ошибка сети при обновлении сохраняет refresh", async () => {
  let refreshes = 0;
  const client = createApi({
    fetcher: async (url, options) => {
      if (url.endsWith("/refreshes")) {
        refreshes += 1;
        assert.equal(JSON.parse(options.body).refresh_token, "r1");
        if (refreshes === 1) throw new TypeError("network");
        return send(next, 201);
      }
      if (url.endsWith("/sessions")) return send(pair, 201);
      return options.headers.Authorization === "Bearer a2"
        ? send(example("currentAccount"))
        : send(unauthorized, 401);
    },
  });
  await client.login("resident@example.test", "demo");
  await assert.rejects(call(client), { kind: "network" });
  await call(client);
  assert.equal(refreshes, 2);
});

test("после выхода запрос выполняется без маркера", async () => {
  const client = createApi({
    fetcher: async (url, options) => {
      if (url.endsWith("/sessions")) return send(pair, 201);
      if (url.endsWith("/current") && options.method === "DELETE") {
        assert.equal(options.headers.Authorization, "Bearer a1");
        return new Response(null, { status: 204 });
      }
      assert.equal(options.headers.Authorization, undefined);
      return send(unauthorized, 401);
    },
  });
  await client.login("resident@example.test", "demo");
  await client.logout();
  await assert.rejects(call(client), { status: 401 });
});
