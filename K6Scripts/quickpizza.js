import http from 'k6/http';
import { check, sleep } from 'k6';
import tempo from 'https://jslib.k6.io/http-instrumentation-tempo/1.0.0/index.js';
import pyroscope from 'https://jslib.k6.io/http-instrumentation-pyroscope/1.0.1/index.js';

export const options = {

  // Default workload when no CLI parameters are supplied.
  vus: 1,
  duration: '10s',

  // Performance test acceptance criteria.
  thresholds: {

    // HTTP request failure rate must be below 1%.
    http_req_failed: ['rate<0.01'],

    // All functional validation checks must pass.
    checks: ['rate==1.0'],

  },
};

tempo.instrumentHTTP({ propagator: 'w3c' });
pyroscope.instrumentHTTP();

export default function () {
  const res = http.get('https://quickpizza.grafana.com', {
    tags: { name: 'QuickPizzaHome' },
  });

  check(res, {
    'status is 200': (r) => r.status === 200,
  });

  sleep(2);
}
