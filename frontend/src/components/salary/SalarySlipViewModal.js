// ============================================
// SALARY SLIP VIEW MODAL - read-only view of a saved slip
// ============================================
// Location: src/components/salary/SalarySlipViewModal.js
//
// Fetches a saved slip by id and shows it exactly as saved (from its own
// snapshots), with Download PDF. Does not touch the generator form; the
// optional "Load into form" action hands off to the page for editing.

import React, { useEffect, useState, useCallback, useMemo } from 'react';
import { createPortal } from 'react-dom';
import { toast } from 'react-toastify';
import { salaryService } from '../../services/salaryService';
import { PDFGenerator } from '../../utils/pdfGenerator';
import { slipToSlipData, salarySlipFilename } from '../../utils/salarySlipHelpers';
import { SalarySlipPreview } from './SalarySlipPreview';
import { MeasureBreakdown, PerformanceSummary, SMALL_TEXT } from '../performance/PerformanceParts';
import { LoadingSpinner } from '../common/ui/LoadingSpinner';
import {
  COLORS,
  SPACING,
  FONT_SIZES,
  FONT_WEIGHTS,
  BORDER_RADIUS,
  TRANSITIONS,
} from '../../utils/designConstants';

const styles = {
  overlay: {
    position: 'fixed',
    inset: 0,
    backgroundColor: 'rgba(0, 0, 0, 0.75)',
    backdropFilter: 'blur(8px)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    zIndex: 2000,
    padding: SPACING.md,
  },
  box: {
    background: 'linear-gradient(135deg, rgba(30, 30, 60, 0.97) 0%, rgba(20, 20, 40, 0.98) 100%)',
    border: '1px solid rgba(255, 255, 255, 0.15)',
    borderRadius: BORDER_RADIUS.xl,
    padding: SPACING.lg,
    width: '100%',
    maxWidth: '760px',
    maxHeight: '92vh',
    display: 'flex',
    flexDirection: 'column',
    boxShadow: '0 25px 50px -12px rgba(0, 0, 0, 0.5)',
  },
  header: {
    display: 'flex',
    alignItems: 'flex-start',
    justifyContent: 'space-between',
    gap: SPACING.md,
    marginBottom: SPACING.md,
  },
  title: {
    color: COLORS.text.white,
    fontSize: FONT_SIZES.lg,
    fontWeight: FONT_WEIGHTS.bold,
    margin: 0,
  },
  subtitle: {
    color: COLORS.text.whiteSubtle,
    fontSize: FONT_SIZES.xs,
    marginTop: '4px',
  },
  closeX: {
    background: 'transparent',
    border: 'none',
    color: COLORS.text.white,
    fontSize: '22px',
    lineHeight: 1,
    cursor: 'pointer',
    padding: '4px 8px',
  },
  body: {
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
  },
  footer: {
    display: 'flex',
    flexWrap: 'wrap',
    gap: SPACING.sm,
    marginTop: SPACING.md,
    justifyContent: 'flex-end',
  },
  button: {
    padding: `${SPACING.sm} ${SPACING.lg}`,
    border: 'none',
    borderRadius: BORDER_RADIUS.lg,
    color: COLORS.text.white,
    cursor: 'pointer',
    fontSize: FONT_SIZES.sm,
    fontWeight: FONT_WEIGHTS.semibold,
    transition: `all ${TRANSITIONS.normal}`,
    minHeight: '40px',
  },
  primary: {
    background: 'linear-gradient(135deg, #3b82f6 0%, #2563eb 100%)',
  },
  secondary: {
    background: 'rgba(96, 165, 250, 0.25)',
    color: '#93C5FD',
  },
  cancel: {
    background: 'rgba(107, 114, 128, 0.3)',
    border: '1px solid rgba(255, 255, 255, 0.1)',
  },
  disabled: {
    opacity: 0.6,
    cursor: 'not-allowed',
  },
  error: {
    color: '#FCA5A5',
    textAlign: 'center',
    padding: SPACING.xl,
  },
};

export function SalarySlipViewModal({ slipId, onClose, onLoad }) {
  const [slip, setSlip] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setSlip(null);
    setLoadError(null);
    salaryService.fetchSalarySlipById(slipId)
      .then((data) => { if (!cancelled) setSlip(data); })
      .catch((err) => {
        if (cancelled) return;
        console.error('Error loading salary slip:', err);
        setLoadError(err?.response?.data?.error || 'Could not load this salary slip.');
      });
    return () => { cancelled = true; };
  }, [slipId]);

  // Close on Escape (unless a download is in progress)
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape' && !downloading) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, downloading]);

  const slipData = useMemo(() => (slip ? slipToSlipData(slip) : null), [slip]);

  const handleDownload = useCallback(async () => {
    if (!slipData) return;
    setDownloading(true);
    try {
      const pdfGen = new PDFGenerator({
        lineSpacing: slipData.lineSpacing,
        backgroundImage: '/bg.png',
        companyName: slipData.companyName,
      });
      const blob = await pdfGen.generateSalarySlipPDF(slipData);
      PDFGenerator.downloadPDF(blob, salarySlipFilename(slipData.name, slipData.fromDate));
    } catch (err) {
      console.error('PDF generation error:', err);
      toast.error(`Failed to generate PDF: ${err.message}`);
    } finally {
      setDownloading(false);
    }
  }, [slipData]);

  // Portal to <body> so page-level stacking contexts (e.g. the floating
  // nav button) can't sit on top of the modal.
  return createPortal(
    <div
      style={styles.overlay}
      onClick={downloading ? undefined : onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Salary slip"
    >
      <div style={styles.box} onClick={(e) => e.stopPropagation()}>
        <div style={styles.header}>
          <div>
            <h3 style={styles.title}>
              {slip ? `${slip.employee_name} — ${slip.period_display}` : 'Salary Slip'}
            </h3>
            {slip && (
              <div style={styles.subtitle}>
                Saved {new Date(slip.updated_at || slip.generated_at).toLocaleString('en-GB', {
                  day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
                })}
                {slip.generated_by_name ? ` by ${slip.generated_by_name}` : ''}
              </div>
            )}
          </div>
          <button
            type="button"
            style={styles.closeX}
            onClick={onClose}
            disabled={downloading}
            aria-label="Close"
          >
            ×
          </button>
        </div>

        <div style={styles.body}>
          {loadError ? (
            <div style={styles.error}>{loadError}</div>
          ) : !slipData ? (
            <LoadingSpinner size="medium" message="Loading salary slip..." />
          ) : (
            <>
              <SalarySlipPreview data={slipData} maxHeight="none" />
              {slip.performance_snapshot?.teacher && (
                <div style={{
                  marginTop: SPACING.lg, padding: SPACING.md, borderRadius: BORDER_RADIUS.lg,
                  border: '1px solid rgba(255,255,255,0.12)', background: 'rgba(255,255,255,0.04)',
                }}>
                  <div style={{ color: COLORS.text.white, fontWeight: FONT_WEIGHTS.bold, marginBottom: SPACING.sm }}>
                    📈 Performance (saved with this slip)
                  </div>
                  <PerformanceSummary
                    row={slip.performance_snapshot.teacher}
                    period={slip.performance_snapshot.period}
                    showRank={!!onLoad}
                  />
                  <div style={{ marginTop: SPACING.md }}>
                    <MeasureBreakdown measures={slip.performance_snapshot.teacher.measures} showMissed />
                  </div>
                  <div style={{ fontSize: SMALL_TEXT, color: 'rgba(255,255,255,0.5)', marginTop: SPACING.sm }}>
                    Printed on the PDF for information — it does not change pay.
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        <div style={styles.footer}>
          {onLoad && slip && (
            <button
              type="button"
              style={{ ...styles.button, ...styles.secondary }}
              onClick={() => onLoad(slip.id)}
              disabled={downloading}
              title="Open this slip in the generator to edit it"
            >
              Load into form
            </button>
          )}
          <button
            type="button"
            style={{ ...styles.button, ...styles.cancel }}
            onClick={onClose}
            disabled={downloading}
          >
            Close
          </button>
          <button
            type="button"
            style={{ ...styles.button, ...styles.primary, ...((!slipData || downloading) ? styles.disabled : {}) }}
            onClick={handleDownload}
            disabled={!slipData || downloading}
          >
            {downloading ? 'Generating PDF...' : '📥 Download PDF'}
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}

export default SalarySlipViewModal;
