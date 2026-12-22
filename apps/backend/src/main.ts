import { NestFactory } from '@nestjs/core';
import { ValidationPipe } from '@nestjs/common';
import { ShawafExceptionFilter } from './common/errors/shawaf-exception';
import { AppModule } from './app.module';

async function bootstrap(): Promise<void> {
  const app = await NestFactory.create(AppModule, { rawBody: true });
  const origin = process.env.FRONTEND_ORIGIN?.trim();
  if (origin) {
    const url = new URL(origin);
    if (!['http:', 'https:'].includes(url.protocol) || url.origin !== origin) {
      throw new Error('FRONTEND_ORIGIN must be a single HTTP(S) origin without a path.');
    }
    app.enableCors({ origin, credentials: true });
  }
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.useGlobalPipes(new ValidationPipe({ whitelist: true, transform: true }));
  // Public routes are /api/v1. Callbacks stay on /internal/v1.
  app.setGlobalPrefix('api/v1', { exclude: ['internal/{*path}'] });
  await app.listen(4000, process.env.BIND_HOST || '0.0.0.0');
}

void bootstrap();
