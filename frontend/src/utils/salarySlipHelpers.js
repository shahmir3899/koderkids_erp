// ============================================
// SALARY SLIP HELPERS
// ============================================
// Location: src/utils/salarySlipHelpers.js
//
// Month <-> date-range conversion for the salary period picker, and mapping
// a saved SalarySlip (API shape) into the data shape that SalarySlipPreview
// and PDFGenerator.generateSalarySlipPDF expect.

import { formatLocalDate, getMonthYear } from './dateFormatters';

/** 'YYYY-MM' -> { fromDate: 'YYYY-MM-01', tillDate: 'YYYY-MM-<last>' } */
export function monthToRange(month) {
  if (!month || !/^\d{4}-\d{2}$/.test(month)) return null;
  const [year, monthNum] = month.split('-').map(Number);
  return {
    fromDate: formatLocalDate(new Date(year, monthNum - 1, 1)),
    tillDate: formatLocalDate(new Date(year, monthNum, 0)),
  };
}

/** True when fromDate..tillDate is exactly one whole calendar month. */
export function isFullMonth(fromDate, tillDate) {
  if (!fromDate || !tillDate) return false;
  const range = monthToRange(fromDate.slice(0, 7));
  return !!range && range.fromDate === fromDate && range.tillDate === tillDate;
}

/** 'YYYY-MM' -> 'November 2026' */
export function formatMonthLabel(month) {
  if (!month) return '';
  const [year, monthNum] = month.split('-').map(Number);
  return new Date(year, monthNum - 1, 1).toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
}

export function salarySlipFilename(name, fromDate) {
  const safeName = (name || 'Employee').replace(/\s+/g, '_');
  return `Salary_Slip_${safeName}_${getMonthYear(fromDate).replace(/\s+/g, '_')}.pdf`;
}

/**
 * Map a saved salary slip (GET /employees/salary-slips/<id>/) to the
 * preview/PDF data shape. Uses only the slip's own snapshots so the result is
 * exactly what was saved, independent of current profile data.
 */
export function slipToSlipData(slip) {
  const num = (v) => parseFloat(v) || 0;
  const workingDays = Array.isArray(slip.working_days_snapshot) ? slip.working_days_snapshot : [];
  const proratedSalary = num(slip.prorated_salary);
  const earnings = (slip.earnings_snapshot || []).map((e) => ({ category: e.category, amount: num(e.amount) }));
  const deductions = (slip.deductions_snapshot || []).map((d) => ({ category: d.category, amount: num(d.amount) }));

  return {
    companyName: slip.company_name,
    name: slip.employee_name || '',
    title: slip.title || '',
    schools: slip.schools || '',
    dateOfJoining: slip.date_of_joining || '',
    fromDate: slip.from_date,
    tillDate: slip.till_date,
    paymentDate: slip.payment_date,
    basicSalary: num(slip.basic_salary),
    bankName: slip.bank_name || '',
    accountTitle: slip.account_title || '',
    accountNumber: slip.account_number || '',
    lineSpacing: slip.line_spacing || '1.5',
    noOfDays: slip.no_of_days,
    proratedSalary,
    // The saved earnings list excludes the prorated salary line; the
    // generator prepends it the same way, so do that here too.
    earnings: [{ category: 'Salary', amount: proratedSalary }, ...earnings],
    deductions,
    totalEarning: num(slip.total_earnings),
    totalDeduction: num(slip.total_deductions),
    netPay: num(slip.net_pay),
    monitoringVisits: slip.monitoring_visits_snapshot || [],
    // Saved teacher performance ({period, teacher, show_rank}); null for non-teachers / older slips
    performance: slip.performance_snapshot?.teacher ? slip.performance_snapshot : null,
    workingDays,
    totalWorkingDays: slip.total_working_days ?? workingDays.length,
    presentDays: slip.present_days ?? workingDays.filter((d) => d.status === 'present').length,
    absentDays: slip.absent_days ?? workingDays.filter((d) => d.status !== 'present').length,
  };
}
