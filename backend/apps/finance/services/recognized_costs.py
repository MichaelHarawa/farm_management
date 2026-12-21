"""Recognize each economic cost once, independently of funding and payments."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cached_property

from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum
from django.utils import timezone

from apps.poultry.models import Batch, BatchStatus, InputCosts, PaymentStatus, Sales, SaleSellingCost
from ..models import (
    AccountingNature, AccountingPeriod, AllocationMethod,
    AllocationSourceType as Source, AssetDepreciationEntry, AssetProductionScope, AssetStatus,
    BirdDaySnapshot, ConsumableUsage, ConsumableUsageScope, CostAllocation, CostScope,
    ExpenseRecognitionSchedule, ExpenseRecognitionType, Expenditure, ExpenditureStatus,
    PayrollEntry, PeriodStatus,
    SharedExpenseScope,
)
from .allocations import (
    VOID, allocate_amount_by_driver, production_depreciation_amount, recognized_expenses, recognized_labour,
)
from .bird_days import CALCULATION_VERSION, calculate_batch_bird_days
from .financial_values import business_date
from .inventory_reporting import stock_returns, stock_losses, movement_cost

ZERO = Decimal("0.00")
PRE_PRODUCTION_STATUSES = {BatchStatus.BOOKED, BatchStatus.DELIVERED, BatchStatus.PLANNED}


def _sum(rows, field):
    return rows.aggregate(total=Sum(field))["total"] or ZERO


def _central_expenses(period):
    # A payroll, labour or shared expense register entry is only a payment mirror.
    return Expenditure.objects.filter(
        accounting_period=period,
        status=ExpenditureStatus.POSTED,
        accounting_nature=AccountingNature.INDIRECT_OPERATING_EXPENSE,
        cost_allocations__isnull=True,
        payroll_entry__isnull=True,
        labour_source__isnull=True,
        legacy_shared_expense__isnull=True,
    )


@dataclass(frozen=True)
class CostLine:
    batch_id: int | None
    day: date
    kind: str  # direct, allocated, selling or unassigned
    source: str
    amount: Decimal
    label: str = ""
    provisional: bool = False


def _period_batch_drivers(period: AccountingPeriod) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
    """Return stable bird-day and revenue drivers for every flock in a period."""

    candidates = list(
        Batch.objects.filter(entry_date__date__lte=period.period_end)
        .filter(Q(closed_at__isnull=True) | Q(closed_at__date__gte=period.period_start))
        .exclude(status__in=PRE_PRODUCTION_STATUSES)
    )
    snapshots = {
        snapshot.batch_id: Decimal(snapshot.bird_days)
        for snapshot in BirdDaySnapshot.objects.filter(
            accounting_period=period, calculation_version=CALCULATION_VERSION,
            batch_id__in=[batch.pk for batch in candidates],
        )
    }
    bird_days: dict[int, Decimal] = {}
    for candidate in candidates:
        if candidate.pk in snapshots:
            bird_days[candidate.pk] = snapshots[candidate.pk]
            continue
        try:
            bird_days[candidate.pk] = Decimal(
                calculate_batch_bird_days(candidate, period)["bird_days"]
            )
        except ValueError:
            bird_days[candidate.pk] = ZERO

    revenue_expression = ExpressionWrapper(
        F("quantity_sold") * F("unit_price"),
        output_field=DecimalField(max_digits=16, decimal_places=2),
    )
    revenue = {
        item["batch_id"]: item["total"] or ZERO
        for item in Sales.objects.filter(
            batch_id__in=[batch.pk for batch in candidates],
            sale_date__date__gte=period.period_start,
            sale_date__date__lte=period.period_end,
        )
        .exclude(payment_status=PaymentStatus.CANCELLED)
        .values("batch_id")
        .annotate(total=Sum(revenue_expression))
    }
    return bird_days, revenue


class PeriodCosts:
    """Share drivers between production, selling and administration in a report."""

    def __init__(self, period: AccountingPeriod):
        self.period = period

    @cached_property
    def drivers(self):
        return _period_batch_drivers(self.period)

    @cached_property
    def payroll(self):
        return list(PayrollEntry.objects.filter(accounting_period=self.period).annotate(
            assigned=Sum("cost_allocations__allocated_amount")
        ))

    @cached_property
    def assets(self):
        return list(AssetDepreciationEntry.objects.filter(
            accounting_period=self.period
        ).select_related("asset").annotate(assigned=Sum("cost_allocations__allocated_amount")))

    @cached_property
    def schedules(self):
        return list(ExpenseRecognitionSchedule.objects.filter(
            accounting_period=self.period,
            source_expense__recognition_type=ExpenseRecognitionType.PREPAID_EXPENSE,
        ).filter(
            Q(source_expense__expenditure__isnull=True)
            | Q(source_expense__expenditure__status=ExpenditureStatus.POSTED)
        ).exclude(source_expense__payment_status__in=VOID).select_related("source_expense"))

    @property
    def day(self):
        if self.period.status == PeriodStatus.OPEN:
            return min(self.period.period_end, timezone.localdate())
        return self.period.period_end

    def _shares(self, amount, source, *, driver=AllocationMethod.BIRD_DAYS, selling=False, label=""):
        if not amount:
            return
        days, revenue = self.drivers
        drivers = days
        if driver == AllocationMethod.EQUAL_SHARE:
            drivers = {key: 1 for key, value in days.items() if value > 0}
        elif driver == AllocationMethod.REVENUE_SHARE and any(revenue.values()):
            drivers = revenue
        shares = allocate_amount_by_driver(amount, drivers)
        if not shares and not selling:
            yield CostLine(None, self.day, "unassigned", source, amount)
        for key, share in shares.items():
            yield CostLine(key, self.day, "selling" if selling else "allocated",
                           source, share, label, provisional=True)

    def pending(self):
        # Test for saved shares against the complete source, never just the
        # requested batches. Manual plans can assign zero to a selected flock.
        period = self.period
        if period.period_start > self.day:
            return
        for entry in self.payroll:
            if entry.assigned is None and not entry.cost_allocation_plan:
                yield from self._shares(entry.production_amount, Source.PAYROLL)
        for entry in self.assets:
            if entry.assigned is None and entry.asset.production_scope not in {
                AssetProductionScope.FARM_ADMINISTRATION,
                AssetProductionScope.SELLING_AND_DISTRIBUTION,
            }:
                if entry.asset.status == AssetStatus.IDLE and not any(self.drivers[0].values()):
                    continue  # Idle capacity is already expensed in the central pool.
                yield from self._shares(
                    production_depreciation_amount(entry),
                    Source.DEPRECIATION, driver=entry.asset.default_allocation_driver,
                )
        for entry in recognized_labour().filter(
            accounting_period=period, cost_allocations__isnull=True, batch__isnull=True,
            cost_scope__in=[CostScope.SHARED_PRODUCTION, CostScope.SELLING_AND_DISTRIBUTION],
        ):
            selling = entry.cost_scope == CostScope.SELLING_AND_DISTRIBUTION
            yield from self._shares(
                entry.payment_amount, Source.AD_HOC_LABOUR, selling=selling,
                driver=AllocationMethod.REVENUE_SHARE if selling else AllocationMethod.BIRD_DAYS,
            )
        for entry in recognized_expenses().filter(
            accounting_period=period, cost_allocations__isnull=True, directly_assigned_batch__isnull=True,
            scope__in=[SharedExpenseScope.SHARED_PRODUCTION, SharedExpenseScope.SELLING_EXPENSE],
        ):
            selling = entry.scope == SharedExpenseScope.SELLING_EXPENSE
            yield from self._shares(
                entry.amount, Source.SHARED_EXPENSE, selling=selling,
                driver=AllocationMethod.REVENUE_SHARE if selling else AllocationMethod.BIRD_DAYS,
            )
        for entry in ConsumableUsage.objects.filter(
            accounting_period=period, cost_allocations__isnull=True, batch__isnull=True,
            usage_scope__in=[ConsumableUsageScope.SHARED_PRODUCTION, ConsumableUsageScope.SELLING_AND_DISTRIBUTION],
        ).select_related("consumable_lot"):
            selling = entry.usage_scope == ConsumableUsageScope.SELLING_AND_DISTRIBUTION
            yield from self._shares(
                entry.recognized_cost, Source.CONSUMABLE_USAGE, selling=selling,
                driver=AllocationMethod.REVENUE_SHARE if selling else entry.allocation_driver,
                label=entry.consumable_lot.category,
            )

    def scheduled_costs(self):
        for schedule in self.schedules:
            expense = schedule.source_expense
            if expense.scope not in (SharedExpenseScope.SHARED_PRODUCTION, SharedExpenseScope.SELLING_EXPENSE):
                continue
            selling = expense.scope == SharedExpenseScope.SELLING_EXPENSE
            if expense.directly_assigned_batch_id:
                yield CostLine(expense.directly_assigned_batch_id, self.day, "selling" if selling else "direct",
                               Source.SHARED_EXPENSE, schedule.amount_recognized, expense.category)
            else:
                drivers = self.drivers[1] if selling and any(self.drivers[1].values()) else self.drivers[0]
                shares = allocate_amount_by_driver(schedule.amount_recognized, drivers)
                if not shares and not selling:
                    yield CostLine(None, self.day, "unassigned", Source.SHARED_EXPENSE, schedule.amount_recognized)
                for key, amount in shares.items():
                    yield CostLine(key, self.day, "selling" if selling else "allocated", Source.SHARED_EXPENSE, amount)

    def central_shares(self):
        days, revenue = self.drivers
        revenue_keys = {"selling_payroll", "selling_asset_depreciation", "finance_cost", "tax"}
        return {
            key: allocate_amount_by_driver(
                amount, revenue if key in revenue_keys and any(revenue.values()) else days
            )
            for key, amount in self.pools.items()
        }

    @cached_property
    def pools(self):
        period = self.period
        dates = (period.period_start, period.period_end)
        admin = selling = ZERO
        for entry in self.payroll:
            if entry.cost_allocation_plan:
                admin += sum((Decimal(row["amount"]) for row in entry.cost_allocation_plan
                              if row["beneficiary_type"] == "administration"), ZERO)
            else:
                # Keep the exact employer cost even when percentages round.
                balance = entry.total_employer_cost - entry.production_amount
                share = min(entry.administration_amount, balance) if entry.selling_percentage else balance
                admin += share
                selling += balance - share

        def expense_total(*scopes):
            return _sum(recognized_expenses().filter(accounting_period=period, scope__in=scopes), "amount") + sum(
                (r.amount_recognized for r in self.schedules if r.source_expense.scope in scopes), ZERO
            )

        admin_depreciation = selling_depreciation = idle = ZERO
        for entry in self.assets:
            asset = entry.asset
            production = production_depreciation_amount(entry)
            balance = entry.period_depreciation - production
            share = (entry.period_depreciation * asset.administration_percentage / 100).quantize(Decimal("0.01"))
            share = min(share, balance) if asset.selling_percentage else balance
            admin_depreciation += share
            selling_depreciation += balance - share
            if asset.status == AssetStatus.IDLE and entry.assigned is None and not any(self.drivers[0].values()):
                idle += production

        return {
            "administration_payroll": admin,
            "administration_labour": _sum(recognized_labour().filter(
                accounting_period=period, cost_scope=CostScope.FARM_ADMINISTRATION), "payment_amount"),
            "administration_consumables": _sum(ConsumableUsage.objects.filter(
                accounting_period=period, usage_scope=ConsumableUsageScope.ADMINISTRATION), "recognized_cost"
            ) - movement_cost(stock_returns().filter(batch__isnull=True, movement_date__range=dates)),
            "inventory_losses": movement_cost(stock_losses().filter(movement_date__range=dates)),
            "administration_overhead": expense_total(SharedExpenseScope.ADMIN_OVERHEAD, SharedExpenseScope.OTHER)
                + _sum(_central_expenses(period), "amount"),
            "administration_asset_depreciation": admin_depreciation,
            "selling_payroll": selling,
            "selling_asset_depreciation": selling_depreciation,
            "idle_capacity_depreciation": idle,
            "finance_cost": expense_total(SharedExpenseScope.FINANCE_COST),
            "tax": expense_total(SharedExpenseScope.TAX),
        }


def cost_periods(batches: list[Batch], *, start=None, end=None) -> list[PeriodCosts]:
    if not batches:
        return []
    start = start or min(business_date(batch.entry_date) for batch in batches)
    end = end or max(business_date(batch.closed_at) if batch.closed_at else timezone.localdate() for batch in batches)
    return [PeriodCosts(period) for period in AccountingPeriod.objects.filter(
        period_end__gte=start, period_start__lte=end,
    ).order_by("period_start")]


def batch_cost_lines(
    batch_ids: list[int],
    periods: list[PeriodCosts],
    *,
    include_pending: bool = True,
    start: date | None = None,
    end: date | None = None,
    production_only: bool = False,
) -> Iterator[CostLine]:
    """Return dated charges. Direct allocations generated at close mirror their source."""
    selected = set(batch_ids)

    def within(rows, field):
        if start:
            rows = rows.filter(**{field + "__gte": start})
        if end:
            rows = rows.filter(**{field + "__lte": end})
        return rows

    legacy = InputCosts.objects.filter(batch_id__in=selected, expenditure__isnull=True).only(
        "batch_id", "purchase_date", "quantity", "unit", "unit_cost", "category", "item"
    )
    for row in within(legacy, "purchase_date__date"):
        yield CostLine(row.batch_id, business_date(row.purchase_date), "direct", Source.EXPENDITURE,
                       row.direct_input_total, f"{row.category} {row.item}")

    allocated = CostAllocation.objects.filter(batch_id__in=selected)
    purchases = allocated.filter(
        source_type=Source.EXPENDITURE, expenditure__status=ExpenditureStatus.POSTED,
        expenditure__accounting_nature__in=[AccountingNature.DIRECT_COST, AccountingNature.INDIRECT_OPERATING_EXPENSE],
        expenditure__payroll_entry__isnull=True, expenditure__labour_source__isnull=True,
        expenditure__legacy_shared_expense__isnull=True,
    ).values_list("batch_id", "expenditure__expenditure_date", "expenditure__accounting_nature",
                  "allocated_amount", "expenditure__category__name", "expenditure__description")
    for key, day, nature, amount, category, description in within(purchases, "expenditure__expenditure_date"):
        kind = "direct" if nature == AccountingNature.DIRECT_COST else "allocated"
        yield CostLine(key, day, kind, Source.EXPENDITURE, amount, category or description)

    labour = recognized_labour().filter(
        batch_id__in=selected, cost_scope__in=[CostScope.BATCH_DIRECT, CostScope.SELLING_AND_DISTRIBUTION],
    )
    for row in within(labour, "work_date").only("batch_id", "work_date", "cost_scope", "payment_amount"):
        kind = "direct" if row.cost_scope == CostScope.BATCH_DIRECT else "selling"
        yield CostLine(row.batch_id, row.work_date, kind, Source.AD_HOC_LABOUR, row.payment_amount)

    expenses = recognized_expenses().filter(
        directly_assigned_batch_id__in=selected,
        scope__in=[SharedExpenseScope.SHARED_PRODUCTION, SharedExpenseScope.SELLING_EXPENSE],
    )
    for row in within(expenses, "expense_date").only(
        "directly_assigned_batch_id", "expense_date", "category", "amount", "scope"
    ):
        kind = "direct" if row.scope == SharedExpenseScope.SHARED_PRODUCTION else "selling"
        yield CostLine(row.directly_assigned_batch_id, row.expense_date, kind, Source.SHARED_EXPENSE, row.amount, row.category)

    usages = ConsumableUsage.objects.filter(
        batch_id__in=selected,
        usage_scope__in=[ConsumableUsageScope.BATCH_DIRECT, ConsumableUsageScope.SELLING_AND_DISTRIBUTION],
    )
    for key, day, scope, amount, label in within(usages, "usage_date").values_list(
        "batch_id", "usage_date", "usage_scope", "recognized_cost", "consumable_lot__category"
    ):
        kind = "direct" if scope == ConsumableUsageScope.BATCH_DIRECT else "selling"
        yield CostLine(key, day, kind, Source.CONSUMABLE_USAGE, amount, label)
    returns = stock_returns().filter(batch_id__in=selected)
    for key, day, amount, label in within(returns, "movement_date").values_list(
        "batch_id", "movement_date", "total_cost", "lot__category"
    ):
        yield CostLine(key, day, "direct", Source.CONSUMABLE_USAGE, -amount, label or "")

    shared = allocated.filter(
        Q(source_type__in=[Source.PAYROLL, Source.DEPRECIATION])
        | Q(source_type=Source.AD_HOC_LABOUR, ad_hoc_labour_payment__in=recognized_labour().filter(
            batch__isnull=True, cost_scope__in=[CostScope.SHARED_PRODUCTION, CostScope.SELLING_AND_DISTRIBUTION]))
        | Q(source_type=Source.SHARED_EXPENSE, shared_expense__in=recognized_expenses().filter(
            directly_assigned_batch__isnull=True,
            scope__in=[SharedExpenseScope.SHARED_PRODUCTION, SharedExpenseScope.SELLING_EXPENSE]))
        | Q(source_type=Source.CONSUMABLE_USAGE, consumable_usage__batch__isnull=True,
            consumable_usage__usage_scope__in=[ConsumableUsageScope.SHARED_PRODUCTION, ConsumableUsageScope.SELLING_AND_DISTRIBUTION])
    ).values_list("batch_id", "accounting_period__period_end", "source_type", "allocated_amount",
                  "ad_hoc_labour_payment__cost_scope", "shared_expense__scope", "consumable_usage__usage_scope",
                  "consumable_usage__consumable_lot__category")
    dates = {ctx.period.period_end: ctx.day for ctx in periods}
    for key, cutoff, source, amount, labour_scope, expense_scope, usage_scope, label in shared:
        day = dates.get(cutoff, cutoff)
        if (start and day < start) or (end and day > end):
            continue
        selling = (labour_scope == CostScope.SELLING_AND_DISTRIBUTION
                   or expense_scope == SharedExpenseScope.SELLING_EXPENSE
                   or usage_scope == ConsumableUsageScope.SELLING_AND_DISTRIBUTION)
        yield CostLine(key, day, "selling" if selling else "allocated", source, amount, label or "")

    for ctx in periods:
        if (start and ctx.day < start) or (end and ctx.day > end):
            continue
        for line in ctx.scheduled_costs():
            if line.batch_id in selected or (production_only and line.batch_id is None):
                yield line
        open_period = ctx.period.status == PeriodStatus.OPEN
        if include_pending and (open_period or (production_only and ctx.period.period_end == end)):
            for line in ctx.pending():
                if (open_period and line.batch_id in selected) or (production_only and line.batch_id is None):
                    yield line

    if not production_only:
        costs = SaleSellingCost.objects.filter(sale__batch_id__in=selected).exclude(
            sale__payment_status=PaymentStatus.CANCELLED
        ).values_list("sale__batch_id", "sale__sale_date", "amount")
        for key, at, amount in within(costs, "sale__sale_date__date"):
            yield CostLine(key, business_date(at), "selling", "sale_cost", amount)
