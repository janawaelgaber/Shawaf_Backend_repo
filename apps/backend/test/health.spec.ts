import 'reflect-metadata';
import { INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import { HealthModule } from '../src/health/health.module';
import { PrismaService } from '../src/prisma/prisma.service';
import { StorageService } from '../src/storage/storage.service';

describe('public health checks', () => {
  const query = jest.fn().mockResolvedValue([]);
  const checkReady = jest.fn().mockResolvedValue(undefined);
  let app: INestApplication;
  let base: string;

  beforeAll(async () => {
    const module = await Test.createTestingModule({ imports: [HealthModule] })
      .overrideProvider(PrismaService).useValue({ $queryRaw: query })
      .overrideProvider(StorageService).useValue({ checkReady })
      .compile();
    app = module.createNestApplication();
    app.setGlobalPrefix('api/v1');
    await app.listen(0);
    base = (await app.getUrl()) + '/api/v1/health/';
  });
  afterAll(() => app.close());

  it('reports liveness independently of the storage services', async () => {
    const res = await fetch(base + 'live');
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ data: { status: 'ok' } });
  });

  it('reports both dependencies when reachable', async () => {
    const res = await fetch(base + 'ready');
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ data: { database: 'up', storage: 'up' } });
  });

  it.each(['database', 'storage'])('reports a failed %s independently', async failed => {
    (failed === 'database' ? query : checkReady).mockRejectedValueOnce(new Error('offline'));
    const res = await fetch(base + 'ready');
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ data: { database: 'up', storage: 'up', [failed]: 'down' } });
  });
});
