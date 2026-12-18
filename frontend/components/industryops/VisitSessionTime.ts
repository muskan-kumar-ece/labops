import type { DepartmentRecord } from "@/lib/api/industryops";
import type { ActiveMembership, AuthContextPayload } from "@/lib/auth/types";

const OVERSIGHT_ROLES = new Set([
  "institution_owner",
  "institution_admin",
  "university_admin",
  "campus_admin",
  "department_head",
  "industry_relations_officer",
  "placement_officer",
]);

const OVERSIGHT_PERMISSIONS = new Set([
  "industryops.companies.manage",
  "organization.departments.manage",
]);

export function resolveSafeTimeZone(timeZone?: string | null): string {
  const candidate = (timeZone ?? "").trim() || "Asia/Kolkata";
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: candidate });
    return candidate;
  } catch {
    return "UTC";
  }
}

export function getTenantTodayIso(timeZone?: string | null): string {
  const tz = resolveSafeTimeZone(timeZone);
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: tz,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
}

function getTzWallParts(epochMs: number, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(epochMs));

  const map: Record<string, number> = {};
  for (const part of parts) {
    if (part.type !== "literal") {
      map[part.type] = Number(part.value);
    }
  }
  return {
    year: map.year ?? 1970,
    month: map.month ?? 1,
    day: map.day ?? 1,
    hour: (map.hour ?? 0) % 24,
    minute: map.minute ?? 0,
    second: map.second ?? 0,
  };
}

function computeZoneOffsetMinutes(epochMs: number, timeZone: string): number {
  const p = getTzWallParts(epochMs, timeZone);
  const asUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, 0);
  const roundedEpoch = Math.floor(epochMs / 60000) * 60000;
  return Math.round((asUtc - roundedEpoch) / 60000);
}

/**
 * Convert HTML `<input type="datetime-local">` ("YYYY-MM-DDTHH:mm") interpreted
 * strictly inside `tenants.timezone` into an explicit offset ISO-8601 timestamp
 * (e.g. "2026-12-19T01:00:00+05:30" or "...Z"), never emitting a naive timestamp.
 */
export function localDateTimeInputToTzIso(
  localValue: string,
  timeZone?: string | null
): string | null {
  const clean = localValue.trim();
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(clean);
  if (!match) {
    return null;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const tz = resolveSafeTimeZone(timeZone);

  const wallUtc = Date.UTC(year, month - 1, day, hour, minute, 0);
  const guessOffsetMin = computeZoneOffsetMinutes(wallUtc, tz);
  const exactInstantMs = wallUtc - guessOffsetMin * 60000;
  const finalOffsetMin = computeZoneOffsetMinutes(exactInstantMs, tz);

  const pad = (n: number) => String(n).padStart(2, "0");
  const datePart = `${match[1]}-${match[2]}-${match[3]}T${pad(hour)}:${pad(minute)}:00`;
  if (finalOffsetMin === 0) {
    return `${datePart}Z`;
  }
  const sign = finalOffsetMin >= 0 ? "+" : "-";
  const absMin = Math.abs(finalOffsetMin);
  const offH = pad(Math.floor(absMin / 60));
  const offM = pad(absMin % 60);
  return `${datePart}${sign}${offH}:${offM}`;
}

export function formatUtcIsoToTenantDatetimeLocalInput(
  isoTimestamp?: string | null,
  timeZone?: string | null
): string {
  if (!isoTimestamp) {
    return "";
  }
  const ms = Date.parse(isoTimestamp);
  if (Number.isNaN(ms)) {
    return "";
  }
  const tz = resolveSafeTimeZone(timeZone);
  const p = getTzWallParts(ms, tz);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${String(p.year).padStart(4, "0")}-${pad(p.month)}-${pad(p.day)}T${pad(p.hour)}:${pad(p.minute)}`;
}

export function formatTenantLocalDateTime(
  isoTimestamp?: string | null,
  timeZone?: string | null
): string {
  if (!isoTimestamp) {
    return "—";
  }
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) {
    return isoTimestamp;
  }
  const tz = resolveSafeTimeZone(timeZone);
  return date.toLocaleString("en-IN", {
    timeZone: tz,
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
    timeZoneName: "short",
  });
}

export function isVisitSessionSelfOnlyActor(auth?: AuthContextPayload | null): boolean {
  if (!auth?.membership) {
    return false;
  }
  if (auth.membership.scope_level === "OWNED_ONLY") {
    return true;
  }
  const roles = auth.roles ?? [];
  if (!roles.includes("faculty_member")) {
    return false;
  }
  if (roles.some((r) => OVERSIGHT_ROLES.has(r))) {
    return false;
  }
  const perms = auth.permissions ?? [];
  return !perms.some((p) => OVERSIGHT_PERMISSIONS.has(p));
}

export function filterVisitSessionScopedDepartments(
  departments: DepartmentRecord[],
  membership?: ActiveMembership | null
): DepartmentRecord[] {
  if (!membership || membership.scope_level === "TENANT") {
    return departments;
  }
  const allowedCampuses = new Set(
    membership.scoped_campus_ids.length > 0
      ? membership.scoped_campus_ids
      : membership.primary_campus_id
        ? [membership.primary_campus_id]
        : []
  );
  const allowedDepts = new Set(
    membership.scoped_department_ids.length > 0
      ? membership.scoped_department_ids
      : membership.primary_department_id
        ? [membership.primary_department_id]
        : []
  );

  if (membership.scope_level === "CAMPUS") {
    return allowedCampuses.size > 0
      ? departments.filter((d) => allowedCampuses.has(d.campus_id))
      : [];
  }
  if (
    membership.scope_level === "DEPARTMENT" ||
    membership.scope_level === "OWNED_ONLY"
  ) {
    return departments.filter((d) => {
      if (allowedDepts.size > 0 && !allowedDepts.has(d.id)) {
        return false;
      }
      if (allowedCampuses.size > 0 && !allowedCampuses.has(d.campus_id)) {
        return false;
      }
      return allowedDepts.size > 0 || allowedCampuses.size > 0;
    });
  }
  return [];
}

export function getDefaultDepartmentId(
  membership?: ActiveMembership | null,
  scopedDepartments: DepartmentRecord[] = []
): string {
  if (!membership) {
    return "";
  }
  const depts =
    membership.scoped_department_ids.length > 0
      ? membership.scoped_department_ids
      : membership.primary_department_id
        ? [membership.primary_department_id]
        : [];
  if (depts.length === 1 && scopedDepartments.some((d) => d.id === depts[0])) {
    return depts[0] ?? "";
  }
  if (scopedDepartments.length === 1) {
    return scopedDepartments[0]?.id ?? "";
  }
  return "";
}
