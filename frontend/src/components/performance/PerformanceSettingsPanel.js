// ============================================
// PERFORMANCE SETTINGS PANEL (Admin)
// ============================================
// Location: src/components/performance/PerformanceSettingsPanel.js
//
// Weights are relative: any non-negative numbers, scaled to 100 (shown live).
// A weight of 0 switches a measure off.

import React, { useEffect, useMemo, useState } from 'react';
import { performanceService, performanceErrorMessage } from '../../services/performanceService';
import { LoadingSpinner } from '../common/ui/LoadingSpinner';
import { BandPill, SMALL_TEXT } from './PerformanceParts';
import {
  COLORS,
  SPACING,
  FONT_SIZES,
  FONT_WEIGHTS,
  BORDER_RADIUS,
  MIXINS,
} from '../../utils/designConstants';

// Display order + help text (keys match backend/performance/defaults.py)
const MEASURES = [
  { key: 'lesson_plans', label: 'Lesson plans', hint: 'One plan per class session, made on or before the class date.' },
  { key: 'attendance_marked', label: 'Student attendance marked', hint: 'Attendance marked on the day of each class.' },
  { key: 'topic_achieved', label: 'Topic achieved recorded', hint: 'Topic achieved filled in for each class held.' },
  { key: 'progress_images', label: 'Progress images', hint: 'At least one progress image per class held.' },
  { key: 'student_reports', label: 'Monthly student reports', hint: 'Each active student\'s monthly report, within the deadline.' },
  { key: 'tasks', label: 'Tasks', hint: 'Tasks assigned to the teacher, done by their due date.' },
  { key: 'own_attendance', label: 'Own attendance (geo check-in)', hint: 'Off while the geofence check-in is unreliable.' },
  { key: 'weekly_checkin', label: 'Weekly check-in', hint: 'Teachers have no weekly check-in yet; keep at 0.' },
];

const card = {
  ...MIXINS.glassmorphicCard,
  borderRadius: BORDER_RADIUS.xl,
  padding: SPACING.lg,
  marginBottom: SPACING.md,
};
const heading = { color: COLORS.text.white, fontSize: FONT_SIZES.md, fontWeight: FONT_WEIGHTS.bold, margin: `0 0 ${SPACING.sm}` };
const hint = { color: 'rgba(255,255,255,0.6)', fontSize: SMALL_TEXT };
const input = {
  width: 80,
  padding: SPACING.xs,
  borderRadius: BORDER_RADIUS.md,
  border: '1px solid rgba(255,255,255,0.25)',
  background: 'rgba(255,255,255,0.1)',
  color: COLORS.text.white,
  fontSize: '16px',
  textAlign: 'right',
};

export function PerformanceSettingsPanel({ onSaved }) {
  const [form, setForm] = useState(null);
  const [meta, setMeta] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [saveError, setSaveError] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    performanceService.fetchConfig()
      .then((data) => {
        setForm({
          weights: { ...data.weights },
          bands: data.bands.map((b) => ({ ...b })),
          attendance_grace_minutes: data.attendance_grace_minutes,
          report_deadline_days: data.report_deadline_days,
          show_rank_to_teachers: data.show_rank_to_teachers,
        });
        setMeta({ updated_at: data.updated_at, updated_by: data.updated_by });
      })
      .catch((err) => setLoadError(performanceErrorMessage(err, 'Could not load settings.')));
  }, []);

  const total = useMemo(
    () => (form ? Object.values(form.weights).reduce((s, v) => s + (parseFloat(v) || 0), 0) : 0),
    [form]
  );

  if (loadError) return <div style={{ color: '#FCA5A5' }}>{loadError}</div>;
  if (!form) return <LoadingSpinner size="medium" message="Loading settings..." />;

  const setWeight = (key, value) => setForm((f) => ({ ...f, weights: { ...f.weights, [key]: value } }));
  const setBand = (idx, field, value) => setForm((f) => ({
    ...f, bands: f.bands.map((b, i) => (i === idx ? { ...b, [field]: value } : b)),
  }));

  const save = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      const payload = {
        ...form,
        weights: Object.fromEntries(Object.entries(form.weights).map(([k, v]) => [k, parseFloat(v) || 0])),
        bands: form.bands.map((b) => ({ ...b, min: parseFloat(b.min) })),
      };
      const data = await performanceService.updateConfig(payload);
      setMeta({ updated_at: data.updated_at, updated_by: data.updated_by });
      onSaved?.();
    } catch (err) {
      setSaveError(performanceErrorMessage(err, 'Could not save settings.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <div style={card}>
        <h3 style={heading}>Weights</h3>
        <p style={{ ...hint, marginTop: 0 }}>
          Relative weights — they are scaled so the score is out of 100. Set 0 to switch a measure off.
          A measure with nothing due for a teacher is also left out and the rest scale up.
        </p>
        {MEASURES.map((m) => {
          const value = form.weights[m.key] ?? 0;
          const share = total > 0 ? ((parseFloat(value) || 0) / total) * 100 : 0;
          return (
            <div key={m.key} style={{
              display: 'flex', alignItems: 'center', gap: SPACING.md, padding: `${SPACING.xs} 0`,
              borderBottom: '1px solid rgba(255,255,255,0.06)',
            }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ color: COLORS.text.white, fontSize: FONT_SIZES.sm }}>{m.label}</div>
                <div style={hint}>{m.hint}</div>
              </div>
              <input
                type="number"
                min="0"
                step="1"
                value={value}
                onChange={(e) => setWeight(m.key, e.target.value)}
                style={input}
                aria-label={`${m.label} weight`}
              />
              <div style={{ width: 54, textAlign: 'right', color: share ? '#93C5FD' : 'rgba(255,255,255,0.4)', fontSize: FONT_SIZES.sm }}>
                {share ? `${share.toFixed(1)}%` : 'off'}
              </div>
            </div>
          );
        })}
        <div style={{ textAlign: 'right', marginTop: SPACING.sm, color: total > 0 ? COLORS.text.white : '#FCA5A5', fontSize: FONT_SIZES.sm }}>
          {total > 0 ? `Weights add up to ${total} → scaled to 100` : 'At least one measure needs a weight above 0'}
        </div>
      </div>

      <div style={card}>
        <h3 style={heading}>Deadlines</h3>
        <label style={{ display: 'flex', alignItems: 'center', gap: SPACING.md, marginBottom: SPACING.sm, color: COLORS.text.white, fontSize: FONT_SIZES.sm }}>
          <span style={{ flex: 1 }}>
            Monthly reports due within this many days after the month ends
          </span>
          <input type="number" min="0" value={form.report_deadline_days}
            onChange={(e) => setForm((f) => ({ ...f, report_deadline_days: e.target.value }))} style={input} />
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: SPACING.md, color: COLORS.text.white, fontSize: FONT_SIZES.sm }}>
          <span style={{ flex: 1 }}>
            Geo check-in grace after school start time (minutes)
            <div style={hint}>Only used when own attendance is switched on and a school has a start time.</div>
          </span>
          <input type="number" min="0" value={form.attendance_grace_minutes}
            onChange={(e) => setForm((f) => ({ ...f, attendance_grace_minutes: e.target.value }))} style={input} />
        </label>
      </div>

      <div style={card}>
        <h3 style={heading}>Bands</h3>
        {form.bands.map((b, idx) => (
          <div key={b.key} style={{ display: 'flex', alignItems: 'center', gap: SPACING.md, padding: `${SPACING.xs} 0` }}>
            <div style={{ width: 150 }}><BandPill band={b.key} label={b.label} /></div>
            <input type="text" value={b.label} onChange={(e) => setBand(idx, 'label', e.target.value)}
              style={{ ...input, width: 160, textAlign: 'left' }} aria-label="Band label" />
            <span style={hint}>from</span>
            <input type="number" min="0" max="100" value={b.min} onChange={(e) => setBand(idx, 'min', e.target.value)}
              style={input} aria-label={`${b.label} minimum`} />
          </div>
        ))}
        <div style={hint}>One band must start at 0.</div>
      </div>

      <div style={card}>
        <label style={{ display: 'flex', alignItems: 'center', gap: SPACING.sm, color: COLORS.text.white, fontSize: FONT_SIZES.sm, cursor: 'pointer' }}>
          <input type="checkbox" checked={form.show_rank_to_teachers}
            onChange={(e) => setForm((f) => ({ ...f, show_rank_to_teachers: e.target.checked }))} />
          Show teachers their position (e.g. "2nd of 6"). They never see other teachers' names or scores.
        </label>
      </div>

      {saveError && <div style={{ color: '#FCA5A5', marginBottom: SPACING.sm }}>{saveError}</div>}
      <div style={{ display: 'flex', alignItems: 'center', gap: SPACING.md, flexWrap: 'wrap' }}>
        <button
          type="button"
          onClick={save}
          disabled={saving || total <= 0}
          style={{
            padding: `${SPACING.sm} ${SPACING.xl}`, border: 'none', borderRadius: BORDER_RADIUS.lg,
            background: 'linear-gradient(135deg, #3b82f6 0%, #2563eb 100%)', color: '#FFFFFF',
            fontWeight: FONT_WEIGHTS.semibold, cursor: saving || total <= 0 ? 'not-allowed' : 'pointer',
            opacity: saving || total <= 0 ? 0.6 : 1, minHeight: 42,
          }}
        >
          {saving ? 'Saving...' : 'Save settings'}
        </button>
        {meta?.updated_at && (
          <span style={hint}>
            Last saved {new Date(meta.updated_at).toLocaleString('en-GB')}{meta.updated_by ? ` by ${meta.updated_by}` : ''}
          </span>
        )}
      </div>
    </div>
  );
}

export default PerformanceSettingsPanel;
