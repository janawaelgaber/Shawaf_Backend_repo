const assert = require('node:assert/strict');
const { createHash, createHmac, randomUUID } = require('node:crypto');
const { test } = require('node:test');
const { setTimeout: delay } = require('node:timers/promises');
const { Module } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');

const secret = 'test-callback-secret';
process.env.AI_TO_NEST_HMAC_SECRET = secret;

const { AppModule } = require('../dist/app.module');
const { ShawafExceptionFilter } = require('../dist/common/errors/shawaf-exception');
const { HmacModule } = require('../dist/common/hmac/hmac.module');
const { CallbackDatabase } = require('../dist/internal-callbacks/callback-database');
const { InternalCallbacksController } = require('../dist/internal-callbacks/internal-callbacks.controller');
const { InternalCallbacksService } = require('../dist/internal-callbacks/internal-callbacks.service');
const { ProcessingCallbacks } = require('../dist/videos/processing-callbacks');

const firstReceipt = { data: { accepted: true, duplicate: false } };
const duplicateReceipt = { data: { accepted: true, duplicate: true } };
const mediaInfo = { duration_ms: 1000, width: 1280, height: 720, fps: 25, codec: 'h264' };

async function startApp(t, module) {
  const app = await NestFactory.create(module, { rawBody: true, logger: false });
  t.after(() => app.close());
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.setGlobalPrefix('api/v1', { exclude: ['internal/{*path}'] });
  await app.listen(0, '127.0.0.1');
  const origin = await app.getUrl();

  return async (jobId, kind, fields, signingSecret = secret) => {
    const path = `/internal/v1/processing-jobs/${jobId}/${kind}`;
    const body = JSON.stringify({ job_id: jobId, sequence: 1, sent_at: new Date().toISOString(), ...fields });
    const timestamp = String(Math.floor(Date.now() / 1000));
    const bodyHash = createHash('sha256').update(body).digest('hex');
    const signature = createHmac('sha256', signingSecret)
      .update([timestamp, 'POST', path, bodyHash].join('\n'))
      .digest('hex');
    const response = await fetch(origin + path, {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        'x-shawaf-service': 'inference',
        'x-shawaf-timestamp': timestamp,
        'x-shawaf-signature': `v1=${signature}`,
      },
      body,
    });
    return { status: response.status, body: await response.json() };
  };
}

test('signed processing callbacks apply once and roll back unsuccessful deliveries', async (t) => {
  const jobId = randomUUID();
  const failedJobId = randomUUID();
  const videos = new Map([[jobId, { state: 'queued' }], [failedJobId, { state: 'queued' }]]);
  const receipts = new Set();
  const changes = [];
  let queue = Promise.resolve();
  let failNextWrite = false;
  const database = {
    $transaction(work) {
      const result = queue.then(async () => {
        const inserted = new Set();
        const updates = new Map();
        const tx = {
          callbackReceipt: {
            async createMany({ data, skipDuplicates }) {
              assert.equal(skipDuplicates, true);
              assert.equal(data.source, 'inference');
              assert.equal(data.resourceType, 'processing_job');
              const key = JSON.stringify(data);
              if (receipts.has(key)) return { count: 0 };
              inserted.add(key);
              return { count: 1 };
            },
          },
          updateVideo(id, video) {
            if (!videos.has(id)) return false;
            updates.set(id, video);
            if (failNextWrite) {
              failNextWrite = false;
              throw new Error('Test transaction failure');
            }
            return true;
          },
        };
        const value = await work(tx);
        inserted.forEach((key) => receipts.add(key));
        updates.forEach((video, id) => {
          videos.set(id, video);
          changes.push(id);
        });
        return value;
      });
      queue = result.catch(() => {});
      return result;
    },
  };
  const processing = {
    async markCompleted(body, tx) {
      return tx.updateVideo(body.job_id, { state: 'ready', media_info: body.media_info });
    },
    async markFailed(body, tx) {
      return tx.updateVideo(body.job_id, { state: 'failed', media_info: null, stage: body.failed_stage });
    },
    async applyProgress(body, tx) {
      return tx.updateVideo(body.job_id, { state: 'running', stage: body.stage });
    },
  };
  class TestModule {}
  Module({
    imports: [HmacModule],
    controllers: [InternalCallbacksController],
    providers: [
      InternalCallbacksService,
      { provide: CallbackDatabase, useValue: database },
      { provide: ProcessingCallbacks, useValue: processing },
    ],
  })(TestModule);

  const post = await startApp(t, TestModule);
  const invalid = await post(jobId, 'completed', { media_info: mediaInfo }, 'wrong-secret');
  assert.equal(invalid.status, 401);
  assert.equal(invalid.body.error.code, 'INVALID_SIGNATURE');
  const mismatched = await post(jobId, 'progress', { job_id: failedJobId, stage: 'probe' });
  assert.equal(mismatched.status, 400);
  assert.equal(mismatched.body.error.code, 'VALIDATION_FAILED');
  assert.equal(receipts.size, 0);

  assert.deepEqual(await post(jobId, 'progress', { stage: 'index' }), { status: 200, body: firstReceipt });
  assert.deepEqual(videos.get(jobId), { state: 'running', stage: 'index' });

  const completed = { sequence: 2, media_info: { ...mediaInfo, score: 0.8 } };
  const results = await Promise.all([post(jobId, 'completed', completed), post(jobId, 'completed', completed)]);
  assert.deepEqual(results.map((result) => result.status), [200, 200]);
  assert.deepEqual(results.map((result) => result.body).sort((a, b) =>
    Number(a.data.duplicate) - Number(b.data.duplicate)), [firstReceipt, duplicateReceipt]);
  assert.deepEqual(videos.get(jobId), { state: 'ready', media_info: mediaInfo });
  assert.deepEqual(await post(jobId, 'failed', { sequence: 2, failed_stage: 'probe', error: 'replay' }), {
    status: 200,
    body: duplicateReceipt,
  });
  assert.equal(changes.length, 2);

  const unknown = await post(randomUUID(), 'progress', { stage: 'probe' });
  assert.equal(unknown.status, 404);
  assert.equal(unknown.body.error.code, 'JOB_NOT_FOUND');
  assert.equal(receipts.size, 2);

  const failed = { failed_stage: 'probe', error: 'Bad media' };
  failNextWrite = true;
  assert.equal((await post(failedJobId, 'failed', failed)).status, 500);
  assert.equal(receipts.size, 2);
  assert.deepEqual(videos.get(failedJobId), { state: 'queued' });
  assert.deepEqual(await post(failedJobId, 'failed', failed), { status: 200, body: firstReceipt });
  assert.deepEqual(videos.get(failedJobId), { state: 'failed', media_info: null, stage: 'probe' });
});

test('the real app mounts the guarded callbacks and reports an unavailable video service', async (t) => {
  const post = await startApp(t, AppModule);
  const jobId = randomUUID();
  const invalid = await post(jobId, 'progress', { stage: 'probe' }, 'wrong-secret');
  assert.equal(invalid.status, 401);
  assert.equal(invalid.body.error.code, 'INVALID_SIGNATURE');
  const unavailable = await post(jobId, 'progress', { stage: 'probe' });
  assert.equal(unavailable.status, 503);
  assert.equal(unavailable.body.error.code, 'PIPELINE_UNAVAILABLE');
});

const testDatabaseUrl = process.env.SCRUM133_TEST_DATABASE_URL;
test('PostgreSQL commits one video update for two concurrent signed callbacks', {
  skip: !testDatabaseUrl && 'Set SCRUM133_TEST_DATABASE_URL to a disposable database with the app schema',
}, async (t) => {
  const database = new CallbackDatabase({ datasourceUrl: testDatabaseUrl });
  const jobId = randomUUID();
  const organizationId = randomUUID();
  const siteId = randomUUID();
  const cameraId = randomUUID();
  const videoId = randomUUID();
  let writes = 0;
  const processing = {
    async markCompleted(body, tx) {
      assert.equal(body.job_id, jobId);
      // Keep the receipt uncommitted while the other request reaches PostgreSQL.
      await delay(200);
      await tx.video.update({
        where: { id: videoId },
        data: { state: 'ready', mediaInfo: body.media_info },
      });
      writes += 1;
      return true;
    },
  };
  class DatabaseTestModule {}
  Module({
    imports: [HmacModule],
    controllers: [InternalCallbacksController],
    providers: [
      InternalCallbacksService,
      { provide: CallbackDatabase, useValue: database },
      { provide: ProcessingCallbacks, useValue: processing },
    ],
  })(DatabaseTestModule);

  try {
    await database.$transaction([
      database.organization.create({ data: { id: organizationId, name: 'Callback fixture', kind: 'test' } }),
      database.site.create({ data: { id: siteId, organizationId, name: 'Fixture site' } }),
      database.camera.create({ data: { id: cameraId, organizationId, siteId, displayName: 'Fixture camera' } }),
      database.video.create({
        data: {
          id: videoId,
          cameraId,
          filename: 'fixture.mp4',
          contentType: 'video/mp4',
          sizeBytes: 4096n,
          mediaRef: 'videos/fixture.mp4',
          state: 'queued',
        },
      }),
    ]);
    const post = await startApp(t, DatabaseTestModule);
    const callback = { media_info: mediaInfo, sent_at: new Date().toISOString() };
    const results = await Promise.all([
      post(jobId, 'completed', callback),
      post(jobId, 'completed', callback),
    ]);

    assert.deepEqual(results.map(({ status }) => status), [200, 200]);
    assert.equal(results.filter(({ body }) => body.data.duplicate).length, 1);
    assert.equal(results.filter(({ body }) => body.data.accepted).length, 2);
    assert.equal(writes, 1);
    assert.equal(await database.callbackReceipt.count({ where: { resourceId: jobId } }), 1);
    const video = await database.video.findUniqueOrThrow({ where: { id: videoId } });
    assert.equal(video.state, 'ready');
    assert.deepEqual(video.mediaInfo, mediaInfo);
  } finally {
    await database.$transaction([
      database.callbackReceipt.deleteMany({ where: { resourceId: jobId } }),
      database.video.deleteMany({ where: { id: videoId } }),
      database.camera.deleteMany({ where: { id: cameraId } }),
      database.site.deleteMany({ where: { id: siteId } }),
      database.organization.deleteMany({ where: { id: organizationId } }),
    ]);
    await database.$disconnect();
  }
});
