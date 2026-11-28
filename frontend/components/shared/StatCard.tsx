import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

export interface StatCardProps {
  label: string;
  value: string | number;
  helperText?: string;
  isLoading?: boolean;
}

export function StatCard({ label, value, helperText, isLoading = false }: StatCardProps) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-[13px] font-medium text-[var(--muted-foreground)]">
          {label}
        </CardTitle>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <div aria-busy="true">
            <Skeleton className="h-7 w-24" />
            <Skeleton className="mt-2 h-4 w-32" />
          </div>
        ) : (
          <>
            <p className="tabular-nums text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
              {value}
            </p>
            {helperText ? (
              <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                {helperText}
              </p>
            ) : null}
          </>
        )}
      </CardContent>
    </Card>
  );
}
