"use client";

import { OUTCOME_TYPE_LABELS } from "@/components/industryops/M66Helpers";
import { Badge } from "@/components/ui/badge";
import type { CollaborationOutcomeType } from "@/lib/api/industryops";

type BadgeVariant =
  "outline" | "success" | "warning" | "destructive" | "industryops" | "neutral" | "info";

const OUTCOME_TYPE_VARIANTS: Record<CollaborationOutcomeType, BadgeVariant> = {
  PROTOTYPE_DELIVERED: "info",
  JOINT_PATENT: "success",
  JOINT_PUBLICATION: "industryops",
  CONSULTANCY: "neutral",
  LAB_SETUP: "info",
  PLACEMENT_CONVERSION: "warning",
  OTHER: "outline",
};

export function OutcomeTypeBadge({
  outcomeType,
}: {
  outcomeType: CollaborationOutcomeType;
}) {
  return (
    <Badge variant={OUTCOME_TYPE_VARIANTS[outcomeType] ?? "neutral"}>
      {OUTCOME_TYPE_LABELS[outcomeType] ?? outcomeType}
    </Badge>
  );
}
