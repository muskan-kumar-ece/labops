"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  VerificationStatusBadge,
  formatPublicationType,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import { canReadResearchOpsMembers } from "@/components/researchops/ResearchOpsHelpers";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  createPublication,
  createSubmissionIdempotencyKey,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  listAllResearchOpsMembers,
  listAllResearchProjects,
  listAllStudentProfiles,
  resubmitPublication,
  toResearchOpsFormError,
  updatePublication,
  verifyPublication,
} from "@/lib/api/researchops";
import type {
  Publication,
  PublicationAuthorInputRequest,
  PublicationTypeEnum,
  ResearchOpsFormError,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const PUBLICATION_TYPES: PublicationTypeEnum[] = [
  "JOURNAL",
  "CONFERENCE",
  "BOOK_CHAPTER",
  "BOOK",
  "PREPRINT",
];

interface DraftAuthorRow {
  localKey: string;
  mode: "STAFF" | "STUDENT" | "EXTERNAL";
  membership_id: string;
  student_profile_id: string;
  external_author_name: string;
  is_corresponding: boolean;
}

function toDraftAuthors(pub: Publication | null): DraftAuthorRow[] {
  if (!pub || pub.authors.length === 0) {
    return [
      {
        localKey: "author-1",
        mode: "STAFF",
        membership_id: "",
        student_profile_id: "",
        external_author_name: "",
        is_corresponding: true,
      },
    ];
  }
  return [...pub.authors]
    .sort((a, b) => a.author_order - b.author_order)
    .map((a, idx) => ({
      localKey: a.id || `author-${idx + 1}`,
      mode: a.membership_id ? "STAFF" : a.student_profile_id ? "STUDENT" : "EXTERNAL",
      membership_id: a.membership_id ?? "",
      student_profile_id: a.student_profile_id ?? "",
      external_author_name: a.external_author_name ?? "",
      is_corresponding: a.is_corresponding,
    }));
}

function PublicationForm({
  editing,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  editing: Publication | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership;
  const isEdit = Boolean(editing);

  const canMembers = canReadResearchOpsMembers(can);
  const canStudents = can("researchops.students.manage");
  const canProjects = can("researchops.projects.view");

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId),
  });
  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId),
  });
  const projectsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "projects", "picker")
      : ["idle"],
    queryFn: () => listAllResearchProjects(),
    enabled: Boolean(tenantId && canProjects),
  });
  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "all")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers(),
    enabled: Boolean(tenantId && canMembers),
  });
  const studentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "students", "pub-eligible")
      : ["idle"],
    queryFn: () => listAllStudentProfiles(),
    enabled: Boolean(tenantId && canStudents),
  });

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const eligibleStudents = (studentsQuery.data ?? []).filter(
    (s) => s.status !== "WITHDRAWN"
  );

  const [campusId, setCampusId] = useState(
    editing?.campus_id ?? membership?.primary_campus_id ?? ""
  );
  const [departmentId, setDepartmentId] = useState(
    editing?.department_id ?? membership?.primary_department_id ?? ""
  );
  const [researchProjectId, setResearchProjectId] = useState(
    editing?.research_project_id ?? ""
  );
  const [title, setTitle] = useState(editing?.title ?? "");
  const [publicationType, setPublicationType] = useState<PublicationTypeEnum>(
    editing?.publication_type ?? "JOURNAL"
  );
  const [venueName, setVenueName] = useState(editing?.venue_name ?? "");
  const [indexing, setIndexing] = useState(editing?.indexing ?? "");
  const [doi, setDoi] = useState(editing?.doi ?? "");
  const [publicationYear, setPublicationYear] = useState(
    String(editing?.publication_year ?? new Date().getFullYear())
  );
  const [publishedDate, setPublishedDate] = useState(editing?.published_date ?? "");
  const [authors, setAuthors] = useState<DraftAuthorRow[]>(() => toDraftAuthors(editing));
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;
  const rotateKey = () => setIdempotencyKey(createSubmissionIdempotencyKey());

  const mutation = useMutation({
    mutationFn: (normalizedAuthors: PublicationAuthorInputRequest[]) =>
      isEdit && editing
        ? updatePublication(editing.id, {
            campus_id: campusId,
            department_id: departmentId,
            research_project_id: researchProjectId || null,
            title: title.trim(),
            publication_type: publicationType,
            venue_name: venueName.trim(),
            indexing: indexing.trim(),
            doi: doi.trim(),
            publication_year: Number(publicationYear),
            published_date: publishedDate || null,
            authors: normalizedAuthors,
            expected_updated_at: editing.updated_at,
          })
        : createPublication(
            {
              campus_id: campusId,
              department_id: departmentId,
              research_project_id: researchProjectId || null,
              title: title.trim(),
              publication_type: publicationType,
              venue_name: venueName.trim(),
              indexing: indexing.trim(),
              doi: doi.trim(),
              publication_year: Number(publicationYear),
              published_date: publishedDate || null,
              authors: normalizedAuthors,
            },
            { idempotencyKey }
          ),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to save publication.")),
  });

  function updateAuthorRow(index: number, patch: Partial<DraftAuthorRow>) {
    setAuthors((prev) =>
      prev.map((row, idx) => {
        if (patch.is_corresponding && idx !== index) {
          return { ...row, is_corresponding: false };
        }
        return idx === index ? { ...row, ...patch } : row;
      })
    );
    rotateKey();
  }

  function moveAuthor(index: number, delta: -1 | 1) {
    const nextIndex = index + delta;
    if (nextIndex < 0 || nextIndex >= authors.length) return;
    setAuthors((prev) => {
      const copy = [...prev];
      const [moved] = copy.splice(index, 1);
      if (!moved) {
        return prev;
      }
      copy.splice(nextIndex, 0, moved);
      return copy;
    });
    rotateKey();
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!campusId || !departmentId) {
      setError({ message: "Campus and department are required." });
      return;
    }
    if (!title.trim() || !venueName.trim()) {
      setError({ message: "Title and publication venue are required." });
      return;
    }
    const yr = Number(publicationYear);
    if (!Number.isInteger(yr) || yr < 1950 || yr > 2100) {
      setError({ message: "Publication year must be between 1950 and 2100." });
      return;
    }
    if (authors.length === 0) {
      setError({ message: "Add at least one author." });
      return;
    }

    const mapped: PublicationAuthorInputRequest[] = [];
    for (let i = 0; i < authors.length; i += 1) {
      const row = authors[i];
      if (!row) continue;
      if (row.mode === "STAFF") {
        if (!row.membership_id) {
          setError({ message: `Author #${i + 1}: select a staff member.` });
          return;
        }
        mapped.push({
          membership_id: row.membership_id,
          student_profile_id: null,
          external_author_name: "",
          author_order: i + 1,
          is_corresponding: row.is_corresponding,
        });
      } else if (row.mode === "STUDENT") {
        if (!row.student_profile_id) {
          setError({ message: `Author #${i + 1}: select an eligible student.` });
          return;
        }
        mapped.push({
          membership_id: null,
          student_profile_id: row.student_profile_id,
          external_author_name: "",
          author_order: i + 1,
          is_corresponding: row.is_corresponding,
        });
      } else {
        if (!row.external_author_name.trim()) {
          setError({ message: `Author #${i + 1}: enter external author name.` });
          return;
        }
        mapped.push({
          membership_id: null,
          student_profile_id: null,
          external_author_name: row.external_author_name.trim(),
          author_order: i + 1,
          is_corresponding: row.is_corresponding,
        });
      }
    }
    mutation.mutate(mapped);
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409 && isEdit
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="pub-form-campus" className="mb-1 block text-[12px] font-medium">
            Campus
          </label>
          <Select
            id="pub-form-campus"
            required
            value={campusId}
            onChange={(e) => {
              const next = e.target.value;
              setCampusId(next);
              if (
                departmentId &&
                next &&
                !departments.some((d) => d.id === departmentId && d.campus_id === next)
              ) {
                setDepartmentId("");
              }
              rotateKey();
            }}
          >
            <option value="">Select campus</option>
            {campuses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.code})
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="pub-form-dept" className="mb-1 block text-[12px] font-medium">
            Department
          </label>
          <Select
            id="pub-form-dept"
            required
            value={departmentId}
            onChange={(e) => {
              setDepartmentId(e.target.value);
              rotateKey();
            }}
          >
            <option value="">Select department</option>
            {visibleDepartments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.code})
              </option>
            ))}
          </Select>
        </div>

        <div className="sm:col-span-2">
          <label htmlFor="pub-form-title" className="mb-1 block text-[12px] font-medium">
            Publication title
          </label>
          <Input
            id="pub-form-title"
            required
            maxLength={300}
            value={title}
            onChange={(e) => {
              setTitle(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pub-form-type" className="mb-1 block text-[12px] font-medium">
            Type
          </label>
          <Select
            id="pub-form-type"
            value={publicationType}
            onChange={(e) => {
              setPublicationType(e.target.value as PublicationTypeEnum);
              rotateKey();
            }}
          >
            {PUBLICATION_TYPES.map((t) => (
              <option key={t} value={t}>
                {formatPublicationType(t)}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="pub-form-venue" className="mb-1 block text-[12px] font-medium">
            Venue / Journal name
          </label>
          <Input
            id="pub-form-venue"
            required
            maxLength={220}
            value={venueName}
            onChange={(e) => {
              setVenueName(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pub-form-doi" className="mb-1 block text-[12px] font-medium">
            DOI (optional, tenant-unique)
          </label>
          <Input
            id="pub-form-doi"
            variant="monospace"
            placeholder="10.1109/..."
            value={doi}
            onChange={(e) => {
              setDoi(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label
            htmlFor="pub-form-indexing"
            className="mb-1 block text-[12px] font-medium"
          >
            Indexing (optional)
          </label>
          <Input
            id="pub-form-indexing"
            placeholder="Scopus / SCI / IEEE"
            value={indexing}
            onChange={(e) => {
              setIndexing(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pub-form-year" className="mb-1 block text-[12px] font-medium">
            Publication year
          </label>
          <Input
            id="pub-form-year"
            type="number"
            min={1950}
            max={2100}
            required
            value={publicationYear}
            onChange={(e) => {
              setPublicationYear(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pub-form-date" className="mb-1 block text-[12px] font-medium">
            Published date (optional)
          </label>
          <Input
            id="pub-form-date"
            type="date"
            value={publishedDate}
            onChange={(e) => {
              setPublishedDate(e.target.value);
              rotateKey();
            }}
          />
        </div>

        {canProjects ? (
          <div className="sm:col-span-2">
            <label htmlFor="pub-form-proj" className="mb-1 block text-[12px] font-medium">
              Linked Research Project (optional)
            </label>
            <Select
              id="pub-form-proj"
              value={researchProjectId}
              onChange={(e) => {
                setResearchProjectId(e.target.value);
                rotateKey();
              }}
            >
              <option value="">Independent institutional publication</option>
              {(projectsQuery.data ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.project_code} — {p.title}
                </option>
              ))}
            </Select>
          </div>
        ) : null}
      </div>

      <div className="space-y-3 rounded-[var(--radius-md)] border border-[var(--border)] p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-[13px] font-semibold">Ordered Authors</p>
            <p className="text-[11px] text-[var(--muted-foreground)]">
              3-way XOR per author: Staff OR Eligible Student (ACTIVE/GRADUATED/ALUMNI) OR
              External. Max one corresponding author.
            </p>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setAuthors((prev) => [
                ...prev,
                {
                  localKey: `author-${Date.now()}-${prev.length}`,
                  mode: canMembers ? "STAFF" : "EXTERNAL",
                  membership_id: "",
                  student_profile_id: "",
                  external_author_name: "",
                  is_corresponding: false,
                },
              ]);
              rotateKey();
            }}
          >
            <Plus className="size-3.5" aria-hidden="true" />
            <span>Add Author</span>
          </Button>
        </div>

        <div className="space-y-2">
          {authors.map((row, idx) => (
            <div
              key={row.localKey}
              className="grid grid-cols-1 items-end gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--muted)]/30 p-2.5 sm:grid-cols-12"
            >
              <div className="sm:col-span-3">
                <label
                  htmlFor={`pub-author-mode-${idx}`}
                  className="mb-1 block text-[11px] font-medium"
                >
                  #{idx + 1} Source
                </label>
                <Select
                  id={`pub-author-mode-${idx}`}
                  value={row.mode}
                  onChange={(e) =>
                    updateAuthorRow(idx, {
                      mode: e.target.value as DraftAuthorRow["mode"],
                      membership_id: "",
                      student_profile_id: "",
                      external_author_name: "",
                    })
                  }
                >
                  <option value="STAFF" disabled={!canMembers}>
                    Staff Member
                  </option>
                  <option value="STUDENT" disabled={!canStudents}>
                    Student (Eligible)
                  </option>
                  <option value="EXTERNAL">External Collaborator</option>
                </Select>
              </div>

              <div className="sm:col-span-5">
                <label
                  htmlFor={`pub-author-val-${idx}`}
                  className="mb-1 block text-[11px] font-medium"
                >
                  Author identity
                </label>
                {row.mode === "STAFF" ? (
                  <Select
                    id={`pub-author-val-${idx}`}
                    value={row.membership_id}
                    onChange={(e) =>
                      updateAuthorRow(idx, { membership_id: e.target.value })
                    }
                  >
                    <option value="">Select staff member</option>
                    {(membersQuery.data ?? []).map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.full_name}
                      </option>
                    ))}
                  </Select>
                ) : row.mode === "STUDENT" ? (
                  <Select
                    id={`pub-author-val-${idx}`}
                    value={row.student_profile_id}
                    onChange={(e) =>
                      updateAuthorRow(idx, { student_profile_id: e.target.value })
                    }
                  >
                    <option value="">Select student</option>
                    {eligibleStudents.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.full_name} ({s.roll_number})
                      </option>
                    ))}
                  </Select>
                ) : (
                  <Input
                    id={`pub-author-val-${idx}`}
                    placeholder="External collaborator full name"
                    value={row.external_author_name}
                    onChange={(e) =>
                      updateAuthorRow(idx, { external_author_name: e.target.value })
                    }
                  />
                )}
              </div>

              <div className="sm:col-span-2">
                <label className="flex h-10 items-center gap-1.5 text-[11px] font-medium">
                  <input
                    type="checkbox"
                    checked={row.is_corresponding}
                    onChange={(e) =>
                      updateAuthorRow(idx, { is_corresponding: e.target.checked })
                    }
                  />
                  <span>Corresp.</span>
                </label>
              </div>

              <div className="flex justify-end gap-1 sm:col-span-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={`Move author ${idx + 1} up`}
                  disabled={idx === 0}
                  onClick={() => moveAuthor(idx, -1)}
                >
                  <ArrowUp className="size-3.5" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={`Move author ${idx + 1} down`}
                  disabled={idx === authors.length - 1}
                  onClick={() => moveAuthor(idx, 1)}
                >
                  <ArrowDown className="size-3.5" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={`Remove author ${idx + 1}`}
                  disabled={authors.length === 1}
                  onClick={() => {
                    setAuthors((prev) => prev.filter((_, i) => i !== idx));
                    rotateKey();
                  }}
                >
                  <Trash2 className="size-3.5" aria-hidden="true" />
                </Button>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          {isEdit ? "Update Publication" : "Submit Publication"}
        </Button>
      </div>
    </form>
  );
}

export function PublicationFormDialog({
  open,
  onClose,
  editing,
  onSuccess,
  onRefreshStale,
}: {
  open: boolean;
  onClose: () => void;
  editing: Publication | null;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={editing ? "Edit Publication Metadata" : "Submit Institutional Publication"}
      description={
        editing
          ? "Updates are permitted only while status is SUBMITTED or REJECTED."
          : "Record bibliographic details and ordered authors for institutional verification."
      }
      className="max-w-3xl"
    >
      {open ? (
        <PublicationForm
          key={editing ? `${editing.id}:${editing.updated_at}` : "create"}
          editing={editing}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}

export function PublicationDetailDialog({
  publication,
  onClose,
}: {
  publication: Publication | null;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={Boolean(publication)}
      onClose={onClose}
      title={publication?.title ?? "Publication Detail"}
      description="Bibliographic record, ordered authors, and verification audit metadata."
      className="max-w-xl"
    >
      {publication ? (
        <div className="space-y-4 text-[13px]">
          <div className="flex flex-wrap gap-2">
            <Badge variant="outline">
              {formatPublicationType(publication.publication_type)}
            </Badge>
            <VerificationStatusBadge status={publication.verification_status} />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Venue
              </p>
              <p className="font-medium">{publication.venue_name}</p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Year / Date
              </p>
              <p>
                {publication.publication_year}
                {publication.published_date
                  ? ` · ${formatResearchOpsDate(publication.published_date)}`
                  : ""}
              </p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">DOI</p>
              <p className="font-mono">{publication.doi || "—"}</p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Indexing
              </p>
              <p>{publication.indexing || "—"}</p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Created By
              </p>
              <p>{publication.created_by_name}</p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Verified / Reviewed By
              </p>
              <p>
                {publication.verified_by_name
                  ? `${publication.verified_by_name} (${formatResearchOpsDate(publication.verified_at)})`
                  : "Pending"}
              </p>
            </div>
          </div>

          <div>
            <p className="mb-1.5 text-[11px] uppercase text-[var(--muted-foreground)]">
              Ordered Authors
            </p>
            <ol className="space-y-1.5">
              {[...publication.authors]
                .sort((a, b) => a.author_order - b.author_order)
                .map((author) => (
                  <li
                    key={author.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--border)] px-3 py-1.5"
                  >
                    <span>
                      {author.author_order}. {author.display_name}
                      {author.roll_number ? ` (${author.roll_number})` : ""}
                    </span>
                    <div className="flex gap-1.5">
                      <Badge variant="outline">{author.author_type}</Badge>
                      {author.is_corresponding ? (
                        <Badge variant="info">Corresponding</Badge>
                      ) : null}
                    </div>
                  </li>
                ))}
            </ol>
          </div>
        </div>
      ) : null}
    </Dialog>
  );
}

function PublicationVerifyForm({
  publication,
  initialDecision,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  publication: Publication;
  initialDecision: "VERIFIED" | "REJECTED";
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const [decision, setDecision] = useState<"VERIFIED" | "REJECTED">(initialDecision);
  const [remarks, setRemarks] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const rotateKey = () => {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  };

  const mutation = useMutation({
    mutationFn: () =>
      verifyPublication(
        publication.id,
        {
          decision,
          remarks: remarks.trim(),
          expected_updated_at: publication.updated_at,
        },
        { idempotencyKey }
      ),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to complete verification decision.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (decision === "REJECTED" && !remarks.trim()) {
      setError({ message: "Remarks are required when rejecting a publication." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div>
        <label
          htmlFor="pub-verify-decision"
          className="mb-1 block text-[12px] font-medium"
        >
          Verification decision
        </label>
        <Select
          id="pub-verify-decision"
          value={decision}
          onChange={(e) => {
            setDecision(e.target.value as "VERIFIED" | "REJECTED");
            rotateKey();
          }}
        >
          <option value="VERIFIED">VERIFIED</option>
          <option value="REJECTED">REJECTED</option>
        </Select>
      </div>

      <div>
        <label
          htmlFor="pub-verify-remarks"
          className="mb-1 block text-[12px] font-medium"
        >
          Reviewer remarks {decision === "REJECTED" ? "(Required)" : "(Optional)"}
        </label>
        <Input
          id="pub-verify-remarks"
          required={decision === "REJECTED"}
          placeholder="Document verification check or rejection feedback"
          value={remarks}
          onChange={(e) => {
            setRemarks(e.target.value);
            rotateKey();
          }}
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Submit Decision
        </Button>
      </div>
    </form>
  );
}

export function PublicationVerifyDialog({
  target,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  target: { publication: Publication; decision: "VERIFIED" | "REJECTED" } | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  return (
    <Dialog
      open={Boolean(target)}
      onClose={onClose}
      title="Publication Verification Decision"
      description={target?.publication.title ?? ""}
    >
      {target ? (
        <PublicationVerifyForm
          key={`${target.publication.id}:${target.decision}:${target.publication.updated_at}`}
          publication={target.publication}
          initialDecision={target.decision}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}

function PublicationResubmitForm({
  publication,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  publication: Publication;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const [remarks, setRemarks] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const rotateKey = () => {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  };

  const mutation = useMutation({
    mutationFn: () =>
      resubmitPublication(
        publication.id,
        {
          remarks: remarks.trim(),
          expected_updated_at: publication.updated_at,
        },
        { idempotencyKey }
      ),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to resubmit publication.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div>
        <label
          htmlFor="pub-resubmit-remarks"
          className="mb-1 block text-[12px] font-medium"
        >
          Resubmission note
        </label>
        <Input
          id="pub-resubmit-remarks"
          placeholder="Describe corrections made since rejection"
          value={remarks}
          onChange={(e) => {
            setRemarks(e.target.value);
            rotateKey();
          }}
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Resubmit for Verification
        </Button>
      </div>
    </form>
  );
}

export function PublicationResubmitDialog({
  publication,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  publication: Publication | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  return (
    <Dialog
      open={Boolean(publication)}
      onClose={onClose}
      title="Resubmit Rejected Publication"
      description={
        publication
          ? `Execute REJECTED -> SUBMITTED workflow transition for "${publication.title}".`
          : ""
      }
    >
      {publication ? (
        <PublicationResubmitForm
          key={`${publication.id}:${publication.updated_at}`}
          publication={publication}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}
