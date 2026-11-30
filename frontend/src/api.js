import * as validators from "./schemas.generated.js";

const publicOperations = new Set(["login", "refresh"]);
const messages = {
  "bad-credentials": "Проверьте электронную почту и пароль.",
  unauthorized: "Сеанс истёк. Войдите ещё раз.",
  "not-found": "Запрошенные сведения недоступны.",
  "invalid-request": "Проверьте данные в форме.",
  "quote-expired": "Условия оплаты изменились. Запросите новую сумму.",
  "active-payment": "По начислению уже есть попытка оплаты.",
  "rate-limit": "Слишком много попыток входа. Повторите позднее.",
  "invitation-used": "Приглашение уже принято.",
};

export class ClientError extends Error {
  constructor(
    message,
    {
      requestId = "",
      status = 0,
      retryable = false,
      kind = "",
      fields = [],
    } = {},
  ) {
    super(message);
    Object.assign(this, { requestId, status, retryable, kind, fields });
  }
}

export function validate(operation, data) {
  const check = validators[operation];
  if (!check) return data;
  if (!check(data))
    throw new ClientError("Сервис вернул ответ в неожиданном формате.", {
      kind: "contract",
    });
  return data;
}

export function createApi({
  fetcher = globalThis.fetch,
  timeout = 10_000,
} = {}) {
  let pair = null;
  let refreshInProgress = null;
  let generation = 0;

  async function call(operation, path, options = {}, retried = false) {
    const { method = "GET", body, key } = options;
    const access = pair?.access_token;
    const session = generation;
    const headers = { Accept: "application/json, application/problem+json" };
    if (access && !publicOperations.has(operation))
      headers.Authorization = "Bearer " + access;
    if (key) headers["Idempotency-Key"] = key;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let response;
    try {
      response = await fetcher("/api" + path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: AbortSignal.timeout(timeout),
      });
    } catch (error) {
      const timedOut =
        error?.name === "TimeoutError" || error?.name === "AbortError";
      throw new ClientError(
        timedOut
          ? "Сервис не ответил вовремя."
          : "Не удалось связаться с сервисом.",
        { retryable: true, kind: timedOut ? "timeout" : "network" },
      );
    }

    if (
      response.status === 401 &&
      !retried &&
      pair &&
      !publicOperations.has(operation) &&
      operation !== "logout" &&
      generation === session
    ) {
      if (pair.access_token === access) await renew(session);
      if (generation === session && pair)
        return call(operation, path, options, true);
    }

    if (response.status === 204) return undefined;
    const requestId = response.headers.get("X-Request-Id") || "";
    let data;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const kind = String(data?.type || "")
        .split(":")
        .at(-1);
      const message =
        messages[kind] ||
        (response.status >= 500
          ? "Сервис временно недоступен."
          : "Запрос отклонён. Проверьте данные.");
      throw new ClientError(message, {
        status: response.status,
        requestId,
        kind,
        fields: data?.errors || [],
        retryable: [429, 502, 503, 504].includes(response.status),
      });
    }
    try {
      return validate(operation, data);
    } catch (error) {
      if (error instanceof ClientError) error.requestId = requestId;
      throw error;
    }
  }

  async function renew(session) {
    if (refreshInProgress) return refreshInProgress;
    const refreshToken = pair.refresh_token;
    const pending = call(
      "refresh",
      "/v1/sessions/refreshes",
      { method: "POST", body: { refresh_token: refreshToken } },
      true,
    );
    refreshInProgress = pending;
    try {
      const next = await pending;
      if (generation === session) pair = next;
    } catch (error) {
      if (generation === session && error.status === 401) pair = null;
      throw error;
    } finally {
      if (refreshInProgress === pending) refreshInProgress = null;
    }
  }

  return {
    call,
    async login(email, password) {
      const next = await call("login", "/v1/sessions", {
        method: "POST",
        body: { email, password },
      });
      generation += 1;
      refreshInProgress = null;
      pair = next;
    },
    async logout() {
      const request = call(
        "logout",
        "/v1/sessions/current",
        { method: "DELETE" },
        true,
      );
      generation += 1;
      refreshInProgress = null;
      pair = null;
      await request;
    },
  };
}

export const api = createApi();
