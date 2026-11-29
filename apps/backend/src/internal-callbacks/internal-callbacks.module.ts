import { Module } from '@nestjs/common';
import { HmacModule } from '../common/hmac/hmac.module';
import { VideosModule } from '../videos/videos.module';
import { CallbackDatabase } from './callback-database';
import { InternalCallbacksController } from './internal-callbacks.controller';
import { InternalCallbacksService } from './internal-callbacks.service';

@Module({
  imports: [HmacModule, VideosModule],
  controllers: [InternalCallbacksController],
  providers: [CallbackDatabase, InternalCallbacksService],
})
export class InternalCallbacksModule {}
