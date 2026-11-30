import http from "k6/http";
import { check } from "k6";

const base = __ENV.BASE_URL || "http://127.0.0.1:8080";
const accountId = __ENV.LAB_ACCOUNT_ID || "00000000-0000-4000-8000-000000000001";
const headers = { "Content-Type": "application/json" };

export const options = {
  scenarios: {
    readCharges: {
      executor: "constant-arrival-rate",
      rate: Number(__ENV.LAB_RATE || 20),
      timeUnit: "1s",
      duration: __ENV.LAB_DURATION || "5m",
      preAllocatedVUs: 12,
      maxVUs: 40,
    },
  },
  thresholds: { checks: ["rate==1"], http_req_duration: ["p(95)<500"], http_req_failed: ["rate<0.01"], dropped_iterations: ["count==0"] },
};

export function setup() {
  const response = http.post(base + "/v1/sessions", JSON.stringify({
    email: "resident@example.test", password: __ENV.LAB_DEMO_PASSWORD,
  }), { headers });
  if (response.status !== 201) throw new Error("Вход учебного жителя завершился с " + response.status);
  return { token: response.json("access_token") };
}

export default function (data) {
  const response = http.get(base + "/v1/accounts/" + accountId + "/charges?period=2026-11", {
    headers: { Authorization: "Bearer " + data.token },
  });
  check(response, { "прочитано начисление": (r) => r.status === 200 && r.json().length > 0 });
}
