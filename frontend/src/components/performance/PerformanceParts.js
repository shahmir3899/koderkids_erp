// ============================================
// PERFORMANCE PARTS - shared UI for teacher performance scores
// ============================================
// Location: src/components/performance/PerformanceParts.js
//
// Used by the admin Teacher Performance page, the teacher's My Performance
// page and the Salary Slip generator. Data shapes come from
// backend/performance/service.py (one "teacher row" with `measures`).

import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faInfoCircle, faChevronDown, faChevronUp } from '@fortawesome/free-solid-svg-icons';

import { performanceService, performanceErrorMessage } from '../../services/performanceService';
import { LoadingSpinner } from '../common/ui/LoadingSpinner';
import {
  COLORS,
  SPACING,
  FONT_SIZES,
  FONT_WEIGHTS,
  BORDER_RADIUS,
} from '../../utils/designConstants';

// ============================================
// HELPERS
// ============================================

// Small text: FONT_SIZES.xs (10px) is too small for detail lines.
export const SMALL_TEXT = '0.78rem';

// color: bars / borders; solid: pill background (white text); text: score
// text on the purple page background (light shades so they stay readable).
export const BAND_STYLES = {
  excellent:       { color: '#34D399', solid: '#047857', text: '#A7F3D0' },
  good:            { color: '#60A5FA', solid: '#1D4ED8', text: '#BFDBFE' },
  fair:            { color: '#FBBF24', solid: '#B45309', text: '#FDE68A' },
  needs_attention: { color: '#F87171', solid: '#B91C1C', text: '#FECACA' },
};
const NO_BAND = { color: 'rgba(255,255,255,0.5)', solid: 'rgba(255,255,255,0.2)', text: 'rgba(255,255,255,0.7)' };

export const bandStyle = (band) => BAND_STYLES[band] || NO_BAND;

const bandForScore = (score) => {
  if (score === null || score === undefined) return null;
  if (score >= 90) return 'excellent';
  if (score >= 75) return 'good';
  if (score >= 60) return 'fair';
  return 'needs_attention';
};

/** Bar colour for a single measure score (same thresholds as the default bands). */
export const scoreColor = (score) => bandStyle(bandForScore(score)).color;
/** Text colour for a single measure score. */
export const scoreTextColor = (score) => bandStyle(bandForScore(score)).text;

export const ordinal = (n) => {
  const rem100 = n % 100;
  if (rem100 >= 11 && rem100 <= 13) return `${n}th`;
  return `${n}${{ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] || 'th'}`;
};

const fmtDate = (iso) => {
  if (!iso) return '';
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', weekday: 'short' });
};

const fmtMonth = (ym) => {
  if (!ym) return '';
  const [y, m] = ym.split('-').map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString('en-US', { month: 'short', year: 'numeric' });
};

/** "Counted up to 1 Dec" note for a period still in progress. */
export const periodNote = (period) => {
  if (!period) return '';
  if (period.frozen_at) {
    const at = new Date(period.frozen_at).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
    return `Final — frozen on ${at}. It no longer changes.`;
  }
  if (!period.last_counted_day) return 'This period has not started yet.';
  if (period.is_complete) return '';
  return `Month in progress — counted up to ${fmtDate(period.last_counted_day)}. Future days are not due yet.`;
};

// ============================================
// SMALL PIECES
// ============================================

export const BandPill = ({ band, label, size = 'sm' }) => {
  const style = bandStyle(band);
  return (
    <span style={{
      display: 'inline-block',
      padding: size === 'lg' ? `${SPACING.xs} ${SPACING.md}` : `2px ${SPACING.sm}`,
      borderRadius: BORDER_RADIUS.full,
      fontSize: size === 'lg' ? FONT_SIZES.sm : SMALL_TEXT,
      fontWeight: FONT_WEIGHTS.semibold,
      background: style.solid,
      color: '#FFFFFF',
      border: '1px solid rgba(255,255,255,0.25)',
      whiteSpace: 'nowrap',
    }}>
      {label || 'No score'}
    </span>
  );
};

export const ScoreValue = ({ score, band, size = 'md' }) => (
  <span style={{
    fontSize: size === 'xl' ? '2.25rem' : size === 'lg' ? FONT_SIZES.xl : FONT_SIZES.lg,
    fontWeight: FONT_WEIGHTS.bold,
    color: score === null || score === undefined ? 'rgba(255,255,255,0.4)' : '#FFFFFF',
    lineHeight: 1,
  }}>
    {score === null || score === undefined ? '—' : score.toFixed(1)}
  </span>
);

const missedLabel = (item) => {
  const when = item.date ? fmtDate(item.date)
    : item.month ? fmtMonth(item.month)
    : item.week_start ? `Week of ${fmtDate(item.week_start)}` : '';
  const what = [item.school, item.class && `Class ${item.class}`, item.title, item.student_id && `Student #${item.student_id}`]
    .filter(Boolean).join(' · ');
  return { when, what, detail: item.detail };
};

// ============================================
// MEASURE BREAKDOWN
// ============================================

const MeasureRow = ({ measure, showMissed }) => {
  const [open, setOpen] = useState(false);
  const off = !measure.weight;
  const notApplicable = !measure.applicable;
  const reason = off ? 'Off in settings' : measure.note || 'Nothing due in this period';
  const missedCount = measure.missed_total || 0;
  const color = scoreColor(measure.score);

  return (
    <div style={{
      padding: `${SPACING.sm} 0`,
      borderBottom: '1px solid rgba(255,255,255,0.06)',
      opacity: notApplicable ? 0.5 : 1,
    }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: SPACING.sm, alignItems: 'baseline' }}>
        <span style={{ color: COLORS.text.white, fontSize: FONT_SIZES.sm, fontWeight: FONT_WEIGHTS.medium }}>
          {measure.label}
          {!notApplicable && (
            <span style={{ color: 'rgba(255,255,255,0.45)', fontSize: SMALL_TEXT, marginLeft: 6 }}>
              {Math.round(measure.effective_weight)}%
            </span>
          )}
        </span>
        <span style={{ color: scoreTextColor(measure.score), fontSize: FONT_SIZES.sm, fontWeight: FONT_WEIGHTS.bold, whiteSpace: 'nowrap' }}>
          {notApplicable ? '—' : `${measure.score.toFixed(1)}`}
        </span>
      </div>

      {notApplicable ? (
        <div style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.55)', marginTop: 2 }}>{reason}</div>
      ) : (
        <>
          <div style={{ height: 6, borderRadius: 3, background: 'rgba(255,255,255,0.08)', overflow: 'hidden', margin: '6px 0 4px' }}>
            <div style={{ height: '100%', width: `${Math.min(100, measure.score)}%`, background: color, borderRadius: 3 }} />
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: SPACING.sm }}>
            <span style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.6)' }}>
              {measure.done} of {measure.due} done
              {measure.late > 0 && ` · ${measure.late} late (half credit)`}
            </span>
            {showMissed && missedCount > 0 && (
              <button
                type="button"
                onClick={() => setOpen((v) => !v)}
                style={{
                  background: 'none', border: 'none', padding: 0, cursor: 'pointer',
                  color: '#93C5FD', fontSize: SMALL_TEXT,
                }}
              >
                {open ? 'Hide' : 'Show'} {missedCount} missed / late{' '}
                <FontAwesomeIcon icon={open ? faChevronUp : faChevronDown} />
              </button>
            )}
          </div>
          {open && measure.missed && (
            <ul style={{ listStyle: 'none', margin: `${SPACING.xs} 0 0`, padding: 0 }}>
              {measure.missed.map((item, idx) => {
                const { when, what, detail } = missedLabel(item);
                const late = item.status === 'late';
                return (
                  <li key={idx} style={{
                    display: 'flex', gap: SPACING.sm, fontSize: SMALL_TEXT, padding: '3px 0',
                    color: 'rgba(255,255,255,0.75)',
                  }}>
                    <span style={{
                      minWidth: 56, color: late ? '#FDE68A' : '#FECACA', fontWeight: FONT_WEIGHTS.semibold,
                    }}>
                      {late ? 'Late' : 'Missing'}
                    </span>
                    <span style={{ minWidth: 92 }}>{when}</span>
                    <span>{what}{detail ? ` — ${detail}` : ''}</span>
                  </li>
                );
              })}
              {missedCount > measure.missed.length && (
                <li style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.5)', padding: '3px 0' }}>
                  …and {missedCount - measure.missed.length} more
                </li>
              )}
            </ul>
          )}
        </>
      )}
    </div>
  );
};

export const MeasureBreakdown = ({ measures = [], showMissed = true }) => {
  const applicable = measures.filter((m) => m.applicable);
  const other = measures.filter((m) => !m.applicable);
  return (
    <div>
      {applicable.map((m) => <MeasureRow key={m.key} measure={m} showMissed={showMissed} />)}
      {other.map((m) => <MeasureRow key={m.key} measure={m} showMissed={false} />)}
    </div>
  );
};

// ============================================
// QUICKEST WINS
// ============================================

export const QuickestWins = ({ wins = [] }) => {
  if (!wins.length) return null;
  return (
    <div>
      <div style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.55)', marginBottom: 4 }}>
        Quickest wins
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: SPACING.xs }}>
        {wins.map((w) => (
          <span key={w.key} style={{
            fontSize: SMALL_TEXT, padding: `2px ${SPACING.sm}`, borderRadius: BORDER_RADIUS.full,
            background: 'rgba(255,255,255,0.08)', color: COLORS.text.white,
          }}>
            {w.label} <span style={{ color: '#FBBF24' }}>+{w.points}</span>
          </span>
        ))}
      </div>
    </div>
  );
};

// ============================================
// INFO BUTTON (explainer modal)
// ============================================

export const PerformanceInfoButton = ({ label = 'How is this scored?' }) => {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!open || data) return;
    performanceService.fetchExplainer()
      .then(setData)
      .catch((err) => setError(performanceErrorMessage(err, 'Could not load the scoring rules.')));
  }, [open, data]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        style={{
          background: 'none', border: 'none', cursor: 'pointer', padding: 0,
          color: '#93C5FD', fontSize: SMALL_TEXT, display: 'inline-flex', alignItems: 'center', gap: 4,
        }}
      >
        <FontAwesomeIcon icon={faInfoCircle} /> {label}
      </button>
      {open && createPortal(
        <div
          onClick={() => setOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-label="How the performance score works"
          style={{
            position: 'fixed', inset: 0, zIndex: 2000, background: 'rgba(0,0,0,0.7)',
            backdropFilter: 'blur(6px)', display: 'flex', alignItems: 'center', justifyContent: 'center',
            padding: SPACING.md,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              background: 'linear-gradient(135deg, rgba(30,30,60,0.97) 0%, rgba(20,20,40,0.98) 100%)',
              border: '1px solid rgba(255,255,255,0.15)', borderRadius: BORDER_RADIUS.xl,
              padding: SPACING.lg, width: '100%', maxWidth: 560, maxHeight: '88vh', overflowY: 'auto',
              color: COLORS.text.white,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: SPACING.md }}>
              <h3 style={{ margin: 0, fontSize: FONT_SIZES.lg }}>How the performance score works</h3>
              <button type="button" aria-label="Close" onClick={() => setOpen(false)}
                style={{ background: 'none', border: 'none', color: COLORS.text.white, fontSize: 22, cursor: 'pointer' }}>
                ×
              </button>
            </div>
            {error ? (
              <p style={{ color: '#FCA5A5' }}>{error}</p>
            ) : !data ? (
              <LoadingSpinner size="small" message="Loading..." />
            ) : (
              <>
                {data.measures.map((m) => (
                  <div key={m.key} style={{ marginBottom: SPACING.md }}>
                    <div style={{ fontWeight: FONT_WEIGHTS.semibold, fontSize: FONT_SIZES.sm }}>
                      {m.label} <span style={{ color: 'rgba(255,255,255,0.5)', fontWeight: 400 }}>· {m.weight}%</span>
                    </div>
                    <div style={{ fontSize: FONT_SIZES.sm, color: 'rgba(255,255,255,0.75)', marginTop: 2 }}>{m.text}</div>
                  </div>
                ))}
                <div style={{ fontWeight: FONT_WEIGHTS.semibold, fontSize: FONT_SIZES.sm, margin: `${SPACING.md} 0 ${SPACING.xs}` }}>
                  Bands
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: SPACING.xs, marginBottom: SPACING.md }}>
                  {data.bands.map((b) => (
                    <BandPill key={b.key} band={b.key} label={`${b.label} · ${b.min}+`} />
                  ))}
                </div>
                <div style={{ fontWeight: FONT_WEIGHTS.semibold, fontSize: FONT_SIZES.sm, marginBottom: SPACING.xs }}>
                  Rules
                </div>
                <ul style={{ margin: 0, paddingLeft: '1.2rem', fontSize: FONT_SIZES.sm, color: 'rgba(255,255,255,0.75)' }}>
                  {data.rules.map((r, i) => <li key={i} style={{ marginBottom: 4 }}>{r}</li>)}
                </ul>
              </>
            )}
          </div>
        </div>,
        document.body
      )}
    </>
  );
};

// ============================================
// SUMMARY (score, band, rank, wins)
// ============================================

// showRank: position among teachers is hidden by default (it can change until
// the month is final). Only the admin ranking list shows positions.
export const PerformanceSummary = ({ row, period, showRank = false }) => {
  if (!row) return null;
  const note = periodNote(period);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: SPACING.sm }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: SPACING.md, flexWrap: 'wrap' }}>
        <ScoreValue score={row.overall_score} band={row.band} size="xl" />
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <BandPill band={row.band} label={row.band_label} size="lg" />
          {showRank && row.rank && row.out_of ? (
            <span style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.65)' }}>
              {ordinal(row.rank)} of {row.out_of} teachers
            </span>
          ) : null}
        </div>
      </div>
      {row.overall_score === null && (
        <div style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.6)' }}>
          Nothing was due in this period, so there is no score.
        </div>
      )}
      {note && <div style={{ fontSize: SMALL_TEXT, color: '#FDE68A' }}>{note}</div>}
      <QuickestWins wins={row.quickest_wins} />
      <PerformanceInfoButton />
    </div>
  );
};
