import { BadGatewayException, Injectable } from '@nestjs/common';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { signInferenceRequest } from '../common/hmac/hmac.util';
import { nestConfig } from '../config/config';
import type { ProcessingJobRequest } from './generated/processing-job';
import type { InternalSearchRequest, SearchHit } from './generated/search';

const PROCESSING_JOB_PATH = '/internal/v1/processing-jobs';
const SEARCH_PATH = '/internal/v1/search';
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
            typeof data?.job_id !== 'string' ||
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
