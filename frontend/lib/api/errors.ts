/** Canonical API_ERROR_HANDLING.md §2 error response envelope & typed exception class. */

export interface FieldErrorItem {
  code: string;
  message: string;
}

export interface ApiErrorBody {
  code: string;
  message: string;
  status: number;
  request_id: string;
  timestamp: string;
  details: Record<string, unknown>;
  field_errors: Record<string, FieldErrorItem[]>;
}

export interface ApiErrorEnvelope {
  error: ApiErrorBody;
}

export class LabOpsClientError extends Error {
  public readonly code: string;
  public readonly status: number;
  public readonly requestId: string;
  public readonly timestamp: string;
  public readonly details: Record<string, unknown>;
  public readonly fieldErrors: Record<string, FieldErrorItem[]>;

  constructor(body: ApiErrorBody) {
    super(body.message);
    this.name = "LabOpsClientError";
    this.code = body.code;
    this.status = body.status;
    this.requestId = body.request_id;
    this.timestamp = body.timestamp;
    this.details = body.details;
    this.fieldErrors = body.field_errors;
  }
}

export function isApiErrorEnvelope(payload: unknown): payload is ApiErrorEnvelope {
  if (!payload || typeof payload !== "object") {
    return false;
  }
  const maybeError = (payload as Record<string, unknown>).error;
  if (!maybeError || typeof maybeError !== "object") {
    return false;
  }
  const errObj = maybeError as Record<string, unknown>;
  return (
    typeof errObj.code === "string" &&
    typeof errObj.message === "string" &&
    typeof errObj.status === "number"
  );
}
