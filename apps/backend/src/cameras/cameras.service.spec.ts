import 'reflect-metadata';
import { plainToInstance } from 'class-transformer';
import { validate } from 'class-validator';
import { describe, expect, it, vi } from 'vitest';
import { CamerasService } from './cameras.service';
import { UpsertDetectionRulesDto, UpsertStreamDto } from './dto/stream.dto';

const ORG = '11111111-1111-4111-8111-111111111111';
const CAMERA = '22222222-2222-4222-8222-222222222222';

const FIVE_RULES = [
  { label: 'fight', min_score: 0.7, min_duration_ms: 1000, cooldown_s: 60 },
  { label: 'fall', min_score: 0.65, min_duration_ms: 500, cooldown_s: 60 },
  { label: 'running', min_score: 0.7, min_duration_ms: 1000, cooldown_s: 30 },
  { label: 'crowd_formation', min_score: 0.6, min_duration_ms: 3000, cooldown_s: 120 },
  { label: 'fire', min_score: 0.6, min_duration_ms: 1000, cooldown_s: 300 },
];

type Row = {
  cameraId: string; mode: string; rtspUrl: string | null;
  configVersion: number; monitoring: string; rules: unknown;
};

/** In-memory camera_streams with the same create/update semantics the service relies on. */
function setup(options: { cameraInOrg?: boolean } = {}) {
  const rows = new Map<string, Row>();
  const apply = (row: Row, data: Record<string, unknown>) => {
    for (const [key, value] of Object.entries(data)) {
      if (key === 'configVersion' && typeof value === 'object') {
        row.configVersion += (value as { increment: number }).increment;
      } else {
        (row as Record<string, unknown>)[key] = value;
      }
    }
    return { ...row };
  };
  const prisma = {
    camera: {
      findFirst: vi.fn().mockResolvedValue(options.cameraInOrg === false ? null : { id: CAMERA }),
    },
    cameraStream: {
      createMany: vi.fn(async ({ data }: { data: Row }) => {
        if (rows.has(data.cameraId)) return { count: 0 };
        rows.set(data.cameraId, {
          cameraId: data.cameraId, mode: data.mode, rtspUrl: data.rtspUrl,
          configVersion: 1, monitoring: 'off', rules: [],
        });
        return { count: 1 };
      }),
      update: vi.fn(async ({ where, data }: { where: { cameraId: string }; data: Record<string, unknown> }) =>
        apply(rows.get(where.cameraId)!, data)),
      updateMany: vi.fn(async ({ where, data }: {
        where: { cameraId: string; monitoring: { not: string } };
        data: Record<string, unknown>;
      }) => {
        const row = rows.get(where.cameraId);
        if (!row || row.monitoring === where.monitoring.not) return { count: 0 };
        apply(row, data);
        return { count: 1 };
      }),
      findUniqueOrThrow: vi.fn(async ({ where }: { where: { cameraId: string } }) => ({ ...rows.get(where.cameraId)! })),
    },
  };
  return { service: new CamerasService(prisma as never), prisma, rows };
}

describe('SCRUM-119 camera stream', () => {
  it('returns exactly the SCRUM-86 stream fields', async () => {
    const { service } = setup();
    const stream = await service.upsertStream(ORG, CAMERA, { mode: 'rtsp_pull', rtsp_url: 'rtsp://cam.local/1' });

    expect(Object.keys(stream).sort()).toEqual(
      ['camera_id', 'config_version', 'mode', 'monitoring', 'rtsp_url', 'rules'],
    );
    expect(stream).toMatchObject({ camera_id: CAMERA, mode: 'rtsp_pull', rtsp_url: 'rtsp://cam.local/1', monitoring: 'off', rules: [] });
  });

  it('accepts push mode and a null rtsp_url (fixture case)', async () => {
    const { service } = setup();
    await expect(service.upsertStream(ORG, CAMERA, { mode: 'push', rtsp_url: null }))
      .resolves.toMatchObject({ mode: 'push', rtsp_url: null });
    await expect(service.upsertStream(ORG, CAMERA, { mode: 'rtsp_pull' }))
      .resolves.toMatchObject({ mode: 'rtsp_pull', rtsp_url: null });
  });

  it('rejects an rtsp_url on push mode and a non-rtsp URL', async () => {
    const { service } = setup();
    await expect(service.upsertStream(ORG, CAMERA, { mode: 'push', rtsp_url: 'rtsp://x' }))
      .rejects.toMatchObject({ response: { code: 'VALIDATION_FAILED' } });
    await expect(service.upsertStream(ORG, CAMERA, { mode: 'rtsp_pull', rtsp_url: 'http://x' }))
      .rejects.toMatchObject({ response: { code: 'VALIDATION_FAILED' } });
  });

  it('returns 404 for a camera in another organization', async () => {
    const { service, prisma } = setup({ cameraInOrg: false });
    await expect(service.upsertStream(ORG, CAMERA, { mode: 'push', rtsp_url: null })).rejects.toMatchObject({ status: 404 });
    expect(prisma.cameraStream.createMany).not.toHaveBeenCalled();
  });
});

describe('SCRUM-119 detection rules', () => {
  it('saves the five rules and returns a bumped config_version', async () => {
    const { service } = setup();
    const before = await service.upsertStream(ORG, CAMERA, { mode: 'push', rtsp_url: null });
    const saved = await service.upsertDetectionRules(ORG, CAMERA, { rules: FIVE_RULES });

    expect(saved.config_version).toBe(before.config_version + 1);
    expect(saved.rules).toEqual(FIVE_RULES);
  });

  it('saves rules before any stream exists, with rtsp_url null', async () => {
    const { service } = setup();
    await expect(service.upsertDetectionRules(ORG, CAMERA, { rules: FIVE_RULES.slice(0, 1) }))
      .resolves.toMatchObject({ rtsp_url: null, config_version: 2, rules: FIVE_RULES.slice(0, 1) });
  });

  it('returns LIVE_EVENT_LABEL_UNKNOWN for an unknown label and saves nothing', async () => {
    const { service, prisma } = setup();
    await expect(service.upsertDetectionRules(ORG, CAMERA, {
      rules: [{ label: 'loitering', min_score: 0.5, min_duration_ms: 0, cooldown_s: 0 }],
    })).rejects.toMatchObject({ status: 400, response: { code: 'LIVE_EVENT_LABEL_UNKNOWN' } });
    expect(prisma.cameraStream.update).not.toHaveBeenCalled();
  });

  it('rejects a duplicate label', async () => {
    const { service } = setup();
    await expect(service.upsertDetectionRules(ORG, CAMERA, { rules: [FIVE_RULES[0], FIVE_RULES[0]] }))
      .rejects.toMatchObject({ response: { code: 'VALIDATION_FAILED' } });
  });

  it('stores only the four rule fields', async () => {
    const { service, rows } = setup();
    await service.upsertDetectionRules(ORG, CAMERA, {
      rules: [{ ...FIVE_RULES[0], extra: 'dropped' } as never],
    });
    expect(rows.get(CAMERA)!.rules).toEqual([FIVE_RULES[0]]);
  });
});

describe('SCRUM-119 monitoring', () => {
  it('start twice stays on, keeps one row, and bumps config_version once', async () => {
    const { service, rows } = setup();
    const first = await service.setMonitoring(ORG, CAMERA, 'on');
    const second = await service.setMonitoring(ORG, CAMERA, 'on');

    expect(first).toMatchObject({ monitoring: 'on', rtsp_url: null });
    expect(second).toEqual(first);
    expect(rows.size).toBe(1);
  });

  it('stop twice stays off; a real change bumps config_version', async () => {
    const { service } = setup();
    const on = await service.setMonitoring(ORG, CAMERA, 'on');
    const off = await service.setMonitoring(ORG, CAMERA, 'off');
    const offAgain = await service.setMonitoring(ORG, CAMERA, 'off');

    expect(off.monitoring).toBe('off');
    expect(off.config_version).toBe(on.config_version + 1);
    expect(offAgain).toEqual(off);
  });
});

describe('SCRUM-119 request validation', () => {
  it('accepts push with rtsp_url null and rejects an unknown mode', async () => {
    expect(await validate(plainToInstance(UpsertStreamDto, { mode: 'push', rtsp_url: null }))).toHaveLength(0);
    expect(await validate(plainToInstance(UpsertStreamDto, { mode: 'webrtc', rtsp_url: null }))).not.toHaveLength(0);
  });

  it('rejects more than five rules and out-of-range values', async () => {
    const tooMany = plainToInstance(UpsertDetectionRulesDto, { rules: [...FIVE_RULES, FIVE_RULES[0]] });
    expect(await validate(tooMany)).not.toHaveLength(0);
    const badScore = plainToInstance(UpsertDetectionRulesDto, { rules: [{ ...FIVE_RULES[0], min_score: 2 }] });
    expect(await validate(badScore)).not.toHaveLength(0);
  });
});
