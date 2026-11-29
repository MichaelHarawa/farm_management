import {
  getAccountingPeriods,
  getEmployees,
  getPayrollEntries,
  getSalaryAdjustments,
} from "@/features/finance/api/finance";
import { getPoultryBatches } from "@/features/poultry/api/batches";
import { PayrollLedgerManager } from "@/features/finance/components/PayrollLedgerManager";
import { SalaryAdjustmentManager } from "@/features/finance/components/SalaryAdjustmentManager";
import {
  AccountingPeriodCreateDialog,
  PeriodActionButtons,
} from "@/features/finance/components/FinanceForms";
import {
  EmptyState,
  FinanceNav,
  FinancePageShell,
  Panel,
} from "@/features/finance/components/FinanceUI";
import { formatDate } from "@/features/finance/utils/formatters";

export default async function FinancePayrollPage() {
  const [periods, entries, batches, employees, salaryAdjustments] = await Promise.all([
    getAccountingPeriods("/finance/payroll"),
    getPayrollEntries("/finance/payroll"),
    getPoultryBatches("/finance/payroll"),
    getEmployees("/finance/payroll"),
    getSalaryAdjustments("/finance/payroll"),
  ]);
  const periodStarts = new Map(periods.map((period) => [period.id, period.period_start]));
  const periodLabels = Object.fromEntries(periods.map((period) => [
    period.id,
    `${formatDate(period.period_start)} to ${formatDate(period.period_end)}`,
  ]));
  const latestEntries = [...entries].sort((left, right) =>
    (periodStarts.get(right.accounting_period) ?? "").localeCompare(
      periodStarts.get(left.accounting_period) ?? "",
    ),
  );

  return (
    <FinancePageShell
      eyebrow="Finance / Payroll"
      title="Payroll payments."
      detail="Generate salary records, record advances, pay the remaining salary from selected cash sources, and allocate the wage cost to batches or administration."
      actions={<FinanceNav />}
    >
      <Panel title="Payroll Actions">
        <AccountingPeriodCreateDialog />
      </Panel>

      <Panel title="Employee Salary Management">
        <SalaryAdjustmentManager
          employees={employees}
          periods={periods}
          adjustments={salaryAdjustments}
        />
      </Panel>

      {periods.length ? (
        <Panel id="period-actions" title="Accounting Periods">
          <div className="grid gap-4">
            {periods.map((period) => (
              <div
                key={period.id}
                className="flex flex-col gap-4 rounded-lg border border-[var(--line)] bg-white/55 p-4 lg:flex-row lg:items-center lg:justify-between"
              >
                <div>
                  <p className="font-extrabold text-[var(--navy)]">
                    {formatDate(period.period_start)} to {formatDate(period.period_end)}
                  </p>
                  <p className="mt-1 text-sm capitalize text-[var(--navy-muted)]">
                    {period.status} period
                  </p>
                </div>
                <PeriodActionButtons period={period} />
              </div>
            ))}
          </div>
        </Panel>
      ) : (
        <Panel id="period-actions" title="Accounting Periods">
          <EmptyState message="No accounting period has been created yet." />
        </Panel>
      )}

      <Panel title="Payroll Entries">
        {entries.length ? (
          <PayrollLedgerManager entries={latestEntries} batches={batches} periodLabels={periodLabels} />
        ) : (
          <EmptyState message="No payroll entries have been generated." />
        )}
      </Panel>
    </FinancePageShell>
  );
}
