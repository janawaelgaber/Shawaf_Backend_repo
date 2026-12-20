import { ScopedRoute } from '../common/auth/scoped-route';
import {
  Body,
  Controller,
  Headers,
  Param,
  ParseUUIDPipe,
  Post,
  Put,
  Req,
  UnauthorizedException,
  UploadedFile,
  UseInterceptors,
} from '@nestjs/common';
import { FileInterceptor } from '@nestjs/platform-express';
import { Request } from 'express';
import { UploadsService } from './uploads.service';

type UploadedVideoFile = { buffer: Buffer; size: number };

type AuthenticatedRequest = Request & {
  user?: {
    organization_id: string;
  };
};

@ScopedRoute('videos.upload')
@Controller('uploads')
export class UploadsController {
  constructor(private readonly uploadsService: UploadsService) {}

  @Post()
  @UseInterceptors(FileInterceptor('file', {
    limits: { fileSize: 1024 * 1024 * 1024 },
  }))
  async create(
    @Req() req: AuthenticatedRequest,
    @Body() body: {
      camera_id: string;
      filename: string;
      content_type: string;
      expected_size_bytes: string;
      recorded_start_utc?: string;
    },
    @UploadedFile() file: UploadedVideoFile,
  ) {
    const organizationId = req.user?.organization_id;
    if (!organizationId) throw new UnauthorizedException();

    return {
      data: await this.uploadsService.create(
        organizationId,
        {
          camera_id: body.camera_id,
          filename: body.filename,
          content_type: body.content_type,
          expected_size_bytes: Number(body.expected_size_bytes),
          recorded_start_utc: body.recorded_start_utc || null,
        },
        file,
      ),
    };
  }

  @Put(':uploadId/seal')
  async seal(
    @Req() req: AuthenticatedRequest,
    @Param('uploadId', ParseUUIDPipe) uploadId: string,
    @Headers('Idempotency-Key') idempotencyKey: string,
  ) {
    const organizationId = req.user?.organization_id;
    if (!organizationId) throw new UnauthorizedException();

    return this.uploadsService.seal(
      organizationId,
      uploadId,
      idempotencyKey,
    );
  }
}
