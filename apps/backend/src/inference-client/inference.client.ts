import type { LiveStream } from '../cameras/cameras.service';
import { BadGatewayException, Injectable } from '@nestjs/common';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { signInferenceRequest } from '../common/hmac/hmac.util';
import { nestConfig } from '../config/config';
import type { ProcessingJobRequest } from './generated/processing-job';
import type { InternalSearchRequest, SearchHit } from './generated/search';

const PROCESSING_JOB_PATH = '/internal/v1/processing-jobs';
const SEARCH_PATH = '/internal/v1/search';
const CLIP_JOB_PATH = '/internal/v1/clip-jobs';
const MAX_PROCESSING_JOB_RETRIES = 3;
const INFERENCE_TIMEOUT_MS = 5_000;

export type ProcessingJob = Pick<ProcessingJobRequest,
  | 'job_id'
  | 'organization_id'
  | 'video_id'
  | 'camera_id'
  | 'media_ref'
  | 'content_type'
  | 'size_bytes'
  | 'attempt'
  | 'requested_at'
> & {
  recorded_start_utc: string | null;
  pipeline_version: 'v1';
};

export interface ProcessingJobAccepted {
  data: {
    job_id: string;
    processing_run_id: string;
    state: 'queued';
    accepted_at: string;
  };
}

/** contracts/internal-inference-api.v1.yaml ClipJobRequest. No processing_run_id. */
export interface ClipJobRequest {
  clip_job_id: string;
  organization_id: string;
  result_id: string;
  video_id: string;
  media_ref: string;
  playback_start_ms: number;
  playback_end_ms: number;
  encoding_profile: 'h264_720p';
}

export type ClipJobReceipt =
  | { clip_job_id: string; state: 'queued' }
  | { clip_job_id: string; state: 'ready'; clip_ref: string };

@Injectable()
export class InferenceClient {
  async submitProcessingJob(job: ProcessingJob, requestId?: string): Promise<ProcessingJobAccepted> {
    const payload: ProcessingJob = {
      job_id: job.job_id,
      organization_id: job.organization_id,
      video_id: job.video_id,
      camera_id: job.camera_id,
      media_ref: job.media_ref,
      content_type: job.content_type,
      size_bytes: job.size_bytes,
      recorded_start_utc: job.recorded_start_utc,
      pipeline_version: job.pipeline_version,
      attempt: job.attempt,
      requested_at: job.requested_at,
    };
    const post = this.prepareSignedPost(PROCESSING_JOB_PATH, payload, requestId);

    for (let retries = 0; ; retries += 1) {
      const response = await post().catch(() => {
        throw new BadGatewayException('Could not reach inference to submit processing job');
      });
      const result = await response.json().catch(() => null) as {
        data?: Partial<ProcessingJobAccepted['data']>;
        error?: { code?: string };
      } | null;

      switch (response.status) {
        case 200:
        case 202: {
          const data = result?.data;
          if (
            data?.job_id !== payload.job_id ||
            typeof data.processing_run_id !== 'string' ||
            data.state !== 'queued' ||
            typeof data.accepted_at !== 'string'
          ) {
            throw new BadGatewayException('Inference returned an invalid processing job receipt');
          }
          return {
            data: {
              job_id: data.job_id,
              processing_run_id: data.processing_run_id,
              state: data.state,
              accepted_at: data.accepted_at,
            },
          };
        }
        case 409:
          throw new ShawafException(ErrorCode.JOB_CONFLICT, 'Inference rejected a conflicting processing job');
        case 401:
          throw new ShawafException(ErrorCode.INVALID_SIGNATURE, 'Inference rejected the processing job signature');
        case 503:
          if (result?.error?.code === ErrorCode.PIPELINE_UNAVAILABLE.code) {
            if (retries < MAX_PROCESSING_JOB_RETRIES) {
              continue;
            }
            throw new ShawafException(ErrorCode.PIPELINE_UNAVAILABLE, 'Inference processing pipeline is unavailable');
          }
          break;
      }
      throw new BadGatewayException('Inference returned an unexpected processing job response');
    }
  }

  /** SCRUM-82. 202 is queued with no clip_ref; 200 is an existing ready clip. */
  async submitClipJob(job: ClipJobRequest, requestId?: string): Promise<ClipJobReceipt> {
    // Explicit field list: nothing else (e.g. processing_run_id) can reach the wire.
    const payload: ClipJobRequest = {
      clip_job_id: job.clip_job_id,
      organization_id: job.organization_id,
      result_id: job.result_id,
      video_id: job.video_id,
      media_ref: job.media_ref,
      playback_start_ms: job.playback_start_ms,
      playback_end_ms: job.playback_end_ms,
      encoding_profile: 'h264_720p',
    };
    const post = this.prepareSignedPost(CLIP_JOB_PATH, payload, requestId);
    const response = await post().catch(() => {
      throw new ShawafException(ErrorCode.INFERENCE_UNAVAILABLE, 'Could not reach inference to submit clip job');
    });
    const result = await response.json().catch(() => null) as {
      data?: { clip_job_id?: unknown; state?: unknown; clip_ref?: unknown };
    } | null;
    const data = result?.data;

    switch (response.status) {
      case 202:
        if (data?.clip_job_id === payload.clip_job_id && data.state === 'queued') {
          return { clip_job_id: payload.clip_job_id, state: 'queued' };
        }
        break;
      case 200:
        if (
          data?.clip_job_id === payload.clip_job_id &&
          data.state === 'ready' &&
          typeof data.clip_ref === 'string' &&
          data.clip_ref.trim()
        ) {
          return { clip_job_id: payload.clip_job_id, state: 'ready', clip_ref: data.clip_ref };
        }
        break;
      case 400:
        throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Inference rejected the clip interval');
      case 401:
        throw new ShawafException(ErrorCode.INVALID_SIGNATURE, 'Inference rejected the clip job signature');
      case 503:
        throw new ShawafException(ErrorCode.INFERENCE_UNAVAILABLE, 'Inference clip service is unavailable');
    }
    throw new BadGatewayException('Inference returned an unexpected clip job response');
  }

  async search(request: InternalSearchRequest, requestId?: string): Promise<SearchHit[]> {
    const post = this.prepareSignedPost(SEARCH_PATH, request, requestId);
    const response = await post().catch(() => {
      throw new BadGatewayException('Could not reach inference to search');
    });
    const result = await response.json().catch(() => null) as { data?: { hits?: SearchHit[] } } | null;
    if (response.status !== 200 || !Array.isArray(result?.data?.hits)) {
      throw new BadGatewayException('Inference returned an invalid search response');
    }
    return result.data.hits;
  }

  async putLiveStream(organizationId: string, stream: LiveStream, requestId?: string): Promise<void> {
    const path = '/internal/v1/live-streams/' + stream.camera_id;
    const body = JSON.stringify({ organization_id: organizationId, stream });
    const response = await fetch(new URL(path, nestConfig.inferenceBaseUrl), {
      method: 'PUT', body, redirect: 'error', signal: AbortSignal.timeout(INFERENCE_TIMEOUT_MS),
      headers: {
        'Content-Type': 'application/json',
        ...signInferenceRequest('PUT', path, Buffer.from(body), requestId),
      },
    }).catch(() => { throw new BadGatewayException('Could not synchronize live stream'); });
    if (response.status === 409) {
      throw new ShawafException(ErrorCode.LIVE_STREAM_CONFLICT, 'Stale stream version');
    }
    const result = await response.json().catch(() => null) as { data?: Partial<LiveStream> } | null;
    const data = result?.data;
    if (response.status !== 200 || data?.camera_id !== stream.camera_id ||
        data.config_version !== stream.config_version || data.monitoring !== stream.monitoring) {
      throw new BadGatewayException('Invalid live stream receipt');
    }
  }

  private prepareSignedPost(path: string, payload: object, requestId?: string): () => Promise<Response> {
    const body = JSON.stringify(payload);
    const url = new URL(path, nestConfig.inferenceBaseUrl);
    const headers = {
      'Content-Type': 'application/json',
      ...signInferenceRequest('POST', url.pathname, Buffer.from(body), requestId),
    };

    return () => fetch(url, {
      method: 'POST',
      headers,
      body,
      redirect: 'error',
      signal: AbortSignal.timeout(INFERENCE_TIMEOUT_MS),
    });
  }
}
