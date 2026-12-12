import { Module } from '@nestjs/common';
import { InferenceClientModule } from '../inference-client/inference-client.module';
import { CallbackDatabaseModule } from '../internal-callbacks/callback-database.module';
import { SearchController } from './search.controller';
import { SearchScopeService } from './search-scope.service';
import { SearchService } from './search.service';

@Module({
  imports: [CallbackDatabaseModule, InferenceClientModule],
  controllers: [SearchController],
  providers: [SearchScopeService, SearchService],
})
export class SearchModule {}
