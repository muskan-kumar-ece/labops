"use client";

import { Building2, CheckCircle2 } from "lucide-react";
import Link from "next/link";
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
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { setPendingMfaChallenge } from "@/lib/auth/context";
import { LoginResponse } from "@/lib/auth/types";

interface VerifiedInviteInfo {
  valid: boolean;
  tenant_id: string;
  tenant_name: string;
  tenant_slug: string;
  email: string;
  full_name: string;
  existing_account: boolean;
  expires_at: string;
}

function AcceptInviteContent() {
  const router = useRouter();
  const params = useSearchParams();
  const token = params.get("token") ?? "";

  const [inviteInfo, setInviteInfo] = useState<VerifiedInviteInfo | null>(null);
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [isLoading, setIsLoading] = useState(Boolean(token));
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  useEffect(() => {
    void apiFetch("/auth/csrf/").catch(() => undefined);
    if (!token) {
      return;
    }

    let cancelled = false;
    async function verify() {
      setIsLoading(true);
      setError(null);
      try {
        const res = await apiFetch<VerifiedInviteInfo>("/auth/invitations/verify/", {
          method: "POST",
          body: { token },
        });
        if (!cancelled) {
          setInviteInfo(res);
          setFullName(res.full_name || "");
        }
      } catch (err) {
        if (!cancelled) {
          if (err instanceof LabOpsClientError) {
            setError({ message: err.message, requestId: err.requestId });
          } else {
            setError({ message: "Unable to verify invitation token." });
          }
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    }
    void verify();
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function handleAccept(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setIsSubmitting(true);
    try {
      const res = await apiFetch<LoginResponse>("/auth/invitations/accept/", {
        method: "POST",
        body: {
          token,
          full_name: fullName.trim(),
          phone: phone.trim(),
          password,
        },
      });
      if (res.mfa_required) {
        if (res.challenge_token) {
          setPendingMfaChallenge({
            challengeToken: res.challenge_token,
            enrollmentRequired: Boolean(res.mfa_enrollment_required),
          });
        }
        router.push(res.mfa_enrollment_required ? "/mfa?enroll=1" : "/mfa");
        return;
      }
      router.push("/dashboard");
    } catch (err) {
      if (err instanceof LabOpsClientError) {
        setError({ message: err.message, requestId: err.requestId });
      } else {
        setError({ message: "Could not accept invitation." });
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <Badge variant="info" className="w-fit">
          Institutional Onboarding
        </Badge>
        <CardTitle as="h1" className="text-[20px]">
          Accept Workspace Invitation
        </CardTitle>
        <CardDescription>
          Activate your staff membership for an institutional workspace.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {isLoading ? (
          <p className="text-[13px] text-[var(--muted-foreground)]">
            Verifying single-use 72-hour invitation token...
          </p>
        ) : null}

        {error || !token ? (
          <div className="space-y-3">
            <ErrorState
              title="Invitation unavailable"
              message={error?.message ?? "Invitation token missing from link."}
              requestId={error?.requestId}
            />
            <Link
              href="/login"
              className="inline-block text-[13px] font-medium text-[var(--primary)] hover:underline"
            >
              Return to sign-in
            </Link>
          </div>
        ) : null}

        {inviteInfo ? (
          <>
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[13px]">
              <div className="flex items-center gap-2 font-semibold text-[var(--foreground)]">
                <Building2 className="size-4 text-[var(--primary)]" aria-hidden="true" />
                <span>{inviteInfo.tenant_name}</span>
              </div>
              <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                Invited Email: {inviteInfo.email}
              </p>
            </div>

            <form onSubmit={(e) => void handleAccept(e)} className="space-y-4">
              {!inviteInfo.existing_account ? (
                <>
                  <div className="space-y-1.5">
                    <label
                      htmlFor="invite-name"
                      className="block text-[13px] font-medium"
                    >
                      Full Name
                    </label>
                    <Input
                      id="invite-name"
                      required
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label
                      htmlFor="invite-phone"
                      className="block text-[13px] font-medium"
                    >
                      Phone (Optional)
                    </label>
                    <Input
                      id="invite-phone"
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                    />
                  </div>
                </>
              ) : null}

              <div className="space-y-1.5">
                <label
                  htmlFor="invite-password"
                  className="block text-[13px] font-medium"
                >
                  {inviteInfo.existing_account
                    ? "Confirm Your Existing Account Password"
                    : "Create Password (min 10 characters)"}
                </label>
                <Input
                  id="invite-password"
                  type="password"
                  required
                  minLength={inviteInfo.existing_account ? 1 : 10}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>

              <Button type="submit" isLoading={isSubmitting} className="w-full">
                <CheckCircle2 className="size-4" aria-hidden="true" />
                <span>Activate Membership</span>
              </Button>
            </form>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

export default function AcceptInvitePage() {
  return (
    <Suspense
      fallback={
        <Card>
          <CardContent className="p-6 text-[13px] text-[var(--muted-foreground)]">
            Loading invitation details...
          </CardContent>
        </Card>
      }
    >
      <AcceptInviteContent />
    </Suspense>
  );
}
