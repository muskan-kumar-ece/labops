"use client";

import { CheckCircle2 } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";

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

function ResetPasswordContent() {
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [done, setDone] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!token) {
      setError({ message: "Reset token missing from URL." });
      return;
    }
    if (newPassword !== confirmPassword) {
      setError({ message: "Password confirmation does not match." });
      return;
    }
    setIsSubmitting(true);
    try {
      await apiFetch("/auth/password-reset/confirm/", {
        method: "POST",
        body: { token, new_password: newPassword },
      });
      setDone(true);
    } catch (err) {
      if (err instanceof LabOpsClientError) {
        setError({ message: err.message, requestId: err.requestId });
      } else {
        setError({ message: "Unable to complete password reset." });
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h1" className="text-[20px]">
          Choose a New Password
        </CardTitle>
        <CardDescription>
          Resetting your password immediately revokes all existing sessions across
          devices.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error ? (
          <ErrorState
            title="Reset failed"
            message={error.message}
            requestId={error.requestId}
          />
        ) : null}

        {done ? (
          <div className="space-y-3 rounded-[var(--radius-md)] border border-[var(--success)]/40 bg-[var(--success-subtle)] p-4 text-[13px]">
            <div className="flex items-center gap-2 font-semibold text-[var(--foreground)]">
              <CheckCircle2 className="size-4 text-[var(--success)]" aria-hidden="true" />
              <span>Password Updated Successfully</span>
            </div>
            <p className="text-[var(--muted-foreground)]">
              Your previous sessions have been terminated. Sign in with your new password.
            </p>
            <Link
              href="/login"
              className="inline-flex h-9 items-center rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[13px] font-medium text-[var(--primary-foreground)]"
            >
              Go to Sign In
            </Link>
          </div>
        ) : (
          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
            <div className="space-y-1.5">
              <label htmlFor="new-pw" className="block text-[13px] font-medium">
                New Password (min 10 characters)
              </label>
              <Input
                id="new-pw"
                type="password"
                minLength={10}
                required
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="confirm-pw" className="block text-[13px] font-medium">
                Confirm New Password
              </label>
              <Input
                id="confirm-pw"
                type="password"
                minLength={10}
                required
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
              />
            </div>
            <Button type="submit" isLoading={isSubmitting} className="w-full">
              Update Password
            </Button>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense
      fallback={
        <Card>
          <CardContent className="p-6 text-[13px] text-[var(--muted-foreground)]">
            Loading password reset form...
          </CardContent>
        </Card>
      }
    >
      <ResetPasswordContent />
    </Suspense>
  );
}
