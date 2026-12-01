// ============================================
// TEACHER PERFORMANCE PAGE (Admin)
// ============================================
// Route: /performance   Access: Admin
//
// Ranking tab: month picker -> ranked teachers; click a teacher for the
// per-measure breakdown with missed / late items.
// Settings tab: weights (relative, scaled to 100), bands, deadlines, rank
// visibility. Backend: backend/performance/.

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { toast } from 'react-toastify';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faChevronDown, faChevronUp, faSyncAlt } from '@fortawesome/free-solid-svg-icons';

import { PageHeader } from '../../components/common/PageHeader';
import { LoadingSpinner } from '../../components/common/ui/LoadingSpinner';
import { ErrorDisplay } from '../../components/common/ui/ErrorDisplay';
import {
  BandPill,
  MeasureBreakdown,
  PerformanceInfoButton,
  QuickestWins,
  ScoreValue,
  bandStyle,
  periodNote,
  SMALL_TEXT,
} from '../../components/performance/PerformanceParts';
import { PerformanceSettingsPanel } from '../../components/performance/PerformanceSettingsPanel';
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

const tabButton = (active) => ({
  padding: `${SPACING.sm} ${SPACING.lg}`,
  borderRadius: BORDER_RADIUS.full,
  border: '1px solid rgba(255,255,255,0.2)',
  background: active ? 'rgba(255,255,255,0.22)' : 'transparent',
  color: COLORS.text.white,
  fontWeight: FONT_WEIGHTS.semibold,
  fontSize: FONT_SIZES.sm,
  cursor: 'pointer',
});

const inputStyle = {
  padding: SPACING.sm,
  borderRadius: BORDER_RADIUS.md,
  border: '1px solid rgba(255,255,255,0.25)',
  background: 'rgba(255,255,255,0.1)',
  color: COLORS.text.white,
  fontSize: '16px',
  colorScheme: 'dark',
  minHeight: 40,
};

// ============================================
// ONE TEACHER ROW (expands to the breakdown)
// ============================================

const TeacherRow = ({ row, month, isMobile }) => {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  // Reset when the month changes
  useEffect(() => { setDetail(null); setOpen(false); }, [month]);

  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (next && !detail && !loading) {
      setLoading(true);
      setError(null);
      try {
        const data = await performanceService.fetchTeacher(row.teacher_id, { month });
        setDetail(data.teacher);
      } catch (err) {
        setError(performanceErrorMessage(err));
      } finally {
        setLoading(false);
      }
    }
  };

  return (
    <div style={{
      ...MIXINS.glassmorphicCard,
      borderRadius: BORDER_RADIUS.xl,
      borderLeft: `4px solid ${bandStyle(row.band).color}`,
      marginBottom: SPACING.sm,
      overflow: 'hidden',
    }}>
      <div
        role="button"
        tabIndex={0}
        onClick={toggle}
        onKeyDown={(e) => e.key === 'Enter' && toggle()}
        style={{
          display: 'flex', alignItems: 'center', gap: SPACING.md, cursor: 'pointer',
          padding: isMobile ? SPACING.md : `${SPACING.md} ${SPACING.lg}`,
        }}
      >
        <div style={{
          width: 36, textAlign: 'center', fontWeight: FONT_WEIGHTS.bold,
          color: 'rgba(255,255,255,0.8)', fontSize: FONT_SIZES.lg, flexShrink: 0,
        }}>
          {row.rank ?? '–'}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ color: COLORS.text.white, fontWeight: FONT_WEIGHTS.semibold, fontSize: FONT_SIZES.sm }}>
            {row.name}
          </div>
          <div style={{
            color: 'rgba(255,255,255,0.55)', fontSize: SMALL_TEXT,
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>
            {row.schools.length ? row.schools.join(' · ') : 'No active school assigned'}
          </div>
          {!isMobile && row.quickest_wins.length > 0 && (
            <div style={{ marginTop: 6 }}><QuickestWins wins={row.quickest_wins} /></div>
          )}
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 4, flexShrink: 0 }}>
          <ScoreValue score={row.overall_score} band={row.band} size="lg" />
          <BandPill band={row.band} label={row.band_label} />
        </div>
        <FontAwesomeIcon icon={open ? faChevronUp : faChevronDown} style={{ color: 'rgba(255,255,255,0.5)' }} />
      </div>

      {open && (
        <div style={{ padding: isMobile ? `0 ${SPACING.md} ${SPACING.md}` : `0 ${SPACING.lg} ${SPACING.lg} 76px` }}>
          {loading && <LoadingSpinner size="small" message="Loading breakdown..." />}
          {error && <div style={{ color: '#FCA5A5', fontSize: FONT_SIZES.sm }}>{error}</div>}
          {detail && (
            <>
              {isMobile && <div style={{ marginBottom: SPACING.sm }}><QuickestWins wins={detail.quickest_wins} /></div>}
              <MeasureBreakdown measures={detail.measures} showMissed />
            </>
          )}
        </div>
      )}
    </div>
  );
};

// ============================================
// RANKING TAB
// ============================================

const RankingTab = ({ isMobile }) => {
  const [month, setMonth] = useState(getCurrentMonthLocal());
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    if (!month) return;
    setLoading(true);
    setError(null);
    try {
      setReport(await performanceService.fetchRanking({ month }));
    } catch (err) {
      setError(performanceErrorMessage(err));
      setReport(null);
    } finally {
      setLoading(false);
    }
  }, [month]);

  useEffect(() => { load(); }, [load]);

  const counts = useMemo(() => {
    const out = {};
    (report?.teachers || []).forEach((t) => { out[t.band || 'none'] = (out[t.band || 'none'] || 0) + 1; });
    return out;
  }, [report]);

  const note = periodNote(report?.period);

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: SPACING.md, flexWrap: 'wrap', marginBottom: SPACING.md }}>
        <label style={{ color: COLORS.text.white, fontSize: FONT_SIZES.sm, fontWeight: FONT_WEIGHTS.semibold }}>
          Month{' '}
          <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} style={{ ...inputStyle, marginLeft: 6 }} />
        </label>
        <button type="button" onClick={load} disabled={loading} style={{ ...tabButton(false), display: 'inline-flex', gap: 6, alignItems: 'center' }}>
          <FontAwesomeIcon icon={faSyncAlt} spin={loading} /> Refresh
        </button>
        <PerformanceInfoButton />
      </div>

      {note && <div style={{ color: '#FDE68A', fontSize: FONT_SIZES.sm, marginBottom: SPACING.sm }}>{note}</div>}
      {(report?.notes || []).map((n) => (
        <div key={n} style={{ color: '#FDE68A', fontSize: FONT_SIZES.sm, marginBottom: SPACING.sm }}>{n}</div>
      ))}

      {report && report.teachers.length > 0 && (
        <div style={{ display: 'flex', gap: SPACING.sm, flexWrap: 'wrap', marginBottom: SPACING.md }}>
          {['excellent', 'good', 'fair', 'needs_attention'].map((band) => {
            const label = report.config.bands.find((b) => b.key === band)?.label || band;
            return counts[band] ? <BandPill key={band} band={band} label={`${label}: ${counts[band]}`} /> : null;
          })}
          {counts.none ? <BandPill band={null} label={`No score: ${counts.none}`} /> : null}
        </div>
      )}

      {error && <ErrorDisplay error={error} />}
      {loading && !report ? (
        <LoadingSpinner size="medium" message="Scoring teachers..." />
      ) : report && report.teachers.length === 0 ? (
        <div style={{ color: 'rgba(255,255,255,0.7)', textAlign: 'center', padding: SPACING.xl }}>
          No active teachers to score.
        </div>
      ) : (
        (report?.teachers || []).map((row) => (
          <TeacherRow key={row.teacher_id} row={row} month={month} isMobile={isMobile} />
        ))
      )}
    </div>
  );
};

// ============================================
// PAGE
// ============================================

function TeacherPerformancePage() {
  const { isMobile, isTablet } = useResponsive();
  const [tab, setTab] = useState('ranking');

  return (
    <div style={{
      padding: isMobile ? SPACING.md : isTablet ? SPACING.lg : SPACING.xl,
      maxWidth: LAYOUT.maxWidth.lg,
      margin: '0 auto',
      minHeight: '100vh',
      boxSizing: 'border-box',
    }}>
      <PageHeader
        icon="📈"
        title="Teacher Performance"
        subtitle="Scores worked out from what teachers actually recorded in the app"
      />
      <div style={{ display: 'flex', gap: SPACING.sm, marginBottom: SPACING.lg }}>
        <button type="button" style={tabButton(tab === 'ranking')} onClick={() => setTab('ranking')}>Ranking</button>
        <button type="button" style={tabButton(tab === 'settings')} onClick={() => setTab('settings')}>Settings</button>
      </div>
      {tab === 'ranking' ? <RankingTab isMobile={isMobile} /> : <PerformanceSettingsPanel onSaved={() => toast.success('Settings saved')} />}
    </div>
  );
}

export default TeacherPerformancePage;
