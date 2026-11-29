from __future__ import annotations

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.poultry.models import Batch
from .services.poultry_stock_guards import PoultryProtectedQuerySet, stock_save_boundary
from .services.funding_receipt_guards import FundingProtectedQuerySet, funding_save_boundary, funding_delete_boundary
from .services.inventory_guards import (InventoryProtectedModel, InventoryProtectedQuerySet,
    InventoryStateModel, InventoryStateQuerySet, guard_new_movement, require_inventory_posting)
from .services.sale_guards import (SaleEvidenceQuerySet, SaleFinancialProtectedModel,
    SaleJournalQuerySet, SaleJournalProtectedModel)
from .services.expenditure_guards import ExpenditureProtectedModel, ExpenditureEvidenceQuerySet
from .services.owner_capital_guards import OwnerCapitalProtectedModel, OwnerCapitalQuerySet, guard_owner_receipt_creation


MONEY_VALIDATOR = MinValueValidator(Decimal("0.00"))
PERCENT_VALIDATOR = MinValueValidator(Decimal("0.00"))
POSITIVE_DECIMAL_VALIDATOR = MinValueValidator(Decimal("0.000001"))


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class DollarReferenceMixin(models.Model):
    usd_exchange_rate = models.DecimalField(
        max_digits=16,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[POSITIVE_DECIMAL_VALIDATOR],
        help_text="MWK per USD at entry time.",
    )
    usd_equivalent = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MONEY_VALIDATOR],
        help_text="USD equivalent captured for future inflation reference.",
    )

    class Meta:
        abstract = True

    def set_usd_equivalent(self, mwk_amount: Decimal | int | None) -> None:
        if self.usd_exchange_rate and mwk_amount is not None:
            self.usd_equivalent = (
                Decimal(mwk_amount) / self.usd_exchange_rate
            ).quantize(Decimal("0.01"))


class EmploymentType(models.TextChoices):
    PERMANENT = "permanent", "Permanent"
    CONTRACT = "contract", "Contract"
    TEMPORARY = "temporary", "Temporary"


class PeriodStatus(models.TextChoices):
    OPEN = "open", "Open"
    CLOSED = "closed", "Closed"


class FinancePaymentStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PAID = "paid", "Paid"
    PARTIAL = "partial", "Partial"
    UNPAID = "unpaid", "Unpaid"
    CANCELLED = "cancelled", "Cancelled"
    REVERSED = "reversed", "Reversed"


class LabourWorkflowStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    APPROVED = "approved", "Approved"
    POSTED = "posted", "Posted / payable"
    PARTIALLY_PAID = "partially_paid", "Partially paid"
    PAID = "paid", "Paid"
    REVERSED = "reversed", "Reversed"


class CostScope(models.TextChoices):
    BATCH_DIRECT = "batch_direct", "Batch direct"
    SHARED_PRODUCTION = "shared_production", "Shared production"
    FARM_ADMINISTRATION = "farm_administration", "Farm administration"
    SELLING_AND_DISTRIBUTION = (
        "selling_and_distribution",
        "Selling and distribution",
    )


class SharedExpenseScope(models.TextChoices):
    SHARED_PRODUCTION = "shared_production", "Shared production"
    ADMIN_OVERHEAD = "admin_overhead", "Admin overhead"
    SELLING_EXPENSE = "selling_expense", "Selling expense"
    FINANCE_COST = "finance_cost", "Finance cost"
    CAPITAL_EXPENDITURE = "capital_expenditure", "Capital expenditure"
    TAX = "tax", "Tax"
    OTHER = "other", "Other"


class ExpenseRecognitionType(models.TextChoices):
    OPERATING_EXPENSE = "operating_expense", "Operating expense"
    CAPITAL_EXPENDITURE = "capital_expenditure", "Capital expenditure"
    PREPAID_EXPENSE = "prepaid_expense", "Prepaid expense"
    SHARED_CONSUMABLE = "shared_consumable", "Shared consumable"
    FINANCE_COST = "finance_cost", "Finance cost"
    TAX = "tax", "Tax"
    OTHER = "other", "Other"


class AllocationMethod(models.TextChoices):
    DIRECT = "direct", "Direct"
    ACTUAL_HOURS = "actual_hours", "Actual hours"
    BIRD_DAYS = "bird_days", "Bird-days"
    BATCH_DAYS = "batch_days", "Batch-days"
    HOUSE_OCCUPANCY_DAYS = "house_occupancy_days", "House occupancy days"
    FLOOR_AREA_DAYS = "floor_area_days", "Floor-area days"
    EQUAL_SHARE = "equal_share", "Equal share"
    REVENUE_SHARE = "revenue_share", "Revenue share"
    SALES_QUANTITY = "sales_quantity", "Sales quantity"
    ACTUAL_QUANTITY = "actual_quantity", "Actual quantity"
    MANUAL_WITH_REASON = "manual_with_reason", "Manual with reason"
    MANUAL = "manual", "Manual"
    NONE = "none", "None"


class AllocationSourceType(models.TextChoices):
    PAYROLL = "payroll", "Payroll"
    AD_HOC_LABOUR = "ad_hoc_labour", "Ad-hoc labour"
    SHARED_EXPENSE = "shared_expense", "Shared expense"
    CONSUMABLE_USAGE = "consumable_usage", "Consumable usage"
    DEPRECIATION = "depreciation", "Depreciation"
    EXPENDITURE = "expenditure", "Expenditure"


class ConsumableUsageScope(models.TextChoices):
    BATCH_DIRECT = "batch_direct", "Batch direct"
    SHARED_PRODUCTION = "shared_production", "Shared production"
    ADMINISTRATION = "administration", "Administration"
    SELLING_AND_DISTRIBUTION = (
        "selling_and_distribution",
        "Selling and distribution",
    )


class RecognitionMethod(models.TextChoices):
    STRAIGHT_LINE = "straight_line", "Straight line"
    USAGE_BASED = "usage_based", "Usage based"
    MANUAL_SCHEDULE = "manual_schedule", "Manual schedule"


class AssetCategoryCode(models.TextChoices):
    POULTRY_HOUSE = "poultry_house", "Poultry house"
    FEEDING_EQUIPMENT = "feeding_equipment", "Feeding equipment"
    WATERING_EQUIPMENT = "watering_equipment", "Watering equipment"
    BROODING_EQUIPMENT = "brooding_equipment", "Brooding equipment"
    WATER_INFRASTRUCTURE = "water_infrastructure", "Water infrastructure"
    PROCESSING_EQUIPMENT = "processing_equipment", "Processing equipment"
    COLD_STORAGE = "cold_storage", "Cold storage"
    SOLAR_EQUIPMENT = "solar_equipment", "Solar equipment"
    VEHICLE = "vehicle", "Vehicle"
    OFFICE_EQUIPMENT = "office_equipment", "Office equipment"
    OTHER = "other", "Other"


class AssetStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    AVAILABLE_FOR_USE = "available_for_use", "Available for use"
    IDLE = "idle", "Idle"
    UNDER_MAINTENANCE = "under_maintenance", "Under maintenance"
    IMPAIRED = "impaired", "Impaired"
    DISPOSED = "disposed", "Disposed"
    RETIRED = "retired", "Retired"


class AssetProductionScope(models.TextChoices):
    POULTRY_PRODUCTION = "poultry_production", "Poultry production"
    SELLING_AND_DISTRIBUTION = (
        "selling_and_distribution",
        "Selling and distribution",
    )
    FARM_ADMINISTRATION = "farm_administration", "Farm administration"
    MIXED_USE = "mixed_use", "Mixed use"


class DepreciationMethod(models.TextChoices):
    STRAIGHT_LINE = "straight_line", "Straight line"
    UNITS_OF_PRODUCTION = "units_of_production", "Units of production"
    DECLINING_BALANCE = "declining_balance", "Declining balance"


class ReserveTransactionType(models.TextChoices):
    CONTRIBUTION = "contribution", "Contribution"
    WITHDRAWAL = "withdrawal", "Withdrawal"
    RETURN = "return", "Investment return"


class AccountingPeriod(TimestampedModel):
    period_start = models.DateField()
    period_end = models.DateField()
    year = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True)
    month = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True)
    status = models.CharField(
        max_length=20,
        choices=PeriodStatus.choices,
        default=PeriodStatus.OPEN,
        db_index=True,
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="closed_accounting_periods",
    )
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reopened_accounting_periods",
    )
    reopening_reason = models.TextField(blank=True, default="")
    recalculation_version = models.PositiveIntegerField(default=1)
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-period_start"]
        constraints = [
            models.UniqueConstraint(
                fields=["period_start", "period_end"],
                name="unique_accounting_period_dates",
            ),
            models.CheckConstraint(
                condition=Q(period_end__gte=models.F("period_start")),
                name="accounting_period_end_after_start",
            ),
            models.CheckConstraint(
                condition=Q(month__isnull=True) | (Q(month__gte=1) & Q(month__lte=12)),
                name="accounting_period_valid_month",
            ),
        ]
        indexes = [
            models.Index(fields=["period_start", "period_end"]),
            models.Index(fields=["status", "period_start"]),
        ]

    def __str__(self) -> str:
        return f"{self.period_start:%Y-%m-%d} to {self.period_end:%Y-%m-%d}"

    def save(self, *args, **kwargs):
        if self.period_start:
            self.year = self.period_start.year
            self.month = self.period_start.month
        super().save(*args, **kwargs)


class EmployeeProfile(DollarReferenceMixin, TimestampedModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="employee_profile",
        null=True,
        blank=True,
    )
    employee_number = models.CharField(max_length=40, unique=True)
    first_name = models.CharField(max_length=150, blank=True, default="")
    last_name = models.CharField(max_length=150, blank=True, default="")
    employment_type = models.CharField(
        max_length=20,
        choices=EmploymentType.choices,
        default=EmploymentType.PERMANENT,
        db_index=True,
    )
    job_title = models.CharField(max_length=120)
    department = models.CharField(max_length=120, blank=True, default="")
    employment_start_date = models.DateField()
    employment_end_date = models.DateField(null=True, blank=True)
    base_monthly_salary = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    standard_working_hours_per_day = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("8.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    standard_working_days_per_week = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=Decimal("5.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    production_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("70.00"),
        validators=[PERCENT_VALIDATOR],
    )
    administration_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("20.00"),
        validators=[PERCENT_VALIDATOR],
    )
    selling_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("10.00"),
        validators=[PERCENT_VALIDATOR],
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_employee_profiles",
    )

    class Meta:
        ordering = ["employee_number"]
        indexes = [
            models.Index(fields=["employment_type", "is_active"]),
            models.Index(fields=["employment_start_date", "employment_end_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.employee_number} - {self.user or self.job_title}"

    @property
    def display_name(self) -> str:
        name = f"{self.first_name} {self.last_name}".strip()
        if name:
            return name
        if self.user_id:
            return self.user.get_full_name() or self.user.username
        return self.employee_number

    def clean(self):
        super().clean()
        allocation_total = (
            self.production_percentage
            + self.administration_percentage
            + self.selling_percentage
        )
        errors = {}
        if allocation_total != Decimal("100.00"):
            errors["production_percentage"] = (
                "Production, administration, and selling percentages must total 100."
            )
        if (
            self.employment_end_date
            and self.employment_end_date < self.employment_start_date
        ):
            errors["employment_end_date"] = (
                "Employment end date cannot be before the start date."
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.base_monthly_salary)
        super().save(*args, **kwargs)


class EmployeeSalaryAdjustment(TimestampedModel):
    """An auditable salary rate change that starts with a payroll period."""

    employee = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.PROTECT,
        related_name="salary_adjustments",
    )
    effective_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="salary_adjustments",
    )
    previous_salary = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    new_salary = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    reason = models.CharField(max_length=500)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_salary_adjustments",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "effective_period"],
                name="unique_salary_adjustment_per_employee_period",
            )
        ]
        indexes = [models.Index(fields=["employee", "effective_period"])]

    def __str__(self) -> str:
        return (
            f"{self.employee.employee_number}: "
            f"{self.previous_salary} to {self.new_salary}"
        )

    @property
    def change_amount(self) -> Decimal:
        return abs(self.new_salary - self.previous_salary).quantize(Decimal("0.01"))

    @property
    def change_type(self) -> str:
        return "increase" if self.new_salary > self.previous_salary else "reduction"


class PayrollEntry(DollarReferenceMixin, TimestampedModel):
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="payroll_entries",
    )
    employee = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.PROTECT,
        related_name="payroll_entries",
    )
    gross_salary = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    employer_costs = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    deductions = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    total_employer_cost = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    production_percentage = models.DecimalField(max_digits=5, decimal_places=2)
    administration_percentage = models.DecimalField(max_digits=5, decimal_places=2)
    selling_percentage = models.DecimalField(max_digits=5, decimal_places=2)
    payment_status = models.CharField(
        max_length=20,
        choices=FinancePaymentStatus.choices,
        default=FinancePaymentStatus.UNPAID,
        db_index=True,
    )
    payment_date = models.DateField(null=True, blank=True, db_index=True)
    notes = models.TextField(blank=True, default="")
    cost_allocation_plan = models.JSONField(default=list, blank=True)
    expenditure = models.OneToOneField(
        "Expenditure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payroll_entry",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_payroll_entries",
    )

    class Meta:
        ordering = ["accounting_period", "employee__employee_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["accounting_period", "employee"],
                name="unique_payroll_entry_per_employee_period",
            )
        ]
        indexes = [
            models.Index(fields=["accounting_period", "employee"]),
            models.Index(fields=["payment_status", "payment_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.employee} payroll for {self.accounting_period}"

    @property
    def production_amount(self) -> Decimal:
        return (
            self.total_employer_cost * self.production_percentage / Decimal("100")
        ).quantize(Decimal("0.01"))

    @property
    def administration_amount(self) -> Decimal:
        return (
            self.total_employer_cost
            * self.administration_percentage
            / Decimal("100")
        ).quantize(Decimal("0.01"))

    @property
    def selling_amount(self) -> Decimal:
        return (
            self.total_employer_cost * self.selling_percentage / Decimal("100")
        ).quantize(Decimal("0.01"))

    @property
    def net_salary_payable(self) -> Decimal:
        return max(self.gross_salary - self.deductions, Decimal("0.00")).quantize(
            Decimal("0.01")
        )

    @property
    def amount_paid(self) -> Decimal:
        payroll_ledger_total = self.payments.filter(status="posted").aggregate(
            total=models.Sum("amount")
        )["total"] or Decimal("0.00")
        expenditure_total = Decimal("0.00")
        if self.expenditure_id:
            expenditure_total = self.expenditure.funding_allocations.aggregate(
                total=models.Sum("amount")
            )["total"] or Decimal("0.00")

        # Salary payments historically used the expenditure payment workflow;
        # newer records may use the dedicated payroll ledger. These are alternate
        # payment channels for one liability, not additive economic events.
        canonical_total = (
            expenditure_total if expenditure_total > 0 else payroll_ledger_total
        )
        return min(
            Decimal(canonical_total), self.net_salary_payable
        ).quantize(Decimal("0.01"))

    @property
    def outstanding_salary(self) -> Decimal:
        return max(self.net_salary_payable - self.amount_paid, Decimal("0.00")).quantize(
            Decimal("0.01")
        )

    def clean(self):
        super().clean()
        if (
            self.production_percentage
            + self.administration_percentage
            + self.selling_percentage
            != Decimal("100.00")
        ):
            raise ValidationError(
                "Payroll allocation percentages must total 100."
            )

    def save(self, *args, **kwargs):
        self.total_employer_cost = (
            self.gross_salary + self.employer_costs
        ).quantize(Decimal("0.01"))
        self.set_usd_equivalent(self.total_employer_cost)
        super().save(*args, **kwargs)


class AdHocLabourPayment(DollarReferenceMixin, TimestampedModel):
    worker_name = models.CharField(max_length=160)
    linked_employee = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ad_hoc_labour_payments",
    )
    task_description = models.CharField(max_length=255)
    work_date = models.DateField(db_index=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    hours_worked = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    payment_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    cost_scope = models.CharField(
        max_length=40,
        choices=CostScope.choices,
        db_index=True,
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ad_hoc_labour_payments",
    )
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ad_hoc_labour_payments",
    )
    payment_date = models.DateField(null=True, blank=True, db_index=True)
    payment_method = models.CharField(max_length=80, blank=True, default="")
    payment_status = models.CharField(
        max_length=20,
        choices=FinancePaymentStatus.choices,
        default=FinancePaymentStatus.UNPAID,
        db_index=True,
    )
    workflow_status = models.CharField(
        max_length=24,
        choices=LabourWorkflowStatus.choices,
        default=LabourWorkflowStatus.DRAFT,
        db_index=True,
    )
    expenditure = models.OneToOneField(
        "Expenditure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="labour_source",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_ad_hoc_labour",
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversed_ad_hoc_labour",
    )
    reversal_reason = models.TextField(blank=True, default="")
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_ad_hoc_labour_payments",
    )

    class Meta:
        ordering = ["-work_date", "-created_at"]
        indexes = [
            models.Index(fields=["accounting_period", "cost_scope"]),
            models.Index(fields=["batch", "cost_scope"]),
            models.Index(fields=["payment_status", "payment_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.worker_name} - {self.task_description}"

    def clean(self):
        super().clean()
        errors = {}
        if self.cost_scope == CostScope.BATCH_DIRECT and self.batch_id is None:
            errors["batch"] = "Batch is required for batch-direct labour."
        if (
            self.cost_scope
            in {CostScope.SHARED_PRODUCTION, CostScope.FARM_ADMINISTRATION}
            and self.batch_id is not None
        ):
            errors["batch"] = "This labour scope cannot be assigned to one batch."
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "End date cannot be before start date."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.payment_amount)
        super().save(*args, **kwargs)


class SharedExpense(DollarReferenceMixin, TimestampedModel):
    description = models.CharField(max_length=255)
    category = models.CharField(max_length=120)
    expense_date = models.DateField(db_index=True)
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="shared_expenses",
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    recognition_type = models.CharField(
        max_length=40,
        choices=ExpenseRecognitionType.choices,
        default=ExpenseRecognitionType.OPERATING_EXPENSE,
        db_index=True,
    )
    scope = models.CharField(
        max_length=40,
        choices=SharedExpenseScope.choices,
        db_index=True,
    )
    directly_assigned_batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="shared_expenses",
    )
    allocation_method = models.CharField(
        max_length=40,
        choices=AllocationMethod.choices,
        default=AllocationMethod.NONE,
    )
    payment_date = models.DateField(null=True, blank=True, db_index=True)
    payment_status = models.CharField(
        max_length=20,
        choices=FinancePaymentStatus.choices,
        default=FinancePaymentStatus.UNPAID,
        db_index=True,
    )
    supplier = models.CharField(max_length=160, blank=True, default="")
    reference_number = models.CharField(max_length=120, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    expenditure = models.OneToOneField(
        "Expenditure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="legacy_shared_expense",
        help_text="Authoritative expenditure projection for this historical finance record.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_shared_expenses",
    )

    class Meta:
        ordering = ["-expense_date", "-created_at"]
        indexes = [
            models.Index(fields=["accounting_period", "scope"]),
            models.Index(fields=["directly_assigned_batch", "scope"]),
            models.Index(fields=["payment_status", "payment_date"]),
            models.Index(fields=["expense_date"]),
        ]

    def __str__(self) -> str:
        return self.description

    @property
    def is_capital_expenditure(self) -> bool:
        return (
            self.scope == SharedExpenseScope.CAPITAL_EXPENDITURE
            or self.recognition_type == ExpenseRecognitionType.CAPITAL_EXPENDITURE
        )

    def clean(self):
        super().clean()
        if (
            self.directly_assigned_batch_id
            and self.scope not in {
                SharedExpenseScope.SHARED_PRODUCTION,
                SharedExpenseScope.SELLING_EXPENSE,
            }
        ):
            raise ValidationError(
                {
                    "directly_assigned_batch": (
                        "Only production or selling expenses can be assigned to a batch."
                    )
                }
            )

        if self.scope == SharedExpenseScope.CAPITAL_EXPENDITURE:
            self.recognition_type = ExpenseRecognitionType.CAPITAL_EXPENDITURE
        elif self.scope == SharedExpenseScope.FINANCE_COST:
            self.recognition_type = ExpenseRecognitionType.FINANCE_COST
        elif self.scope == SharedExpenseScope.TAX:
            self.recognition_type = ExpenseRecognitionType.TAX

    def save(self, *args, **kwargs):
        if self.scope == SharedExpenseScope.CAPITAL_EXPENDITURE:
            self.recognition_type = ExpenseRecognitionType.CAPITAL_EXPENDITURE
        elif self.scope == SharedExpenseScope.FINANCE_COST:
            self.recognition_type = ExpenseRecognitionType.FINANCE_COST
        elif self.scope == SharedExpenseScope.TAX:
            self.recognition_type = ExpenseRecognitionType.TAX
        self.set_usd_equivalent(self.amount)
        super().save(*args, **kwargs)


class EmployeeBatchWorkLog(TimestampedModel):
    employee = models.ForeignKey(
        EmployeeProfile,
        on_delete=models.PROTECT,
        related_name="batch_work_logs",
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        related_name="employee_work_logs",
    )
    work_date = models.DateField(db_index=True)
    hours_worked = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    task = models.CharField(max_length=255)
    notes = models.TextField(blank=True, default="")
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_employee_batch_work_logs",
    )

    class Meta:
        ordering = ["-work_date", "employee"]
        indexes = [
            models.Index(fields=["employee", "work_date"]),
            models.Index(fields=["batch", "work_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.employee} worked {self.hours_worked}h on {self.batch}"


class BirdDaySnapshot(TimestampedModel):
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="bird_day_snapshots",
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        related_name="bird_day_snapshots",
    )
    active_days = models.PositiveIntegerField(default=0)
    opening_live_birds = models.PositiveIntegerField(default=0)
    mortality = models.PositiveIntegerField(default=0)
    valid_bird_units_sold = models.PositiveIntegerField(default=0)
    closing_live_birds = models.PositiveIntegerField(default=0)
    bird_days = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        validators=[MONEY_VALIDATOR],
    )
    calculation_version = models.CharField(max_length=40, default="bird-days-v1")
    calculated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["accounting_period", "batch"]
        constraints = [
            models.UniqueConstraint(
                fields=["accounting_period", "batch", "calculation_version"],
                name="unique_bird_day_snapshot_period_batch_version",
            )
        ]
        indexes = [
            models.Index(fields=["accounting_period", "batch"]),
        ]

    def __str__(self) -> str:
        return f"{self.batch} bird-days for {self.accounting_period}"


class SharedConsumableLot(DollarReferenceMixin, InventoryProtectedModel, TimestampedModel):
    objects = InventoryProtectedQuerySet.as_manager()
    item = models.CharField(max_length=160)
    category = models.CharField(max_length=120)
    purchase_date = models.DateField(db_index=True)
    supplier = models.CharField(max_length=160, blank=True, default="")
    invoice_reference = models.CharField(max_length=120, blank=True, default="")
    quantity_purchased = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    unit_of_measurement = models.CharField(max_length=40)
    total_purchase_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    unit_cost = models.DecimalField(
        max_digits=16,
        decimal_places=6,
        validators=[MONEY_VALIDATOR],
    )
    expiry_date = models.DateField(null=True, blank=True, db_index=True)
    storage_location = models.CharField(max_length=160, blank=True, default="")
    quantity_available = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        default=Decimal("0.0000"),
        validators=[MONEY_VALIDATOR],
    )
    payment_status = models.CharField(
        max_length=20,
        choices=FinancePaymentStatus.choices,
        default=FinancePaymentStatus.UNPAID,
        db_index=True,
    )
    payment_date = models.DateField(null=True, blank=True, db_index=True)
    linked_expense = models.OneToOneField(
        SharedExpense,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="consumable_lot",
    )
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_consumable_lots",
    )

    class Meta:
        ordering = ["item", "purchase_date"]
        indexes = [
            models.Index(fields=["category", "purchase_date"]),
            models.Index(fields=["expiry_date"]),
            models.Index(fields=["payment_status", "payment_date"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity_purchased__gt=0),
                name="consumable_quantity_purchased_positive",
            ),
            models.CheckConstraint(
                condition=Q(quantity_available__gte=0),
                name="consumable_quantity_available_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(total_purchase_cost__gte=0),
                name="consumable_purchase_cost_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.item} lot from {self.purchase_date:%Y-%m-%d}"

    @property
    def is_expired(self) -> bool:
        return bool(self.expiry_date and self.expiry_date < timezone.localdate())

    def clean(self):
        super().clean()
        if self.quantity_available > self.quantity_purchased:
            raise ValidationError(
                {"quantity_available": "Available stock cannot exceed purchased stock."}
            )

    def save(self, *args, **kwargs):
        self.unit_cost = (
            self.total_purchase_cost / self.quantity_purchased
        ).quantize(Decimal("0.000001"))
        if self._state.adding and self.quantity_available == Decimal("0.0000"):
            self.quantity_available = self.quantity_purchased
        self.set_usd_equivalent(self.total_purchase_cost)
        super().save(*args, **kwargs)


class ConsumableUsage(InventoryProtectedModel, TimestampedModel):
    objects = InventoryProtectedQuerySet.as_manager()
    consumable_lot = models.ForeignKey(
        SharedConsumableLot,
        on_delete=models.PROTECT,
        related_name="usages",
    )
    usage_date = models.DateField(db_index=True)
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="consumable_usages",
    )
    quantity_used = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="consumable_usages",
    )
    poultry_house = models.CharField(max_length=120, blank=True, default="")
    usage_scope = models.CharField(
        max_length=40,
        choices=ConsumableUsageScope.choices,
        db_index=True,
    )
    allocation_driver = models.CharField(
        max_length=40,
        choices=AllocationMethod.choices,
        default=AllocationMethod.NONE,
    )
    task_or_purpose = models.CharField(max_length=255)
    recognized_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_consumable_usages",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_consumable_usages",
    )
    notes = models.TextField(blank=True, default="")
    locked = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["-usage_date", "-created_at"]
        indexes = [
            models.Index(fields=["accounting_period", "usage_scope"]),
            models.Index(fields=["batch", "usage_scope"]),
            models.Index(fields=["locked"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity_used__gt=0),
                name="consumable_usage_quantity_positive",
            ),
            models.CheckConstraint(
                condition=Q(recognized_cost__gte=0),
                name="consumable_usage_cost_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.quantity_used} {self.consumable_lot.unit_of_measurement} {self.consumable_lot.item}"

    def clean(self):
        super().clean()
        errors = {}
        if self.accounting_period.status == PeriodStatus.CLOSED:
            errors["accounting_period"] = "Closed accounting periods cannot be changed."
        if self.usage_scope == ConsumableUsageScope.BATCH_DIRECT and not self.batch_id:
            errors["batch"] = "Batch is required for direct consumable usage."
        if (
            self.usage_scope
            in {
                ConsumableUsageScope.SHARED_PRODUCTION,
                ConsumableUsageScope.ADMINISTRATION,
            }
            and self.batch_id
        ):
            errors["batch"] = "This usage scope cannot be assigned to one batch."
        if (
            self.batch_id
            and self.usage_scope
            in {
                ConsumableUsageScope.BATCH_DIRECT,
                ConsumableUsageScope.SELLING_AND_DISTRIBUTION,
            }
            and self.allocation_driver != AllocationMethod.DIRECT
        ):
            errors["allocation_driver"] = (
                "Batch-assigned usage must use direct allocation."
            )
        if self.quantity_used > self.consumable_lot.quantity_available and self._state.adding:
            errors["quantity_used"] = "Usage cannot exceed available stock."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Only the tested server inventory boundary supplies this value. Ordinary
        # serializers cannot pass save kwargs; legacy costing is unchanged.
        valued_cost = kwargs.pop("_valued_cost", None)
        if valued_cost is not None:
            from .services.financial_values import exact_decimal
            if not self._state.adding:
                raise ValidationError("A valued stock issue cannot be rewritten.")
            self.recognized_cost = exact_decimal(valued_cost, max_digits=16)
        else:
            self.recognized_cost = (
                self.quantity_used * self.consumable_lot.unit_cost
            ).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)

    def save_base(self, *args, **kwargs):
        with stock_save_boundary(self, kwargs.get("update_fields")):
            return super().save_base(*args, **kwargs)


class ExpenseRecognitionSchedule(DollarReferenceMixin, TimestampedModel):
    source_expense = models.ForeignKey(
        SharedExpense,
        on_delete=models.PROTECT,
        related_name="recognition_schedules",
    )
    benefit_start_date = models.DateField()
    benefit_end_date = models.DateField()
    total_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    recognition_method = models.CharField(
        max_length=40,
        choices=RecognitionMethod.choices,
        default=RecognitionMethod.STRAIGHT_LINE,
    )
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="expense_recognition_schedules",
    )
    amount_recognized = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    remaining_deferred_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    generated_at = models.DateTimeField(default=timezone.now)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_expense_recognition_schedules",
    )
    locked = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["accounting_period", "source_expense"]
        indexes = [
            models.Index(fields=["accounting_period", "locked"]),
            models.Index(fields=["source_expense", "accounting_period"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["source_expense", "accounting_period"],
                name="unique_expense_recognition_per_period",
            ),
            models.CheckConstraint(
                condition=Q(benefit_end_date__gte=models.F("benefit_start_date")),
                name="expense_recognition_benefit_end_after_start",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source_expense} recognition for {self.accounting_period}"

    def clean(self):
        super().clean()
        if self.accounting_period.status == PeriodStatus.CLOSED and not self.locked:
            raise ValidationError(
                {"accounting_period": "Closed-period recognition entries must be locked."}
            )

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.amount_recognized)
        super().save(*args, **kwargs)


class CostAllocation(ExpenditureProtectedModel, TimestampedModel):
    objects = ExpenditureEvidenceQuerySet.as_manager()
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="cost_allocations",
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        related_name="cost_allocations",
    )
    source_type = models.CharField(max_length=30, choices=AllocationSourceType.choices)
    payroll_entry = models.ForeignKey(
        PayrollEntry,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cost_allocations",
    )
    ad_hoc_labour_payment = models.ForeignKey(
        AdHocLabourPayment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cost_allocations",
    )
    shared_expense = models.ForeignKey(
        SharedExpense,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cost_allocations",
    )
    consumable_usage = models.ForeignKey(
        ConsumableUsage,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cost_allocations",
    )
    depreciation_entry = models.ForeignKey(
        "AssetDepreciationEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cost_allocations",
    )
    expenditure = models.ForeignKey(
        "Expenditure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cost_allocations",
        help_text="Link when this cost allocation comes from a general Expenditure.",
    )
    allocation_method = models.CharField(
        max_length=40,
        choices=AllocationMethod.choices,
    )
    driver_quantity = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        default=Decimal("0.0000"),
        validators=[MONEY_VALIDATOR],
    )
    total_driver_quantity = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        default=Decimal("0.0000"),
        validators=[MONEY_VALIDATOR],
    )
    allocation_percentage = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        default=Decimal("0.0000"),
        validators=[PERCENT_VALIDATOR],
    )
    allocated_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    calculation_version = models.CharField(max_length=40, default="allocation-v1")
    generated_at = models.DateTimeField(default=timezone.now)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_cost_allocations",
    )
    manual_reason = models.TextField(blank=True, default="")
    locked = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["accounting_period", "batch", "source_type"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        payroll_entry__isnull=False,
                        ad_hoc_labour_payment__isnull=True,
                        shared_expense__isnull=True,
                        consumable_usage__isnull=True,
                        depreciation_entry__isnull=True,
                        expenditure__isnull=True,
                    )
                    | Q(
                        payroll_entry__isnull=True,
                        ad_hoc_labour_payment__isnull=False,
                        shared_expense__isnull=True,
                        consumable_usage__isnull=True,
                        depreciation_entry__isnull=True,
                        expenditure__isnull=True,
                    )
                    | Q(
                        payroll_entry__isnull=True,
                        ad_hoc_labour_payment__isnull=True,
                        shared_expense__isnull=False,
                        consumable_usage__isnull=True,
                        depreciation_entry__isnull=True,
                        expenditure__isnull=True,
                    )
                    | Q(
                        payroll_entry__isnull=True,
                        ad_hoc_labour_payment__isnull=True,
                        shared_expense__isnull=True,
                        consumable_usage__isnull=False,
                        depreciation_entry__isnull=True,
                        expenditure__isnull=True,
                    )
                    | Q(
                        payroll_entry__isnull=True,
                        ad_hoc_labour_payment__isnull=True,
                        shared_expense__isnull=True,
                        consumable_usage__isnull=True,
                        depreciation_entry__isnull=False,
                        expenditure__isnull=True,
                    )
                    | Q(
                        payroll_entry__isnull=True,
                        ad_hoc_labour_payment__isnull=True,
                        shared_expense__isnull=True,
                        consumable_usage__isnull=True,
                        depreciation_entry__isnull=True,
                        expenditure__isnull=False,
                    )
                ),
                name="cost_allocation_exactly_one_source",
            ),
            models.UniqueConstraint(
                fields=["accounting_period", "batch", "payroll_entry"],
                condition=Q(payroll_entry__isnull=False),
                name="unique_payroll_allocation_period_batch",
            ),
            models.UniqueConstraint(
                fields=["accounting_period", "batch", "ad_hoc_labour_payment"],
                condition=Q(ad_hoc_labour_payment__isnull=False),
                name="unique_labour_allocation_period_batch",
            ),
            models.UniqueConstraint(
                fields=["accounting_period", "batch", "shared_expense"],
                condition=Q(shared_expense__isnull=False),
                name="unique_expense_allocation_period_batch",
            ),
            models.UniqueConstraint(
                fields=["accounting_period", "batch", "consumable_usage"],
                condition=Q(consumable_usage__isnull=False),
                name="unique_consumable_allocation_period_batch",
            ),
            models.UniqueConstraint(
                fields=["accounting_period", "batch", "depreciation_entry"],
                condition=Q(depreciation_entry__isnull=False),
                name="unique_depreciation_allocation_period_batch",
            ),
            models.UniqueConstraint(
                fields=["accounting_period", "batch", "expenditure"],
                condition=Q(expenditure__isnull=False),
                name="unique_expenditure_allocation_period_batch",
            ),
        ]
        indexes = [
            models.Index(fields=["accounting_period", "batch"]),
            models.Index(fields=["source_type", "allocation_method"]),
            models.Index(fields=["locked"]),
        ]

    def __str__(self) -> str:
        return f"{self.allocated_amount} to {self.batch}"

    def clean(self):
        super().clean()
        source_count = sum(
            bool(value)
            for value in (
                self.payroll_entry_id,
                self.ad_hoc_labour_payment_id,
                self.shared_expense_id,
                self.consumable_usage_id,
                self.depreciation_entry_id,
                self.expenditure_id,
            )
        )
        if source_count != 1:
            raise ValidationError("Exactly one allocation source is required.")
        if (
            self.allocation_method
            in {AllocationMethod.MANUAL, AllocationMethod.MANUAL_WITH_REASON}
            and not self.manual_reason
        ):
            raise ValidationError(
                {"manual_reason": "Manual allocations require an audit reason."}
            )


class AssetCategory(TimestampedModel):
    name = models.CharField(max_length=120)
    code = models.CharField(
        max_length=40,
        choices=AssetCategoryCode.choices,
    )
    default_useful_life_months = models.PositiveIntegerField()
    default_residual_value_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[PERCENT_VALIDATOR],
    )
    default_depreciation_method = models.CharField(
        max_length=40,
        choices=DepreciationMethod.choices,
        default=DepreciationMethod.STRAIGHT_LINE,
    )
    default_production_scope = models.CharField(
        max_length=40,
        choices=AssetProductionScope.choices,
        default=AssetProductionScope.POULTRY_PRODUCTION,
    )
    default_allocation_driver = models.CharField(
        max_length=40,
        choices=AllocationMethod.choices,
        default=AllocationMethod.BIRD_DAYS,
    )
    capitalization_threshold = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    requires_serial_number = models.BooleanField(default=False)
    maintenance_interval_days = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["code", "is_active"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(default_residual_value_percentage__gte=0)
                & Q(default_residual_value_percentage__lte=100),
                name="asset_category_residual_percentage_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Asset(DollarReferenceMixin, TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset_code = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True, default="")
    asset_category = models.ForeignKey(
        AssetCategory,
        on_delete=models.PROTECT,
        related_name="assets",
    )
    category_other = models.CharField(max_length=120, blank=True, default="")
    serial_number = models.CharField(max_length=120, blank=True, default="")
    manufacturer = models.CharField(max_length=120, blank=True, default="")
    model_number = models.CharField(max_length=120, blank=True, default="")
    supplier = models.CharField(max_length=160, blank=True, default="")
    invoice_reference = models.CharField(max_length=120, blank=True, default="")
    purchase_date = models.DateField(db_index=True)
    available_for_use_date = models.DateField(null=True, blank=True, db_index=True)
    purchase_price = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    delivery_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    installation_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    non_refundable_tax_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    other_capitalized_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    total_capitalized_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    residual_value = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    recognized_impairment_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    useful_life_months = models.PositiveIntegerField()
    depreciation_method = models.CharField(
        max_length=40,
        choices=DepreciationMethod.choices,
        default=DepreciationMethod.STRAIGHT_LINE,
    )
    depreciation_unit = models.CharField(max_length=40, blank=True, default="")
    estimated_total_lifetime_units = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MONEY_VALIDATOR],
    )
    production_scope = models.CharField(
        max_length=40,
        choices=AssetProductionScope.choices,
        default=AssetProductionScope.POULTRY_PRODUCTION,
        db_index=True,
    )
    production_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("100.00"),
        validators=[PERCENT_VALIDATOR],
    )
    administration_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[PERCENT_VALIDATOR],
    )
    selling_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[PERCENT_VALIDATOR],
    )
    default_allocation_driver = models.CharField(
        max_length=40,
        choices=AllocationMethod.choices,
        default=AllocationMethod.BIRD_DAYS,
    )
    fallback_allocation_driver = models.CharField(
        max_length=40,
        choices=AllocationMethod.choices,
        default=AllocationMethod.EQUAL_SHARE,
    )
    location = models.CharField(max_length=160, blank=True, default="")
    custodian = models.CharField(max_length=160, blank=True, default="")
    condition = models.CharField(max_length=80, blank=True, default="")
    status = models.CharField(
        max_length=40,
        choices=AssetStatus.choices,
        default=AssetStatus.DRAFT,
        db_index=True,
    )
    warranty_expiry_date = models.DateField(null=True, blank=True)
    financing_type = models.CharField(max_length=80, blank=True, default="")
    disposal_date = models.DateField(null=True, blank=True)
    disposal_proceeds = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    disposal_gain_loss = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_assets",
    )

    class Meta:
        ordering = ["asset_code", "name"]
        indexes = [
            models.Index(fields=["status", "production_scope"]),
            models.Index(fields=["purchase_date", "available_for_use_date"]),
            models.Index(fields=["asset_category", "status"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(total_capitalized_cost__gt=0),
                name="asset_total_capitalized_cost_positive",
            ),
            models.CheckConstraint(
                condition=Q(residual_value__gte=0),
                name="asset_residual_value_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(residual_value__lte=models.F("total_capitalized_cost")),
                name="asset_residual_not_above_cost",
            ),
            models.CheckConstraint(
                condition=Q(production_percentage__gte=0)
                & Q(production_percentage__lte=100)
                & Q(administration_percentage__gte=0)
                & Q(administration_percentage__lte=100)
                & Q(selling_percentage__gte=0)
                & Q(selling_percentage__lte=100),
                name="asset_percentages_between_zero_and_hundred",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.asset_code} - {self.name}"

    @property
    def depreciable_amount(self) -> Decimal:
        amount = (
            self.total_capitalized_cost
            - self.residual_value
            - self.recognized_impairment_amount
        )
        return max(amount, Decimal("0.00")).quantize(Decimal("0.01"))

    def clean(self):
        super().clean()
        errors = {}
        if self.available_for_use_date and self.available_for_use_date < self.purchase_date:
            errors["available_for_use_date"] = (
                "Available-for-use date cannot be before purchase date."
            )
        if self.asset_category.requires_serial_number and not self.serial_number:
            errors["serial_number"] = "This asset category requires a serial number."
        if self.asset_category.code == AssetCategoryCode.OTHER and not self.category_other:
            errors["category_other"] = "Enter the manual category for Other assets."
        if (
            self.production_percentage
            + self.administration_percentage
            + self.selling_percentage
            != Decimal("100.00")
        ):
            errors["production_percentage"] = (
                "Production, administration, and selling percentages must total 100."
            )
        if (
            self.depreciation_method == DepreciationMethod.UNITS_OF_PRODUCTION
            and not self.estimated_total_lifetime_units
        ):
            errors["estimated_total_lifetime_units"] = (
                "Units-of-production depreciation requires estimated lifetime units."
            )
        if self.status == AssetStatus.DISPOSED and not self.disposal_date:
            errors["disposal_date"] = "Disposed assets require a disposal date."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.asset_code:
            self.asset_code = f"AST-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
        self.total_capitalized_cost = (
            self.purchase_price
            + self.delivery_cost
            + self.installation_cost
            + self.non_refundable_tax_cost
            + self.other_capitalized_cost
        ).quantize(Decimal("0.01"))
        self.set_usd_equivalent(self.total_capitalized_cost)
        super().save(*args, **kwargs)


class AssetCapitalizedCost(DollarReferenceMixin, TimestampedModel):
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        related_name="capitalized_cost_links",
    )
    expense = models.ForeignKey(
        SharedExpense,
        on_delete=models.PROTECT,
        related_name="capitalized_asset_links",
    )
    capitalized_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_asset_capitalized_costs",
    )

    class Meta:
        ordering = ["asset", "expense"]
        constraints = [
            models.UniqueConstraint(
                fields=["asset", "expense"],
                name="unique_asset_capitalized_expense_link",
            ),
            models.CheckConstraint(
                condition=Q(capitalized_amount__gte=0),
                name="asset_capitalized_amount_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.expense} capitalized into {self.asset}"

    def clean(self):
        super().clean()
        if not self.expense.is_capital_expenditure:
            raise ValidationError(
                {"expense": "Only capital-expenditure expenses can be capitalized."}
            )

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.capitalized_amount)
        super().save(*args, **kwargs)


class AssetUsageRecord(TimestampedModel):
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        related_name="usage_records",
    )
    usage_date = models.DateField(db_index=True)
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="asset_usage_records",
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="asset_usage_records",
    )
    usage_unit = models.CharField(max_length=40)
    quantity = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    meter_opening = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MONEY_VALIDATOR],
    )
    meter_closing = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MONEY_VALIDATOR],
    )
    notes = models.TextField(blank=True, default="")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_asset_usage",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_asset_usage",
    )
    locked = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["-usage_date", "-created_at"]
        indexes = [
            models.Index(fields=["asset", "accounting_period"]),
            models.Index(fields=["batch", "usage_date"]),
            models.Index(fields=["locked"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="asset_usage_quantity_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.asset} {self.quantity} {self.usage_unit}"

    def clean(self):
        super().clean()
        errors = {}
        if self.accounting_period.status == PeriodStatus.CLOSED and not self.locked:
            errors["accounting_period"] = "Closed-period asset usage must be locked."
        if self.asset.status == AssetStatus.DISPOSED:
            errors["asset"] = "Disposed assets cannot receive usage records."
        if (
            self.meter_opening is not None
            and self.meter_closing is not None
            and self.meter_closing < self.meter_opening
        ):
            errors["meter_closing"] = "Meter closing cannot be below opening."
        if self.asset.disposal_date and self.usage_date > self.asset.disposal_date:
            errors["usage_date"] = "Usage cannot be recorded after disposal."
        if errors:
            raise ValidationError(errors)


class AssetDepreciationEntry(DollarReferenceMixin, TimestampedModel):
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        related_name="depreciation_entries",
    )
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="asset_depreciation_entries",
    )
    opening_carrying_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    depreciation_method_snapshot = models.CharField(max_length=40)
    useful_life_snapshot = models.PositiveIntegerField()
    residual_value_snapshot = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    period_depreciation = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    impairment_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    closing_carrying_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    calculation_version = models.CharField(max_length=40, default="depreciation-v1")
    generated_at = models.DateTimeField(default=timezone.now)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_asset_depreciation_entries",
    )
    locked = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["accounting_period", "asset"]
        indexes = [
            models.Index(fields=["accounting_period", "locked"]),
            models.Index(fields=["asset", "accounting_period"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["asset", "accounting_period"],
                name="unique_asset_depreciation_entry_per_period",
            ),
            models.CheckConstraint(
                condition=Q(period_depreciation__gte=0),
                name="asset_period_depreciation_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.asset} depreciation for {self.accounting_period}"

    def clean(self):
        super().clean()
        if self.accounting_period.status == PeriodStatus.CLOSED and not self.locked:
            raise ValidationError(
                {"accounting_period": "Closed-period depreciation must be locked."}
            )

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.period_depreciation)
        super().save(*args, **kwargs)


class AssetMaintenanceRecord(DollarReferenceMixin, TimestampedModel):
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        related_name="maintenance_records",
    )
    maintenance_date = models.DateField(db_index=True)
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="asset_maintenance_records",
    )
    description = models.CharField(max_length=255)
    cost_amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    linked_expense = models.ForeignKey(
        SharedExpense,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="asset_maintenance_records",
    )
    next_due_date = models.DateField(null=True, blank=True, db_index=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_asset_maintenance",
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-maintenance_date", "-created_at"]
        indexes = [
            models.Index(fields=["asset", "maintenance_date"]),
            models.Index(fields=["next_due_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.asset} maintenance on {self.maintenance_date}"

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.cost_amount)
        super().save(*args, **kwargs)


class AssetReplacementPlan(DollarReferenceMixin, TimestampedModel):
    asset = models.OneToOneField(
        Asset,
        on_delete=models.PROTECT,
        related_name="replacement_plan",
    )
    current_replacement_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    annual_inflation_rate_percent = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[PERCENT_VALIDATOR],
    )
    target_replacement_date = models.DateField()
    projected_future_replacement_cost = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    target_reserve_balance = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MONEY_VALIDATOR],
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_asset_replacement_plans",
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["asset"]

    def __str__(self) -> str:
        return f"{self.asset} replacement plan"

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.projected_future_replacement_cost)
        super().save(*args, **kwargs)


class ReplacementReserveTransaction(DollarReferenceMixin, TimestampedModel):
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reserve_transactions",
    )
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="replacement_reserve_transactions",
    )
    transaction_date = models.DateField(db_index=True)
    transaction_type = models.CharField(
        max_length=40,
        choices=ReserveTransactionType.choices,
        db_index=True,
    )
    amount = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="authorized_replacement_reserve_transactions",
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-transaction_date", "-created_at"]
        indexes = [
            models.Index(fields=["asset", "transaction_date"]),
            models.Index(fields=["transaction_type", "transaction_date"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="replacement_reserve_amount_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.transaction_type} {self.amount}"

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.amount)
        super().save(*args, **kwargs)


class BatchProfitabilitySnapshot(TimestampedModel):
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        related_name="profitability_snapshots",
    )
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="batch_profitability_snapshots",
    )
    status = models.CharField(max_length=20)
    revenue = models.DecimalField(max_digits=14, decimal_places=2)
    cash_collected = models.DecimalField(max_digits=14, decimal_places=2)
    accounts_receivable = models.DecimalField(max_digits=14, decimal_places=2)
    direct_batch_cost = models.DecimalField(max_digits=14, decimal_places=2)
    allocated_production_cost = models.DecimalField(max_digits=14, decimal_places=2)
    total_production_cost = models.DecimalField(max_digits=14, decimal_places=2)
    batch_gross_profit = models.DecimalField(max_digits=14, decimal_places=2)
    fully_loaded_batch_profit = models.DecimalField(max_digits=14, decimal_places=2)
    central_selling_cost = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    total_selling_cost = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    allocated_administration_cost = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    allocated_finance_cost = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    allocated_tax = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    total_attributed_cost = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    management_net_position = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    management_cost_breakdown = models.JSONField(default=list, blank=True)
    valid_bird_units_sold = models.PositiveIntegerField(default=0)
    remaining_live_birds = models.PositiveIntegerField(default=0)
    final = models.BooleanField(default=False, db_index=True)
    calculation_version = models.CharField(max_length=40, default="profitability-v1")
    finalized_at = models.DateTimeField(null=True, blank=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_profitability_snapshots",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["batch"],
                condition=Q(final=True),
                name="unique_final_profitability_snapshot_per_batch",
            )
        ]
        indexes = [
            models.Index(fields=["batch", "final"]),
            models.Index(fields=["accounting_period", "final"]),
        ]

    def __str__(self) -> str:
        label = "final" if self.final else "provisional"
        return f"{self.batch} {label} profitability"


# =============================================================================
# Revenue Funding & Expenditure Tracking (new for batch cash utilization)
# =============================================================================

class AccountingNature(models.TextChoices):
    DIRECT_COST = "direct_cost", "Direct Cost"
    INDIRECT_OPERATING_EXPENSE = "indirect_operating_expense", "Indirect Operating Expense"
    CAPITAL_EXPENDITURE = "capital_expenditure", "Capital Expenditure"
    INVENTORY_PURCHASE = "inventory_purchase", "Inventory Purchase (cost recognized on issue)"
    LOAN_REPAYMENT = "loan_repayment", "Loan Repayment"
    OWNER_WITHDRAWAL = "owner_withdrawal", "Owner Withdrawal"
    TRANSFER = "transfer", "Transfer"
    OTHER = "other", "Other"


class ExpenditureCategory(models.Model):
    """Configurable categories for expenditures with default accounting nature."""
    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=50, unique=True)
    default_accounting_nature = models.CharField(
        max_length=40,
        choices=AccountingNature.choices,
        default=AccountingNature.OTHER,
    )
    is_active = models.BooleanField(default=True, db_index=True)
    display_order = models.PositiveIntegerField(default=0)
    requires_item_details = models.BooleanField(default=False)
    requires_batch_beneficiary = models.BooleanField(default=False)

    class Meta:
        ordering = ["display_order", "name"]

    def __str__(self):
        return self.name


class ExpenditureStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    POSTED = "posted", "Posted"
    VOID = "void", "Void"


class ExpenditurePaymentStatus(models.TextChoices):
    UNPAID = "unpaid", "Unpaid / payable"
    PARTIAL = "partial", "Partially paid"
    PAID = "paid", "Paid"
    HISTORICAL_UNASSIGNED = "historical_unassigned", "Historical funding unassigned"


class ExpenditureOrigin(models.TextChoices):
    BATCH_COST = "batch_cost", "Batch cost form"
    FINANCE = "finance", "Finance expenditure form"
    HISTORICAL_INPUT_COST = "historical_input_cost", "Historical input cost migration"


class FundingSourceType(models.TextChoices):
    BATCH_COLLECTION = "batch_collection", "Batch Sales Collections"
    OWNER_CAPITAL = "owner_capital", "Owner Capital"
    LOAN = "loan", "Loan Funding"
    GRANT = "grant", "Grant / Subsidy"
    OTHER_INCOME = "other_income", "Other Income"
    GENERAL_FARM_CASH = "general_farm_cash", "General Farm Cash"


class FundingClassification(models.TextChoices):
    REINVESTMENT = "reinvestment", "Reinvestment in Operations"
    WORKING_CAPITAL = "working_capital", "Working Capital"
    COST_RECOVERY = "cost_recovery", "Cost Recovery"
    OWNER_DISTRIBUTION = "owner_distribution", "Owner Profit Distribution"
    OWNER_CAPITAL_RETURN = "owner_capital_return", "Return of Owner Capital"
    OWNER_DRAWING = "owner_drawing", "Owner Drawing"
    OWNER_COMPENSATION = "owner_compensation", "Owner Compensation"
    DEBT_SERVICE = "debt_service", "Debt Service"
    OTHER = "other", "Other"


class CustomerContributionLabel(models.TextChoices):
    IDEAL = "ideal", "Ideal"
    HEALTHY = "healthy", "Healthy"
    REVIEW = "review", "Review"
    UNPROFITABLE = "unprofitable", "Unprofitable"
    STRATEGIC_EXCEPTION = "strategic_exception", "Strategic Exception"


class CustomerCostCategory(models.TextChoices):
    DIRECT_DELIVERY = "direct_delivery", "Direct Delivery Cost"
    SUPPORT = "support", "Support Cost"
    REWORK = "rework", "Rework Cost"
    ACQUISITION = "acquisition", "Acquisition Cost"


class CustomerCostSourceType(models.TextChoices):
    EXPENDITURE = "expenditure", "Expenditure"
    PAYROLL = "payroll", "Payroll Entry"
    LABOUR = "labour", "Ad-hoc Labour"
    COST_ALLOCATION = "cost_allocation", "Batch Cost Allocation"
    MANUAL_ESTIMATE = "manual_estimate", "Documented Estimate"


class CustomerCostEvidenceStatus(models.TextChoices):
    ACTUAL = "actual", "Actual / Source Linked"
    ESTIMATED = "estimated", "Estimated"


class CustomerCostAttributionStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    REVERSED = "reversed", "Reversed"


class Customer(TimestampedModel):
    """Stable customer identity; free-text sale buyer names remain historical facts."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    display_name = models.CharField(max_length=200, db_index=True)
    customer_type = models.CharField(max_length=40, blank=True, default="")
    contact_name = models.CharField(max_length=160, blank=True, default="")
    phone = models.CharField(max_length=80, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    notes = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    contribution_label = models.CharField(
        max_length=30,
        choices=CustomerContributionLabel.choices,
        blank=True,
        default="",
    )
    review_notes = models.TextField(blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_finance_customers",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_finance_customers",
    )

    class Meta:
        ordering = ["display_name", "pk"]
        indexes = [models.Index(fields=["is_active", "display_name"])]

    def __str__(self) -> str:
        return self.display_name

    def clean(self):
        super().clean()
        self.display_name = (self.display_name or "").strip()
        if len(self.display_name) < 2:
            raise ValidationError({"display_name": "Enter at least 2 characters."})
        if (
            self.contribution_label == CustomerContributionLabel.STRATEGIC_EXCEPTION
            and not (self.review_notes or "").strip()
        ):
            raise ValidationError(
                {"review_notes": "Explain why this customer is a strategic exception."}
            )


class CustomerCostAttribution(TimestampedModel):
    """Analytical customer cost share; never creates an expense or cash payment."""

    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="cost_attributions",
    )
    sale = models.ForeignKey(
        "poultry.Sales",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="customer_cost_attributions",
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="customer_cost_attributions",
    )
    attribution_date = models.DateField(db_index=True)
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="customer_cost_attributions",
    )
    category = models.CharField(
        max_length=30,
        choices=CustomerCostCategory.choices,
        db_index=True,
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    source_type = models.CharField(
        max_length=30,
        choices=CustomerCostSourceType.choices,
        db_index=True,
    )
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    economic_source_key = models.CharField(max_length=100, db_index=True)
    source_label = models.CharField(max_length=255)
    evidence_status = models.CharField(
        max_length=20,
        choices=CustomerCostEvidenceStatus.choices,
        default=CustomerCostEvidenceStatus.ACTUAL,
        db_index=True,
    )
    attribution_basis = models.CharField(max_length=160)
    reason = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=CustomerCostAttributionStatus.choices,
        default=CustomerCostAttributionStatus.POSTED,
        db_index=True,
    )
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    request_fingerprint = models.CharField(max_length=64, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_customer_cost_attributions",
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversed_customer_cost_attributions",
    )
    reversal_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-attribution_date", "-created_at", "-pk"]
        indexes = [
            models.Index(fields=["customer", "attribution_date"]),
            models.Index(fields=["economic_source_key", "status"]),
            models.Index(fields=["source_type", "source_id"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        source_type=CustomerCostSourceType.MANUAL_ESTIMATE,
                        source_id__isnull=True,
                        evidence_status=CustomerCostEvidenceStatus.ESTIMATED,
                    )
                    | ~models.Q(source_type=CustomerCostSourceType.MANUAL_ESTIMATE)
                ),
                name="finance_manual_customer_cost_is_estimate",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        source_type=CustomerCostSourceType.MANUAL_ESTIMATE,
                        source_id__isnull=True,
                    )
                    | models.Q(source_id__isnull=False)
                ),
                name="finance_customer_cost_source_identity",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.customer}: {self.get_category_display()} {self.amount}"

    def save(self, *args, **kwargs):
        if self.pk:
            original = type(self).objects.get(pk=self.pk)
            immutable_fields = (
                "customer_id",
                "sale_id",
                "batch_id",
                "attribution_date",
                "category",
                "amount",
                "source_type",
                "source_id",
                "economic_source_key",
                "evidence_status",
                "attribution_basis",
                "reason",
            )
            if any(getattr(original, field) != getattr(self, field) for field in immutable_fields):
                raise ValidationError("Posted customer cost attributions are immutable; reverse and replace.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Customer cost attributions cannot be deleted; reverse them.")


class OwnerContributor(OwnerCapitalProtectedModel, TimestampedModel):
    """A stable non-login identity for a person or entity contributing capital."""

    objects = OwnerCapitalQuerySet.as_manager()

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    display_name = models.CharField(max_length=160)
    notes = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_owner_contributors",
    )

    class Meta:
        ordering = ["display_name", "pk"]

    def __str__(self) -> str:
        return self.display_name


class FundingSource(TimestampedModel):
    """
    Represents a source of funds that can be used to pay for expenditures.
    For BATCH_COLLECTION, the available balance is derived from posted
    FundingAllocations + the batch's cash_collected.
    """
    source_type = models.CharField(
        max_length=30,
        choices=FundingSourceType.choices,
        db_index=True,
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="funding_sources",
        help_text="The batch whose collected revenue is the source (for BATCH_COLLECTION).",
    )
    owner = models.ForeignKey(
        OwnerContributor,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="funding_sources",
        help_text="Stable contributor identity for an OWNER_CAPITAL source.",
    )
    description = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)

    objects = FundingProtectedQuerySet.as_manager()

    def save_base(self, *args, **kwargs):
        with funding_save_boundary(self, kwargs.get("update_fields")):
            return super().save_base(*args, **kwargs)

    def delete(self, *args, **kwargs):
        with funding_delete_boundary(self):
            return super().delete(*args, **kwargs)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["source_type", "batch"]),
            models.Index(fields=["source_type", "owner"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(owner__isnull=True)
                | Q(source_type=FundingSourceType.OWNER_CAPITAL),
                name="finance_funding_source_owner_only_for_capital",
            ),
        ]

    def __str__(self) -> str:
        if self.batch and self.source_type == FundingSourceType.BATCH_COLLECTION:
            return f"Batch {self.batch.batch_id} sales collections"
        return self.description or self.get_source_type_display()


class FundingReceiptStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    REVERSED = "reversed", "Reversed"


class FundingReceipt(TimestampedModel):
    """Append-only cash received for non-sales funding sources."""

    funding_source = models.ForeignKey(
        FundingSource,
        on_delete=models.PROTECT,
        related_name="receipts",
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    receipt_date = models.DateTimeField(default=timezone.now, db_index=True)
    reference = models.CharField(max_length=120, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    idempotency_key = models.CharField(
        max_length=120,
        null=True,
        blank=True,
        unique=True,
        help_text="Client-generated key used to safely retry contribution receipts.",
    )
    request_fingerprint = models.CharField(max_length=64, blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=FundingReceiptStatus.choices,
        default=FundingReceiptStatus.POSTED,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_funding_receipts",
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversed_funding_receipts",
    )
    reversal_reason = models.TextField(blank=True, default="")

    objects = FundingProtectedQuerySet.as_manager()

    def clean(self):
        super().clean()
        if not self.pk or not type(self).objects.filter(pk=self.pk).exists():
            guard_owner_receipt_creation(self, self._state.db or "default")

    def save_base(self, *args, **kwargs):
        with funding_save_boundary(self, kwargs.get("update_fields")):
            return super().save_base(*args, **kwargs)

    def delete(self, *args, **kwargs):
        with funding_delete_boundary(self):
            return super().delete(*args, **kwargs)

    class Meta:
        ordering = ["-receipt_date", "-created_at"]
        indexes = [models.Index(fields=["funding_source", "status"])]

    def __str__(self) -> str:
        return f"{self.amount} received into {self.funding_source}"


class OwnerDesignationStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    REVERSED = "reversed", "Reversed"


class OwnerReceiptDesignation(OwnerCapitalProtectedModel, TimestampedModel):
    """Analytical designation of one existing owner receipt to a poultry batch."""

    objects = OwnerCapitalQuerySet.as_manager()

    receipt = models.ForeignKey(
        FundingReceipt,
        on_delete=models.PROTECT,
        related_name="owner_designations",
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.PROTECT,
        related_name="owner_capital_designations",
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    designation_date = models.DateField(default=timezone.localdate, db_index=True)
    notes = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=OwnerDesignationStatus.choices,
        default=OwnerDesignationStatus.POSTED,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_owner_designations",
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversed_owner_designations",
    )
    reversal_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-designation_date", "-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["receipt", "batch"],
                condition=Q(status=OwnerDesignationStatus.POSTED),
                name="finance_one_posted_owner_designation_per_batch",
            ),
        ]
        indexes = [
            models.Index(fields=["receipt", "status"]),
            models.Index(fields=["batch", "designation_date"]),
        ]


class FinanceActionEvent(models.Model):
    """Append-only audit trail for privileged finance actions and access."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="finance_actions",
    )
    action = models.CharField(max_length=80, db_index=True)
    entity_type = models.CharField(max_length=80, db_index=True)
    entity_id = models.CharField(max_length=120, blank=True, default="")
    before_data = models.JSONField(default=dict, blank=True)
    after_data = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["entity_type", "entity_id"])]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Finance action events are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Finance action events cannot be deleted.")


class Expenditure(ExpenditureProtectedModel, DollarReferenceMixin, TimestampedModel):
    """
    A general record of money spent by the farm.
    This is the central record for tracking both funding source and cost allocation.
    """
    objects = ExpenditureEvidenceQuerySet.as_manager()
    expenditure_date = models.DateField(db_index=True)
    accounting_period = models.ForeignKey(
        AccountingPeriod,
        on_delete=models.PROTECT,
        related_name="expenditures",
        null=True,
        blank=True,
    )

    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    category = models.ForeignKey(
        "ExpenditureCategory",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="expenditures",
    )
    other_category_detail = models.CharField(max_length=200, blank=True, default="")
    accounting_nature = models.CharField(
        max_length=40,
        choices=AccountingNature.choices,
        default=AccountingNature.OTHER,
        db_index=True,
    )
    other_nature_detail = models.CharField(max_length=200, blank=True, default="")

    description = models.CharField(max_length=255)
    payee = models.CharField(max_length=160, blank=True, default="")
    payment_method = models.CharField(max_length=50, blank=True, default="")
    reference_number = models.CharField(max_length=120, blank=True, default="", editable=False)  # now generated EXP-...
    external_reference = models.CharField(max_length=120, blank=True, default="")  # receipt/invoice

    status = models.CharField(
        max_length=20,
        choices=ExpenditureStatus.choices,
        default=ExpenditureStatus.DRAFT,
        db_index=True,
    )
    payment_status = models.CharField(
        max_length=30,
        choices=ExpenditurePaymentStatus.choices,
        default=ExpenditurePaymentStatus.UNPAID,
        db_index=True,
    )
    origin = models.CharField(
        max_length=30,
        choices=ExpenditureOrigin.choices,
        default=ExpenditureOrigin.FINANCE,
        db_index=True,
    )
    idempotency_key = models.CharField(
        max_length=120,
        null=True,
        blank=True,
        unique=True,
        help_text="Client-generated key that prevents duplicate expenditure submissions.",
    )

    # Replaced free-text farm_module with structured beneficiary
    farm_module = models.CharField(max_length=50, blank=True, default="")  # legacy
    beneficiary_type = models.CharField(max_length=50, blank=True, default="")  # one_batch, multiple_batches, whole_poultry, crops, admin, capital, other
    beneficiary_detail = models.TextField(blank=True, default="")
    cost_allocation_plan = models.JSONField(
        default=list,
        blank=True,
        help_text="Draft beneficiary allocation rows applied atomically when posted.",
    )

    # Generated unique reference
    expenditure_reference = models.CharField(max_length=32, unique=True, null=True, blank=True, editable=False, db_index=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_expenditures",
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="posted_expenditures",
    )
    posted_at = models.DateTimeField(null=True, blank=True)

    # For reversals / corrections
    reversed_expenditure = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversals",
    )
    reversal_reason = models.TextField(blank=True, default="")
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversed_expenditures",
    )

    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-expenditure_date", "-created_at"]
        indexes = [
            models.Index(fields=["status", "expenditure_date"]),
            models.Index(fields=["accounting_nature"]),
            models.Index(fields=["accounting_period"]),
        ]

    def __str__(self) -> str:
        return f"{self.expenditure_date} - {self.description} ({self.amount})"

    @property
    def is_posted(self) -> bool:
        return self.status == ExpenditureStatus.POSTED

    def clean(self):
        super().clean()
        if self.category and self.category.name.lower() == "other" and not self.other_category_detail:
            if self.status == ExpenditureStatus.POSTED:
                raise ValidationError({"other_category_detail": "Provide details when category is 'Other'."})
        if self.accounting_nature == AccountingNature.OTHER and not self.other_nature_detail:
            # Only enforce when trying to post
            if self.status == ExpenditureStatus.POSTED:
                raise ValidationError({"other_nature_detail": "Provide details when nature is 'Other'."})
        if not getattr(self, "_inventory_purchase", False):
            managed_purchase = self.accounting_nature == AccountingNature.INVENTORY_PURCHASE or (
                self.pk and Expenditure.objects.filter(pk=self.pk, accounting_nature=AccountingNature.INVENTORY_PURCHASE).exists())
            if managed_purchase:
                raise ValidationError({"accounting_nature": "Managed inventory purchases require the explicit atomic workflow, not generic editing."})

    def save(self, *args, **kwargs):
        self.set_usd_equivalent(self.amount)
        if not self.expenditure_reference:
            reference_date = self.expenditure_date or timezone.localdate()
            prefix = f"EXP-{reference_date.strftime('%Y%m%d')}"
            # Simple unique by counting same prefix today (transactional best effort)
            existing = Expenditure.objects.filter(expenditure_reference__startswith=prefix).count() + 1
            self.expenditure_reference = f"{prefix}-{existing:04d}"
        super().save(*args, **kwargs)


class FundingAllocation(ExpenditureProtectedModel, TimestampedModel):
    """
    Links an Expenditure to the source of funds used to pay for it.
    This is the "Funding allocation" dimension (where the money came from).
    """
    objects = ExpenditureEvidenceQuerySet.as_manager()
    expenditure = models.ForeignKey(
        Expenditure,
        on_delete=models.CASCADE,
        related_name="funding_allocations",
    )
    funding_source = models.ForeignKey(
        FundingSource,
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MONEY_VALIDATOR],
    )
    allocation_date = models.DateField()

    classification = models.CharField(
        max_length=30,
        choices=FundingClassification.choices,
        default=FundingClassification.REINVESTMENT,
    )
    notes = models.TextField(blank=True, default="")
    payment_group_key = models.CharField(
        max_length=120,
        blank=True,
        default="",
        db_index=True,
        help_text="Groups split funding rows belonging to one idempotent payment.",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_funding_allocations",
    )

    class Meta:
        ordering = ["-allocation_date"]
        indexes = [
            models.Index(fields=["expenditure"]),
            models.Index(fields=["funding_source"]),
        ]

    def __str__(self) -> str:
        return f"{self.amount} from {self.funding_source} to expenditure {self.expenditure_id}"


class PayrollPaymentStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    REVERSED = "reversed", "Reversed"


class PayrollPaymentKind(models.TextChoices):
    ADVANCE = "advance", "Salary advance"
    SALARY = "salary", "Salary payment"


class PayrollPayment(TimestampedModel):
    payroll_entry = models.ForeignKey(
        PayrollEntry, on_delete=models.PROTECT, related_name="payments"
    )
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    payment_date = models.DateField(db_index=True)
    payment_method = models.CharField(max_length=80)
    payment_kind = models.CharField(
        max_length=20,
        choices=PayrollPaymentKind.choices,
        default=PayrollPaymentKind.SALARY,
        db_index=True,
    )
    external_reference = models.CharField(max_length=120, blank=True, default="")
    idempotency_key = models.CharField(max_length=120, unique=True)
    status = models.CharField(
        max_length=20,
        choices=PayrollPaymentStatus.choices,
        default=PayrollPaymentStatus.POSTED,
        db_index=True,
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="posted_payroll_payments",
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversed_payroll_payments",
    )
    reversal_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-payment_date", "-created_at"]


class PayrollPaymentFunding(TimestampedModel):
    payment = models.ForeignKey(
        PayrollPayment, on_delete=models.PROTECT, related_name="funding_allocations"
    )
    funding_source = models.ForeignKey(
        FundingSource, on_delete=models.PROTECT, related_name="payroll_allocations"
    )
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )


class PayrollLiability(TimestampedModel):
    payroll_entry = models.OneToOneField(
        PayrollEntry, on_delete=models.PROTECT, related_name="deduction_liability"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MONEY_VALIDATOR])
    remitted_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0.00"), validators=[MONEY_VALIDATOR]
    )
    description = models.CharField(
        max_length=160, default="Employee deductions payable to statutory authority"
    )


class InputCostReconciliation(TimestampedModel):
    class ReconciliationStatus(models.TextChoices):
        MATCHED = "matched", "Matched existing expenditure"
        MIGRATED = "migrated", "Migrated to new expenditure"
        UNCERTAIN = "uncertain", "Possible match requires review"
        UNRESOLVED = "unresolved", "Unresolved"

    input_cost = models.OneToOneField(
        "poultry.InputCosts",
        on_delete=models.PROTECT,
        related_name="financial_reconciliation",
    )
    expenditure = models.ForeignKey(
        Expenditure,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="input_cost_reconciliations",
    )
    status = models.CharField(
        max_length=20,
        choices=ReconciliationStatus.choices,
        db_index=True,
    )
    match_basis = models.TextField(blank=True, default="")
    requires_manual_review = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["status", "input_cost_id"]

    def __str__(self) -> str:
        return f"Input cost {self.input_cost_id}: {self.status}"


class SalePaymentStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    REVERSED = "reversed", "Reversed"


class SalePayment(SaleFinancialProtectedModel, TimestampedModel):
    """Immutable receipt ledger for a poultry sale; reversals preserve the row."""

    objects = SaleEvidenceQuerySet.as_manager()

    sale = models.ForeignKey(
        "poultry.Sales",
        on_delete=models.PROTECT,
        related_name="payments",
    )
    payment_reference = models.CharField(
        max_length=40,
        unique=True,
        editable=False,
        db_index=True,
    )
    idempotency_key = models.CharField(
        max_length=120,
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    payment_date = models.DateTimeField(default=timezone.now, db_index=True)
    payment_method = models.CharField(max_length=50)
    external_reference = models.CharField(max_length=120, blank=True, default="")
    received_by_name = models.CharField(max_length=200, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=SalePaymentStatus.choices,
        default=SalePaymentStatus.POSTED,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_sale_payments",
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversed_sale_payments",
    )
    reversal_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-payment_date", "-created_at"]
        indexes = [
            models.Index(fields=["sale", "status"]),
            models.Index(fields=["payment_date", "status"]),
        ]

    def save(self, *args, **kwargs):
        if not self.payment_reference:
            self.payment_reference = f"PAY-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:10].upper()}"
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.payment_reference}: {self.amount} for {self.sale_id}"


# Note: Cost allocation side continues to use the existing CostAllocation model
# (or can be extended later). The combination of FundingAllocation + CostAllocation
# gives the two required dimensions.


class AccountType(models.TextChoices):
    ASSET = "asset", "Asset"
    LIABILITY = "liability", "Liability"
    EQUITY = "equity", "Equity"
    REVENUE = "revenue", "Revenue"
    EXPENSE = "expense", "Expense"


class NormalBalance(models.TextChoices):
    DEBIT = "debit", "Debit"
    CREDIT = "credit", "Credit"


class JournalStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    POSTED = "posted", "Posted"
    REVERSED = "reversed", "Reversed"


class ChartOfAccount(TimestampedModel):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=160)
    account_type = models.CharField(max_length=20, choices=AccountType.choices)
    normal_balance = models.CharField(max_length=10, choices=NormalBalance.choices)
    control_type = models.CharField(max_length=40, blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class CashOrBankAccount(TimestampedModel):
    name = models.CharField(max_length=120, unique=True)
    ledger_account = models.OneToOneField(
        ChartOfAccount, on_delete=models.PROTECT, related_name="cash_account"
    )
    funding_source = models.OneToOneField(
        FundingSource,
        on_delete=models.PROTECT,
        related_name="cash_or_bank_account",
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(default=True, db_index=True)


class JournalEntry(SaleJournalProtectedModel, TimestampedModel):
    objects = SaleJournalQuerySet.as_manager()
    reference = models.CharField(max_length=40, unique=True, db_index=True)
    posting_date = models.DateField(db_index=True)
    accounting_period = models.ForeignKey(
        AccountingPeriod, on_delete=models.PROTECT, related_name="journal_entries"
    )
    description = models.CharField(max_length=255)
    source_model = models.CharField(max_length=80, db_index=True)
    source_identifier = models.CharField(max_length=120, db_index=True)
    idempotency_key = models.CharField(max_length=180, unique=True)
    status = models.CharField(
        max_length=20, choices=JournalStatus.choices, default=JournalStatus.DRAFT, db_index=True
    )
    reversal_of = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        related_name="reversal_entry",
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_journal_entries",
        null=True,
        blank=True,
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="posted_journal_entries",
        null=True,
        blank=True,
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="reversed_journal_entries",
        null=True,
        blank=True,
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversal_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-posting_date", "-pk"]
        indexes = [models.Index(fields=["source_model", "source_identifier"])]

    def save(self, *args, **kwargs):
        if self.pk:
            original = JournalEntry.objects.filter(pk=self.pk).values(
                "status", "posting_date", "accounting_period_id", "description",
                "source_model", "source_identifier", "idempotency_key", "reversal_of_id",
            ).first()
            if original and original["status"] in {JournalStatus.POSTED, JournalStatus.REVERSED}:
                protected = {key: original[key] for key in original}
                current = {
                    "status": self.status,
                    "posting_date": self.posting_date,
                    "accounting_period_id": self.accounting_period_id,
                    "description": self.description,
                    "source_model": self.source_model,
                    "source_identifier": self.source_identifier,
                    "idempotency_key": self.idempotency_key,
                    "reversal_of_id": self.reversal_of_id,
                }
                allowed_status_change = original["status"] == JournalStatus.POSTED and self.status == JournalStatus.REVERSED
                if any(protected[key] != current[key] for key in protected if key != "status") or (
                    original["status"] != self.status and not allowed_status_change
                ):
                    raise ValidationError("Posted journals are immutable; create a reversal journal.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != JournalStatus.DRAFT:
            raise ValidationError("Posted or reversed journals cannot be deleted.")
        return super().delete(*args, **kwargs)


class JournalLine(SaleJournalProtectedModel, TimestampedModel):
    objects = SaleJournalQuerySet.as_manager()
    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.PROTECT, related_name="lines"
    )
    account = models.ForeignKey(
        ChartOfAccount, on_delete=models.PROTECT, related_name="journal_lines"
    )
    debit = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    credit = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    batch = models.ForeignKey(
        Batch, on_delete=models.PROTECT, related_name="journal_lines", null=True, blank=True
    )
    funding_source = models.ForeignKey(
        FundingSource,
        on_delete=models.PROTECT,
        related_name="journal_lines",
        null=True,
        blank=True,
    )
    memo = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(debit__gt=0, credit=0) | Q(credit__gt=0, debit=0)),
                name="journal_line_exactly_one_side",
            )
        ]

    def save(self, *args, **kwargs):
        if self.journal_entry_id and self.journal_entry.status != JournalStatus.DRAFT:
            raise ValidationError("Lines of a posted journal are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.journal_entry.status != JournalStatus.DRAFT:
            raise ValidationError("Lines of a posted journal cannot be deleted.")
        return super().delete(*args, **kwargs)


class ReportingPolicy(TimestampedModel):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=160)
    version = models.PositiveIntegerField(default=1)
    effective_from = models.DateField()
    inventory_costing_method = models.CharField(max_length=30, default="weighted_average")
    biological_asset_basis = models.CharField(max_length=40, default="management_cost")
    administration_driver = models.CharField(max_length=40, default="bird_days")
    selling_driver = models.CharField(max_length=40, default="revenue_share")
    notes = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )


class AllocationPolicy(TimestampedModel):
    name = models.CharField(max_length=120)
    cost_pool = models.CharField(max_length=60)
    driver = models.CharField(max_length=40, choices=AllocationMethod.choices)
    version = models.PositiveIntegerField(default=1)
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cost_pool", "version"], name="unique_allocation_policy_version"
            )
        ]


class PeriodReportSnapshot(TimestampedModel):
    accounting_period = models.ForeignKey(
        AccountingPeriod, on_delete=models.PROTECT, related_name="report_snapshots"
    )
    version = models.PositiveIntegerField()
    report_data = models.JSONField()
    reporting_policy = models.ForeignKey(
        ReportingPolicy, on_delete=models.PROTECT, null=True, blank=True
    )
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    generated_at = models.DateTimeField(default=timezone.now)
    supersedes = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="superseded_by"
    )

    class Meta:
        ordering = ["accounting_period", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["accounting_period", "version"], name="unique_period_report_version"
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Period report snapshots are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Period report snapshots cannot be deleted.")


class InventoryCostingMethod(models.TextChoices):
    WEIGHTED_AVERAGE = "weighted_average", "Weighted average"
    FIFO = "fifo", "FIFO"


class StockMovementType(models.TextChoices):
    RECEIPT = "receipt", "Supplier receipt"
    ISSUE = "issue", "Issue"
    RETURN = "return", "Return"
    TRANSFER = "transfer", "Transfer"
    WASTE = "waste", "Waste"
    EXPIRY = "expiry", "Expiry"
    ADJUSTMENT = "adjustment", "Adjustment"


class ConsumableItem(InventoryProtectedModel, TimestampedModel):
    objects = InventoryProtectedQuerySet.as_manager()
    sku = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=160)
    category = models.CharField(max_length=80)
    base_unit = models.CharField(max_length=40)
    costing_method = models.CharField(
        max_length=24,
        choices=InventoryCostingMethod.choices,
        default=InventoryCostingMethod.WEIGHTED_AVERAGE,
    )
    reorder_level = models.DecimalField(
        max_digits=14, decimal_places=4, default=Decimal("0.0000"), validators=[MONEY_VALIDATOR]
    )
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["category", "is_active"])]

    def __str__(self):
        return f"{self.sku} - {self.name}"

    def save_base(self, *args, **kwargs):
        with stock_save_boundary(self, kwargs.get("update_fields")):
            return super().save_base(*args, **kwargs)


class InventoryUnitConversion(TimestampedModel):
    item = models.ForeignKey(ConsumableItem, on_delete=models.PROTECT, related_name="unit_conversions")
    from_unit = models.CharField(max_length=40)
    to_base_multiplier = models.DecimalField(
        max_digits=18, decimal_places=6, validators=[POSITIVE_DECIMAL_VALIDATOR]
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["item", "from_unit"], name="unique_inventory_item_unit")
        ]


class InventoryLocation(TimestampedModel):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class StockMovementQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Stock movements are immutable; post a correcting movement.")

    def bulk_update(self, *args, **kwargs):
        raise ValidationError("Stock movements are immutable; post a correcting movement.")

    def bulk_create(self, *args, **kwargs):
        raise ValidationError("Use an explicit stock movement boundary.")

    def delete(self):
        raise ValidationError("Stock movements are immutable; post a correcting movement.")

    def _raw_delete(self, using):
        raise ValidationError("Stock movements are immutable; post a correcting movement.")


class StockMovement(TimestampedModel):
    movement_type = models.CharField(max_length=20, choices=StockMovementType.choices, db_index=True)
    movement_date = models.DateField(db_index=True)
    item = models.ForeignKey(ConsumableItem, on_delete=models.PROTECT, related_name="movements")
    lot = models.ForeignKey(
        SharedConsumableLot, on_delete=models.PROTECT, related_name="movements", null=True, blank=True
    )
    usage = models.OneToOneField(
        ConsumableUsage, on_delete=models.PROTECT, related_name="stock_movement", null=True, blank=True
    )
    from_location = models.ForeignKey(
        InventoryLocation, on_delete=models.PROTECT, related_name="outgoing_movements", null=True, blank=True
    )
    to_location = models.ForeignKey(
        InventoryLocation, on_delete=models.PROTECT, related_name="incoming_movements", null=True, blank=True
    )
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="stock_movements", null=True, blank=True)
    quantity = models.DecimalField(
        max_digits=14, decimal_places=4, validators=[MinValueValidator(Decimal("0.0001"))]
    )
    unit_cost = models.DecimalField(max_digits=16, decimal_places=6, validators=[MONEY_VALIDATOR])
    total_cost = models.DecimalField(max_digits=16, decimal_places=2, validators=[MONEY_VALIDATOR])
    reference = models.CharField(max_length=120, blank=True, default="")
    reason = models.CharField(max_length=255, blank=True, default="")
    idempotency_key = models.CharField(max_length=160, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_stock_movements"
    )
    objects = StockMovementQuerySet.as_manager()

    class Meta:
        ordering = ["-movement_date", "-pk"]
        indexes = [
            models.Index(fields=["item", "movement_date"]),
            models.Index(fields=["batch", "movement_date"]),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields") is not None:
            raise ValidationError("Stock movements are immutable; post a correcting movement.")
        valued_cost = kwargs.pop("_valued_cost", None)
        if valued_cost is None:
            self.total_cost = (self.quantity * self.unit_cost).quantize(Decimal("0.01"))
        else:
            from .services.financial_values import exact_decimal
            self.total_cost = exact_decimal(valued_cost, max_digits=16)
        kwargs["force_insert"] = True
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Stock movements are immutable; post a correcting movement.")

    def save_base(self, *args, **kwargs):
        if (not self._state.adding or kwargs.get("raw") or kwargs.get("force_update")
                or kwargs.get("update_fields") is not None):
            raise ValidationError("Stock movements are immutable; post a correcting movement.")
        from django.db import transaction
        with transaction.atomic():
            guard_new_movement(self)
            kwargs["force_insert"] = True
            return super().save_base(*args, **kwargs)


class InventoryValuePool(InventoryStateModel, TimestampedModel):
    """Moving weighted-average value for explicitly managed, reconciled stock.

    No automatic opening balance or historical lot import. Old lots keep their
    previous behavior; a conflicting legacy SKU requires explicit reconciliation.
    """
    item = models.OneToOneField(ConsumableItem, on_delete=models.PROTECT, related_name="value_pool")
    quantity = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    carrying_value = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    last_movement_date = models.DateField()
    revision = models.PositiveBigIntegerField(default=1)
    objects = InventoryStateQuerySet.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gte=0), name="inventory_pool_quantity_nonnegative"),
            models.CheckConstraint(condition=Q(carrying_value__gte=0), name="inventory_pool_value_nonnegative"),
            models.CheckConstraint(condition=Q(quantity__gt=0) | Q(carrying_value=0), name="inventory_empty_pool_zero_value"),
        ]


class InventoryLotBinding(InventoryStateModel, TimestampedModel):
    """Explicit new lot -> item and one inventory purchase payable; no guessing."""
    lot = models.OneToOneField(SharedConsumableLot, on_delete=models.PROTECT, related_name="inventory_binding")
    item = models.ForeignKey(ConsumableItem, on_delete=models.PROTECT, related_name="inventory_lots")
    expenditure = models.OneToOneField(Expenditure, on_delete=models.PROTECT, related_name="inventory_lot")
    invoice_key = models.CharField(max_length=64, unique=True, null=True, blank=True, default=None)
    objects = StockMovementQuerySet.as_manager()

    def save_base(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields") is not None:
            raise ValidationError("Inventory lot/item/payable bindings are immutable.")
        kwargs["force_insert"] = True
        return super().save_base(*args, **kwargs)


class InventoryLocationStock(InventoryStateModel, TimestampedModel):
    binding = models.ForeignKey(InventoryLotBinding, on_delete=models.PROTECT, related_name="location_stock")
    location = models.ForeignKey(InventoryLocation, on_delete=models.PROTECT, related_name="lot_stock")
    quantity = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    objects = InventoryStateQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["binding", "location"], name="inventory_unique_lot_location"),
            models.CheckConstraint(condition=Q(quantity__gte=0), name="inventory_location_quantity_nonnegative"),
        ]


class InventoryMovementEvidence(TimestampedModel):
    """Append-only original issue/count evidence for managed corrections.

    Additive table: old movements/lots are not rewritten or auto-imported.
    Count corrections record both the locked expected quantity and actual count;
    they cannot invent a positively valued opening balance.
    """
    movement = models.OneToOneField(StockMovement, on_delete=models.PROTECT, related_name="inventory_evidence")
    original_issue = models.ForeignKey(StockMovement, on_delete=models.PROTECT,
        related_name="stock_returns", null=True, blank=True)
    expected_quantity = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    counted_quantity = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    objects = StockMovementQuerySet.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(expected_quantity__isnull=True) | Q(expected_quantity__gte=0),
                name="inventory_evidence_expected_nonnegative"),
            models.CheckConstraint(condition=Q(counted_quantity__isnull=True) | Q(counted_quantity__gte=0),
                name="inventory_evidence_counted_nonnegative"),
            models.CheckConstraint(condition=Q(expected_quantity__isnull=True, counted_quantity__isnull=True)
                | Q(expected_quantity__isnull=False, counted_quantity__isnull=False),
                name="inventory_evidence_count_pair"),
            models.CheckConstraint(condition=Q(expected_quantity__isnull=True)
                | Q(expected_quantity__gt=F("counted_quantity")), name="inventory_evidence_count_loss_only"),
        ]

    def clean(self):
        super().clean()
        if not self.movement_id:
            raise ValidationError("Correction evidence requires its committed movement in the same transaction.")
        movement = self.movement
        if movement.movement_type not in {StockMovementType.RETURN, StockMovementType.TRANSFER,
                StockMovementType.WASTE, StockMovementType.EXPIRY, StockMovementType.ADJUSTMENT}:
            raise ValidationError("Only a correcting stock movement has this evidence.")
        if (movement.movement_type == StockMovementType.RETURN) != bool(self.original_issue_id):
            raise ValidationError("Only a return requires the original issue.")
        if self.original_issue_id:
            original = self.original_issue
            if (original.movement_type != StockMovementType.ISSUE or original.usage_id is None
                    or (original.item_id, original.lot_id, original.batch_id) !=
                       (movement.item_id, movement.lot_id, movement.batch_id)):
                raise ValidationError("Return item, lot and cost beneficiary must match the original issue.")
        if (movement.movement_type == StockMovementType.ADJUSTMENT) != (self.expected_quantity is not None):
            raise ValidationError("Only a count adjustment requires expected and counted quantities.")
        if self.expected_quantity is not None and (self.counted_quantity is None
                or self.expected_quantity - self.counted_quantity != movement.quantity):
            raise ValidationError("Count loss must equal the locked expected quantity less the observed count.")

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields") is not None:
            raise ValidationError("Inventory correction evidence is immutable.")
        self.full_clean()
        kwargs["force_insert"] = True
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Inventory correction evidence is immutable.")

    def save_base(self, *args, **kwargs):
        require_inventory_posting()
        if (not self._state.adding or kwargs.get("raw") or kwargs.get("force_update")
                or kwargs.get("update_fields") is not None):
            raise ValidationError("Inventory correction evidence is immutable.")
        self.full_clean()
        kwargs["force_insert"] = True
        return super().save_base(*args, **kwargs)


class PoultryStockKind(models.TextChoices):
    FEED = "feed", "Feed"
    TREATMENT = "treatment", "Treatment / vaccination"


class PoultryStockItemPolicy(TimestampedModel):
    """Explicit classification and unit snapshot; never inferred from old names."""
    item = models.OneToOneField(ConsumableItem, on_delete=models.PROTECT, related_name="poultry_policy")
    kind = models.CharField(max_length=16, choices=PoultryStockKind.choices)
    base_unit = models.CharField(max_length=40)
    reason = models.CharField(max_length=255)
    configured_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    objects = StockMovementQuerySet.as_manager()

    def clean(self):
        super().clean()
        if self.base_unit != self.item.base_unit or not self.base_unit.strip():
            raise ValidationError({"base_unit": "Use the item's explicit current base unit."})
        if self.kind == PoultryStockKind.FEED and self.base_unit not in {"g", "kg"}:
            raise ValidationError({"base_unit": "Stock-backed feed supports grams/kilograms only; bag conversions require verified evidence."})
        if not self.reason.strip():
            raise ValidationError({"reason": "Record the explicit item classification evidence."})

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields") is not None:
            raise ValidationError("Poultry stock classification evidence is immutable.")
        self.full_clean()
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Poultry stock classification evidence is immutable.")

    def save_base(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("raw") or kwargs.get("force_update"):
            raise ValidationError("Use validated append-only poultry stock classification.")
        return super().save_base(*args, **kwargs)


class PoultryStockConsumption(TimestampedModel):
    """One original observation -> one valued consumption; no legacy auto-link."""
    usage = models.OneToOneField(ConsumableUsage, on_delete=models.PROTECT, related_name="poultry_consumption")
    policy = models.ForeignKey(PoultryStockItemPolicy, on_delete=models.PROTECT)
    feed = models.OneToOneField("poultry.FeedUsage", on_delete=models.PROTECT, null=True, blank=True, related_name="stock_consumption")
    treatment = models.OneToOneField("poultry.DrugsVaccination", on_delete=models.PROTECT, null=True, blank=True, related_name="stock_consumption")
    quantity_unit = models.CharField(max_length=40)
    objects = StockMovementQuerySet.as_manager()

    class Meta:
        constraints = [models.CheckConstraint(condition=(Q(feed__isnull=False, treatment__isnull=True)
            | Q(feed__isnull=True, treatment__isnull=False)), name="poultry_stock_one_observation")]

    def clean(self):
        super().clean()
        if bool(self.feed_id) == bool(self.treatment_id):
            raise ValidationError("Link exactly one original feed or treatment observation.")
        from .services.financial_values import business_date
        record = self.feed if self.feed_id else self.treatment
        usage = self.usage
        kind = PoultryStockKind.FEED if self.feed_id else PoultryStockKind.TREATMENT
        at = record.feeding_start_date if self.feed_id else record.vaccination_date
        quantity = Decimal(record.quantity_given if self.feed_id else record.quantity)
        if self.feed_id:
            if self.quantity_unit != record.unit_of_measurement or self.quantity_unit not in {"g", "kg"}:
                raise ValidationError("Original feed unit must be explicit grams/kilograms.")
            if self.quantity_unit != self.policy.base_unit:
                quantity *= Decimal("0.001") if self.quantity_unit == "g" else Decimal("1000")
        elif self.quantity_unit != self.policy.base_unit:
            raise ValidationError("Treatment unit must equal the explicitly classified item base unit.")
        if (self.policy.kind != kind or usage.batch_id != record.batch_id or usage.usage_date != business_date(at)
                or usage.usage_scope != ConsumableUsageScope.BATCH_DIRECT or usage.quantity_used != quantity
                or not InventoryLotBinding.objects.filter(lot_id=usage.consumable_lot_id, item_id=self.policy.item_id).exists()):
            raise ValidationError("Consumption must match the original observation's item, batch, date and exact quantity.")
        if not StockMovement.objects.filter(usage=usage, movement_type=StockMovementType.ISSUE,
                batch_id=usage.batch_id, lot_id=usage.consumable_lot_id, quantity=usage.quantity_used,
                total_cost=usage.recognized_cost, movement_date=usage.usage_date).exists():
            raise ValidationError("Consumption requires its exact immutable valued issue movement.")

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields") is not None:
            raise ValidationError("Poultry stock consumption evidence is immutable.")
        self.full_clean()
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Poultry stock consumption evidence is immutable.")

    def save_base(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("raw") or kwargs.get("force_update"):
            raise ValidationError("Use validated append-only poultry stock consumption.")
        return super().save_base(*args, **kwargs)


class AssetEventType(models.TextChoices):
    ACQUISITION = "acquisition", "Acquisition"
    AVAILABLE_FOR_USE = "available_for_use", "Available for use"
    CAPITALIZED_COST = "capitalized_cost", "Additional capitalized cost"
    USAGE = "usage", "Usage reading"
    MAINTENANCE = "maintenance", "Maintenance"
    ESTIMATE_CHANGE = "estimate_change", "Prospective estimate change"
    IMPAIRMENT = "impairment", "Impairment"
    TRANSFER = "transfer", "Transfer / custodian change"
    DISPOSAL = "disposal", "Disposal"


class AssetLifecycleEvent(TimestampedModel):
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="lifecycle_events")
    event_type = models.CharField(max_length=30, choices=AssetEventType.choices, db_index=True)
    event_date = models.DateField(db_index=True)
    reason = models.TextField(blank=True, default="")
    details = models.JSONField(default=dict)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_asset_lifecycle_events"
    )

    class Meta:
        ordering = ["-event_date", "-pk"]
        indexes = [models.Index(fields=["asset", "event_type", "event_date"])]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Asset lifecycle events are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Asset lifecycle events are immutable.")


class SaleCostPaymentQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Sale-cost payment evidence is immutable.")

    def bulk_update(self, *args, **kwargs):
        raise ValidationError("Sale-cost payment evidence is immutable.")

    def bulk_create(self, *args, **kwargs):
        raise ValidationError("Use the atomic sale-cost settlement service.")

    def delete(self):
        raise ValidationError("Sale-cost payment evidence cannot be deleted.")

    def _raw_delete(self, using):
        raise ValidationError("Sale-cost payment evidence cannot be deleted.")


class SaleCostPayment(TimestampedModel):
    """One immutable funding split of an actual sale-specific cost payment.

    Not an expenditure or additional selling expense. Submission groups retain
    their original dated evidence and permanent financial command receipt.
    Reversal/publication/owner-cash policy must pass before exposing this model.
    """
    selling_cost = models.ForeignKey("poultry.SaleSellingCost", on_delete=models.PROTECT,
                                     related_name="payments")
    funding_source = models.ForeignKey(FundingSource, on_delete=models.PROTECT,
                                       related_name="sale_cost_payments")
    payable_journal = models.ForeignKey(JournalEntry, on_delete=models.PROTECT,
                                       related_name="sale_cost_settlements")
    source_version = models.CharField(max_length=64)
    submission_id = models.UUIDField(db_index=True)
    split_index = models.PositiveSmallIntegerField()
    amount = models.DecimalField(max_digits=14, decimal_places=2,
                                 validators=[MinValueValidator(Decimal("0.01"))])
    payment_date = models.DateField(db_index=True)
    payment_method = models.CharField(max_length=20, choices=[("cash", "Cash"),
        ("mobile_money", "Mobile Money"), ("bank_transfer", "Bank Transfer")])
    classification = models.CharField(max_length=30, choices=FundingClassification.choices)
    payee = models.CharField(max_length=200)
    external_reference = models.CharField(max_length=120, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="created_sale_cost_payments")
    objects = SaleCostPaymentQuerySet.as_manager()

    class Meta:
        ordering = ["payment_date", "created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["submission_id", "split_index"], name="sale_cost_payment_split_unique"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="sale_cost_payment_positive"),
            models.CheckConstraint(condition=Q(split_index__lt=50), name="sale_cost_payment_bounded_split"),
        ]

    def save(self, *args, **kwargs):
        posting = kwargs.pop("_financial_posting", False)
        if (not posting or not self._state.adding or kwargs.get("force_update")
                or kwargs.get("update_fields") is not None):
            raise ValidationError("Use the atomic append-only sale-cost settlement service.")
        self.full_clean()
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def save_base(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("raw") or kwargs.get("force_update"):
            raise ValidationError("Sale-cost payment evidence is immutable.")
        return super().save_base(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Sale-cost payment evidence cannot be deleted.")


class FinancialReceiptQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Financial deduplication receipts are immutable.")

    def bulk_update(self, *args, **kwargs):
        raise ValidationError("Financial deduplication receipts are immutable.")

    def bulk_create(self, *args, **kwargs):
        raise ValidationError("Use an explicit financial submission boundary.")

    def delete(self):
        raise ValidationError("Financial deduplication receipts cannot be deleted.")

    def _raw_delete(self, using):
        raise ValidationError("Financial deduplication receipts cannot be deleted.")


class FinancialCommandReceipt(TimestampedModel):
    """Permanent accepted-effect deduplication; independent of sync retention.

    Not a replicated entity or a public generic command API. Only explicit
    financial service boundaries may create/complete these rows atomically.
    """
    submission_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    command = models.CharField(max_length=40)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                              related_name="financial_command_receipts")
    request_hash = models.CharField(max_length=64)
    result = models.JSONField(default=dict)
    completed_at = models.DateTimeField(null=True, blank=True)
    objects = FinancialReceiptQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields") is not None:
            raise ValidationError("Accepted financial receipts and their identity are immutable.")
        if self.completed_at is None or not self.result:
            raise ValidationError("Only completed atomic financial effects may create a receipt.")
        # A newly constructed model with an existing UUID must never use
        # Django's update fallback (including an explicit force_update).
        kwargs["force_insert"] = True
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Financial deduplication receipts cannot be deleted.")

    def save_base(self, raw=False, force_insert=False, force_update=False, using=None, update_fields=None):
        # Fixture/raw import and a direct save_base must not overwrite retained
        # command results or adopt an incomplete definition as accepted history.
        if not self._state.adding or raw or force_update or update_fields is not None:
            raise ValidationError("Accepted financial receipts and their identity are immutable.")
        if self.completed_at is None or not self.result:
            raise ValidationError("Only completed atomic financial effects may create a receipt.")
        return super().save_base(raw=False, force_insert=True, force_update=False,
            using=using, update_fields=None)


class FundingReversalQuerySet(FinancialReceiptQuerySet):
    def _raw_delete(self, using):
        raise ValidationError("Funding reversal evidence cannot be deleted.")


class FundingReceiptReversal(TimestampedModel):
    """One dated full reversal; the original receipt remains unchanged forever."""
    receipt = models.OneToOneField(FundingReceipt, on_delete=models.PROTECT, related_name="financial_reversal")
    funding_source = models.ForeignKey(FundingSource, on_delete=models.PROTECT, related_name="funding_reversals")
    original_journal = models.OneToOneField(JournalEntry, on_delete=models.PROTECT, related_name="funding_reversal_source")
    reversal_journal = models.OneToOneField(JournalEntry, on_delete=models.PROTECT, related_name="funding_reversal_effect")
    submission_id = models.UUIDField(unique=True)
    source_version = models.CharField(max_length=64)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    reversal_date = models.DateField(db_index=True)
    reason = models.CharField(max_length=2000)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_funding_reversals")
    objects = FundingReversalQuerySet.as_manager()

    class Meta:
        ordering = ["reversal_date", "pk"]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="funding_reversal_positive")]

    def save(self, *args, **kwargs):
        from .services.funding_receipt_guards import linked_funding_reversal_allowed
        if (not linked_funding_reversal_allowed(self.original_journal_id) or not self._state.adding
                or kwargs.get("force_update") or kwargs.get("update_fields") is not None):
            raise ValidationError("Use the atomic append-only funding reversal service.")
        self.full_clean()
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def save_base(self, *args, **kwargs):
        from .services.funding_receipt_guards import linked_funding_reversal_allowed
        if (not linked_funding_reversal_allowed(self.original_journal_id) or not self._state.adding
                or kwargs.get("raw") or kwargs.get("force_update")):
            raise ValidationError("Funding reversal evidence is immutable.")
        return super().save_base(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Funding reversal evidence cannot be deleted.")


class SaleCostPaymentReversal(TimestampedModel):
    """One immutable full refunded split; all original group splits commit together."""
    payment = models.OneToOneField(SaleCostPayment, on_delete=models.PROTECT, related_name="refund")
    funding_source = models.ForeignKey(FundingSource, on_delete=models.PROTECT, related_name="sale_cost_refunds")
    original_journal = models.OneToOneField(JournalEntry, on_delete=models.PROTECT, related_name="sale_cost_refund_source")
    reversal_journal = models.OneToOneField(JournalEntry, on_delete=models.PROTECT, related_name="sale_cost_refund_effect")
    submission_id = models.UUIDField(db_index=True)
    split_index = models.PositiveSmallIntegerField()
    source_version = models.CharField(max_length=64)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    refund_date = models.DateField(db_index=True)
    refund_method = models.CharField(max_length=20, choices=[("cash", "Cash"),
        ("mobile_money", "Mobile Money"), ("bank_transfer", "Bank Transfer")])
    external_reference = models.CharField(max_length=120)
    reason = models.CharField(max_length=2000)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_sale_cost_refunds")
    objects = FundingReversalQuerySet.as_manager()

    class Meta:
        ordering = ["refund_date", "split_index", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["submission_id", "split_index"], name="sale_cost_refund_split_unique"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="sale_cost_refund_positive"),
            models.CheckConstraint(condition=Q(split_index__lt=50), name="sale_cost_refund_bounded_split"),
        ]

    def save(self, *args, **kwargs):
        from .services.sale_cost_reversal_guards import sale_cost_reversal_allowed
        if (not sale_cost_reversal_allowed(self.original_journal_id) or not self._state.adding
                or kwargs.get("force_update") or kwargs.get("update_fields") is not None):
            raise ValidationError("Use the atomic append-only sale-cost refund service.")
        self.full_clean()
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def save_base(self, *args, **kwargs):
        from .services.sale_cost_reversal_guards import sale_cost_reversal_allowed
        if (not sale_cost_reversal_allowed(self.original_journal_id) or not self._state.adding
                or kwargs.get("raw") or kwargs.get("force_update")):
            raise ValidationError("Sale-cost refund evidence is immutable.")
        return super().save_base(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Sale-cost refund evidence cannot be deleted.")
