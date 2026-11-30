"""URL routing for /api/v1/billing/ tenant billing & payment settlement."""

from __future__ import annotations

from django.urls import path

from apps.billing.views import (
    BillingInvoiceListView,
    BillingInvoicePaymentSubmitView,
    BillingSubscriptionView,
    BillingSupportTicketListCreateView,
)

urlpatterns = [
    path(
        "subscription/",
        BillingSubscriptionView.as_view(),
        name="billing-subscription",
    ),
    path(
        "invoices/",
        BillingInvoiceListView.as_view(),
        name="billing-invoices",
    ),
    path(
        "invoices/<uuid:invoice_id>/payments/",
        BillingInvoicePaymentSubmitView.as_view(),
        name="billing-invoice-payments",
    ),
    path(
        "support-tickets/",
        BillingSupportTicketListCreateView.as_view(),
        name="billing-support-tickets",
    ),
]
