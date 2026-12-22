import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { nestConfig } from '../config/config';
import { InferenceClient } from '../inference-client/inference.client';
import { ClipsService } from './clips.service';

const ORG = '11111111-1111-4111-8111-111111111111';
const CAMERA = '22222222-2222-4222-8222-222222222222';
const VIDEO = '33333333-3333-4333-8333-333333333333';
const RESULT = '44444444-4444-4444-8444-444444444444';
const CLIP_JOB = '55555555-5555-4555-8555-555555555555';
const CLIP_REF = `clips/${VIDEO}/8000-19000-h264_720p.mp4`;
const scope = { organization_id: ORG, camera_ids: [CAMERA] };

// SCRUM-69 saved values. The pad is already inside playback_*; nothing here may change them.
const savedResult = {
  resultId: RESULT,
  videoId: VIDEO,
  playbackStartMs: 8000,
  playbackEndMs: 19000,
  video: { cameraId: CAMERA, mediaRef: `videos/${VIDEO}/original.mp4` },
};

type Clip = { clipJobId: string; state: string; clipRef: string | null };

function setup(options: { result?: typeof savedResult | null; clip?: Clip | null } = {}) {
  let clip: Clip | null = options.clip ?? null;
  const database = {
    searchResult: {
      findFirst: vi.fn().mockResolvedValue(options.result === undefined ? savedResult : options.result),
    },
    clipJob: {
      createMany: vi.fn(async ({ data }: { data: Clip }) => {
        if (clip) return { count: 0 };
        clip = { clipJobId: data.clipJobId, state: data.state, clipRef: null };
        return { count: 1 };
      }),
      findUnique: vi.fn(async () => clip && { ...clip }),
      updateMany: vi.fn(async ({ where, data }: { where: { state: string | { in: string[] } }; data: Partial<Clip> }) => {
        const states = typeof where.state === 'string' ? [where.state] : where.state.in;
        if (!clip || !states.includes(clip.state)) return { count: 0 };
        clip = { ...clip, ...data };
        return { count: 1 };
      }),
    },
  };
  const inference = { submitClipJob: vi.fn() };
  const storage = { signedGetUrl: vi.fn().mockResolvedValue(`https://minio.example/${CLIP_REF}?sig=x`) };
  const service = new ClipsService(database as never, inference as never, storage as never);
  return { service, database, inference, storage, current: () => clip };
}

describe('ClipsService.requestClip', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.useRealTimers();
  });

  it('denies clip creation without playback permission after checking scope', async () => {
    const { service, inference, current } = setup();
    await expect(service.requestClip(scope, RESULT, 'org_admin')).rejects.toMatchObject({ status: 403 });
    expect(inference.submitClipJob).not.toHaveBeenCalled();
    expect(current()).toBeNull();
  });

  it('submits the saved playback interval unchanged, h264_720p, and stays queued without a URL', async () => {
    const { service, inference, current } = setup();
    inference.submitClipJob.mockImplementation(async (job: { clip_job_id: string }) => ({
      clip_job_id: job.clip_job_id, state: 'queued',
    }));

    const response = await service.requestClip(scope, RESULT, 'investigator', 'req-1');

    expect(response).toEqual({ status: 202, body: { data: { clip_job_id: current()!.clipJobId, state: 'queued' } } });
    const [job, requestId] = inference.submitClipJob.mock.calls[0];
    expect(job).toEqual({
      clip_job_id: current()!.clipJobId,
      organization_id: ORG,
      result_id: RESULT,
      video_id: VIDEO,
      media_ref: `videos/${VIDEO}/original.mp4`,
      playback_start_ms: 8000,
      playback_end_ms: 19000,
      encoding_profile: 'h264_720p',
    });
    expect(job).not.toHaveProperty('processing_run_id');
    expect(requestId).toBe('req-1');
    expect(current()!.state).toBe('queued');
  });

  it('does not resubmit while a clip is queued', async () => {
    const { service, inference } = setup({ clip: { clipJobId: CLIP_JOB, state: 'queued', clipRef: null } });
    await expect(service.requestClip(scope, RESULT, 'investigator')).resolves.toEqual({
      status: 202, body: { data: { clip_job_id: CLIP_JOB, state: 'queued' } },
    });
    expect(inference.submitClipJob).not.toHaveBeenCalled();
  });

  it('returns a signed URL for a stored clip_ref without cutting the file again', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-08T10:00:00.000Z'));
    vi.stubEnv('STORAGE_DRIVER', 'minio');
    const { service, inference, storage } = setup({ clip: { clipJobId: CLIP_JOB, state: 'ready', clipRef: CLIP_REF } });

    const first = await service.requestClip(scope, RESULT, 'investigator');
    const second = await service.requestClip(scope, RESULT, 'investigator');

    const expected = {
      status: 200,
      body: { data: { url: `https://minio.example/${CLIP_REF}?sig=x`, expires_at: '2026-12-08T10:15:00.000Z' } },
    };
    expect(first).toEqual(expected);
    expect(second).toEqual(expected);
    expect(inference.submitClipJob).not.toHaveBeenCalled();
    expect(storage.signedGetUrl).toHaveBeenCalledWith(CLIP_REF, 900);
  });

  it('stores clip_ref when inference already has the clip ready', async () => {
    vi.stubEnv('STORAGE_DRIVER', 'minio');
    const { service, inference, current } = setup();
    inference.submitClipJob.mockImplementation(async (job: { clip_job_id: string }) => ({
      clip_job_id: job.clip_job_id, state: 'ready', clip_ref: CLIP_REF,
    }));

    await expect(service.requestClip(scope, RESULT, 'investigator')).resolves.toMatchObject({ status: 200 });
    expect(current()).toMatchObject({ state: 'ready', clipRef: CLIP_REF });
  });

  it('returns 404 for a result from another organization and does not call inference', async () => {
    const { service, database, inference } = setup({ result: null });

    await expect(service.requestClip(scope, RESULT, 'investigator')).rejects.toMatchObject({
      status: 404,
      response: { code: 'RESULT_NOT_FOUND' },
    });
    expect(database.searchResult.findFirst).toHaveBeenCalledWith(expect.objectContaining({
      where: { resultId: RESULT, search: { organizationId: ORG } },
    }));
    expect(database.clipJob.createMany).not.toHaveBeenCalled();
    expect(inference.submitClipJob).not.toHaveBeenCalled();
  });

  it('returns 404 for a result on a camera outside the caller scope', async () => {
    const { service, inference } = setup();
    await expect(service.requestClip({ organization_id: ORG, camera_ids: [] }, RESULT, 'investigator')).rejects.toMatchObject({
      status: 404,
    });
    expect(inference.submitClipJob).not.toHaveBeenCalled();
  });

  it('keeps the job pending_dispatch when submission fails so the next request retries', async () => {
    const { service, inference, current } = setup();
    inference.submitClipJob.mockRejectedValueOnce(new Error('down'));

    await expect(service.requestClip(scope, RESULT, 'investigator')).rejects.toThrow('down');
    expect(current()!.state).toBe('pending_dispatch');

    inference.submitClipJob.mockImplementation(async (job: { clip_job_id: string }) => ({
      clip_job_id: job.clip_job_id, state: 'queued',
    }));
    await expect(service.requestClip(scope, RESULT, 'investigator')).resolves.toMatchObject({ status: 202 });
    expect(inference.submitClipJob).toHaveBeenCalledTimes(2);
  });

  it('retries a failed clip under a new clip_job_id', async () => {
    const { service, inference, current } = setup({ clip: { clipJobId: CLIP_JOB, state: 'failed', clipRef: null } });
    inference.submitClipJob.mockImplementation(async (job: { clip_job_id: string }) => ({
      clip_job_id: job.clip_job_id, state: 'queued',
    }));

    await service.requestClip(scope, RESULT, 'investigator');

    const [job] = inference.submitClipJob.mock.calls[0];
    expect(job.clip_job_id).not.toBe(CLIP_JOB);
    expect(current()).toMatchObject({ clipJobId: job.clip_job_id, state: 'queued' });
  });
});

describe('ClipsService.applyStatus', () => {
  function tx(state: string | null) {
    return {
      clipJob: {
        findUnique: vi.fn().mockResolvedValue(state === null ? null : { state }),
        update: vi.fn().mockResolvedValue({}),
      },
    };
  }
  const service = new ClipsService({} as never, {} as never, {} as never);

  it('stores clip_ref when the SCRUM-136 callback reports ready', async () => {
    const t = tx('queued');
    await service.applyStatus({ clip_job_id: CLIP_JOB, sequence: 1, state: 'ready', clip_ref: CLIP_REF }, t as never);
    expect(t.clipJob.update).toHaveBeenCalledWith({
      where: { clipJobId: CLIP_JOB },
      data: { state: 'ready', clipRef: CLIP_REF },
    });
  });

  it('marks a queued clip failed, but never overwrites a ready clip', async () => {
    const queuedTx = tx('queued');
    await service.applyStatus({ clip_job_id: CLIP_JOB, sequence: 2, state: 'failed', clip_ref: null }, queuedTx as never);
    expect(queuedTx.clipJob.update).toHaveBeenCalledWith({
      where: { clipJobId: CLIP_JOB },
      data: { state: 'failed', clipRef: null },
    });

    const readyTx = tx('ready');
    await service.applyStatus({ clip_job_id: CLIP_JOB, sequence: 3, state: 'failed', clip_ref: null }, readyTx as never);
    expect(readyTx.clipJob.update).not.toHaveBeenCalled();
  });

  it('rejects an unknown clip job', async () => {
    await expect(
      service.applyStatus({ clip_job_id: CLIP_JOB, sequence: 1, state: 'failed', clip_ref: null }, tx(null) as never),
    ).rejects.toMatchObject({ response: { code: 'JOB_NOT_FOUND' } });
  });
});

describe('InferenceClient.submitClipJob', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const job = {
    clip_job_id: CLIP_JOB,
    organization_id: ORG,
    result_id: RESULT,
    video_id: VIDEO,
    media_ref: `videos/${VIDEO}/original.mp4`,
    playback_start_ms: 8000,
    playback_end_ms: 19000,
    encoding_profile: 'h264_720p' as const,
  };

  function stubFetch(status: number, body: unknown) {
    nestConfig.nestToAiHmacSecret = 'test-secret';
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('posts a signed body with encoding_profile and without processing_run_id', async () => {
    const fetchMock = stubFetch(202, { data: { clip_job_id: CLIP_JOB, state: 'queued' } });

    await expect(
      new InferenceClient().submitClipJob({ ...job, processing_run_id: 'must-not-leak' } as never),
    ).resolves.toEqual({ clip_job_id: CLIP_JOB, state: 'queued' });

    const [url, init] = fetchMock.mock.calls[0];
    expect(new URL(url).pathname).toBe('/internal/v1/clip-jobs');
    const posted = JSON.parse(init.body);
    expect(posted).toEqual(job);
    expect(posted).not.toHaveProperty('processing_run_id');
    expect(init.headers['X-Shawaf-Signature']).toMatch(/^v1=[0-9a-f]{64}$/);
  });

  it('returns clip_ref for an already-cut clip', async () => {
    stubFetch(200, { data: { clip_job_id: CLIP_JOB, state: 'ready', clip_ref: CLIP_REF } });
    await expect(new InferenceClient().submitClipJob(job)).resolves.toEqual({
      clip_job_id: CLIP_JOB, state: 'ready', clip_ref: CLIP_REF,
    });
  });

  it('maps a rejected interval to VALIDATION_FAILED', async () => {
    stubFetch(400, { error: { code: 'VALIDATION_FAILED' } });
    await expect(new InferenceClient().submitClipJob(job)).rejects.toMatchObject({
      response: { code: 'VALIDATION_FAILED' },
    });
  });
});

describe('SCRUM-82 boundaries', () => {
  const sources = readdirSync(__dirname)
    .filter((file) => file.endsWith('.ts') && !file.endsWith('.spec.ts'))
    .map((file) => readFileSync(join(__dirname, file), 'utf8'))
    .join('\n')
    // Code only: doc comments are allowed to name what the code must not do.
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\/\/.*$/gm, '');

  it('does not read PLAYBACK_PAD_MS', () => {
    expect(sources).not.toMatch(/PLAYBACK_PAD_MS|playbackPadMs/);
  });

  it('does not run ffmpeg or spawn processes in NestJS', () => {
    expect(sources).not.toMatch(/ffmpeg|child_process|spawn\(|execFile/);
  });
});
