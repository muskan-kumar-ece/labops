"use client";

import { CheckCircle2, Copy, KeyRound, ShieldCheck } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { getPendingMfaChallenge, setPendingMfaChallenge } from "@/lib/auth/context";
import { sanitizeNextPath } from "@/lib/auth/next-path";
import { MfaVerifyResponse } from "@/lib/auth/types";

function MfaPageContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialEnroll = searchParams.get("enroll") === "1";
  const safeNext = sanitizeNextPath(searchParams.get("next"));

  const [mode, setMode] = useState<"totp" | "recovery">("totp");
  const [enrollData, setEnrollData] = useState<{
    secret: string;
    otpauth_uri: string;
    account_name: string;
  } | null>(null);
  const [code, setCode] = useState("");
  const [recoveryCode, setRecoveryCode] = useState("");
  const [issuedRecoveryCodes, setIssuedRecoveryCodes] = useState<string[] | null>(null);
  const [finalDestination, setFinalDestination] = useState("/dashboard");
  const [copiedSecret, setCopiedSecret] = useState(false);
  const [isLoadingEnroll, setIsLoadingEnroll] = useState(initialEnroll);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  useEffect(() => {
    const pending = getPendingMfaChallenge();
    const shouldEnroll = initialEnroll || Boolean(pending?.enrollmentRequired);
    if (!shouldEnroll) {
      return;
    }

    let cancelled = false;
    async function loadSetup() {
      setIsLoadingEnroll(true);
      setError(null);
      try {
        const res = await apiFetch<{
          secret: string;
          otpauth_uri: string;
          account_name: string;
        }>("/auth/mfa/enroll/", {
          method: "POST",
          body: pending?.challengeToken
            ? { challenge_token: pending.challengeToken }
            : {},
          skipAuthRefresh: true,
        });
        if (!cancelled) {
          setEnrollData(res);
        }
      } catch (err) {
        if (!cancelled) {
          if (err instanceof LabOpsClientError) {
            setError({ message: err.message, requestId: err.requestId });
          } else {
            setError({ message: "Unable to start MFA enrollment setup." });
          }
        }
      } finally {
        if (!cancelled) {
          setIsLoadingEnroll(false);
        }
      }
    }
    void loadSetup();
    return () => {
      cancelled = true;
    };
  }, [initialEnroll]);

  async function handleVerify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setIsSubmitting(true);
    const pending = getPendingMfaChallenge();
    try {
      const payload =
        mode === "recovery" && !enrollData
          ? {
              challenge_token: pending?.challengeToken ?? "",
              recovery_code: recoveryCode.trim(),
            }
          : {
              challenge_token: pending?.challengeToken ?? "",
              code: code.trim(),
            };

      const res = await apiFetch<MfaVerifyResponse>("/auth/mfa/verify/", {
        method: "POST",
        body: payload,
        skipAuthRefresh: true,
      });

      setPendingMfaChallenge(null);
      const isPlatformOnly = Boolean(res.user.is_platform_admin && !res.active_tenant);
      const defaultDest = isPlatformOnly ? "/platform/tenants" : "/dashboard";
      const dest =
        safeNext &&
        (isPlatformOnly
          ? safeNext.startsWith("/platform")
          : !safeNext.startsWith("/platform"))
          ? safeNext
          : defaultDest;

      if (res.recovery_codes && res.recovery_codes.length > 0) {
        setFinalDestination(dest);
        setIssuedRecoveryCodes(res.recovery_codes);
        return;
      }
      router.push(dest);
    } catch (err) {
      if (err instanceof LabOpsClientError) {
        setError({ message: err.message, requestId: err.requestId });
      } else {
        setError({ message: "Unable to verify MFA code." });
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  if (issuedRecoveryCodes) {
    return (
      <Card>
        <CardHeader>
          <Badge variant="success" className="w-fit">
            MFA Activated
          </Badge>
          <CardTitle as="h1" className="text-[20px]">
            Save Your Backup Codes
          </CardTitle>
          <CardDescription>
            Store these 10 single-use recovery codes securely offline. They are shown only
            once.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-2 gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 font-mono text-[13px] tabular-nums">
            {issuedRecoveryCodes.map((c) => (
              <div key={c} className="rounded bg-[var(--card)] px-2.5 py-1.5 text-center">
                {c}
              </div>
            ))}
          </div>
          <Button
            type="button"
            variant="outline"
            className="w-full"
            onClick={() => {
              void navigator.clipboard
                ?.writeText(issuedRecoveryCodes.join("\n"))
                .then(() => setCopiedSecret(true))
                .catch(() => setCopiedSecret(false));
            }}
          >
            <Copy className="size-4" aria-hidden="true" />
            <span>{copiedSecret ? "Copied to Clipboard" : "Copy All Backup Codes"}</span>
          </Button>
          <Button
            type="button"
            className="w-full"
            onClick={() => router.push(finalDestination)}
          >
            <CheckCircle2 className="size-4" aria-hidden="true" />
            <span>I Have Stored My Codes Safely — Continue</span>
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <div className="mb-1 inline-flex w-fit items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--muted)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--muted-foreground)]">
          <ShieldCheck className="size-3.5 text-[var(--primary)]" aria-hidden="true" />
          <span>RFC 6238 Authenticator Verification</span>
        </div>
        <CardTitle as="h1" className="text-[20px]">
          {enrollData ? "Enroll Authenticator App (TOTP)" : "Two-Factor Verification"}
        </CardTitle>
        <CardDescription>
          {enrollData
            ? "Add this secret key into Google Authenticator, Authy, or 1Password, then confirm the 6-digit code."
            : "Enter the 6-digit code from your authenticator app or a backup recovery code."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error ? (
          <ErrorState
            title="MFA verification error"
            message={error.message}
            requestId={error.requestId}
          />
        ) : null}

        {isLoadingEnroll ? (
          <p className="text-[13px] text-[var(--muted-foreground)]">
            Generating encrypted TOTP provisioning secret...
          </p>
        ) : null}

        {enrollData ? (
          <div className="space-y-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3">
            <p className="text-[12px] font-medium text-[var(--muted-foreground)]">
              Manual TOTP Secret ({enrollData.account_name})
            </p>
            <div className="flex items-center justify-between gap-2">
              <code className="break-all font-mono text-[13px] font-semibold text-[var(--foreground)]">
                {enrollData.secret}
              </code>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  void navigator.clipboard
                    ?.writeText(enrollData.secret)
                    .then(() => setCopiedSecret(true))
                    .catch(() => setCopiedSecret(false));
                }}
              >
                <Copy className="size-3.5" aria-hidden="true" />
                <span>{copiedSecret ? "Copied" : "Copy"}</span>
              </Button>
            </div>
            <details className="text-[11px] text-[var(--muted-foreground)]">
              <summary className="cursor-pointer font-medium">
                Show otpauth:// provisioning URI
              </summary>
              <code className="mt-1 block break-all font-mono text-[11px]">
                {enrollData.otpauth_uri}
              </code>
            </details>
          </div>
        ) : (
          <Tabs
            tabs={[
              { id: "totp", label: "6-Digit TOTP Code" },
              { id: "recovery", label: "Backup Recovery Code" },
            ]}
            activeTab={mode}
            onChange={(id) => setMode(id as "totp" | "recovery")}
          />
        )}

        <form onSubmit={(e) => void handleVerify(e)} className="space-y-4">
          {mode === "totp" || enrollData ? (
            <div className="space-y-1.5">
              <label
                htmlFor="mfa-code"
                className="block text-[13px] font-medium text-[var(--foreground)]"
              >
                6-Digit Authenticator Code
              </label>
              <Input
                id="mfa-code"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={8}
                required
                placeholder="123456"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                className="font-mono tracking-widest"
              />
            </div>
          ) : (
            <div className="space-y-1.5">
              <label
                htmlFor="mfa-recovery"
                className="block text-[13px] font-medium text-[var(--foreground)]"
              >
                Single-Use Backup Recovery Code
              </label>
              <Input
                id="mfa-recovery"
                required
                placeholder="XXXX-YYYY"
                value={recoveryCode}
                onChange={(e) => setRecoveryCode(e.target.value)}
                className="font-mono uppercase"
              />
            </div>
          )}

          <Button type="submit" isLoading={isSubmitting} className="w-full">
            <KeyRound className="size-4" aria-hidden="true" />
            <span>{enrollData ? "Activate MFA & Continue" : "Verify & Continue"}</span>
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

export default function MfaPage() {
  return (
    <Suspense
      fallback={
        <Card>
          <CardContent className="p-6 text-[13px] text-[var(--muted-foreground)]">
            Loading MFA verification...
          </CardContent>
        </Card>
      }
    >
      <MfaPageContent />
    </Suspense>
  );
}
