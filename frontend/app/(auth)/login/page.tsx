"use client";

import { ArrowRight, KeyRound, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { setPendingMfaChallenge } from "@/lib/auth/context";
import { appendNextParam, sanitizeNextPath } from "@/lib/auth/next-path";
import { LoginResponse } from "@/lib/auth/types";

function getSafeWindowNext(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  const params = new URLSearchParams(window.location.search);
  return sanitizeNextPath(params.get("next"));
}

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  useEffect(() => {
    void apiFetch("/auth/csrf/").catch(() => undefined);
  }, []);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setIsSubmitting(true);
    try {
      const res = await apiFetch<LoginResponse>("/auth/login/", {
        method: "POST",
        body: { email: email.trim(), password },
        skipAuthRefresh: true,
      });

      const safeNext = getSafeWindowNext();

      if (res.mfa_required) {
        if (res.challenge_token) {
          setPendingMfaChallenge({
            challengeToken: res.challenge_token,
            enrollmentRequired: Boolean(res.mfa_enrollment_required),
          });
        }
        const mfaBase = res.mfa_enrollment_required ? "/mfa?enroll=1" : "/mfa";
        router.push(appendNextParam(mfaBase, safeNext));
        return;
      }

      if (res.user?.is_platform_admin && !res.active_tenant) {
        router.push(safeNext?.startsWith("/platform") ? safeNext : "/platform/tenants");
        return;
      }
      router.push(
        safeNext && !safeNext.startsWith("/platform") ? safeNext : "/dashboard"
      );
    } catch (err) {
      if (err instanceof LabOpsClientError) {
        setError({ message: err.message, requestId: err.requestId });
      } else {
        setError({ message: "Unable to sign in. Please verify your credentials." });
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div className="mb-1 inline-flex w-fit items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--muted)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--muted-foreground)]">
          <ShieldCheck className="size-3.5 text-[var(--primary)]" aria-hidden="true" />
          <span>Institutional Single Workspace Sign-In</span>
        </div>
        <CardTitle as="h1" className="text-[20px]">
          Sign in to LabOps
        </CardTitle>
        <CardDescription>
          Enter your invited institutional email and password. Public signup is disabled.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {error ? (
          <div className="mb-4">
            <ErrorState
              title="Sign-in failed"
              message={error.message}
              requestId={error.requestId}
            />
          </div>
        ) : null}

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor="login-email"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Institutional Email
            </label>
            <Input
              id="login-email"
              type="email"
              autoComplete="email"
              required
              placeholder="name@institution.edu.in"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label
                htmlFor="login-password"
                className="block text-[13px] font-medium text-[var(--foreground)]"
              >
                Password
              </label>
              <Link
                href="/forgot-password"
                className="text-[12px] font-medium text-[var(--primary)] hover:underline"
              >
                Forgot password?
              </Link>
            </div>
            <Input
              id="login-password"
              type="password"
              autoComplete="current-password"
              required
              placeholder="Enter your password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          <Button type="submit" isLoading={isSubmitting} className="w-full">
            <KeyRound className="size-4" aria-hidden="true" />
            <span>Sign In</span>
            <ArrowRight className="size-4" aria-hidden="true" />
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
