import { describe, it, expect, vi } from 'vitest';
import { ProcessingService } from './processing.service';

describe('ProcessingService', () => {
  it('dispatches once and marks the video queued after acceptance', async () => {
    const job = {
      job_id: 'job-1',
      organization_id: 'org-1',
      video_id: 'video-1',
      camera_id: 'camera-1',
      media_ref: 'videos/video-1/original.mp4',
      content_type: 'video/mp4',
      size_bytes: 1024,
      recorded_start_utc: null,
      pipeline_version: 'v1' as const,
      attempt: 1,
      requested_at: new Date().toISOString(),
    };

    const submitProcessingJob = vi.fn().mockResolvedValue({
      data: {
        job_id: 'job-1',
        processing_run_id: 'run-1',
        state: 'queued',
        accepted_at: new Date().toISOString(),
      },
    });

    const update = vi.fn().mockResolvedValue({});
    const service = new ProcessingService(
      { submitProcessingJob } as any,
      { video: { updateMany: update } } as any,
    );

    const result = await service.dispatch(job);

    expect(submitProcessingJob).toHaveBeenCalledTimes(1);
    expect(submitProcessingJob).toHaveBeenCalledWith(job);
    expect(update).toHaveBeenCalledWith({
      where: { id: 'video-1', state: 'pending_dispatch' },
      data: { state: 'queued' },
    });
    expect(result).toEqual({
      job_id: 'job-1',
      video_id: 'video-1',
      state: 'pending_dispatch',
    });
  });

  it('does not mark the video queued when dispatch fails', async () => {
    const job = {
      job_id: 'job-2',
      organization_id: 'org-1',
      video_id: 'video-2',
      camera_id: 'camera-1',
      media_ref: 'videos/video-2/original.mp4',
      content_type: 'video/mp4',
      size_bytes: 1024,
      recorded_start_utc: null,
      pipeline_version: 'v1' as const,
      attempt: 1,
      requested_at: new Date().toISOString(),
    };

    const submitProcessingJob = vi.fn().mockRejectedValue(new Error('Unavailable'));
    const update = vi.fn();
    const service = new ProcessingService(
      { submitProcessingJob } as any,
      { video: { updateMany: update } } as any,
    );

    await expect(service.dispatch(job)).rejects.toThrow('Unavailable');
    expect(submitProcessingJob).toHaveBeenCalledTimes(1);
    expect(update).not.toHaveBeenCalled();
  });
});
