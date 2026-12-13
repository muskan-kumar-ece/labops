"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, GraduationCap } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { useAuth } from "@/lib/auth/context";
import type { components } from "@/lib/api/generated/v1";

type StudentDetail = components["schemas"]["StudentProfileDetail"];
type StudentUpdate = components["schemas"]["StudentProfileUpdateRequest"];
const statuses = ["ACTIVE", "GRADUATED", "WITHDRAWN", "ALUMNI"] as const;

export default function ResearchOpsStudentDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState<{ full_name: string; roll_number: string; program: string; current_semester: string; graduation_year: string; status: StudentUpdate["status"] }>({ full_name: "", roll_number: "", program: "", current_semester: "", graduation_year: "", status: "ACTIVE" });

  const detailQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "researchops", "student", id) : ["idle"],
    queryFn: () => apiFetch<StudentDetail>(\`/researchops/student-profiles/\${id}/\`),
    enabled: Boolean(tenantId && id && can("researchops.students.manage")),
  });
  const student = detailQuery.data;
  const current = student ? { full_name: student.full_name, roll_number: student.roll_number, program: student.program, current_semester: student.current_semester?.toString() ?? "", graduation_year: student.graduation_year?.toString() ?? "", status: student.status } : form;

  const save = async () => {
    if (!student) return;
    setSaving(true);
    try {
      const payload: StudentUpdate = {
        full_name: form.full_name.trim(),
        roll_number: form.roll_number.trim(),
        program: form.program.trim(),
        current_semester: form.current_semester ? Number(form.current_semester) : null,
        graduation_year: form.graduation_year ? Number(form.graduation_year) : null,
        status: form.status,
        expected_updated_at: student.updated_at,
      };
      await apiFetch<StudentDetail>(\`/researchops/student-profiles/\${id}/\`, { method: "PATCH", body: payload });
      await queryClient.invalidateQueries({ queryKey: tenantQueryKey(tenantId, "researchops", "student", id) });
      await queryClient.invalidateQueries({ queryKey: tenantQueryKey(tenantId, "researchops", "students") });
    } finally {
      setSaving(false);
    }
  };

  if (!auth?.active_tenant) return <EmptyState title="No active institutional workspace" description="Switch to an active institution to view this student record." />;
  if (!can("researchops.students.manage")) return <EmptyState title="Student record access required" description="Your role cannot view institution-managed student records." />;

  return <div className="space-y-5">
    <Link href="/researchops/students" className="inline-flex items-center gap-2 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"><ArrowLeft className="size-4" aria-hidden="true" /> Student directory</Link>
    {detailQuery.isError ? <ErrorState message={detailQuery.error instanceof Error ? detailQuery.error.message : "Unable to load student record."} requestId={detailQuery.error instanceof LabOpsClientError ? detailQuery.error.requestId : undefined} onRetry={() => void detailQuery.refetch()} /> : null}
    {detailQuery.isLoading ? <div aria-busy="true" className="h-64 animate-pulse rounded border bg-[var(--muted)]" /> : student ? <>
      <header className="flex flex-wrap items-start justify-between gap-3"><div><Badge variant="researchops">Student participant</Badge><h1 className="mt-2 text-[24px] font-semibold">{student.full_name}</h1><p className="mt-1 font-mono text-[12px] text-[var(--muted-foreground)]">{student.roll_number}</p></div><Badge variant={student.status === "ACTIVE" ? "success" : "outline"}>{student.status}</Badge></header>
      <div className="rounded-[var(--radius-lg)] border border-[var(--info)] bg-[var(--info-subtle)] p-3 text-[13px]">No student login required in MVP · Staff-managed participant record (ADR-003). Contact details are not collected or displayed.</div>
      <Card><CardHeader><CardTitle as="h2">Academic record</CardTitle><CardDescription>Update the institution-managed student profile. Historical project participation is retained.</CardDescription></CardHeader><CardContent>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="text-[12px] font-medium">Full name<Input value={current.full_name} onChange={(event) => setForm({ ...form, full_name: event.target.value })} onFocus={() => { if (!form.full_name) setForm({ ...form, ...current }); }} /></label>
          <label className="text-[12px] font-medium">Roll number<Input value={current.roll_number} onChange={(event) => setForm({ ...form, roll_number: event.target.value })} onFocus={() => { if (!form.roll_number) setForm({ ...form, ...current }); }} /></label>
          <label className="text-[12px] font-medium">Program<Input value={current.program} onChange={(event) => setForm({ ...form, program: event.target.value })} onFocus={() => { if (!form.program) setForm({ ...form, ...current }); }} /></label>
          <label className="text-[12px] font-medium">Current semester<Input type="number" min={1} max={20} value={current.current_semester} onChange={(event) => setForm({ ...form, ...current, current_semester: event.target.value })} /></label>
          <label className="text-[12px] font-medium">Graduation year<Input type="number" min={1950} max={2100} value={current.graduation_year} onChange={(event) => setForm({ ...form, ...current, graduation_year: event.target.value })} /></label>
          <label className="text-[12px] font-medium">Status<Select value={current.status} onChange={(event) => setForm({ ...form, ...current, status: event.target.value as StudentUpdate["status"] })}>{statuses.map((value) => <option key={value} value={value}>{value}</option>)}</Select></label>
        </div>
        <div className="mt-4 flex justify-end"><Button onClick={() => void save()} isLoading={saving}>Save changes</Button></div>
      </CardContent></Card>
      <Card><CardHeader><CardTitle as="h2">Research project participation</CardTitle><CardDescription>Scoped participation history associated with this student.</CardDescription></CardHeader><CardContent>
        {student.project_participations.length ? <div className="space-y-2">{student.project_participations.map((item) => <div key={item.project_id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--border)] p-3"><div><p className="font-medium text-[13px]">{item.title}</p><p className="font-mono text-[11px] text-[var(--muted-foreground)]">{item.project_code} · {item.member_role}</p></div><div className="flex gap-2"><Badge variant="outline">{item.project_type}</Badge><Badge variant={item.is_active ? "success" : "neutral"}>{item.project_status}</Badge></div></div>)}</div> : <EmptyState icon={<GraduationCap className="size-5" />} title="No project participation" description="No scoped ResearchOps project participation is currently linked to this record." />}
      </CardContent></Card>
    </> : null}
  </div>;
}
