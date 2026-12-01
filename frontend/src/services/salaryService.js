// ============================================
// SALARY SERVICE - API calls for salary slips
// ============================================
// Location: src/services/salaryService.js

import axios from 'axios';
import { getAuthHeaders } from '../api';

const API_BASE_URL = process.env.REACT_APP_API_URL;

export const salaryService = {
  // ============================================
  // TEACHER/EMPLOYEE DATA
  // ============================================

  // Fetch all teachers for dropdown (Admin only)
  fetchTeachers: async () => {
    const response = await axios.get(
      `${API_BASE_URL}/employees/teachers/`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  /**
   * Fetch current user's salary data (Self-Service)
   * Available to: Teacher, BDM, Admin
   * @returns {Promise<Object>} { user, profile, schools, earnings, deductions }
   */
  fetchMySalaryData: async () => {
    const response = await axios.get(
      `${API_BASE_URL}/employees/my-salary-data/`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  // Fetch default salary period dates
  fetchDefaultDates: async () => {
    const response = await axios.get(
      `${API_BASE_URL}/employees/default-dates/`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  // Fetch specific teacher's profile
  fetchTeacherProfile: async (teacherId) => {
    const response = await axios.get(
      `${API_BASE_URL}/employees/teacher/${teacherId}/`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  // ============================================
  // SALARY SLIP HISTORY
  // ============================================

  /**
   * Fetch salary slip history (list)
   * @param {Object} filters - Optional filters: { teacher_id, from_date, till_date }
   * @returns {Promise<Array>} List of salary slips
   */
  fetchSalarySlips: async (filters = {}) => {
    const params = new URLSearchParams();
    if (filters.teacher_id) params.append('teacher_id', filters.teacher_id);
    if (filters.from_date) params.append('from_date', filters.from_date);
    if (filters.till_date) params.append('till_date', filters.till_date);
    if (filters.month) params.append('month', filters.month);

    const queryString = params.toString();
    const url = `${API_BASE_URL}/employees/salary-slips/${queryString ? `?${queryString}` : ''}`;

    const response = await axios.get(url, { headers: getAuthHeaders() });
    return response.data;
  },

  /**
   * Fetch a specific salary slip by ID
   * @param {number} slipId - Salary slip ID
   * @returns {Promise<Object>} Full salary slip data
   */
  fetchSalarySlipById: async (slipId) => {
    const response = await axios.get(
      `${API_BASE_URL}/employees/salary-slips/${slipId}/`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  /**
   * Default month for a new slip: the month after the employee's latest slip
   * (current month if they have none).
   * @param {number|string} teacherId
   * @returns {Promise<{teacher:number, month:string, last_slip_month:string|null}>}
   */
  fetchNextSalaryMonth: async (teacherId) => {
    const response = await axios.get(
      `${API_BASE_URL}/employees/salary-slips/next-month/?teacher_id=${encodeURIComponent(teacherId)}`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  /**
   * Preview monitoring visit rows for a salary period.
   * @param {number} teacherId
   * @param {string} fromDate - YYYY-MM-DD
   * @param {string} tillDate - YYYY-MM-DD
   */
  fetchMonitoringLinesPreview: async (teacherId, fromDate, tillDate) => {
    const params = new URLSearchParams();
    if (teacherId) params.append('teacher_id', teacherId);
    if (fromDate) params.append('from_date', fromDate);
    if (tillDate) params.append('till_date', tillDate);

    const response = await axios.get(
      `${API_BASE_URL}/employees/salary-slips/monitoring-lines/?${params.toString()}`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  /**
   * Preview working days (default all present) for a salary period, derived
   * from the union of the teacher's assigned schools' weekly class days.
   * @param {number} teacherId
   * @param {string} fromDate - YYYY-MM-DD
   * @param {string} tillDate - YYYY-MM-DD
   */
  fetchWorkingDaysPreview: async (teacherId, fromDate, tillDate) => {
    const params = new URLSearchParams();
    if (teacherId) params.append('teacher_id', teacherId);
    if (fromDate) params.append('from_date', fromDate);
    if (tillDate) params.append('till_date', tillDate);

    const response = await axios.get(
      `${API_BASE_URL}/employees/salary-slips/working-days/?${params.toString()}`,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  /**
   * Save salary slip to database (Admin only)
   * Creates new or updates existing slip for same teacher/period
   * @param {Object} slipData - Complete salary slip data
   * @returns {Promise<Object>} Saved salary slip
   */
  saveSalarySlip: async (slipData) => {
    const response = await axios.post(
      `${API_BASE_URL}/employees/salary-slips/create/`,
      slipData,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  /**
   * Update an existing salary slip (Admin only)
   * @param {number} slipId - Salary slip ID
   * @param {Object} slipData - Updated salary slip data
   * @returns {Promise<Object>} Updated salary slip
   */
  updateSalarySlip: async (slipId, slipData) => {
    const response = await axios.put(
      `${API_BASE_URL}/employees/salary-slips/${slipId}/`,
      slipData,
      { headers: getAuthHeaders() }
    );
    return response.data;
  },

  /**
   * Delete a salary slip
   * @param {number} slipId - Salary slip ID
   * @returns {Promise<void>}
   */
  deleteSalarySlip: async (slipId) => {
    await axios.delete(
      `${API_BASE_URL}/employees/salary-slips/${slipId}/`,
      { headers: getAuthHeaders() }
    );
  },
};