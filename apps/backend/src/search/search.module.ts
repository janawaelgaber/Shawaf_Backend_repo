import { Module } from '@nestjs/common';
import { InferenceClientModule } from '../inference-client/inference-client.module';
import { CallbackDatabaseModule } from '../internal-callbacks/callback-database.module';
import { SearchController } from './search.controller';

import { SearchService } from './search.service';
import { VideosModule } from '../videos/videos.module';

@Module({
  imports: [CallbackDatabaseModule, InferenceClientModule, VideosModule],
  controllers: [SearchController],
  providers: [SearchService],
})
export class SearchModule {}
