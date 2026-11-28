"""Standard pagination contract (CODING_STANDARDS.md §4: default 25, max 100)."""

from rest_framework.pagination import PageNumberPagination


class LabOpsPagination(PageNumberPagination):
    """Consistent page-number pagination across /api/v1/ collections."""

    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100
