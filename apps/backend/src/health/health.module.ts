import { Controller, Get, Module, Res } from '@nestjs/common';
import type { Response } from 'express';
import { PrismaModule } from '../prisma/prisma.module';
import { PrismaService } from '../prisma/prisma.service';
import { StorageModule } from '../storage/storage.module';
import { StorageService } from '../storage/storage.service';

@Controller('health')
class HealthController {
  constructor(private readonly db: PrismaService, private readonly storage: StorageService) {}

  @Get('live')
  live() {
    return { data: { status: 'ok' } };
  }

  @Get('ready')
  async ready(@Res({ passthrough: true }) response: Response) {
    const [db, bucket] = await Promise.allSettled([
      this.db.$queryRaw`SELECT 1`, this.storage.checkReady(),
    ]);
    const database = db.status === 'fulfilled' ? 'up' : 'down';
    const storage = bucket.status === 'fulfilled' ? 'up' : 'down';
    if (database === 'down' || storage === 'down') response.status(503);
    return { data: { database, storage } };
  }
}

@Module({ imports: [PrismaModule, StorageModule], controllers: [HealthController] })
export class HealthModule {}
