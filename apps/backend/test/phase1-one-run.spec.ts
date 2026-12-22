// SCRUM-99. Run explicitly against an isolated, seeded local stack with real models.
// This test creates media and changes the stream and rules of its demo camera.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { setTimeout as pause } from 'node:timers/promises';
import { resolve } from 'node:path';

const base = new URL(process.env.E2E_BASE_URL || 'http://127.0.0.1:4000/api/v1/');
const expected = process.env.E2E_LABEL || 'fight';
const rules = [
  { label: 'fight', min_score: 0.70, min_duration_ms: 1000, cooldown_s: 60 },
  { label: 'fall', min_score: 0.65, min_duration_ms: 500, cooldown_s: 60 },
  { label: 'running', min_score: 0.70, min_duration_ms: 1000, cooldown_s: 30 },
  { label: 'fire', min_score: 0.60, min_duration_ms: 1000, cooldown_s: 300 },
];
const rule = rules.find(r => r.label === expected);
const pollBudget = Number(process.env.E2E_WAIT_MS || 600000); // Local test budget only.

async function until<T>(stage: string, attempt: () => Promise<T | undefined>): Promise<T> {
  const deadline = Date.now() + pollBudget;
  do {
    const value = await attempt();
    if (value !== undefined) return value;
    await pause(1000);
  } while (Date.now() < deadline);
  throw new Error('Test timed out waiting for ' + stage);
}

async function call(method: string, path: string, token = '', body?: object,
                    status = 200, extra: Record<string, string> = {}) {
  const headers: Record<string, string> = { ...extra };
  if (token) headers.Authorization = 'Bearer ' + token;
  if (body && !(body instanceof FormData)) headers['Content-Type'] = 'application/json';
  const res = await fetch(new URL(path, base), {
    method, headers, redirect: 'error',
    body: body instanceof FormData ? body : JSON.stringify(body),
  });
  assert.equal(res.status, status, method + ' ' + path + ' returned ' + res.status);
  const result = await res.json();
  assert.ok(result.data);
  return result.data;
}

async function login(role: string, email: string) {
  const data = await call('POST', 'auth/login', '', { email, password: process.env.E2E_PASSWORD });
  assert.equal(data.role, role);
  assert.ok(data.access_token);
  return data.access_token as string;
}

async function checkPlayback(value: string) {
  const signed = new URL(value);
  assert.ok(signed.searchParams.has('X-Amz-Signature'), 'Expected signed object URL');
  const anonymous = new URL(signed);
  anonymous.search = '';
  const denied = await fetch(anonymous, {redirect: 'error'});
  await denied.body?.cancel();
  assert.equal(denied.status, 403);
  const clip = await fetch(signed, {redirect: 'error'});
  assert.equal(clip.status, 200);
  assert.ok((await clip.arrayBuffer()).byteLength > 0);
}

async function run() {
  assert.equal(process.env.SHAWAF_E2E, 'disposable', 'Use only on an isolated demo stack');
  assert.ok(['127.0.0.1', 'localhost'].includes(base.hostname) && base.pathname === '/api/v1/');
  assert.ok(process.env.E2E_PASSWORD && rule && pollBudget > 0);
  const admin = await login('org_admin', 'admin@demo.local');
  const inv = await login('investigator', 'investigator@demo.local');
  const cameras = await call('GET', 'cameras', inv);
  const camera = process.env.E2E_CAMERA_ID || cameras.items[0]?.id;
  assert.ok(camera && cameras.items.some((c: {id: string}) => c.id === camera));
  const upload = await readFile(process.env.E2E_UPLOAD || resolve('../../deployment/fixtures/sample.mp4'));
  const form = new FormData();
  form.set('camera_id', camera);
  form.set('filename', 'phase1.mp4');
  form.set('content_type', 'video/mp4');
  form.set('expected_size_bytes', String(upload.length));
  form.set('file', new Blob([new Uint8Array(upload)], {type: 'video/mp4'}), 'phase1.mp4');
  const {video_id, upload_id} = await call('POST', 'uploads', admin, form, 201);
  const seal = () => call('PUT', 'uploads/' + upload_id + '/seal', admin, {}, 200,
                          {'Idempotency-Key': upload_id});
  const receipt = await seal();
  assert.ok(receipt.job_id && receipt.video_id === video_id);
  console.log('Sealed', video_id, receipt.job_id);
  await until('indexed video', async () => {
    const video = await call('GET', 'videos/' + video_id + '/status', inv);
    assert.notEqual(video.state, 'failed', 'Video processing failed');
    if (video.state !== 'ready') return;
    assert.ok(video.media_info.duration_ms > 0);
    return video;
  });
  assert.deepEqual(await seal(), receipt);
  console.log('Upload ready');
  const search = await call('POST', 'search', inv, {
    query_text: 'a person running', camera_ids: [camera], video_ids: [video_id],
    identity_reference: null, limit: 10,
  });
  assert.ok(search.search_id && search.results.length > 0);
  for (const [i, hit] of search.results.entries()) {
    assert.equal(hit.video_id, video_id);
    assert.equal(hit.rank, i + 1);
    assert.ok(!('score' in hit) && !('search_id' in hit));
    assert.ok(hit.playback_start_ms < hit.playback_end_ms);
  }
  const saved = await call('GET', 'search/' + search.search_id, inv);
  assert.deepEqual(saved.results, search.results);
  const history = await call('GET', 'search', inv);
  assert.ok(history.items.some((s: {search_id: string}) => s.search_id === search.search_id));
  console.log('Search reopened', search.search_id, search.results.length);
  const clipPath = 'search-results/' + search.results[0].result_id + '/clip';
  const queued = await call('POST', clipPath, inv, {}, 202);
  assert.equal(queued.state, 'queued');
  assert.match(queued.clip_job_id, /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i);
  const signed = await until('clip playback', async () => {
    const res = await fetch(new URL(clipPath, base), {
      method: 'POST', redirect: 'error', headers: {Authorization: 'Bearer ' + inv, 'Content-Type': 'application/json'}, body: '{}',
    });
    if (res.status === 202) {
      assert.deepEqual((await res.json()).data, queued);
      return;
    }
    assert.equal(res.status, 200);
    return (await res.json()).data.url as string;
  });
  await checkPlayback(signed);
  await checkPlayback((await call('GET', 'videos/' + video_id + '/playback-url', inv)).url);
  console.log('Signed playback passed');
  const prefix = 'cameras/' + camera + '/';
  await call('PUT', prefix + 'stream', admin, {mode: 'rtsp_pull', rtsp_url: null});
  await call('PUT', prefix + 'detection-rules', admin, {rules});
  const monitor = (action: string) => call('POST', prefix + 'monitoring/' + action, admin, {});
  const alerts = async () => (await call('GET', 'alerts', inv)).items
    .filter((a: {camera_id: string}) => a.camera_id === camera);
  const before = new Set((await alerts()).map((a: {alert_id: string}) => a.alert_id));
  const fresh = async () => (await alerts()).filter((a: {alert_id: string}) => !before.has(a.alert_id));
  try {
    const on = await monitor('start');
    assert.equal(on.monitoring, 'on');
    assert.deepEqual(await monitor('start'), on);
    const first = await until('fixture alert', async () => (await fresh())[0]);
    assert.equal(first.label, expected);
    assert.equal(first.status, 'new');
    // Replay the short positive fixture again within the configured cooldown.
    const observeMs = Number(process.env.E2E_OBSERVE_MS || 12000);
    assert.ok(observeMs > 0 && observeMs < rule.cooldown_s * 1000);
    await pause(observeMs);
    assert.deepEqual(await fresh(), [first]);
    console.log('One alert during replay', first.label, first.alert_id);
  } finally {
    const off = await monitor('stop');
    assert.equal(off.monitoring, 'off');
    assert.deepEqual(await monitor('stop'), off);
  }
  console.log(JSON.stringify({upload_ready: true, search_moments: saved.results.length, alerts: 1}));
}

run().catch(error => { console.error(error.message); process.exitCode = 1; });
