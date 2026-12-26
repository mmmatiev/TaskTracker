import http from "k6/http";
import { check } from "k6";

const mode = __ENV.MODE || "unspecified";

export const options = {
  thresholds: {
    checks: ["rate==1"],
    http_req_failed: ["rate==0"],
  },
  scenarios: {
    api: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "15s", target: 5 },
        { duration: "30s", target: 20 },
        { duration: "15s", target: 0 },
      ],
    },
  },
  tlsAuth: [
    {
      // От каталога скрипта: deploy/defense/.local. CA сервера — SSL_CERT_FILE.
      cert: open(__ENV.K6_CERT || "../../.local/mcp/client.crt"),
      key: open(__ENV.K6_KEY || "../../.local/mcp/client.key"),
    },
  ],
  summaryTrendStats: ["avg", "min", "med", "max", "p(95)", "count"],
};

export default function () {
  const response = http.get("https://localhost:9443/api/v1/demo/hello");
  check(response, {
    "hello-world": (item) => item.status === 200 && String(item.body).indexOf("hello-world") >= 0,
  });
}

export function handleSummary(data) {
  const reqs = data.metrics.http_reqs ? data.metrics.http_reqs.values : {};
  const duration = data.metrics.http_req_duration ? data.metrics.http_req_duration.values : {};
  const failed = data.metrics.http_req_failed ? data.metrics.http_req_failed.values : {};
  const report = {
    mode,
    count: reqs.count ?? null,
    rps: reqs.rate ?? null,
    p95_ms: duration["p(95)"] ?? null,
    error_rate: failed.rate ?? null,
    check_rate: data.metrics.checks?.values?.rate ?? null,
  };
  return { stdout: JSON.stringify(report) + "\n" };
}
