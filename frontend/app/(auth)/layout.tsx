import { LockKeyhole } from "lucide-react";
import Link from "next/link";
import { ReactNode } from "react";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-[100dvh] flex-col bg-[var(--background)] text-[var(--foreground)]">
      <header className="border-b border-[var(--border)] bg-[var(--card)]">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5">
            <span className="inline-flex size-8 items-center justify-center rounded-[var(--radius-md)] bg-[var(--primary)] font-mono text-[13px] font-semibold text-[var(--primary-foreground)]">
              LO
            </span>
            <span className="text-[15px] font-semibold tracking-[-0.01em]">LabOps</span>
          </Link>
          <div className="inline-flex items-center gap-1.5 text-[12px] text-[var(--muted-foreground)]">
            <LockKeyhole className="size-3.5 text-[var(--primary)]" aria-hidden="true" />
            <span>Invite-Only Institutional Access</span>
          </div>
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 py-10">
        <div className="w-full max-w-md">{children}</div>
      </main>
    </div>
  );
}
