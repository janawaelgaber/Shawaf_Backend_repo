import { Module } from '@nestjs/common';
import { InferenceClientModule } from '../inference-client/inference-client.module';
import { CallbackDatabaseModule } from '../internal-callbacks/callback-database.module';
import { SearchController } from './search.controller';
import { SavedSearchController } from './saved-search.controller';
import { SavedSearchService } from './saved-search.service';
import { SearchScopeService } from './search-scope.service';
import { SearchService } from './search.service';

@Module({
  imports: [CallbackDatabaseModule, InferenceClientModule],
  controllers: [SearchController, SavedSearchController],
  providers: [SearchScopeService, SearchService, SavedSearchService],
})
export class SearchModule {}
