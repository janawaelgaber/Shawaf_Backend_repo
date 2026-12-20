import { AuthModule } from '../auth/auth.module';
import { Module } from '@nestjs/common';
import { InferenceClientModule } from '../inference-client/inference-client.module';
import { CallbackDatabaseModule } from '../internal-callbacks/callback-database.module';
import { SearchController } from './search.controller';
import { SavedSearchController } from './saved-search.controller';
import { SavedSearchService } from './saved-search.service';
import { SearchService } from './search.service';
import { VideosModule } from '../videos/videos.module';

@Module({
  imports: [AuthModule, CallbackDatabaseModule, InferenceClientModule, VideosModule],
  controllers: [SearchController, SavedSearchController],
  providers: [SearchService, SavedSearchService],
})
export class SearchModule {}
