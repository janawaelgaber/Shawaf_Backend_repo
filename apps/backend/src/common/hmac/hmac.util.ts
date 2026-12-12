import { createHash, createHmac, randomUUID, timingSafeEqual } from 'node:crypto';
import { nestConfig } from '../../config/config';

const MAX_CLOCK_SKEW_SECONDS = 300;

function unixSeconds(): number {
  return Math.floor(Date.now() / 1000);
}

function signatureDigest(
  secret: string,
  timestamp: string,
  method: string,
  path: string,
  rawBody: Buffer,
): Buffer {
  const bodyHash = createHash('sha256').update(rawBody).digest('hex');
  const pathWithoutQuery = path.split('?', 1)[0];
  const payload = [timestamp, method.toUpperCase(), pathWithoutQuery, bodyHash].join('\n');
  return createHmac('sha256', secret).update(payload).digest();
}

export function signInferenceRequest(
  method: string,
  path: string,
  rawBody: Buffer,
  requestId: string = randomUUID(),
  timestamp = String(unixSeconds()),
): Record<string, string> {
  const secret = nestConfig.nestToAiHmacSecret;
  if (!secret) {
    throw new Error('NEST_TO_AI_HMAC_SECRET is required to sign inference requests');
  }

  const signature = signatureDigest(secret, timestamp, method, path, rawBody).toString('hex');
  return {
    'X-Shawaf-Timestamp': timestamp,
    'X-Shawaf-Signature': `v1=${signature}`,
    'X-Shawaf-Service': 'backend',
    'X-Request-Id': requestId,
  };
}

export function verifyInferenceSignature(
  method: string,
  path: string,
  rawBody: Buffer,
  timestamp: string | undefined,
  signature: string | undefined,
  now = unixSeconds(),
): boolean {
  const secret = nestConfig.aiToNestHmacSecret;
  if (
    !secret ||
    !timestamp ||
    !/^\d+$/.test(timestamp) ||
    !signature ||
    !/^v1=[0-9a-fA-F]{64}$/.test(signature)
  ) {
    return false;
  }

  const sentAt = Number(timestamp);
  if (!Number.isSafeInteger(sentAt) || Math.abs(now - sentAt) > MAX_CLOCK_SKEW_SECONDS) {
    return false;
  }

  const expected = signatureDigest(secret, timestamp, method, path, rawBody);
  const received = Buffer.from(signature.slice(3), 'hex');
  return timingSafeEqual(expected, received);
}
