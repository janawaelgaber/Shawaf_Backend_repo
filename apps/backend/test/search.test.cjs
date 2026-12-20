const assert = require('node:assert/strict');
const { createHash, createHmac, randomUUID } = require('node:crypto');
const { once } = require('node:events');
const { createServer } = require('node:http');
const { test } = require('node:test');
const { NestFactory } = require('@nestjs/core');

const databaseUrl = process.env.SCRUM133_TEST_DATABASE_URL;

test('search sends only permitted ready videos and stores ranked hits without scores', {
  skip: !databaseUrl && 'Set SCRUM133_TEST_DATABASE_URL to a disposable PostgreSQL database with the app migrations',
}, async (t) => {
  const secret = 'test-search-secret';
  const [organizationId, foreignOrgId] = [randomUUID(), randomUUID()];
  const [siteId, foreignSiteId] = [randomUUID(), randomUUID()];
  const [grantedCamera, ungrantedCamera, foreignCamera] = [randomUUID(), randomUUID(), randomUUID()];
  const [ready, excluded, ungranted, foreign, queued] = Array.from({ length: 5 }, () => randomUUID());
  const organizations = [organizationId, foreignOrgId];
  const sites = [siteId, foreignSiteId];
  const cameras = [grantedCamera, ungrantedCamera, foreignCamera];
  const videoIds = [ready, excluded, ungranted, foreign, queued];
  const scope = { organization_id: organizationId, camera_ids: [grantedCamera] };
  const outbound = [];
  let inferenceUnavailable = false;
  const inference = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const bytes = Buffer.concat(chunks);
    const bodyHash = createHash('sha256').update(bytes).digest('hex');
    const digest = createHmac('sha256', secret)
      .update([request.headers['x-shawaf-timestamp'], request.method, request.url, bodyHash].join('\n'))
      .digest('hex');
    const valid = request.headers['x-shawaf-signature'] === `v1=${digest}`;
    outbound.push({ method: request.method, path: request.url, headers: request.headers, body: JSON.parse(bytes) });
    response.setHeader('Content-Type', 'application/json');
    if (!valid || inferenceUnavailable) {
      response.statusCode = valid ? 503 : 401;
      response.end(JSON.stringify({ error: { code: valid ? 'PIPELINE_UNAVAILABLE' : 'INVALID_SIGNATURE' } }));
      return;
    }
    response.end(JSON.stringify({ data: { hits: [
      { video_id: foreign, match_start_ms: 1000, match_end_ms: 2000, score: 0.99 },
      { video_id: ready, match_start_ms: 8500, match_end_ms: 9000, score: 0.45 },
      { video_id: excluded, match_start_ms: 1000, match_end_ms: 2000, score: 0.97 },
      { video_id: ready, match_start_ms: 1000, match_end_ms: 2000, score: 0.95 },
    ] } }));
  });
  inference.listen(0, '127.0.0.1');
  t.after(() => new Promise((resolve, reject) => inference.close((error) => error ? reject(error) : resolve())));
  await once(inference, 'listening');
  process.env.DATABASE_URL = databaseUrl;
  process.env.INFERENCE_BASE_URL = `http://127.0.0.1:${inference.address().port}`;
  process.env.NEST_TO_AI_HMAC_SECRET = secret;
  process.env.PLAYBACK_PAD_MS = '2000';

  const { AppModule } = require('../dist/app.module');
  const { ShawafExceptionFilter } = require('../dist/common/errors/shawaf-exception');
  const { CallbackDatabase } = require('../dist/internal-callbacks/callback-database');
  const database = new CallbackDatabase({ datasourceUrl: databaseUrl });
  t.after(() => database.$disconnect());
  const app = await NestFactory.create(AppModule, { rawBody: true, logger: false });
  t.after(() => app.close());
  const token = (organization_id) => 'Bearer ' + new (require('@nestjs/jwt').JwtService)().sign(
    { sub: randomUUID(), organization_id, role: 'investigator' },
    { secret: require('../dist/config/config').nestConfig.jwtSecret });
  app.get(require('../dist/common/auth/camera-scope.service').CameraScopeService).resolveCameraIds =
    async session => session.organization_id === organizationId
      ? scope : { organization_id: foreignOrgId, camera_ids: [foreignCamera] };
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.setGlobalPrefix('api/v1', { exclude: ['internal/{*path}'] });
  await app.listen(0, '127.0.0.1');
  const url = `${await app.getUrl()}/api/v1/search`;
  const requestId = randomUUID();
  const headers = {
    authorization: token(organizationId),
    'content-type': 'application/json',
    'x-request-id': requestId,
  };
  const request = { query_text: 'person running', video_ids: [ready, foreign, queued, ungranted], identity_reference: null };
  const post = (body, requestHeaders = headers) => fetch(url, {
    method: 'POST', headers: requestHeaders, body: JSON.stringify(body),
  });

  await database.$transaction([
    ...organizations.map((id) => database.organization.create({ data: { id, name: 'Search test', kind: 'test' } })),
    ...sites.map((id, index) => database.site.create({
      data: { id, organizationId: organizations[index], name: 'Search test' },
    })),
    ...cameras.map((id, index) => database.camera.create({
      data: {
        id, organizationId: index === 2 ? foreignOrgId : organizationId,
        siteId: index === 2 ? foreignSiteId : siteId, displayName: 'Fixture camera',
      },
    })),
    ...[grantedCamera, grantedCamera, ungrantedCamera, foreignCamera, grantedCamera]
      .map((cameraId, index) => database.video.create({
        data: {
          id: videoIds[index], cameraId, filename: 'test.mp4', contentType: 'video/mp4',
          sizeBytes: 1024n, mediaRef: 'videos/test.mp4', state: index === 4 ? 'queued' : 'ready',
          mediaInfo: { duration_ms: 10_000 },
        },
      })),
  ]);
  t.after(async () => {
    const queries = await database.searchQuery.findMany({ where: { organizationId }, select: { searchId: true } });
    await database.$transaction([
      database.searchResult.deleteMany({ where: { searchId: { in: queries.map(({ searchId }) => searchId) } } }),
      database.searchQuery.deleteMany({ where: { organizationId } }),
      database.video.deleteMany({ where: { id: { in: videoIds } } }),
      database.camera.deleteMany({ where: { id: { in: cameras } } }),
      database.site.deleteMany({ where: { id: { in: sites } } }),
      database.organization.deleteMany({ where: { id: { in: organizations } } }),
    ]);
    await database.$disconnect();
  });

  assert.equal((await post(request, { 'content-type': 'application/json' })).status, 401);
  const initialList = await fetch(url, { headers });
  assert.equal(initialList.status, 200);
  assert.deepEqual(await initialList.json(), { data: { items: [] } });
  const forbidden = await post({ ...request, camera_ids: [foreignCamera] });
  assert.equal(forbidden.status, 404);
  assert.equal((await forbidden.json()).error.code, 'CAMERA_NOT_FOUND');
  assert.equal(outbound.length, 0);

  const response = await post(request);
  assert.equal(response.status, 200);
  const { data: { search_id: searchId, results } } = await response.json();
  assert.equal(outbound.length, 1);
  assert.equal(outbound[0].method, 'POST');
  assert.equal(outbound[0].path, '/internal/v1/search');
  assert.equal(outbound[0].headers['x-shawaf-service'], 'backend');
  assert.equal(outbound[0].headers['x-request-id'], requestId);
  assert.deepEqual(outbound[0].body, {
    search_id: searchId, organization_id: organizationId, query_text: request.query_text,
    authorized_video_ids: [ready], identity_reference: null, include_tentative: true, limit: 10,
  });
  assert.equal(results.length, 2);
  assert.deepEqual(results, [
    { result_id: results[0].result_id, video_id: ready, match_start_ms: 8500, match_end_ms: 9000,
      playback_start_ms: 6500, playback_end_ms: 10_000, rank: 1 },
    { result_id: results[1].result_id, video_id: ready, match_start_ms: 1000, match_end_ms: 2000,
      playback_start_ms: 0, playback_end_ms: 4000, rank: 2 },
  ]);
  const stored = await database.searchQuery.findUniqueOrThrow({
    where: { searchId }, include: { results: { orderBy: { rank: 'asc' } } },
  });
  assert.equal(stored.organizationId, organizationId);
  assert.equal(stored.queryText, request.query_text);
  assert.deepEqual(stored.results, results.map((result) => ({
    resultId: result.result_id, searchId, videoId: result.video_id, matchStartMs: result.match_start_ms,
    matchEndMs: result.match_end_ms, playbackStartMs: result.playback_start_ms,
    playbackEndMs: result.playback_end_ms, rank: result.rank,
  })));

  // SCRUM-77: reopen the exact persisted moments without doing new inference or inserts.
  const list = await fetch(url, { headers });
  assert.equal(list.status, 200);
  assert.deepEqual((await list.json()).data.items, [{
    search_id: searchId, query_text: request.query_text, created_at: stored.createdAt.toISOString(),
  }]);
  const saved = await fetch(url + '/' + searchId, { headers });
  assert.equal(saved.status, 200);
  assert.deepEqual(await saved.json(), { data: { search_id: searchId, query_text: request.query_text, results } });
  const foreignSaved = await fetch(url + '/' + searchId, { headers: { authorization: token(foreignOrgId) } });
  assert.equal(foreignSaved.status, 404);
  assert.equal((await fetch(url + '/' + randomUUID(), { headers })).status, 404);
  assert.equal((await fetch(url + '/' + searchId)).status, 401);
  assert.equal(outbound.length, 1);
  assert.equal(await database.searchQuery.count({ where: { organizationId } }), 1);

  const empty = await post({ ...request, video_ids: [foreign] });
  assert.equal(empty.status, 200);
  const emptySearch = (await empty.json()).data;
  assert.deepEqual(emptySearch.results, []);
  assert.equal(outbound.length, 1);
  assert.equal(await database.searchResult.count({ where: { searchId: emptySearch.search_id } }), 0);
  const reopenedEmpty = await fetch(url + '/' + emptySearch.search_id, { headers });
  assert.deepEqual((await reopenedEmpty.json()).data.results, []);
  assert.equal(outbound.length, 1);
  assert.equal(await database.searchQuery.count({ where: { searchId: emptySearch.search_id } }), 1);

  inferenceUnavailable = true;
  assert.equal((await post(request)).status, 502);
  assert.equal(outbound.length, 2);
  assert.equal(await database.searchQuery.count({ where: { organizationId } }), 2);
});
