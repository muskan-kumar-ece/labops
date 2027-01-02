import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Compose Tailwind class names safely without style collisions. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

/** Validate standard 8-4-4-4-12 UUID strings safely before API requests. */
export function isValidUuid(value: string): boolean {
  return UUID_PATTERN.test(value.trim());
}

/** Parse an optional URL UUID parameter without forwarding malformed values. */
export function parseUuidQueryParam(raw: string | null): {
  value: string;
  isInvalid: boolean;
} {
  const trimmed = raw?.trim() ?? "";
  if (!trimmed) {
    return { value: "", isInvalid: false };
  }
  if (isValidUuid(trimmed)) {
    return { value: trimmed, isInvalid: false };
  }
  return { value: "", isInvalid: true };
}
