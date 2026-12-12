import { CanActivate, ExecutionContext, Injectable, RawBodyRequest } from '@nestjs/common';
import { Request } from 'express';
import { ErrorCode, ShawafException } from '../errors/shawaf-exception';
import { verifyInferenceSignature } from './hmac.util';

const EMPTY_BODY = Buffer.alloc(0);

@Injectable()
export class InferenceSignatureGuard implements CanActivate {
  canActivate(context: ExecutionContext): boolean {
    const request = context.switchToHttp().getRequest<RawBodyRequest<Request>>();
    const contentLength = request.header('content-length');
    const hasBody = request.header('transfer-encoding') !== undefined ||
      (contentLength !== undefined && contentLength !== '0');
    if (
      request.header('x-shawaf-service') !== 'inference' ||
      (hasBody && request.rawBody === undefined) ||
      !verifyInferenceSignature(
        request.method,
        request.originalUrl,
        request.rawBody ?? EMPTY_BODY,
        request.header('x-shawaf-timestamp'),
        request.header('x-shawaf-signature'),
      )
    ) {
      throw new ShawafException(ErrorCode.INVALID_SIGNATURE, 'Invalid service signature');
    }
    return true;
  }
}
