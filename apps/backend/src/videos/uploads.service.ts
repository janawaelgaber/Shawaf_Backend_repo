import {
  BadRequestException,
  ConflictException,
  Injectable,
  NotFoundException,
} from '@nestjs/common';
import { randomUUID } from 'node:crypto';
import { PrismaService } from '../prisma/prisma.service';
import { StorageService } from '../storage/storage.service';
import { ProcessingService } from '../processing/processing.service';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';

type UploadedVideoFile = { buffer: Buffer; size: number };

export interface CreateUploadInput {
  camera_id: string;
  filename: string;
  content_type: string;
  expected_size_bytes: number;
  recorded_start_utc: string | null;
}

@Injectable()
export class UploadsService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly storage: StorageService,
    private readonly processing: ProcessingService,
  ) {}

  async create(
    organizationId: string,
    input: CreateUploadInput,
    file: UploadedVideoFile,
  ) {
    if (!file?.buffer?.length) {
      throw new BadRequestException('A finished video file is required');
    }

    if (
      !Number.isSafeInteger(input.expected_size_bytes) ||
      input.expected_size_bytes <= 0 ||
      file.size !== input.expected_size_bytes
    ) {
      throw new BadRequestException(
        'Uploaded file size does not match expected_size_bytes',
      );
    }

    if (!input.filename?.trim() || !input.content_type?.startsWith('video/')) {
      throw new BadRequestException(
        'A valid filename and video content_type are required',
      );
    }

    let recordedStartUtc: Date | null = null;
    if (input.recorded_start_utc) {
      recordedStartUtc = new Date(input.recorded_start_utc);
      if (Number.isNaN(recordedStartUtc.getTime())) {
        throw new BadRequestException(
          'recorded_start_utc must be a valid date',
        );
      }
    }

    const camera = await this.prisma.camera.findFirst({
      where: { id: input.camera_id, organizationId },
      select: { id: true },
    });

    if (!camera) {
      throw new NotFoundException('Camera not found');
    }

    const videoId = randomUUID();
    const uploadId = randomUUID();
    const mediaRef = this.storage.buildOriginalVideoKey(videoId);

    await this.storage.putObject({
      key: mediaRef,
      body: file.buffer,
      contentType: input.content_type,
    });

    await this.prisma.$transaction(async (tx) => {
      await tx.video.create({
        data: {
          id: videoId,
          cameraId: camera.id,
          filename: input.filename,
          contentType: input.content_type,
          sizeBytes: BigInt(file.size),
          recordedStartUtc,
          mediaRef,
          state: 'pending_dispatch',
        },
      });

      await tx.upload.create({
        data: {
          id: uploadId,
          organizationId,
          cameraId: camera.id,
          videoId,
          expectedSizeBytes: BigInt(input.expected_size_bytes),
          status: 'uploaded',
        },
      });
    });

    return { upload_id: uploadId, video_id: videoId };
  }

  async seal(
    organizationId: string,
    uploadId: string,
    idempotencyKey: string,
  ) {
    if (!idempotencyKey?.trim()) {
      throw new BadRequestException('Idempotency-Key header is required');
    }

    let upload = await this.prisma.upload.findFirst({
      where: { id: uploadId, organizationId },
      include: { video: true, camera: true },
    });

    if (!upload) {
      throw new ShawafException(
        ErrorCode.UPLOAD_NOT_FOUND,
        'Upload not found',
      );
    }

    if (
      upload.sealIdempotencyKey &&
      upload.sealIdempotencyKey !== idempotencyKey
    ) {
      throw new ShawafException(
        ErrorCode.JOB_CONFLICT,
        'Upload was already sealed with a different Idempotency-Key',
      );
    }

    if (!upload.jobId) {
      const jobId = randomUUID();
      const requestedAt = new Date();

      await this.prisma.upload.updateMany({
        where: {
          id: uploadId,
          organizationId,
          jobId: null,
          sealIdempotencyKey: null,
        },
        data: {
          jobId,
          sealIdempotencyKey: idempotencyKey,
          requestedAt,
          status: 'sealed',
        },
      });

      upload = await this.prisma.upload.findFirst({
        where: { id: uploadId, organizationId },
        include: { video: true, camera: true },
      });

      if (!upload) {
        throw new ShawafException(
          ErrorCode.UPLOAD_NOT_FOUND,
          'Upload not found',
        );
      }
    }

    if (upload.sealIdempotencyKey !== idempotencyKey || !upload.jobId) {
      throw new ShawafException(
        ErrorCode.JOB_CONFLICT,
        'Upload was sealed with a different Idempotency-Key',
      );
    }

    // SCRUM-36: Verify the uploaded object before processing dispatch.
    const objectMetadata = await this.storage.headObject(upload.video.mediaRef);

    if (BigInt(objectMetadata.size) !== upload.expectedSizeBytes) {
      throw new BadRequestException('Stored object size does not match expected_size_bytes');
    }

    if (
      !objectMetadata.contentType.toLowerCase().startsWith('video/') ||
      objectMetadata.contentType !== upload.video.contentType
    ) {
      throw new BadRequestException('Stored object content type is invalid or does not match the upload');
    }
    const job = {
      job_id: upload.jobId,
      organization_id: upload.camera.organizationId,
      video_id: upload.video.id,
      camera_id: upload.cameraId,
      media_ref: upload.video.mediaRef,
      content_type: upload.video.contentType,
      size_bytes: Number(upload.video.sizeBytes),
      recorded_start_utc: upload.video.recordedStartUtc?.toISOString() ?? null,
      pipeline_version: 'v1' as const,
      attempt: 1,
      requested_at: (upload.requestedAt ?? new Date()).toISOString(),
    };

    if (upload.video.state !== 'pending_dispatch') {
      return {
        data: {
          job_id: upload.jobId,
          video_id: upload.video.id,
          state: 'pending_dispatch' as const,
        },
      };
    }

    try {
      return {
        data: await this.processing.dispatch(job),
      };
    } catch (error) {
      if (
        error instanceof Error &&
        'getStatus' in error &&
        typeof error.getStatus === 'function' &&
        error.getStatus() === 503
      ) {
        throw new ShawafException(
          ErrorCode.INFERENCE_UNAVAILABLE,
          'Inference service is unavailable after retries',
        );
      }

      throw error;
    }
  }
}
