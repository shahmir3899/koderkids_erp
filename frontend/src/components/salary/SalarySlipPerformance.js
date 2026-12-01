// ============================================
// SALARY SLIP PERFORMANCE - on-screen performance for the slip's period
// ============================================
// Location: src/components/salary/SalarySlipPerformance.js
//
// Shown in the admin Salary Slip generator for teachers only. The loaded
// result is handed to the page (onLoaded) and printed on the PDF. It never
// changes pay.

import React, { useEffect, useState } from 'react';
import { performanceService, performanceErrorMessage } from '../../services/performanceService';
import { LoadingSpinner } from '../common/ui/LoadingSpinner';
import { MeasureBreakdown, PerformanceSummary, SMALL_TEXT } from '../performance/PerformanceParts';
import { SPACING } from '../../utils/designConstants';

export function SalarySlipPerformance({ teacherId, fromDate, tillDate, isMobile, onLoaded }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    onLoaded?.(null);
    if (!teacherId || !fromDate || !tillDate || tillDate < fromDate) {
      setData(null);
      return undefined;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    performanceService.fetchTeacher(teacherId, { start: fromDate, end: tillDate })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        // Same shape as SalarySlip.performance_snapshot, for the PDF
        onLoaded?.({
          period: res.period,
          teacher: res.teacher,
          show_rank: !!res.config?.show_rank_to_teachers,
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setData(null);
        setError(performanceErrorMessage(err));
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
    // onLoaded is a state setter from the page (stable); not a dependency
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [teacherId, fromDate, tillDate]);

  if (loading && !data) return <LoadingSpinner size="small" message="Working out performance..." />;
  if (error) return <div style={{ color: '#FCA5A5', fontSize: SMALL_TEXT }}>{error}</div>;
  if (!data) return null;

  return (
    <div style={{ opacity: loading ? 0.6 : 1 }}>
      <div style={{
        display: 'grid',
        gridTemplateColumns: isMobile ? '1fr' : 'minmax(220px, 1fr) 2fr',
        gap: isMobile ? SPACING.lg : SPACING.xl,
        alignItems: 'start',
      }}>
        <PerformanceSummary row={data.teacher} period={data.period} />
        <MeasureBreakdown measures={data.teacher.measures} showMissed />
      </div>
      <div style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.5)', marginTop: SPACING.md }}>
        Printed on the salary slip for information — it does not change pay.
      </div>
    </div>
  );
}

export default SalarySlipPerformance;
