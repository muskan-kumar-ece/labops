"use client";

import { ErrorState } from "@/components/shared/ErrorState";

export default function GlobalErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="mx-auto flex min-h-[60vh] max-w-xl items-center px-4 py-12">
      <div className="w-full">
        <ErrorState
          title="Application error"
          message="An unexpected client rendering error occurred. Please retry."
          requestId={error.digest}
          onRetry={reset}
        />
      </div>
    </main>
  );
}
