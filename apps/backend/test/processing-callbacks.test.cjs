const assert = require('node:assert/strict');
const { createHash, createHmac, randomUUID } = require('node:crypto');
const { test } = require('node:test');
const { setTimeout: delay } = require('node:timers/promises');
const { Module } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');

const secret = 'test-callback-secret';
process.env.AI_TO_NEST_HMAC_SECRET = secret;

const { AppModule } = require('../dist/app.module');
const { LiveEventCallbacks } = require('../dist/alerts/live-event-callbacks');
const { ClipCallbacks } = require('../dist/clips/clip-callbacks');
const { ShawafExceptionFilter } = require('../dist/common/errors/shawaf-exception');
const { HmacModule } = require('../dist/common/hmac/hmac.module');
const { CallbackDatabase } = require('../dist/internal-callbacks/callback-database');
const { InternalCallbacksController } = require('../dist/internal-callbacks/internal-callbacks.controller');
const { InternalCallbacksService } = require('../dist/internal-callbacks/internal-callbacks.service');
const { ProcessingCallbacks } = require('../dist/videos/processing-callbacks');

const firstReceipt = { data: { accepted: true, duplicate: false } };
const duplicateReceipt = { data: { accepted: true, duplicate: true } };
const mediaInfo = { duration_ms: 1000, width: 1280, height: 720, fps: 25, codec: 'h264' };

async function startApp(t, module, configure) {
  const app = await NestFactory.create(module, { rawBody: true, logger: false });
  t.after(() => app.close());
  configure?.(app);
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.setGlobalPrefix('api/v1', { exclude: ['internal/{*path}'] });
  await app.listen(0, '127.0.0.1');
  const origin = await app.getUrl();

  const post = async (path, payload, signingSecret = secret) => {
    const body = JSON.stringify(payload);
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
  return { origin, post };
}

async function startProcessingApp(t, module) {
  const { post } = await startApp(t, module);
  return (jobId, kind, fields, signingSecret) => post(
    `/internal/v1/processing-jobs/${jobId}/${kind}`,
    { job_id: jobId, sequence: 1, sent_at: new Date().toISOString(), ...fields },
    signingSecret,
  );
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

  const post = await startProcessingApp(t, TestModule);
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

test('the integrated app verifies signatures and rejects unknown jobs', {
  skip: !process.env.SCRUM133_TEST_DATABASE_URL && 'Requires the disposable app schema',
}, async (t) => {
  const previousUrl = process.env.DATABASE_URL;
  t.after(() => {
    if (previousUrl === undefined) delete process.env.DATABASE_URL;
    else process.env.DATABASE_URL = previousUrl;
  });
  process.env.DATABASE_URL = process.env.SCRUM133_TEST_DATABASE_URL;
  const { post } = await startApp(t, AppModule);
  const jobId = randomUUID();
  const processingPath = `/internal/v1/processing-jobs/${jobId}/progress`;
  const processing = { job_id: jobId, sequence: 1, sent_at: new Date().toISOString(), stage: 'probe' };
  const invalid = await post(processingPath, processing, 'wrong-secret');
  assert.equal(invalid.status, 401);
  assert.equal(invalid.body.error.code, 'INVALID_SIGNATURE');
  const requests = [
    [processingPath, processing],
    [`/internal/v1/clip-jobs/${jobId}/status`, {
      clip_job_id: jobId, sequence: 1, state: 'ready', clip_ref: 'clips/test.mp4',
    }],
  ];
  for (const [path, body] of requests) {
    const unknown = await post(path, body);
    assert.equal(unknown.status, 404);
    assert.equal(unknown.body.error.code, 'JOB_NOT_FOUND');
  }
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
    const post = await startProcessingApp(t, DatabaseTestModule);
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

test('live and clip callbacks verify signatures, validate payloads and forward new deliveries once', async (t) => {
  const orgId = randomUUID();
  const otherOrgId = randomUUID();
  const cameraId = randomUUID();
  const otherCameraId = randomUUID();
  const clipJobId = randomUUID();
  const cameraOrganizations = new Map([[cameraId, orgId], [otherCameraId, otherOrgId]]);
  const receipts = new Set();
  const liveEvents = [];
  const clipUpdates = [];
  const tx = {
    camera: {
      async findUnique({ where }) {
        const organizationId = cameraOrganizations.get(where.id);
        return organizationId ? { organizationId } : null;
      },
    },
    callbackReceipt: {
      async createMany({ data, skipDuplicates }) {
        assert.equal(skipDuplicates, true);
        const key = JSON.stringify(data);
        if (receipts.has(key)) return { count: 0 };
        receipts.add(key);
        return { count: 1 };
      },
    },
  };
  class MediaCallbackTestModule {}
  Module({
    imports: [HmacModule],
    controllers: [InternalCallbacksController],
    providers: [
      InternalCallbacksService,
      { provide: CallbackDatabase, useValue: { $transaction: (work) => work(tx) } },
      {
        provide: LiveEventCallbacks,
        useValue: { async recordLiveEvent(body, transaction) {
          assert.equal(transaction, tx);
          liveEvents.push(body);
        } },
      },
      {
        provide: ClipCallbacks,
        useValue: { async applyStatus(body, transaction) {
          assert.equal(transaction, tx);
          clipUpdates.push(body);
        } },
      },
    ],
  })(MediaCallbackTestModule);

  const { post } = await startApp(t, MediaCallbackTestModule);
  const livePath = '/internal/v1/live-events';
  const clipPath = `/internal/v1/clip-jobs/${clipJobId}/status`;
  const event = {
    camera_id: cameraId,
    organization_id: orgId,
    label: 'fight',
    score: 0.9,
    external_event_id: 'same-event-id',
    sequence: 1,
    sent_at: new Date().toISOString(),
  };
  const ready = { clip_job_id: clipJobId, sequence: 1, state: 'ready', clip_ref: 'clips/test.mp4' };

  for (const [path, body] of [[livePath, event], [clipPath, ready]]) {
    const response = await post(path, body, 'wrong-secret');
    assert.equal(response.status, 401);
    assert.equal(response.body.error.code, 'INVALID_SIGNATURE');
  }
  assert.equal((await post(livePath, { ...event, label: 'unknown' })).status, 400);
  assert.equal((await post(clipPath, { ...ready, clip_job_id: randomUUID() })).status, 400);
  assert.equal((await post(clipPath, { ...ready, clip_ref: null })).status, 400);
  assert.equal(receipts.size, 0);

  const liveReplies = await Promise.all([post(livePath, event), post(livePath, event)]);
  assert.deepEqual(liveReplies.map(({ status }) => status), [200, 200]);
  assert.equal(liveReplies.filter(({ body }) => body.data.duplicate).length, 1);
  assert.deepEqual(liveEvents, [event]);
  const foreign = await post(livePath, { ...event, organization_id: otherOrgId });
  assert.equal(foreign.status, 404);
  assert.equal(foreign.body.error.code, 'CAMERA_NOT_FOUND');
  const otherEvent = { ...event, camera_id: otherCameraId, organization_id: otherOrgId };
  assert.deepEqual(await post(livePath, otherEvent), { status: 200, body: firstReceipt });
  assert.deepEqual(liveEvents, [event, otherEvent]);

  assert.deepEqual(await post(clipPath, ready), { status: 200, body: firstReceipt });
  assert.deepEqual(await post(clipPath, ready), { status: 200, body: duplicateReceipt });
  const failed = { ...ready, sequence: 2, state: 'failed', clip_ref: null };
  assert.deepEqual(await post(clipPath, failed), { status: 200, body: firstReceipt });
  assert.deepEqual(clipUpdates, [ready, failed]);
  assert.equal(receipts.size, 4);
});

test('live callbacks store one alert per organization and the alert list honors camera scope', {
  skip: !testDatabaseUrl && 'Set SCRUM133_TEST_DATABASE_URL to a disposable database with both migrations',
}, async (t) => {
  const database = new CallbackDatabase({ datasourceUrl: testDatabaseUrl });
  const organizations = [randomUUID(), randomUUID()];
  const sites = [randomUUID(), randomUUID()];
  const cameras = [randomUUID(), randomUUID(), randomUUID()];
  const eventId = randomUUID();
  const restrictedEventId = randomUUID();
  const previousUrl = process.env.DATABASE_URL;
  process.env.DATABASE_URL = testDatabaseUrl;
  t.after(() => {
    if (previousUrl === undefined) {
      delete process.env.DATABASE_URL;
    } else {
      process.env.DATABASE_URL = previousUrl;
    }
  });

  try {
    await database.$transaction([
      ...organizations.map((id) => database.organization.create({ data: { id, name: 'Test org', kind: 'test' } })),
      ...sites.map((id, index) => database.site.create({
        data: { id, organizationId: organizations[index], name: 'Test site' },
      })),
      ...cameras.map((id, index) => database.camera.create({
        data: {
          id, organizationId: organizations[index === 1 ? 1 : 0],
          siteId: sites[index === 1 ? 1 : 0], displayName: 'Test camera',
        },
      })),
    ]);
    const { origin, post } = await startApp(t, AppModule, (app) => {
      app.get(require('../dist/common/auth/camera-scope.service').CameraScopeService).resolveCameraIds =
        async () => ({ organization_id: organizations[0], camera_ids: [cameras[0]] });
    });
    const token = new (require('@nestjs/jwt').JwtService)().sign(
      { sub: randomUUID(), organization_id: organizations[0], role: 'investigator' },
      { secret: require('../dist/config/config').nestConfig.jwtSecret });
    const livePath = '/internal/v1/live-events';
    const event = {
      camera_id: cameras[0],
      organization_id: organizations[0],
      label: 'fight',
      score: 0.9,
      external_event_id: eventId,
      sequence: 1,
      sent_at: '2026-11-29T10:00:00.000Z',
    };
    const [first, second] = await Promise.all([
      post(livePath, event),
      post(livePath, { ...event, sequence: 2 }),
    ]);
    assert.deepEqual(first, { status: 200, body: firstReceipt });
    assert.deepEqual(second, { status: 200, body: firstReceipt });
    assert.deepEqual(await post(livePath, event), { status: 200, body: duplicateReceipt });
    assert.equal(await database.alert.count({ where: { organizationId: organizations[0], externalEventId: eventId } }), 1);

    assert.deepEqual(await post(livePath, {
      ...event, camera_id: cameras[1], organization_id: organizations[1],
    }), { status: 200, body: firstReceipt });
    assert.equal(await database.alert.count({ where: { externalEventId: eventId } }), 2);
    assert.deepEqual(await post(livePath, {
      ...event, camera_id: cameras[2], external_event_id: restrictedEventId,
    }), { status: 200, body: firstReceipt });

    const url = `${origin}/api/v1/alerts`;
    assert.equal((await fetch(url)).status, 401);
    const list = await fetch(url, { headers: { authorization: 'Bearer ' + token } });
    assert.equal(list.status, 200);
    const saved = await database.alert.findUniqueOrThrow({
      where: { organizationId_externalEventId: { organizationId: organizations[0], externalEventId: eventId } },
    });
    assert.deepEqual(await list.json(), { data: { items: [{
      alert_id: saved.alertId,
      camera_id: cameras[0],
      organization_id: organizations[0],
      label: event.label,
      external_event_id: eventId,
      opened_at: event.sent_at,
      status: 'new',
    }] } });
  } finally {
    await database.$transaction([
      database.callbackReceipt.deleteMany({ where: { resourceId: { in: [
        ...organizations.map((id) => `${id}:${eventId}`), `${organizations[0]}:${restrictedEventId}`,
      ] } } }),
      database.alert.deleteMany({ where: { organizationId: { in: organizations } } }),
      database.camera.deleteMany({ where: { id: { in: cameras } } }),
      database.site.deleteMany({ where: { id: { in: sites } } }),
      database.organization.deleteMany({ where: { id: { in: organizations } } }),
    ]);
    await database.$disconnect();
  }
});
