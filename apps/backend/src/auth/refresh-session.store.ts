import { Injectable } from '@nestjs/common';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { nestConfig } from '../config/config';

interface RefreshRecord {
  familyId: string;
  userId: string;
  used: boolean;
  expiresAt: number;
}

const hash = (token: string): string => createHash('sha256').update(token).digest('hex');

/**
 * Refresh-token session store (SCRUM-24). Tokens are stored hashed and rotate on every use.
 * Reusing an already-rotated token revokes the whole family. In memory for now;
 * replace with a table behind the same methods.
 */
@Injectable()
export class RefreshSessionStore {
  private readonly records = new Map<string, RefreshRecord>();
  private readonly revokedFamilies = new Set<string>();

  /** Start a new family and return its first token. */
  start(userId: string): string {
    return this.issue(userId, randomUUID());
  }

  /** Rotate a token. Returns null when it is unknown, expired, revoked, or reused. */
  rotate(token: string): { userId: string; token: string } | null {
    const record = this.records.get(hash(token));
    if (!record || record.expiresAt <= Date.now() || this.revokedFamilies.has(record.familyId)) {
      return null;
    }
    if (record.used) {
      this.revokedFamilies.add(record.familyId);
      return null;
    }
    record.used = true;
    return { userId: record.userId, token: this.issue(record.userId, record.familyId) };
  }

  /** Revoke the family of this token. Unknown tokens are ignored. */
  revoke(token: string): void {
    const record = this.records.get(hash(token));
    if (record) this.revokedFamilies.add(record.familyId);
  }

  private issue(userId: string, familyId: string): string {
    const token = randomBytes(32).toString('base64url');
    this.records.set(hash(token), {
      familyId,
      userId,
      used: false,
      expiresAt: Date.now() + nestConfig.refreshTokenTtlSeconds * 1000,
    });
    return token;
  }
}
