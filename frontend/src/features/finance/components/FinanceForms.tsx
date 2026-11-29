"use client";

import { Dialog } from "@/components/ui";
import type { PoultryBatch } from "@/features/poultry/types";
import { clientApiFetch } from "@/lib/client-api";
import { getApiErrorMessage } from "@/lib/errors";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";

import type {
  AccountingPeriod,
  AssetCategory,
  EmployeeProfile,
  PayrollEntry,
  SharedConsumableLot,
} from "../types";
import { formatDate } from "../utils/formatters";

type SubmitState = {
  status: "idle" | "loading" | "error";
  message: string;
};

const initialState: SubmitState = {
  status: "idle",
  message: "",
};

type FormSuccessProps = {
  onSuccess?: () => void;
};

const STANDARD_WORKING_DAYS_PER_WEEK = 6;

const DEPARTMENT_OPTIONS = [
  ["production", "Production"],
  ["administration", "Administration"],
  ["sales_distribution", "Sales And Distribution"],
  ["finance", "Finance"],
  ["management", "Management"],
  ["other", "Other"],
] as const;

const ROLE_JOB_OPTIONS = [
  ["general_worker", "General Worker", "general_worker"],
  ["farm_supervisor", "Farm Supervisor", "farm_supervisor"],
  ["farm_manager", "Farm Manager", "farm_manager"],
  ["director", "Director", "director"],
  ["stake_holder", "Stake Holder", "stake_holder"],
  ["admin", "Admin", "admin"],
  ["other", "Other", ""],
] as const;

async function postJson(path: string, payload: unknown) {
  const response = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const details: unknown = await response.json().catch(() => null);
    throw new Error(financeRequestError(details));
  }

  return response;
}

function financeRequestError(details: unknown): string {
  if (!details || typeof details !== "object") return "Request failed.";
  const fields = details as Record<string, unknown>;
  for (const preferredField of ["detail", "message"]) {
    const value = fields[preferredField];
    if (typeof value === "string") return value;
  }
  const firstError = Object.entries(fields)[0];
  if (!firstError) return "Request failed.";
  const [field, rawValue] = firstError;
  const value = Array.isArray(rawValue) ? rawValue[0] : rawValue;
  return `${field.replace(/_/g, " ")}: ${String(value)}`;
}

function FinanceFormDialog({
  triggerLabel,
  eyebrow,
  title,
  size = "xl",
  children,
}: {
  triggerLabel: string;
  eyebrow: string;
  title: string;
  size?: "md" | "lg" | "xl";
  children: (close: () => void) => ReactNode;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const close = () => setIsOpen(false);

  return (
    <>
      <button
        type="button"
        onClick={() => setIsOpen(true)}
        className="finance-button"
      >
        {triggerLabel}
      </button>
      <Dialog
        open={isOpen}
        onClose={close}
        eyebrow={eyebrow}
        title={title}
        size={size}
      >
        {children(close)}
      </Dialog>
    </>
  );
}

type EmployeeCreateFormProps = FormSuccessProps & {
  existingUser?: {
    id: string;
    full_name: string;
    username: string;
    job_title: string;
    department: string;
  };
};

export function EmployeeCreateForm({ existingUser, onSuccess }: EmployeeCreateFormProps = {}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);
  const [departmentChoice, setDepartmentChoice] = useState("production");
  const [roleChoice, setRoleChoice] = useState("general_worker");
  const [hoursPerDay, setHoursPerDay] = useState("8.00");
  const weeklyHours =
    (Number(hoursPerDay) || 0) * STANDARD_WORKING_DAYS_PER_WEEK;

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    const selectedRole = ROLE_JOB_OPTIONS.find(([value]) => value === roleChoice);
    const manualRole = String(formData.get("role_other") ?? "").trim();
    const roleSlug = selectedRole?.[2] ?? "";
    const jobTitle = roleChoice === "other" ? manualRole : selectedRole?.[1] ?? "";
    const department =
      departmentChoice === "other"
        ? String(formData.get("department_other") ?? "").trim()
        : DEPARTMENT_OPTIONS.find(([value]) => value === departmentChoice)?.[1] ?? "";
    const newAccount = {
      username: formData.get("username"),
      email: formData.get("email"),
      first_name: formData.get("first_name"),
      last_name: formData.get("last_name"),
      password: formData.get("password"),
      role_slugs: roleSlug ? [roleSlug] : [],
    };
    const payload = {
      ...(existingUser ? { user_id: existingUser.id } : newAccount),
      employee_number: formData.get("employee_number"),
      employment_type: formData.get("employment_type"),
      job_title: existingUser ? formData.get("job_title") : jobTitle,
      department: existingUser ? formData.get("department") : department,
      employment_start_date: formData.get("employment_start_date"),
      base_monthly_salary: formData.get("base_monthly_salary"),
      standard_working_hours_per_day: hoursPerDay,
      standard_working_days_per_week: STANDARD_WORKING_DAYS_PER_WEEK.toFixed(2),
      production_percentage: formData.get("production_percentage"),
      administration_percentage: formData.get("administration_percentage"),
      selling_percentage: formData.get("selling_percentage"),
      is_active: true,
    };

    try {
      await postJson("/api/finance/employees", payload);
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void onSubmit(new FormData(event.currentTarget));
      }}
      className="grid gap-4 md:grid-cols-2"
    >
      {existingUser ? (
        <p className="text-sm text-[var(--navy-muted)] md:col-span-2">
          Employee profile for <strong>{existingUser.full_name || existingUser.username}</strong>
          {" "}({existingUser.username})
        </p>
      ) : (
        <>
          <TextInput label="Username" name="username" required />
          <TextInput label="Email" name="email" type="email" required />
          <TextInput label="First name" name="first_name" />
          <TextInput label="Last name" name="last_name" />
          <TextInput label="Temporary password" name="password" type="password" required />
        </>
      )}
      <TextInput label="Employee number" name="employee_number" required />
      {existingUser ? (
        <>
          <TextInput label="Job title" name="job_title" defaultValue={existingUser.job_title} required />
          <TextInput label="Department" name="department" defaultValue={existingUser.department} />
        </>
      ) : (
        <>
          <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
            System role/job title
            <select
              name="role_choice"
              className="form-input"
              value={roleChoice}
              onChange={(event) => setRoleChoice(event.target.value)}
            >
              {ROLE_JOB_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {roleChoice === "other" ? (
            <TextInput label="Other system role/job title" name="role_other" required />
          ) : null}
          <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
            Department
            <select
              name="department_choice"
              className="form-input"
              value={departmentChoice}
              onChange={(event) => setDepartmentChoice(event.target.value)}
            >
              {DEPARTMENT_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {departmentChoice === "other" ? (
            <TextInput label="Other department" name="department_other" required />
          ) : null}
        </>
      )}
      <SelectInput
        label="Employment type"
        name="employment_type"
        options={[
          ["permanent", "Permanent"],
          ["contract", "Contract"],
          ["temporary", "Temporary"],
        ]}
      />
      <TextInput label="Start date" name="employment_start_date" type="date" required />
      <TextInput
        label="Monthly salary"
        name="base_monthly_salary"
        type="number"
        step="0.01"
        required
      />
      <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
        Hours per day
        <input
          className="form-input"
          name="standard_working_hours_per_day"
          type="number"
          step="0.01"
          value={hoursPerDay}
          onChange={(event) => setHoursPerDay(event.target.value)}
        />
      </label>
      <div className="rounded-lg border border-[var(--line)] bg-white/50 px-4 py-3">
        <p className="text-label text-[var(--navy-muted)]">Weekly hours</p>
        <p className="mt-2 text-lg font-extrabold text-[var(--navy)]">
          {weeklyHours.toFixed(2)}
        </p>
      </div>
      <TextInput
        label="Production %"
        name="production_percentage"
        type="number"
        step="0.01"
        defaultValue="70.00"
      />
      <TextInput
        label="Administration %"
        name="administration_percentage"
        type="number"
        step="0.01"
        defaultValue="20.00"
      />
      <TextInput
        label="Selling %"
        name="selling_percentage"
        type="number"
        step="0.01"
        defaultValue="10.00"
      />
      <FormFooter state={state} label={existingUser ? "Create payroll profile" : "Create employee"} />
    </form>
  );
}

export function EmployeeCreateDialog() {
  return (
    <FinanceFormDialog
      triggerLabel="Create Employee"
      eyebrow="Workforce"
      title="Create employee"
    >
      {(close) => <EmployeeCreateForm onSuccess={close} />}
    </FinanceFormDialog>
  );
}

type PayrollEmployee = Pick<EmployeeProfile, "id" | "display_name" | "employee_number">;

export function PeriodActionButtons({ period }: { period: AccountingPeriod }) {
  const router = useRouter();
  const [state, setState] = useState(initialState);
  const [payrollEmployees, setPayrollEmployees] = useState<PayrollEmployee[] | null>(null);
  const [payrollMessage, setPayrollMessage] = useState("");
  const [reopenIsOpen, setReopenIsOpen] = useState(false);
  const [reopeningReason, setReopeningReason] = useState("");

  async function reviewPayroll() {
    setState({ status: "loading", message: "" });
    setPayrollMessage("");
    try {
      const employees = await clientApiFetch<PayrollEmployee[]>(
        `/api/finance/accounting-periods/${period.id}/payroll-employees`,
      );
      setPayrollEmployees(employees);
      setState(initialState);
    } catch (error) {
      setState({ status: "error", message: getApiErrorMessage(error) });
    }
  }

  async function runAction(
    action: "generate-payroll" | "recalculate" | "close" | "reopen",
    payload: Record<string, unknown> = {}
  ) {
    if (action === "close" && !confirm("Close this accounting period?")) {
      return;
    }

    setState({ status: "loading", message: "" });
    try {
      const response = await postJson(`/api/finance/accounting-periods/${period.id}/${action}`, payload);
      if (action === "generate-payroll") {
        const entries: PayrollEntry[] = await response.json();
        setPayrollMessage(entries.length
          ? `Payroll is ready for ${entries.length} ${entries.length === 1 ? "employee" : "employees"}.`
          : "No employees qualified for payroll in this period.");
        setPayrollEmployees(null);
      }
      setState(initialState);
      if (action === "reopen") {
        setReopenIsOpen(false);
        setReopeningReason("");
      }
      router.refresh();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        {period.status === "open" ? (
          <>
            <button
              type="button"
              onClick={reviewPayroll}
              disabled={state.status === "loading"}
              className="finance-button disabled:cursor-wait disabled:opacity-60"
            >
              Generate Payroll
            </button>
            <button
              type="button"
              onClick={() => runAction("recalculate")}
              disabled={state.status === "loading"}
              className="finance-button disabled:cursor-wait disabled:opacity-60"
            >
              Recalculate
            </button>
            <button
              type="button"
              onClick={() => runAction("close")}
              disabled={state.status === "loading"}
              className="finance-button disabled:cursor-wait disabled:opacity-60"
            >
              Close Period
            </button>
          </>
        ) : (
          <button
            type="button"
            onClick={() => {
              setState(initialState);
              setReopenIsOpen(true);
            }}
            className="finance-button"
          >
            Reopen Period
          </button>
        )}
        {state.status === "error" && payrollEmployees === null && !reopenIsOpen ? (
          <span role="alert" className="text-sm font-semibold text-[var(--danger)]">
            {state.message}
          </span>
        ) : null}
        {payrollMessage ? <p role="status" className="text-sm">{payrollMessage}</p> : null}
      </div>

      <Dialog
        open={payrollEmployees !== null}
        onClose={() => {
          if (state.status === "loading") return;
          setPayrollEmployees(null);
          setState(initialState);
        }}
        title="Review payroll employees"
        size="md"
      >
        <div className="grid gap-4">
          <p className="text-sm text-[var(--navy-muted)]">
            {formatDate(period.period_start)} to {formatDate(period.period_end)}
          </p>
          {payrollEmployees?.length ? (
            <ul className="max-h-60 overflow-y-auto rounded-lg border border-[var(--line)]">
              {payrollEmployees.map((employee) => (
                <li key={employee.id} className="flex flex-wrap justify-between gap-2 border-b border-[var(--line)] px-4 py-3 text-sm last:border-b-0">
                  <span className="font-bold">{employee.display_name}</span>
                  <span className="text-[var(--navy-muted)]">{employee.employee_number}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm">No employees qualify for this period.</p>
          )}
          <p className="text-sm text-[var(--navy-muted)]">
            Payroll includes active permanent employees whose employment dates overlap this period. Check the{" "}
            <Link href="/finance/employees" className="font-bold underline">employee register</Link>
            {" "}for missing employees.
          </p>
          {state.status === "error" ? (
            <p role="alert" className="text-sm font-semibold text-[var(--danger)]">{state.message}</p>
          ) : null}
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => runAction("generate-payroll")}
              disabled={state.status === "loading" || !payrollEmployees?.length}
              className="finance-button disabled:opacity-60"
            >
              {state.status === "loading" ? "Generating..." : "Generate Payroll"}
            </button>
          </div>
        </div>
      </Dialog>

      <Dialog
        open={reopenIsOpen}
        onClose={() => setReopenIsOpen(false)}
        eyebrow="Controlled correction"
        title="Reopen accounting period"
        size="md"
      >
        <div className="grid gap-5">
          <p className="text-sm leading-6 text-[var(--navy-soft)]">
            Reopening unlocks allocations and invalidates affected final batch snapshots.
            Make the correction, recalculate, and close the period again.
          </p>
          <label className="grid gap-2">
            <span className="text-label text-[var(--navy-muted)]">
              Reason for reopening
            </span>
            <textarea
              value={reopeningReason}
              onChange={(event) => setReopeningReason(event.target.value)}
              rows={4}
              placeholder="Example: Correct shared utility allocation entered against the wrong period."
              className="rounded-lg border border-[var(--line)] bg-white px-4 py-3 text-sm text-[var(--navy)] outline-none transition focus:border-[var(--gold)] focus:ring-2 focus:ring-[var(--gold)]/20"
            />
          </label>
          {state.status === "error" ? (
            <p role="alert" className="text-sm font-semibold text-[var(--danger)]">
              {state.message}
            </p>
          ) : null}
          <div className="flex flex-col-reverse gap-3 border-t border-[var(--line)] pt-5 sm:flex-row sm:justify-end">
            <button
              type="button"
              onClick={() => setReopenIsOpen(false)}
              className="rounded-lg px-4 py-3 text-sm font-extrabold text-[var(--navy-muted)] transition hover:bg-[var(--page-cream)]"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => runAction("reopen", { reason: reopeningReason.trim() })}
              disabled={state.status === "loading" || !reopeningReason.trim()}
              className="finance-button disabled:cursor-wait disabled:opacity-60"
            >
              {state.status === "loading" ? "Reopening..." : "Reopen Period"}
            </button>
          </div>
        </div>
      </Dialog>
    </>
  );
}

export function AccountingPeriodCreateForm({ onSuccess }: FormSuccessProps = {}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    try {
      await postJson("/api/finance/accounting-periods", {
        period_start: formData.get("period_start"),
        period_end: formData.get("period_end"),
        notes: formData.get("notes") || "",
      });
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form action={onSubmit} className="grid gap-4 md:grid-cols-[1fr_1fr_1.2fr_auto] md:items-start">
      <TextInput
        label="Period start"
        name="period_start"
        type="date"
        placeholder="2026-07-01"
        hint="Example: 2026-07-01"
        required
      />
      <TextInput
        label="Period end"
        name="period_end"
        type="date"
        placeholder="2026-07-31"
        hint="Example: 2026-07-31"
        required
      />
      <TextInput
        label="Notes"
        name="notes"
        placeholder="Example: July 2026 payroll and operating period"
      />
      <div className="md:pt-[1.72rem]">
        <button
          type="submit"
          disabled={state.status === "loading"}
          className="finance-button w-full disabled:cursor-wait disabled:opacity-60"
        >
          {state.status === "loading" ? "Saving..." : "Create Period"}
        </button>
      </div>
      {state.status === "error" ? (
        <p className="text-sm font-semibold text-[var(--danger)] md:col-span-4">
          {state.message}
        </p>
      ) : null}
    </form>
  );
}

export function LabourPaymentForm({
  periods,
  batches,
  onSuccess,
}: {
  periods: AccountingPeriod[];
  batches: PoultryBatch[];
  onSuccess?: () => void;
}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);
  const [costScope, setCostScope] = useState("shared_production");

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    const batchValue = formData.get("batch");
    try {
      await postJson("/api/finance/ad-hoc-labour", {
        worker_name: formData.get("worker_name"),
        task_description: formData.get("task_description"),
        work_date: formData.get("work_date"),
        hours_worked: formData.get("hours_worked") || "0.00",
        payment_amount: formData.get("payment_amount"),
        cost_scope: costScope,
        batch: batchValue ? Number(batchValue) : null,
        accounting_period: Number(formData.get("accounting_period")),
      });
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form action={onSubmit} className="grid gap-4 md:grid-cols-2">
      <TextInput label="Worker name" name="worker_name" required />
      <TextInput label="Task" name="task_description" required />
      <TextInput label="Work date" name="work_date" type="date" required />
      <TextInput label="Hours" name="hours_worked" type="number" step="0.01" />
      <TextInput label="Payment amount" name="payment_amount" type="number" step="0.01" required />
      <SelectInput
        label="Cost scope"
        name="cost_scope"
        value={costScope}
        onValueChange={setCostScope}
        options={[
          ["shared_production", "Shared Production"],
          ["batch_direct", "Batch Direct"],
          ["farm_administration", "Farm Administration"],
          ["selling_and_distribution", "Selling And Distribution"],
        ]}
      />
      {costScope === "batch_direct" ? (
        <BatchSelect batches={batches} required />
      ) : costScope === "selling_and_distribution" ? (
        <BatchSelect batches={batches} allowShared />
      ) : null}
      <PeriodSelect periods={periods} />
      <FormFooter state={state} label="Save labour draft" />
    </form>
  );
}

export function ExpenseForm({
  periods,
  batches,
  onSuccess,
}: {
  periods: AccountingPeriod[];
  batches: PoultryBatch[];
  onSuccess?: () => void;
}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);
  const [scope, setScope] = useState("shared_production");

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    const batchValue = formData.get("batch");
    try {
      await postJson("/api/finance/expenses", {
        description: formData.get("description"),
        category: formData.get("category"),
        expense_date: formData.get("expense_date"),
        accounting_period: Number(formData.get("accounting_period")),
        amount: formData.get("amount"),
        scope,
        directly_assigned_batch: batchValue ? Number(batchValue) : null,
        payment_status: formData.get("payment_status"),
        allocation_method: batchValue ? "direct" : "none",
      });
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form action={onSubmit} className="grid gap-4 md:grid-cols-2">
      <TextInput label="Description" name="description" required />
      <TextInput label="Category" name="category" required />
      <TextInput label="Expense date" name="expense_date" type="date" required />
      <TextInput label="Amount" name="amount" type="number" step="0.01" required />
      <SelectInput
        label="Scope"
        name="scope"
        value={scope}
        onValueChange={setScope}
        options={[
          ["shared_production", "Shared Production"],
          ["admin_overhead", "Admin Overhead"],
          ["selling_expense", "Selling Expense"],
          ["finance_cost", "Finance Cost"],
          ["capital_expenditure", "Capital Expenditure"],
          ["tax", "Tax"],
          ["other", "Other"],
        ]}
      />
      {scope === "shared_production" || scope === "selling_expense" ? (
        <BatchSelect batches={batches} allowShared />
      ) : null}
      <PeriodSelect periods={periods} />
      <SelectInput
        label="Payment status"
        name="payment_status"
        options={[
          ["unpaid", "Unpaid"],
          ["paid", "Paid"],
          ["partial", "Partial"],
          ["pending", "Pending"],
        ]}
      />
      <FormFooter state={state} label="Record expense" />
    </form>
  );
}

export function ConsumableLotForm({ onSuccess }: FormSuccessProps = {}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    try {
      await postJson("/api/finance/consumable-lots", {
        item: formData.get("item"),
        category: formData.get("category"),
        purchase_date: formData.get("purchase_date"),
        supplier: formData.get("supplier") || "",
        invoice_reference: formData.get("invoice_reference") || "",
        quantity_purchased: formData.get("quantity_purchased"),
        unit_of_measurement: formData.get("unit_of_measurement"),
        total_purchase_cost: formData.get("total_purchase_cost"),
        expiry_date: formData.get("expiry_date") || null,
        storage_location: formData.get("storage_location") || "",
        payment_status: formData.get("payment_status"),
        payment_date: formData.get("payment_date") || null,
        usd_exchange_rate: formData.get("usd_exchange_rate") || null,
        notes: formData.get("notes") || "",
      });
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form action={onSubmit} className="grid gap-4 md:grid-cols-2">
      <TextInput label="Item" name="item" required />
      <TextInput label="Category" name="category" required />
      <TextInput label="Purchase date" name="purchase_date" type="date" required />
      <TextInput label="Supplier" name="supplier" />
      <TextInput label="Invoice reference" name="invoice_reference" />
      <TextInput label="Quantity purchased" name="quantity_purchased" type="number" step="0.0001" required />
      <TextInput label="Unit" name="unit_of_measurement" placeholder="kg, litres, packets" required />
      <TextInput label="Total purchase cost" name="total_purchase_cost" type="number" step="0.01" required />
      <TextInput label="Expiry date" name="expiry_date" type="date" />
      <TextInput label="Storage location" name="storage_location" />
      <SelectInput
        label="Payment status"
        name="payment_status"
        options={[
          ["unpaid", "Unpaid"],
          ["paid", "Paid"],
          ["partial", "Partial"],
          ["pending", "Pending"],
        ]}
      />
      <TextInput label="Payment date" name="payment_date" type="date" />
      <TextInput label="MWK per USD" name="usd_exchange_rate" type="number" step="0.000001" />
      <TextInput label="Notes" name="notes" />
      <FormFooter state={state} label="Record lot" />
    </form>
  );
}

export function ConsumableUsageForm({
  periods,
  lots,
  batches,
  onSuccess,
}: {
  periods: AccountingPeriod[];
  lots: SharedConsumableLot[];
  batches: PoultryBatch[];
  onSuccess?: () => void;
}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);
  const [usageScope, setUsageScope] = useState("batch_direct");

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    const batchValue = formData.get("batch");
    try {
      await postJson("/api/finance/consumable-usages", {
        consumable_lot: Number(formData.get("consumable_lot")),
        usage_date: formData.get("usage_date"),
        accounting_period: Number(formData.get("accounting_period")),
        quantity_used: formData.get("quantity_used"),
        usage_scope: usageScope,
        batch: batchValue ? Number(batchValue) : null,
        allocation_driver:
          usageScope === "batch_direct"
            ? "direct"
            : usageScope === "selling_and_distribution" && batchValue
              ? "direct"
            : usageScope === "shared_production"
              ? formData.get("allocation_driver")
              : "none",
        task_or_purpose: formData.get("task_or_purpose"),
        poultry_house: formData.get("poultry_house") || "",
        notes: formData.get("notes") || "",
      });
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form action={onSubmit} className="grid gap-4 md:grid-cols-2">
      <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
        Consumable lot
        <select name="consumable_lot" className="form-input" required>
          {lots.map((lot) => (
            <option key={lot.id} value={lot.id}>
              {lot.item} ({lot.quantity_available} {lot.unit_of_measurement} available)
            </option>
          ))}
        </select>
      </label>
      <TextInput label="Usage date" name="usage_date" type="date" required />
      <TextInput label="Quantity used" name="quantity_used" type="number" step="0.0001" required />
      <PeriodSelect periods={periods} />
      <SelectInput
        label="Usage scope"
        name="usage_scope"
        value={usageScope}
        onValueChange={setUsageScope}
        options={[
          ["batch_direct", "Batch Direct"],
          ["shared_production", "Shared Production"],
          ["administration", "Administration"],
          ["selling_and_distribution", "Selling And Distribution"],
        ]}
      />
      {usageScope === "batch_direct" ? (
        <BatchSelect batches={batches} required />
      ) : usageScope === "selling_and_distribution" ? (
        <BatchSelect batches={batches} allowShared />
      ) : null}
      {usageScope === "shared_production" ? (
        <SelectInput
          label="Allocation driver"
          name="allocation_driver"
          options={[
            ["bird_days", "Bird-Days"],
            ["equal_share", "Equal Share"],
            ["house_occupancy_days", "House Occupancy Days"],
            ["manual_with_reason", "Manual With Reason"],
          ]}
        />
      ) : null}
      <TextInput label="Task or purpose" name="task_or_purpose" required />
      <TextInput label="House or location" name="poultry_house" />
      <TextInput label="Notes" name="notes" />
      <FormFooter state={state} label="Record usage" />
    </form>
  );
}

export function AssetCategoryForm({ onSuccess }: FormSuccessProps = {}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    try {
      await postJson("/api/finance/asset-categories", {
        name: formData.get("name"),
        code: formData.get("code"),
        default_useful_life_months: Number(formData.get("default_useful_life_months")),
        default_residual_value_percentage:
          formData.get("default_residual_value_percentage") || "0.00",
        default_depreciation_method: formData.get("default_depreciation_method"),
        default_production_scope: formData.get("default_production_scope"),
        default_allocation_driver: formData.get("default_allocation_driver"),
        capitalization_threshold: formData.get("capitalization_threshold") || "0.00",
        requires_serial_number: formData.get("requires_serial_number") === "on",
        is_active: true,
      });
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form action={onSubmit} className="grid gap-4 md:grid-cols-2">
      <TextInput label="Category name" name="name" required />
      <SelectInput
        label="Category code"
        name="code"
        options={[
          ["poultry_house", "Poultry House"],
          ["feeding_equipment", "Feeding Equipment"],
          ["watering_equipment", "Watering Equipment"],
          ["brooding_equipment", "Brooding Equipment"],
          ["vehicle", "Vehicle"],
          ["office_equipment", "Office Equipment"],
          ["other", "Other"],
        ]}
      />
      <TextInput label="Useful life months" name="default_useful_life_months" type="number" defaultValue="60" required />
      <TextInput label="Residual value %" name="default_residual_value_percentage" type="number" step="0.01" defaultValue="0.00" />
      <SelectInput
        label="Depreciation method"
        name="default_depreciation_method"
        options={[
          ["straight_line", "Straight Line"],
          ["units_of_production", "Units Of Production"],
        ]}
      />
      <SelectInput
        label="Production scope"
        name="default_production_scope"
        options={[
          ["poultry_production", "Poultry Production"],
          ["farm_administration", "Farm Administration"],
          ["selling_and_distribution", "Selling And Distribution"],
          ["mixed_use", "Mixed Use"],
        ]}
      />
      <SelectInput
        label="Default allocation driver"
        name="default_allocation_driver"
        options={[
          ["bird_days", "Bird-Days"],
          ["equal_share", "Equal Share"],
          ["house_occupancy_days", "House Occupancy Days"],
        ]}
      />
      <TextInput label="Capitalization threshold" name="capitalization_threshold" type="number" step="0.01" defaultValue="0.00" />
      <label className="flex items-center gap-3 text-sm font-bold text-[var(--navy)]">
        <input type="checkbox" name="requires_serial_number" />
        Requires serial number
      </label>
      <FormFooter state={state} label="Create category" />
    </form>
  );
}

export function AssetForm({
  categories,
  onSuccess,
}: {
  categories: AssetCategory[];
  onSuccess?: () => void;
}) {
  const router = useRouter();
  const [state, setState] = useState(initialState);

  async function onSubmit(formData: FormData) {
    setState({ status: "loading", message: "" });
    try {
      const category = categories.find(
        (item) => item.id === Number(formData.get("asset_category"))
      );
      await postJson("/api/finance/assets", {
        name: formData.get("name"),
        asset_category: Number(formData.get("asset_category")),
        category_other: formData.get("category_other") || "",
        purchase_date: formData.get("purchase_date"),
        available_for_use_date: formData.get("available_for_use_date") || null,
        purchase_price: formData.get("purchase_price"),
        delivery_cost: formData.get("delivery_cost") || "0.00",
        installation_cost: formData.get("installation_cost") || "0.00",
        non_refundable_tax_cost: formData.get("non_refundable_tax_cost") || "0.00",
        other_capitalized_cost: formData.get("other_capitalized_cost") || "0.00",
        residual_value: formData.get("residual_value") || "0.00",
        useful_life_months:
          Number(formData.get("useful_life_months")) ||
          category?.default_useful_life_months ||
          60,
        depreciation_method: formData.get("depreciation_method"),
        depreciation_unit: formData.get("depreciation_unit") || "",
        estimated_total_lifetime_units:
          formData.get("estimated_total_lifetime_units") || null,
        production_scope: formData.get("production_scope"),
        production_percentage: formData.get("production_percentage") || "100.00",
        administration_percentage: formData.get("administration_percentage") || "0.00",
        selling_percentage: formData.get("selling_percentage") || "0.00",
        default_allocation_driver: formData.get("default_allocation_driver"),
        fallback_allocation_driver: "equal_share",
        status: formData.get("status"),
        supplier: formData.get("supplier") || "",
        location: formData.get("location") || "",
        custodian: formData.get("custodian") || "",
        usd_exchange_rate: formData.get("usd_exchange_rate") || null,
      });
      setState(initialState);
      router.refresh();
      onSuccess?.();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <form action={onSubmit} className="grid gap-4 md:grid-cols-2">
      <TextInput label="Asset name" name="name" required />
      <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
        Asset category
        <select name="asset_category" className="form-input" required>
          {categories.map((category) => (
            <option key={category.id} value={category.id}>
              {category.name}
            </option>
          ))}
        </select>
      </label>
      <TextInput label="Other category" name="category_other" />
      <TextInput label="Purchase date" name="purchase_date" type="date" required />
      <TextInput label="Available for use" name="available_for_use_date" type="date" />
      <TextInput label="Purchase price" name="purchase_price" type="number" step="0.01" required />
      <TextInput label="Delivery cost" name="delivery_cost" type="number" step="0.01" />
      <TextInput label="Installation cost" name="installation_cost" type="number" step="0.01" />
      <TextInput label="Non-refundable tax" name="non_refundable_tax_cost" type="number" step="0.01" />
      <TextInput label="Other capitalized cost" name="other_capitalized_cost" type="number" step="0.01" />
      <TextInput label="Residual value" name="residual_value" type="number" step="0.01" />
      <TextInput label="Useful life months" name="useful_life_months" type="number" defaultValue="60" />
      <SelectInput
        label="Depreciation method"
        name="depreciation_method"
        options={[
          ["straight_line", "Straight Line"],
          ["units_of_production", "Units Of Production"],
        ]}
      />
      <TextInput label="Depreciation unit" name="depreciation_unit" placeholder="hours, km, birds" />
      <TextInput label="Lifetime units" name="estimated_total_lifetime_units" type="number" step="0.0001" />
      <SelectInput
        label="Production scope"
        name="production_scope"
        options={[
          ["poultry_production", "Poultry Production"],
          ["farm_administration", "Farm Administration"],
          ["selling_and_distribution", "Selling And Distribution"],
          ["mixed_use", "Mixed Use"],
        ]}
      />
      <TextInput label="Production %" name="production_percentage" type="number" step="0.01" defaultValue="100.00" />
      <TextInput label="Administration %" name="administration_percentage" type="number" step="0.01" defaultValue="0.00" />
      <TextInput label="Selling %" name="selling_percentage" type="number" step="0.01" defaultValue="0.00" />
      <SelectInput
        label="Allocation driver"
        name="default_allocation_driver"
        options={[
          ["bird_days", "Bird-Days"],
          ["equal_share", "Equal Share"],
          ["house_occupancy_days", "House Occupancy Days"],
        ]}
      />
      <SelectInput
        label="Status"
        name="status"
        options={[
          ["draft", "Draft"],
          ["available_for_use", "Available For Use"],
          ["idle", "Idle"],
          ["under_maintenance", "Under Maintenance"],
        ]}
      />
      <TextInput label="Supplier" name="supplier" />
      <TextInput label="Location" name="location" />
      <TextInput label="Custodian" name="custodian" />
      <TextInput label="MWK per USD" name="usd_exchange_rate" type="number" step="0.000001" />
      <FormFooter state={state} label="Create asset" />
    </form>
  );
}

export function AccountingPeriodCreateDialog() {
  return (
    <FinanceFormDialog
      triggerLabel="Create Accounting Period"
      eyebrow="Payroll"
      title="Create accounting period"
      size="lg"
    >
      {(close) => <AccountingPeriodCreateForm onSuccess={close} />}
    </FinanceFormDialog>
  );
}

export function LabourPaymentDialog({
  periods,
  batches,
}: {
  periods: AccountingPeriod[];
  batches: PoultryBatch[];
}) {
  return (
    <FinanceFormDialog
      triggerLabel="Record Labour"
      eyebrow="Labour"
      title="Record ad-hoc labour"
      size="lg"
    >
      {(close) => (
        <LabourPaymentForm periods={periods} batches={batches} onSuccess={close} />
      )}
    </FinanceFormDialog>
  );
}

export function ExpenseDialog({
  periods,
  batches,
}: {
  periods: AccountingPeriod[];
  batches: PoultryBatch[];
}) {
  return (
    <FinanceFormDialog
      triggerLabel="Record Expense"
      eyebrow="Expenses"
      title="Record shared expense"
      size="lg"
    >
      {(close) => (
        <ExpenseForm periods={periods} batches={batches} onSuccess={close} />
      )}
    </FinanceFormDialog>
  );
}

export function ConsumableLotDialog() {
  return (
    <FinanceFormDialog
      triggerLabel="Record Purchase"
      eyebrow="Consumables"
      title="Record consumable purchase"
    >
      {(close) => <ConsumableLotForm onSuccess={close} />}
    </FinanceFormDialog>
  );
}

export function ConsumableUsageDialog({
  periods,
  lots,
  batches,
}: {
  periods: AccountingPeriod[];
  lots: SharedConsumableLot[];
  batches: PoultryBatch[];
}) {
  return (
    <FinanceFormDialog
      triggerLabel="Record Usage"
      eyebrow="Consumables"
      title="Record consumable usage"
      size="lg"
    >
      {(close) => (
        <ConsumableUsageForm
          periods={periods}
          lots={lots}
          batches={batches}
          onSuccess={close}
        />
      )}
    </FinanceFormDialog>
  );
}

export function AssetCategoryDialog() {
  return (
    <FinanceFormDialog
      triggerLabel="Create Asset Category"
      eyebrow="Assets"
      title="Create asset category"
      size="lg"
    >
      {(close) => <AssetCategoryForm onSuccess={close} />}
    </FinanceFormDialog>
  );
}

export function AssetDialog({ categories }: { categories: AssetCategory[] }) {
  return (
    <FinanceFormDialog
      triggerLabel="Create Asset"
      eyebrow="Assets"
      title="Create asset"
    >
      {(close) => <AssetForm categories={categories} onSuccess={close} />}
    </FinanceFormDialog>
  );
}

export function PeriodDepreciationButtons({ period }: { period: AccountingPeriod }) {
  const router = useRouter();
  const [state, setState] = useState(initialState);

  async function runAction(action: "generate-depreciation" | "allocate-depreciation") {
    setState({ status: "loading", message: "" });
    try {
      await postJson(`/api/finance/accounting-periods/${period.id}/${action}`, {});
      setState(initialState);
      router.refresh();
    } catch (error) {
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "Request failed.",
      });
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" onClick={() => runAction("generate-depreciation")} className="finance-button">
        Generate Depreciation
      </button>
      <button type="button" onClick={() => runAction("allocate-depreciation")} className="finance-button">
        Allocate Depreciation
      </button>
      {state.status === "error" ? (
        <span className="text-sm font-semibold text-[var(--danger)]">
          {state.message}
        </span>
      ) : null}
    </div>
  );
}

function PeriodSelect({ periods }: { periods: AccountingPeriod[] }) {
  return (
    <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
      Accounting period
      <select name="accounting_period" className="form-input" required>
        {periods.map((period) => (
          <option key={period.id} value={period.id}>
            {period.period_start} to {period.period_end}
          </option>
        ))}
      </select>
    </label>
  );
}

function BatchSelect({
  batches,
  required = false,
  allowShared = false,
}: {
  batches: PoultryBatch[];
  required?: boolean;
  allowShared?: boolean;
}) {
  return (
    <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
      Poultry batch
      <select name="batch" className="form-input" required={required}>
        {allowShared ? <option value="">Shared across eligible batches</option> : null}
        {!allowShared ? <option value="">Select a batch</option> : null}
        {batches.map((batch) => (
          <option key={batch.id} value={batch.id}>
            {batch.batch_id} · {batch.bird_type.replace(/_/g, " ")} · {batch.status}
          </option>
        ))}
      </select>
    </label>
  );
}

function TextInput({
  label,
  name,
  type = "text",
  step,
  placeholder,
  hint,
  required = false,
  defaultValue,
}: {
  label: string;
  name: string;
  type?: string;
  step?: string;
  placeholder?: string;
  hint?: string;
  required?: boolean;
  defaultValue?: string;
}) {
  return (
    <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
      {label}
      <input
        className="form-input"
        name={name}
        type={type}
        step={step}
        placeholder={placeholder}
        required={required}
        defaultValue={defaultValue}
      />
      {hint ? (
        <span className="text-xs font-semibold text-[var(--navy-muted)]">
          {hint}
        </span>
      ) : null}
    </label>
  );
}

function SelectInput({
  label,
  name,
  options,
  value,
  onValueChange,
  required = false,
}: {
  label: string;
  name: string;
  options: Array<[string, string]>;
  value?: string;
  onValueChange?: (value: string) => void;
  required?: boolean;
}) {
  return (
    <label className="grid gap-2 text-sm font-bold text-[var(--navy)]">
      {label}
      <select
        name={name}
        className="form-input"
        value={value}
        onChange={
          onValueChange ? (event) => onValueChange(event.target.value) : undefined
        }
        required={required}
      >
        {options.map(([value, optionLabel]) => (
          <option key={value} value={value}>
            {optionLabel}
          </option>
        ))}
      </select>
    </label>
  );
}

function FormFooter({ state, label }: { state: SubmitState; label: string }) {
  return (
    <div className="md:col-span-2">
      <button
        type="submit"
        disabled={state.status === "loading"}
        className="finance-button disabled:cursor-wait disabled:opacity-60"
      >
        {state.status === "loading" ? "Saving..." : label}
      </button>
      {state.status === "error" ? (
        <p className="mt-3 text-sm font-semibold text-[var(--danger)]">
          {state.message}
        </p>
      ) : null}
    </div>
  );
}
