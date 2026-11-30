"use client";

import {
  ArrowLeft,
  Building2,
  CreditCard,
  FileSearch,
  LifeBuoy,
  LogOut,
  ShieldAlert,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth/context";
import { cn } from "@/lib/utils";

export function PlatformAdminShell({ children }: { children: ReactNode }) {
  const { auth, logout } = useAuth();
  const pathname = usePathname();

  const links = [
    { href: "/platform/tenants", label: "Institution Tenants", icon: Building2 },
    { href: "/platform/plans", label: "Subscription Plans", icon: CreditCard },
    { href: "/platform/support-tickets", label: "Support Triage", icon: LifeBuoy },
    { href: "/platform/audit-logs", label: "Platform Audit Log", icon: FileSearch },
  ];

  return (
    <div className="flex min-h-[100dvh] flex-col bg-[var(--background)] text-[var(--foreground)]">
      <header className="sticky top-0 z-30 border-b border-[var(--warning)]/35 bg-[var(--card)]">
        <div className="mx-auto flex h-16 max-w-[1440px] items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <span className="inline-flex size-8 items-center justify-center rounded-[var(--radius-md)] bg-[var(--warning-solid)] text-white">
              <ShieldAlert className="size-4" aria-hidden="true" />
            </span>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-[14px] font-semibold tracking-[-0.01em]">
                  LabOps Control Plane
                </span>
                <Badge variant="warning" className="hidden sm:inline-flex">
                  Isolated Super Admin
                </Badge>
              </div>
              <p className="hidden text-[11px] text-[var(--muted-foreground)] sm:block">
                Audited global tenant provisioning and emergency MFA governance
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {auth && auth.workspaces.length > 0 ? (
              <Link
                href="/dashboard"
                aria-label="Workspace"
                className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-2.5 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
              >
                <ArrowLeft className="size-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">Workspace</span>
              </Link>
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-label="Sign Out"
              onClick={() => void logout()}
            >
              <LogOut className="size-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Sign Out</span>
            </Button>
          </div>
        </div>

        <div className="border-t border-[var(--border)] bg-[var(--muted)]/40">
          <nav
            aria-label="Platform control plane navigation"
            className="mx-auto flex max-w-[1440px] items-center gap-2 overflow-x-auto px-4 py-2 sm:px-6 lg:px-8"
          >
            {links.map((item) => {
              const Icon = item.icon;
              const active =
                pathname === item.href || pathname.startsWith(`${item.href}/`);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "inline-flex h-8 shrink-0 items-center gap-2 rounded-[var(--radius-md)] px-3 text-[13px] font-medium transition-colors",
                    active
                      ? "bg-[var(--card)] text-[var(--foreground)] shadow-xs"
                      : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                  )}
                >
                  <Icon className="size-3.5" aria-hidden="true" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 lg:px-8">
        {children}
      </main>
    </div>
  );
}
