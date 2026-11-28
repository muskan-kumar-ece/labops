import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { StatCard } from "@/components/shared/StatCard";
import { Button } from "@/components/ui/button";

describe("Design System UI Primitives", () => {
  it("renders accessible loading Button with aria-busy", () => {
    render(<Button isLoading>Save Asset</Button>);
    const btn = screen.getByRole("button", { name: /Save Asset/i });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute("aria-busy", "true");
  });

  it("renders ErrorState with role=alert and request_id", () => {
    const onRetry = vi.fn();
    render(
      <ErrorState
        message="Unable to reach service"
        requestId="req_01937abc"
        onRetry={onRetry}
      />
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/request_id: req_01937abc/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("renders EmptyState and StatCard cleanly", () => {
    render(
      <>
        <EmptyState
          title="No equipment yet"
          description="Register an asset to begin tracking calibration and bookings."
        />
        <StatCard label="Active Assets" value={42} helperText="Scoped to lab" />
      </>
    );
    expect(screen.getByText("No equipment yet")).toBeInTheDocument();
    expect(screen.getByText("42")).toBeInTheDocument();
  });
});
