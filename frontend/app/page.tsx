import Link from "next/link";
import {
  Building2,
  FlaskConical,
  Handshake,
  LockKeyhole,
  ShieldCheck,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

const MODULES = [
  {
    badge: "LabOps",
    variant: "labops" as const,
    icon: FlaskConical,
    title: "Laboratory Operations",
    description:
      "Manage labs, equipment QR identities, corrective maintenance, calibration logs, stock ledgers, and conflict-free bookings.",
  },
  {
    badge: "ResearchOps",
    variant: "researchops" as const,
    icon: Building2,
    title: "Research & Innovation",
    description:
      "Coordinate faculty grants, non-login student project teams, guide allocations, milestones, publications, patents, and TRL prototypes.",
  },
  {
    badge: "IndustryOps",
    variant: "industryops" as const,
    icon: Handshake,
    title: "Industry Collaboration",
    description:
      "Track corporate partners, MoU renewals, officer-managed student internships, visits, sponsored projects, and verified outcomes.",
  },
];

export default function HomePage() {
  return (
    <div className="flex min-h-[100dvh] flex-col bg-[var(--background)] text-[var(--foreground)]">
      <header className="border-b border-[var(--border)] bg-[var(--card)]">
        <div className="mx-auto flex h-16 max-w-[1440px] items-center justify-between px-4 sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <span className="inline-flex size-8 items-center justify-center rounded-[var(--radius-md)] bg-[var(--primary)] font-mono text-[13px] font-semibold text-[var(--primary-foreground)]">
              LO
            </span>
            <span className="text-[15px] font-semibold tracking-[-0.01em]">LabOps</span>
            <Badge variant="outline" className="hidden sm:inline-flex">
              Phase 0 Foundation
            </Badge>
          </div>
          <nav aria-label="Primary navigation" className="flex items-center gap-3">
            <Link
              href="/api/v1/schema/"
              prefetch={false}
              className="rounded-[var(--radius-md)] px-3 py-2 text-[13px] font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            >
              OpenAPI v1
            </Link>
            <Link
              href="/health/live/"
              prefetch={false}
              className="inline-flex h-9 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
            >
              API Health
            </Link>
            <Link
              href="/login"
              className="inline-flex h-9 items-center rounded-[var(--radius-md)] bg-[var(--primary)] px-3.5 text-[13px] font-medium text-[var(--primary-foreground)] transition-colors hover:opacity-95"
            >
              Sign In
            </Link>
          </nav>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-[1440px] flex-1 flex-col justify-center px-4 py-10 sm:px-6 lg:px-8">
        <section className="grid grid-cols-1 items-start gap-8 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <Badge variant="info" className="mb-3">
              Institutional Operations & Innovation Platform
            </Badge>
            <h1 className="max-w-[20ch] text-[28px] font-semibold leading-[1.2] tracking-[-0.02em] sm:text-[36px]">
              Every Lab. Every Project. Every Partnership.
            </h1>
            <p className="mt-4 max-w-[60ch] text-[14px] leading-6 text-[var(--muted-foreground)] sm:text-[15px]">
              One unified multi-tenant workspace for colleges and universities across
              India, combining laboratory operations, research lifecycle governance, and
              industry collaboration under single institutional tenant isolation.
            </p>
            <div className="mt-6 flex flex-wrap items-center gap-3">
              <div className="inline-flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3.5 py-2 text-[13px] text-[var(--foreground)]">
                <LockKeyhole
                  className="size-4 text-[var(--primary)]"
                  aria-hidden="true"
                />
                <span>Invite-Only Access & MFA Ready (Phase 2)</span>
              </div>
              <div className="inline-flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3.5 py-2 text-[13px] text-[var(--foreground)]">
                <ShieldCheck
                  className="size-4 text-[var(--success)]"
                  aria-hidden="true"
                />
                <span>PostgreSQL FORCE RLS Foundation</span>
              </div>
            </div>
          </div>

          <div className="lg:col-span-5">
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <CardTitle>Phase 0 Foundation Status</CardTitle>
                  <Badge variant="warning">Pre-Tenant Build</Badge>
                </div>
                <CardDescription>
                  Workspace infrastructure and architectural guardrails initialized per
                  Implementation Roadmap Phase 0.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <dl className="divide-y divide-[var(--border)] text-[13px]">
                  <div className="flex items-center justify-between py-2.5">
                    <dt className="text-[var(--muted-foreground)]">
                      Platform Architecture
                    </dt>
                    <dd className="font-mono text-[12px] font-medium">
                      Django 5 + Next.js App Router
                    </dd>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <dt className="text-[var(--muted-foreground)]">Tenant Isolation</dt>
                    <dd className="font-mono text-[12px] font-medium">
                      SET LOCAL + labops_app
                    </dd>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <dt className="text-[var(--muted-foreground)]">Primary Keys</dt>
                    <dd className="font-mono text-[12px] font-medium">Python UUIDv7</dd>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <dt className="text-[var(--muted-foreground)]">Subscription Scope</dt>
                    <dd className="font-medium">All 3 Modules Unified</dd>
                  </div>
                </dl>
              </CardContent>
            </Card>
          </div>
        </section>

        <section
          aria-labelledby="integrated-modules-heading"
          className="mt-10 border-t border-[var(--border)] pt-8"
        >
          <h2
            id="integrated-modules-heading"
            className="text-[18px] font-semibold leading-6 tracking-[-0.01em]"
          >
            Unified Institutional Modules
          </h2>
          <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-3">
            {MODULES.map((mod) => {
              const Icon = mod.icon;
              return (
                <Card key={mod.badge}>
                  <CardHeader>
                    <div className="flex items-center justify-between">
                      <Badge variant={mod.variant}>{mod.badge}</Badge>
                      <Icon
                        className="size-4 text-[var(--muted-foreground)]"
                        aria-hidden="true"
                      />
                    </div>
                    <CardTitle className="mt-2">{mod.title}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-[13px] leading-[18px] text-[var(--muted-foreground)]">
                      {mod.description}
                    </p>
                  </CardContent>
                </Card>
              );
            })}
          </div>
        </section>
      </main>

      <footer className="border-t border-[var(--border)] bg-[var(--card)]">
        <div className="mx-auto flex max-w-[1440px] flex-col gap-2 px-4 py-4 text-[12px] text-[var(--muted-foreground)] sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
          <span>LabOps · Institutional Operations & Innovation Platform</span>
          <span className="font-mono">Wave 7 Phase-0 Baseline</span>
        </div>
      </footer>
    </div>
  );
}
