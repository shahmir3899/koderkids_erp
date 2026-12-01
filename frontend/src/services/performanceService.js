// ============================================
// PERFORMANCE SERVICE - teacher performance score API
// ============================================
// Location: src/services/performanceService.js
//
// Backend: backend/performance/ (see docs/SALARY_SLIP_PERFORMANCE_PLAN.md)
//   GET  /api/performance/?month=YYYY-MM | ?start=&end=   Admin: ranked list
//   GET  /api/performance/<teacherId>/?month=             Admin: one teacher + missed items
//   GET  /api/performance/my/?month=                      Teacher: own score
//   GET  /api/performance/config/  PUT                    Admin: settings
//   GET  /api/performance/explainer/                      Info-button content

import axios from 'axios';
import { API_URL } from '../utils/constants';
import { getAuthHeaders } from '../utils/authHelpers';

const BASE = `${API_URL}/api/performance`;

/** period: { month: 'YYYY-MM' } or { start: 'YYYY-MM-DD', end: 'YYYY-MM-DD' } */
const periodParams = (period = {}) => {
  if (period.start && period.end) return { start: period.start, end: period.end };
  if (period.month) return { month: period.month };
  return {};
};

const get = async (url, params) => {
  const response = await axios.get(url, { headers: getAuthHeaders(), params });
  return response.data;
};

export const performanceService = {
  fetchRanking: (period) => get(`${BASE}/`, periodParams(period)),
  fetchTeacher: (teacherId, period) => get(`${BASE}/${teacherId}/`, periodParams(period)),
  fetchMine: (period) => get(`${BASE}/my/`, periodParams(period)),
  fetchConfig: () => get(`${BASE}/config/`),
  fetchExplainer: () => get(`${BASE}/explainer/`),
  updateConfig: async (data) => {
    const response = await axios.put(`${BASE}/config/`, data, { headers: getAuthHeaders() });
    return response.data;
  },
};

/** Readable message from an API error. */
export const performanceErrorMessage = (err, fallback = 'Could not load performance data.') => {
  const data = err?.response?.data;
  if (data?.error) return data.error;
  if (data?.errors) {
    return Object.values(data.errors).flat().join(' ');
  }
  return fallback;
};

export default performanceService;
