"""ResearchOps M5.1 domain service contracts."""

from apps.researchops.services.access import (
    assert_expected_updated_at,
    assert_has_any_permission,
    assert_project_in_scope,
    get_project_for_scope,
    is_active_project_participant,
    project_allowed_in_scope,
    require_active_membership,
    require_matching_tenant,
    require_student_profile,
    resolve_project_notification_recipients,
)
from apps.researchops.services.documents import (
    authorize_researchops_document_access,
    validate_researchops_file_for_linking,
)
from apps.researchops.services.funding import (
    FundingBalanceSummary,
    FundingTransactionResult,
    compute_funding_balance_summary,
    create_research_funding,
    get_funding_balance_summary,
    record_funding_transaction,
)
from apps.researchops.services.projects import (
    ProjectStatusTransitionResult,
    append_initial_project_history,
    transition_research_project_status,
)
from apps.researchops.services.teams import (
    add_project_member,
    assign_project_guide,
    deactivate_project_guide,
    deactivate_project_member,
)

__all__ = [
    "FundingBalanceSummary",
    "FundingTransactionResult",
    "ProjectStatusTransitionResult",
    "add_project_member",
    "append_initial_project_history",
    "assert_expected_updated_at",
    "assert_has_any_permission",
    "assert_project_in_scope",
    "assign_project_guide",
    "authorize_researchops_document_access",
    "compute_funding_balance_summary",
    "create_research_funding",
    "deactivate_project_guide",
    "deactivate_project_member",
    "get_funding_balance_summary",
    "get_project_for_scope",
    "is_active_project_participant",
    "project_allowed_in_scope",
    "record_funding_transaction",
    "require_active_membership",
    "require_matching_tenant",
    "require_student_profile",
    "resolve_project_notification_recipients",
    "transition_research_project_status",
    "validate_researchops_file_for_linking",
]
