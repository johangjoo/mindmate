import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';

if (!existsSync('.env.local')) throw new Error('Local test configuration is missing');
process.loadEnvFile('.env.local');
const base = 'http://127.0.0.1:' + (process.env.PORT || '3107');
const userId = process.env.MOBILE_TEST_USER_ID;
const apiKey = process.env.MOBILE_TEST_API_KEY;
if (!userId || !apiKey) throw new Error('Test credentials are missing');
let cookie = '';
async function call(endpoint, method = 'GET', body) {
  const r = await fetch(base + '/api/v1/' + endpoint, {
    method, signal: AbortSignal.timeout(20000),
    headers: { 'Content-Type': 'application/json', 'X-Mindmate-Request': '1', ...(cookie ? { Cookie: cookie } : {}) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const raw = await r.text();
  assert.ok(!raw.includes(apiKey), 'Response must not contain credentials');
  assert.equal(r.status, 200, endpoint + ' failed with HTTP ' + r.status);
  const payload = JSON.parse(raw);
  assert.equal(payload.success, true);
  if (endpoint === 'auth/login') cookie = r.headers.get('set-cookie')?.split(';')[0] || '';
  return payload.data;
}
try {
  await call('auth/login', 'POST', { userId, apiKey });
  assert.ok(cookie);
  const profile = await call('profile');
  assert.equal(profile.userId, userId);
  const capabilities = await call('capabilities');
  const counts = {};
  for (const endpoint of ['facts', 'sessions', 'tasks']) {
    const rows = await call(endpoint);
    assert.ok(Array.isArray(rows));
    counts[endpoint] = rows.length;
  }
  const inspect = directory => {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const file = path.join(directory, entry.name);
      if (entry.isDirectory()) inspect(file);
      else assert.ok(!readFileSync(file).includes(Buffer.from(apiKey)), 'Build contains a credential');
    }
  };
  if (existsSync('dist')) inspect('dist');
  console.log(JSON.stringify({ authentication: 'passed', matchingUser: true, counts, capabilities, buildSecretCheck: existsSync('dist') ? 'passed' : 'not-built' }));
} finally {
  if (cookie) { await call('auth/logout', 'POST'); cookie = ''; }
}
