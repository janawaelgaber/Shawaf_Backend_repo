const assert = require('node:assert/strict');
const { createHash, createHmac, randomUUID } = require('node:crypto');
const { once } = require('node:events');
const { createServer } = require('node:http');
const { test } = require('node:test');
const { NestFactory } = require('@nestjs/core');

const secret = 'test-processing-job-secret';
const path = '/internal/v1/processing-jobs';
const job = {
  job_id: randomUUID(),
  organization_id: randomUUID(),
  video_id: randomUUID(),
  camera_id: randomUUID(),
  media_ref: 'videos/example/original.mp4',
  content_type: 'video/mp4',
  size_bytes: 4096,
  recorded_start_utc: null,
  pipeline_version: 'v1',
  attempt: 1,
  requested_at: '2026-11-03T10:00:00Z',
};
const acceptance = {
  data: {
    job_id: job.job_id,
    processing_run_id: randomUUID(),
    state: 'queued',
    accepted_at: '2026-11-03T10:00:01Z',
  },
};

test('the NestJS inference client submits signed processing jobs over HTTP', async (t) => {
  const requests = [];
  const replies = [];
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) {
      chunks.push(chunk);
    }
    const body = Buffer.concat(chunks);
    const headers = request.headers;
    requests.push({ body, headers, method: request.method, path: request.url });

    const bodyHash = createHash('sha256').update(body).digest('hex');
    const digest = createHmac('sha256', secret)
      .update([headers['x-shawaf-timestamp'], request.method, request.url, bodyHash].join('\n'))
      .digest('hex');
    const validSignature = headers['x-shawaf-signature'] === `v1=${digest}`;
    const reply = validSignature
      ? replies.shift() ?? [500, { error: { code: 'UNEXPECTED_REQUEST' } }]
      : [401, { error: { code: 'INVALID_SIGNATURE' } }];
    response.writeHead(reply[0], { 'Content-Type': 'application/json' });
    response.end(JSON.stringify(reply[1]));
  });
  server.listen(0, '127.0.0.1');
  t.after(() => new Promise((resolve, reject) => {
    server.close((error) => error ? reject(error) : resolve());
  }));
  await once(server, 'listening');

  process.env.NEST_TO_AI_HMAC_SECRET = secret;
  process.env.INFERENCE_BASE_URL = `http://127.0.0.1:${server.address().port}`;
  const { InferenceClient } = require('../dist/inference-client/inference.client');
  const { InferenceClientModule } = require('../dist/inference-client/inference-client.module');
  const { nestConfig } = require('../dist/config/config');
  const app = await NestFactory.createApplicationContext(InferenceClientModule, { logger: false });
  t.after(() => app.close());
  const client = app.get(InferenceClient);

  await t.test('202 and replay 200 return the same queued receipt', async () => {
    replies.push([202, acceptance], [200, acceptance]);
    const requestId = randomUUID();
    assert.deepEqual(await client.submitProcessingJob({ ...job, query_text: 'omit this' }, requestId), acceptance);
    assert.deepEqual(await client.submitProcessingJob(job, requestId), acceptance);
    const acceptedRequests = requests.splice(0);
    assert.equal(acceptedRequests.length, 2);
    for (const request of acceptedRequests) {
      assert.equal(request.method, 'POST');
      assert.equal(request.path, path);
      assert.equal(request.headers['x-shawaf-service'], 'backend');
      assert.equal(request.headers['x-request-id'], requestId);
      assert.match(request.headers['x-shawaf-timestamp'], /^\d+$/);
      assert.deepEqual(JSON.parse(request.body.toString()), job);
    }
  });

  await t.test('a receipt for another job is rejected', async () => {
    replies.push([202, { data: { ...acceptance.data, job_id: randomUUID() } }]);
    await assert.rejects(client.submitProcessingJob(job), (error) => error.getStatus() === 502);
    assert.equal(requests.splice(0).length, 1);
  });

  const unavailable = [503, { error: { code: 'PIPELINE_UNAVAILABLE' } }];
  await t.test('503 PIPELINE_UNAVAILABLE retries with the original signed body and request ID', async () => {
    replies.push(unavailable, [202, acceptance]);
    assert.deepEqual(await client.submitProcessingJob(job), acceptance);
    const retriedRequests = requests.splice(0);
    assert.equal(retriedRequests.length, 2);
    assert.deepEqual(retriedRequests[1].body, retriedRequests[0].body);
    assert.deepEqual(retriedRequests[1].headers, retriedRequests[0].headers);
  });

  await t.test('persistent 503 stops after three retries', async () => {
    replies.push(unavailable, unavailable, unavailable, unavailable);
    await assert.rejects(client.submitProcessingJob(job), (error) =>
      error.getStatus() === 503 && error.getResponse().code === 'PIPELINE_UNAVAILABLE',
    );
    assert.equal(requests.splice(0).length, 4);
  });

  await t.test('409 JOB_CONFLICT stops after the first request', async () => {
    replies.push([409, { error: { code: 'JOB_CONFLICT' } }]);
    await assert.rejects(client.submitProcessingJob(job), (error) =>
      error.getStatus() === 409 && error.getResponse().code === 'JOB_CONFLICT',
    );
    assert.equal(requests.splice(0).length, 1);
  });

  await t.test('an upstream signature rejection stops after the first request', async () => {
    nestConfig.nestToAiHmacSecret = 'incorrect-test-secret';
    try {
      await assert.rejects(client.submitProcessingJob(job), (error) =>
        error.getStatus() === 401 && error.getResponse().code === 'INVALID_SIGNATURE',
      );
      assert.equal(requests.splice(0).length, 1);
    } finally {
      nestConfig.nestToAiHmacSecret = secret;
    }
  });
});
