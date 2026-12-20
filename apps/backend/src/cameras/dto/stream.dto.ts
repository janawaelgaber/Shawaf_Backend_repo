import {
  ArrayMaxSize, IsArray, IsIn, IsInt, IsNumber, IsOptional, IsString,
  Max, Min, ValidateNested,
} from 'class-validator';
import { Type } from 'class-transformer';

export const STREAM_MODES = ['rtsp_pull', 'push'] as const;
export type StreamMode = (typeof STREAM_MODES)[number];

/** SCRUM-119 stream_request: { mode, rtsp_url: string | null }. */
export class UpsertStreamDto {
  @IsIn(STREAM_MODES)
  mode!: StreamMode;

  // null until a camera stream is reachable; SCRUM-86 then reads the fixture file.
  @IsOptional()
  @IsString()
  rtsp_url?: string | null;
}

export class DetectionRuleDto {
  // Checked against the five live labels in the service so an unknown one is LIVE_EVENT_LABEL_UNKNOWN.
  @IsString()
  label!: string;

  @IsNumber()
  @Min(0)
  @Max(1)
  min_score!: number;

  @IsInt()
  @Min(0)
  min_duration_ms!: number;

  @IsInt()
  @Min(0)
  cooldown_s!: number;
}

export class UpsertDetectionRulesDto {
  @IsArray()
  @ArrayMaxSize(5)
  @ValidateNested({ each: true })
  @Type(() => DetectionRuleDto)
  rules!: DetectionRuleDto[];
}
