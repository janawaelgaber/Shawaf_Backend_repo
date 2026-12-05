import { Module } from '@nestjs/common';
import { CallbackDatabase } from './callback-database';

@Module({
  providers: [CallbackDatabase],
  exports: [CallbackDatabase],
})
export class CallbackDatabaseModule {}
