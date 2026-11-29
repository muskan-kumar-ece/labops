"use client";

import { MailCheck } from "lucide-react";
import Link from "next/link";
import { FormEvent, useState } from "react";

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

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setIsSubmitting(true);
    try {
      await apiFetch("/auth/password-reset/request/", {
        method: "POST",
        body: { email: email.trim() },
      });
      setSubmitted(true);
    } catch (err) {
      if (err instanceof LabOpsClientError) {
        setError({ message: err.message, requestId: err.requestId });
      } else {
        setError({ message: "Unable to process password reset request." });
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h1" className="text-[20px]">
          Reset Password
        </CardTitle>
        <CardDescription>
          We will send a single-use 30-minute reset link to active institutional accounts.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error ? (
          <ErrorState
            title="Request error"
            message={error.message}
            requestId={error.requestId}
          />
        ) : null}

        {submitted ? (
          <div className="space-y-3 rounded-[var(--radius-md)] border border-[var(--success)]/40 bg-[var(--success-subtle)] p-4 text-[13px]">
            <div className="flex items-center gap-2 font-semibold text-[var(--foreground)]">
              <MailCheck className="size-4 text-[var(--success)]" aria-hidden="true" />
              <span>Check Your Institutional Inbox</span>
            </div>
            <p className="text-[var(--muted-foreground)]">
              If an active account exists for <strong>{email}</strong>, password reset
              instructions have been dispatched.
            </p>
            <Link
              href="/login"
              className="inline-block font-medium text-[var(--primary)] hover:underline"
            >
              Return to sign-in
            </Link>
          </div>
        ) : (
          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
            <div className="space-y-1.5">
              <label htmlFor="reset-email" className="block text-[13px] font-medium">
                Institutional Email
              </label>
              <Input
                id="reset-email"
                type="email"
                required
                placeholder="name@institution.edu.in"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <Button type="submit" isLoading={isSubmitting} className="w-full">
              Send Reset Instructions
            </Button>
            <div className="text-center">
              <Link
                href="/login"
                className="text-[12px] font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              >
                Back to sign-in
              </Link>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}
