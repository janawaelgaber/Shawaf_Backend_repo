import { Injectable } from '@nestjs/common';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';

const MAX_FAILURES = 5;
const WINDOW_MS = 60_000;

/** Blocks a key (email + client IP) after repeated failed logins. */
@Injectable()
export class LoginRateLimiter {
  private readonly failures = new Map<string, { count: number; resetAt: number }>();

  assertAllowed(key: string): void {
    const entry = this.failures.get(key);
    if (entry && entry.resetAt > Date.now() && entry.count >= MAX_FAILURES) {
      throw new ShawafException(ErrorCode.RATE_LIMITED, 'Too many login attempts. Try again later.');
    }
  }

  recordFailure(key: string): void {
    const now = Date.now();
    const entry = this.failures.get(key);
    if (!entry || entry.resetAt <= now) {
      this.failures.set(key, { count: 1, resetAt: now + WINDOW_MS });
    } else {
      entry.count += 1;
    }
  }

  reset(key: string): void {
    this.failures.delete(key);
  }
}
