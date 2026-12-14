"use client";

import { Badge } from "@/components/ui/badge";
import type {
  IncubationStageEnum,
  PatentStatusEnum,
  PrototypeStatusEnum,
  PublicationTypeEnum,
  ResearchFundingStatusEnum,
  ResearchMilestoneStatusEnum,
  ResearchProjectStatusEnum,
  ResearchProjectTypeEnum,
  StudentProfileStatusEnum,
  VerificationStatusEnum,
} from "@/lib/api/researchops";

type BadgeVariant =
  | "neutral"
  | "success"
  | "warning"
  | "destructive"
  | "info"
  | "outline"
  | "labops"
  | "researchops"
  | "industryops";

const PROJECT_STATUS_VARIANTS: Record<ResearchProjectStatusEnum, BadgeVariant> = {
  DRAFT: "neutral",
  PROPOSED: "info",
  UNDER_REVIEW: "warning",
  APPROVED: "info",
  IN_PROGRESS: "researchops",
  ON_HOLD: "warning",
  COMPLETED: "success",
  CANCELLED: "destructive",
  REJECTED: "destructive",
};

const PROJECT_TYPE_LABELS: Record<ResearchProjectTypeEnum, string> = {
  FACULTY_RESEARCH: "Faculty Research",
  STUDENT_PROJECT: "Student Project",
  INNOVATION: "Innovation",
};

const MILESTONE_STATUS_VARIANTS: Record<ResearchMilestoneStatusEnum, BadgeVariant> = {
  PENDING: "neutral",
  IN_PROGRESS: "info",
  COMPLETED: "success",
  OVERDUE: "destructive",
  CANCELLED: "outline",
};

const FUNDING_STATUS_VARIANTS: Record<ResearchFundingStatusEnum, BadgeVariant> = {
  PROPOSED: "neutral",
  SANCTIONED: "info",
  ACTIVE: "success",
  EXHAUSTED: "warning",
  CLOSED: "outline",
};

const VERIFICATION_STATUS_VARIANTS: Record<VerificationStatusEnum, BadgeVariant> = {
  SUBMITTED: "warning",
  VERIFIED: "success",
  REJECTED: "destructive",
};

const PATENT_STATUS_VARIANTS: Record<PatentStatusEnum, BadgeVariant> = {
  FILED: "neutral",
  PUBLISHED: "info",
  EXAMINATION: "warning",
  GRANTED: "success",
  ABANDONED: "outline",
  REJECTED: "destructive",
};

const PROTOTYPE_STATUS_VARIANTS: Record<PrototypeStatusEnum, BadgeVariant> = {
  IN_BUILD: "warning",
  TESTED: "info",
  DEMONSTRATED: "success",
};

const INCUBATION_LABELS: Record<IncubationStageEnum, string> = {
  IDEATION: "Ideation",
  PROTOTYPING: "Prototyping",
  INCUBATED: "Incubated",
  COMMERCIALIZED: "Commercialized",
};

const PUBLICATION_TYPE_LABELS: Record<PublicationTypeEnum, string> = {
  JOURNAL: "Journal Article",
  CONFERENCE: "Conference Paper",
  BOOK_CHAPTER: "Book Chapter",
  BOOK: "Book",
  PREPRINT: "Preprint",
};

const STUDENT_STATUS_VARIANTS: Record<StudentProfileStatusEnum, BadgeVariant> = {
  ACTIVE: "success",
  GRADUATED: "info",
  ALUMNI: "neutral",
  WITHDRAWN: "outline",
};

export function ProjectStatusBadge({ status }: { status: ResearchProjectStatusEnum }) {
  return (
    <Badge variant={PROJECT_STATUS_VARIANTS[status] ?? "neutral"}>
      {status.replace(/_/g, " ")}
    </Badge>
  );
}

export function ProjectTypeBadge({ type }: { type: ResearchProjectTypeEnum }) {
  return <Badge variant="researchops">{PROJECT_TYPE_LABELS[type] ?? type}</Badge>;
}

export function MilestoneStatusBadge({
  status,
}: {
  status: ResearchMilestoneStatusEnum;
}) {
  return (
    <Badge variant={MILESTONE_STATUS_VARIANTS[status] ?? "neutral"}>
      {status.replace(/_/g, " ")}
    </Badge>
  );
}

export function FundingStatusBadge({ status }: { status: ResearchFundingStatusEnum }) {
  return <Badge variant={FUNDING_STATUS_VARIANTS[status] ?? "neutral"}>{status}</Badge>;
}

export function VerificationStatusBadge({ status }: { status: VerificationStatusEnum }) {
  return (
    <Badge variant={VERIFICATION_STATUS_VARIANTS[status] ?? "neutral"}>{status}</Badge>
  );
}

export function PatentStatusBadge({ status }: { status: PatentStatusEnum }) {
  return <Badge variant={PATENT_STATUS_VARIANTS[status] ?? "neutral"}>{status}</Badge>;
}

export function PrototypeStatusBadge({ status }: { status: PrototypeStatusEnum }) {
  return (
    <Badge variant={PROTOTYPE_STATUS_VARIANTS[status] ?? "neutral"}>
      {status.replace(/_/g, " ")}
    </Badge>
  );
}

export function StudentStatusBadge({ status }: { status: StudentProfileStatusEnum }) {
  return <Badge variant={STUDENT_STATUS_VARIANTS[status] ?? "neutral"}>{status}</Badge>;
}

export function formatIncubationStage(stage: IncubationStageEnum): string {
  return INCUBATION_LABELS[stage] ?? stage;
}

export function formatPublicationType(type: PublicationTypeEnum): string {
  return PUBLICATION_TYPE_LABELS[type] ?? type;
}

export function formatResearchOpsDate(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
  }).format(d);
}
