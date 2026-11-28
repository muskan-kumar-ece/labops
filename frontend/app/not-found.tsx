import Link from "next/link";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export default function NotFoundPage() {
  return (
    <main className="mx-auto flex min-h-[60vh] max-w-lg items-center px-4 py-12">
      <Card className="w-full">
        <CardHeader>
          <CardTitle>Page not found</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-[13px] text-[var(--muted-foreground)]">
            The requested route does not exist or is unavailable in this workspace.
          </p>
          <Link
            href="/"
            className="mt-4 inline-flex h-9 items-center rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[13px] font-medium text-[var(--primary-foreground)]"
          >
            Return Home
          </Link>
        </CardContent>
      </Card>
    </main>
  );
}
