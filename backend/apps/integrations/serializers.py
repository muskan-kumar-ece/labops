"""DRF serializers for Layer-3 cross-module integrations endpoints."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers


class PublicModuleContractSerializer(serializers.Serializer[Any]):
    """Published cross-module interface descriptor."""

    contract_id = serializers.CharField(read_only=True)
    provider_module = serializers.CharField(read_only=True)
    entrypoint = serializers.CharField(read_only=True)
    access_mode = serializers.CharField(read_only=True)
    summary = serializers.CharField(read_only=True)


class IntegrationConsumerSpecSerializer(serializers.Serializer[Any]):
    """Registered Layer-3 outbox consumer descriptor."""

    consumer_name = serializers.CharField(read_only=True)
    pattern = serializers.CharField(read_only=True)
    owner_module = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)


class IntegrationContractCatalogSerializer(serializers.Serializer[Any]):
    """Catalog of public Layer-3 contracts & active outbox consumers."""

    contracts = PublicModuleContractSerializer(many=True, read_only=True)
    outbox_consumers = IntegrationConsumerSpecSerializer(many=True, read_only=True)


class SponsorshipIndicatorSerializer(serializers.Serializer[Any]):
    """Strictly non-financial M6-PO-10-A6 sponsorship indicator."""

    is_sponsored = serializers.BooleanField(read_only=True)
    sponsored_project_id = serializers.UUIDField(allow_null=True, read_only=True)
    title = serializers.CharField(allow_null=True, read_only=True)
    status = serializers.CharField(allow_null=True, read_only=True)
    company_id = serializers.UUIDField(allow_null=True, read_only=True)
    company_name = serializers.CharField(allow_null=True, read_only=True)
    mou_id = serializers.UUIDField(allow_null=True, read_only=True)
    mou_reference_number = serializers.CharField(allow_null=True, read_only=True)
    start_date = serializers.DateField(allow_null=True, read_only=True)
    end_date = serializers.DateField(allow_null=True, read_only=True)


class IntegrationBookingSummarySerializer(serializers.Serializer[Any]):
    """Scoped booking counts attributed to a ResearchProject."""

    total_bookings = serializers.IntegerField(read_only=True)
    active_bookings = serializers.IntegerField(read_only=True)
    completed_bookings = serializers.IntegerField(read_only=True)
    impact_flagged_bookings = serializers.IntegerField(read_only=True)


class IntegrationConsumableUsageSummarySerializer(serializers.Serializer[Any]):
    """Scoped consumable ledger counts & quantities for a ResearchProject."""

    total_stock_transactions = serializers.IntegerField(read_only=True)
    issue_transactions_count = serializers.IntegerField(read_only=True)
    return_transactions_count = serializers.IntegerField(read_only=True)
    total_issued_quantity = serializers.DecimalField(
        max_digits=16, decimal_places=3, read_only=True
    )
    total_returned_quantity = serializers.DecimalField(
        max_digits=16, decimal_places=3, read_only=True
    )


class IntegrationOutcomeSummarySerializer(serializers.Serializer[Any]):
    """Scoped non-financial collaboration outcome totals."""

    total_outcomes = serializers.IntegerField(read_only=True)
    by_type = serializers.DictField(
        child=serializers.IntegerField(),
        read_only=True,
    )


class ResearchProjectIntegrationSummarySerializer(serializers.Serializer[Any]):
    """Read-only Layer-3 ResearchProject summary spanning Research/Lab/Industry."""

    research_project_id = serializers.UUIDField(read_only=True)
    tenant_id = serializers.UUIDField(read_only=True)
    campus_id = serializers.UUIDField(read_only=True)
    department_id = serializers.UUIDField(read_only=True)
    project_code = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    project_type = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    sponsorship = SponsorshipIndicatorSerializer(read_only=True)
    bookings_permitted = serializers.BooleanField(read_only=True)
    bookings = IntegrationBookingSummarySerializer(allow_null=True, read_only=True)
    inventory_permitted = serializers.BooleanField(read_only=True)
    inventory = IntegrationConsumableUsageSummarySerializer(
        allow_null=True, read_only=True
    )
    outcomes_permitted = serializers.BooleanField(read_only=True)
    outcomes = IntegrationOutcomeSummarySerializer(allow_null=True, read_only=True)
