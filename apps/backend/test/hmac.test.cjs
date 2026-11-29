const assert = require('node:assert/strict');
const { createHash, createHmac, randomUUID } = require('node:crypto');
const { test } = require('node:test');
const { Controller, Module, Post, UseGuards } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');
const vector = require('../../../ai/contracts/fixtures/hmac_test_vector.json');

const callbackSecret = 'test-callback-secret';
process.env.NEST_TO_AI_HMAC_SECRET = vector.secret;
process.env.AI_TO_NEST_HMAC_SECRET = callbackSecret;

const { HmacModule } = require('../dist/common/hmac/hmac.module');
const { InferenceSignatureGuard } = require('../dist/common/hmac/inference-signature.guard');
const { signInferenceRequest, verifyInferenceSignature } = require('../dist/common/hmac/hmac.util');
const { ShawafExceptionFilter } = require('../dist/common/errors/shawaf-exception');

function callbackSignature(secret, timestamp, method, path, body) {
  const bodyHash = createHash('sha256').update(body).digest('hex');
  const digest = createHmac('sha256', secret)
    .update([timestamp, method, path, bodyHash].join('\n'))
    .digest('hex');
  return `v1=${digest}`;
}

test('outbound headers match the signature computed by ai.contracts.hmac for the shared vector', () => {
  const requestId = randomUUID();
  const headers = signInferenceRequest(
    vector.method,
    vector.path,
    Buffer.from(vector.raw_body),
    requestId,
    vector.timestamp,
  );
  assert.deepEqual(headers, {
    'X-Shawaf-Timestamp': vector.timestamp,
    'X-Shawaf-Signature': 'v1=7a352e672f0377d75fbbd2a1de447e03b976d83722a426855fd4daecd2519394',
    'X-Shawaf-Service': 'backend',
    'X-Request-Id': requestId,
  });
});

test('the callback timestamp can differ by at most 300 seconds in either direction', () => {
  const { timestamp, method, path, raw_body: rawBody } = vector;
  const body = Buffer.from(rawBody);
  const signature = callbackSignature(callbackSecret, timestamp, method, path, body);
  for (const skew of [-301, -300, 300, 301]) {
    assert.equal(
      verifyInferenceSignature(method, path, body, timestamp, signature, Number(timestamp) + skew),
      Math.abs(skew) <= 300,
    );
  }
});

test('a guarded NestJS callback authenticates raw bytes and rejects invalid credentials', async (t) => {
  const path = '/internal/v1/test-callback';
  let accepted = 0;
  class TestCallbackController {
    receive() {
      accepted += 1;
      return { accepted: true };
    }
  }
  Controller(path)(TestCallbackController);
  UseGuards(InferenceSignatureGuard)(TestCallbackController);
  Post()(
    TestCallbackController.prototype,
    'receive',
    Object.getOwnPropertyDescriptor(TestCallbackController.prototype, 'receive'),
  );

  class TestCallbackModule {}
  Module({ imports: [HmacModule], controllers: [TestCallbackController] })(TestCallbackModule);

  const app = await NestFactory.create(TestCallbackModule, { rawBody: true, logger: false });
  t.after(() => app.close());
  app.useGlobalFilters(new ShawafExceptionFilter());
  await app.listen(0, '127.0.0.1');

  const body = '{ "a": 1 }';
  const timestamp = String(Math.floor(Date.now() / 1000));
  const signature = callbackSignature(callbackSecret, timestamp, 'POST', path, body);
  const headers = {
    'content-type': 'application/json',
    'x-shawaf-service': 'inference',
    'x-shawaf-timestamp': timestamp,
    'x-shawaf-signature': signature,
  };
  const url = `${await app.getUrl()}${path}?ignored=yes`;
  const valid = await fetch(url, { method: 'POST', headers, body });
  assert.equal(valid.status, 201);
  assert.deepEqual(await valid.json(), { accepted: true });

  const wrongSignature = callbackSignature(vector.secret, timestamp, 'POST', path, body);
  const invalidRequests = [
    { headers: { ...headers, 'x-shawaf-signature': wrongSignature }, body },
    { headers: { ...headers, 'x-shawaf-service': 'backend' }, body },
    { headers: { ...headers, 'x-shawaf-signature': 'v1=not-hex' }, body },
    { headers, body: '{"a":1}' },
  ];
  for (const request of invalidRequests) {
    const response = await fetch(url, { method: 'POST', ...request });
    assert.equal(response.status, 401);
    assert.equal((await response.json()).error.code, 'INVALID_SIGNATURE');
  }
  assert.equal(accepted, 1);
});
