import 'reflect-metadata';
import { Test } from '@nestjs/testing';
import { HealthModule } from './health.module';

describe('HealthModule', () => {
  it('compiles', async () => {
    const moduleRef = await Test.createTestingModule({
      imports: [HealthModule],
    }).compile();

    expect(moduleRef.get(HealthModule)).toBeDefined();
  });
}); 