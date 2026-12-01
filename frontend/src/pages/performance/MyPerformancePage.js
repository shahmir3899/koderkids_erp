// ============================================
// MY PERFORMANCE PAGE (Teacher)
// ============================================
// Route: /my-performance   Access: Teacher
//
// The teacher's own score for a month: overall, band, position (if the
// admin allows it), quickest wins and every measure with missed / late
// items. Never shows other teachers.

import React, { useCallback, useEffect, useState } from 'react';

import { PageHeader } from '../../components/common/PageHeader';
import { LoadingSpinner } from '../../components/common/ui/LoadingSpinner';
import { ErrorDisplay } from '../../components/common/ui/ErrorDisplay';
import { MeasureBreakdown, PerformanceSummary } from '../../components/performance/PerformanceParts';
import { performanceService, performanceErrorMessage } from '../../services/performanceService';
import { useResponsive } from '../../hooks/useResponsive';
import { getCurrentMonthLocal } from '../../utils/dateFormatters';
import {
  COLORS,
  SPACING,
  FONT_SIZES,
  FONT_WEIGHTS,
  BORDER_RADIUS,
  LAYOUT,
  MIXINS,
} from '../../utils/designConstants';

const card = {
  ...MIXINS.glassmorphicCard,
  borderRadius: BORDER_RADIUS.xl,
  padding: SPACING.lg,
  marginBottom: SPACING.md,
};

function MyPerformancePage() {
  const { isMobile, isTablet } = useResponsive();
  const [month, setMonth] = useState(getCurrentMonthLocal());
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    if (!month) return;
    setLoading(true);
    setError(null);
    try {
      setData(await performanceService.fetchMine({ month }));
    } catch (err) {
      setError(performanceErrorMessage(err));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [month]);

  useEffect(() => { load(); }, [load]);

  return (
    <div style={{
      padding: isMobile ? SPACING.md : isTablet ? SPACING.lg : SPACING.xl,
      maxWidth: LAYOUT.maxWidth.md || LAYOUT.maxWidth.lg,
      margin: '0 auto',
      minHeight: '100vh',
      boxSizing: 'border-box',
    }}>
      <PageHeader
        icon="📈"
        title="My Performance"
        subtitle="Your score from the work you recorded in the app"
      />

      <label style={{ color: COLORS.text.white, fontSize: FONT_SIZES.sm, fontWeight: FONT_WEIGHTS.semibold }}>
        Month{' '}
        <input
          type="month"
          value={month}
          onChange={(e) => setMonth(e.target.value)}
          style={{
            marginLeft: 6, padding: SPACING.sm, borderRadius: BORDER_RADIUS.md,
            border: '1px solid rgba(255,255,255,0.25)', background: 'rgba(255,255,255,0.1)',
            color: COLORS.text.white, fontSize: '16px', colorScheme: 'dark', minHeight: 40,
          }}
        />
      </label>

      <div style={{ marginTop: SPACING.lg }}>
        {error && <ErrorDisplay error={error} />}
        {loading && !data ? (
          <LoadingSpinner size="medium" message="Working out your score..." />
        ) : data ? (
          <>
            <div style={card}>
              <PerformanceSummary row={data.teacher} period={data.period} />
            </div>
            <div style={card}>
              <h3 style={{ color: COLORS.text.white, fontSize: FONT_SIZES.md, margin: `0 0 ${SPACING.sm}` }}>
                Breakdown
              </h3>
              <MeasureBreakdown measures={data.teacher.measures} showMissed />
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}

export default MyPerformancePage;
