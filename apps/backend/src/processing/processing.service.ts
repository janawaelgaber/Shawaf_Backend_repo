import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import {
  InferenceClient,
  ProcessingJob,
} from '../inference-client/inference.client';

@Injectable()
export class ProcessingService {
  constructor(
    private readonly inferenceClient: InferenceClient,
    private readonly prisma: PrismaService,
  ) {}

  async dispatch(job: ProcessingJob): Promise<{
    job_id: string;
    video_id: string;
    state: 'pending_dispatch';
  }> {
    // InferenceClient owns retries. Do not add another retry loop here.
    await this.inferenceClient.submitProcessingJob(job);

    // Update only after the inference service accepts the job.
    await this.prisma.video.updateMany({
      where: { id: job.video_id, state: 'pending_dispatch' },
      data: { state: 'queued' },
    });

    // The upload/seal API keeps its public response contract.
    return {
      job_id: job.job_id,
      video_id: job.video_id,
      state: 'pending_dispatch',
    };
  }
}
