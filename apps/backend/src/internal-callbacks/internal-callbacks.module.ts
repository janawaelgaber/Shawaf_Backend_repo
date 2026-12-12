import { Module } from '@nestjs/common';
import { AlertsModule } from '../alerts/alerts.module';
import { ClipsModule } from '../clips/clips.module';
import { HmacModule } from '../common/hmac/hmac.module';
import { VideosModule } from '../videos/videos.module';
import { CallbackDatabaseModule } from './callback-database.module';
import { InternalCallbacksController } from './internal-callbacks.controller';
import { InternalCallbacksService } from './internal-callbacks.service';

@Module({
  imports: [HmacModule, VideosModule, AlertsModule, ClipsModule, CallbackDatabaseModule],
  controllers: [InternalCallbacksController],
  providers: [InternalCallbacksService],
})
export class InternalCallbacksModule {}
