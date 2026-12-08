// ============================================
// RECONCILE SERVICE
// API calls for the guided bank-statement reconciliation
// Location: frontend/src/services/reconcileService.js
// ============================================

import axios from 'axios';

const API_URL = process.env.REACT_APP_API_URL || 'http://localhost:8000';

// Same silent client idea as aiService: no global loader while the user reviews lines.
const client = axios.create({ baseURL: API_URL });

const authHeaders = () => {
  const token = localStorage.getItem('access');
  return token ? { Authorization: `Bearer ${token}` } : {};
};

const errorMessage = (error, fallback) =>
  error.response?.data?.error || error.response?.data?.detail || fallback;

const call = async (request, fallback) => {
  try {
    const response = await request();
    return { ok: true, data: response.data };
  } catch (error) {
    return { ok: false, error: errorMessage(error, fallback) };
  }
};

// Spreadsheets: the file's columns, sample rows and a guessed mapping, for the column picker.
export const getStatementColumns = (file) => {
  const form = new FormData();
  form.append('file', file);
  return call(
    () => client.post('/api/ai/reconcile/columns/', form, { headers: authHeaders() }),
    'Could not read the columns of this file'
  );
};

export const startReconciliation = (file, accountId, mapping = null) => {
  const form = new FormData();
  form.append('file', file);
  form.append('account_id', accountId);
  if (mapping) form.append('mapping', JSON.stringify(mapping));
  return call(
    () => client.post('/api/ai/reconcile/start/', form, { headers: authHeaders() }),
    'Could not read the statement'
  );
};

export const getOpenReconciliation = (accountId) =>
  call(
    () => client.get('/api/ai/reconcile/open/', { params: { account_id: accountId }, headers: authHeaders() }),
    'Could not check for an unfinished reconciliation'
  );

export const getReconciliation = (id) =>
  call(() => client.get(`/api/ai/reconcile/${id}/`, { headers: authHeaders() }), 'Could not load the reconciliation');

export const reconcileLineAction = (id, lineId, action, body = {}) =>
  call(
    () => client.post(`/api/ai/reconcile/${id}/lines/${lineId}/${action}/`, body, { headers: authHeaders() }),
    `Could not ${action} this line`
  );

// extra: {date, reason}
export const adjustReconciliation = (id, expectedDifference, extra = {}) =>
  call(
    () =>
      client.post(
        `/api/ai/reconcile/${id}/adjust/`,
        { ...extra, confirm: true, expected_difference: String(expectedDifference) },
        { headers: authHeaders() }
      ),
    'Could not create the adjustment'
  );

export const completeReconciliation = (id) =>
  call(() => client.post(`/api/ai/reconcile/${id}/complete/`, {}, { headers: authHeaders() }), 'Could not finish');

// Skip every row dated before the last entry already in the books.
export const skipEarlierRows = (id) =>
  call(() => client.post(`/api/ai/reconcile/${id}/skip-earlier/`, {}, { headers: authHeaders() }), 'Could not skip those rows');

// The books' balance for the session's account at the end of a day.
export const getBooksBalanceAt = (id, date) =>
  call(() => client.get(`/api/ai/reconcile/${id}/balance-at/`, { params: { date }, headers: authHeaders() }),
    'Could not read the balance in your books');

// Two-way comparison of the whole statement and the books.
export const getFullReport = (id) =>
  call(() => client.get(`/api/ai/reconcile/${id}/full/`, { headers: authHeaders() }), 'Could not run the full reconciliation');

// Merge two entries that are the same payment; returns the refreshed full report.
export const mergeDuplicate = (id, body) =>
  call(() => client.post(`/api/ai/reconcile/${id}/merge/`, { confirm: true, ...body }, { headers: authHeaders() }),
    'Could not merge these entries');

// Merge entries with the statement rows they add up to; returns the refreshed full report.
export const mergeSplit = (id, body) =>
  call(() => client.post(`/api/ai/reconcile/${id}/split/`, { confirm: true, ...body }, { headers: authHeaders() }),
    'Could not merge these entries');

// Remember (or undo) "keep this entry" / "these are separate payments"; returns the refreshed full report.
export const decideEntries = (id, body) =>
  call(() => client.post(`/api/ai/reconcile/${id}/decide/`, body, { headers: authHeaders() }), 'Could not save your choice');

// Do one action for many items; returns the refreshed full report plus bulk: {done, failed}.
export const bulkReconcile = (id, body) =>
  call(() => client.post(`/api/ai/reconcile/${id}/bulk/`, { confirm: true, ...body }, { headers: authHeaders() }),
    'Could not do this for the selected items');

// Undo a merge, bulk action or adjustment; returns the refreshed full report.
export const undoReconcile = (id, historyId) =>
  call(() => client.post(`/api/ai/reconcile/${id}/undo/`, { id: historyId }, { headers: authHeaders() }), 'Could not undo');

// What the agent remembers for an account, and forgetting one of those.
export const getLearned = (accountId) =>
  call(() => client.get('/api/ai/reconcile/learned/', { headers: authHeaders(), params: { account: accountId } }),
    'Could not load what was learned');
export const forgetLearned = (id) =>
  call(() => client.delete(`/api/ai/reconcile/learned/${id}/`, { headers: authHeaders() }), 'Could not delete');

export const discardReconciliation = (id) =>
  call(() => client.delete(`/api/ai/reconcile/${id}/`, { headers: authHeaders() }), 'Could not discard');

const reconcileService = {
  discardReconciliation,
  getFullReport,
  mergeDuplicate,
  mergeSplit,
  decideEntries,
  bulkReconcile,
  undoReconcile,
  getLearned,
  forgetLearned,
  skipEarlierRows,
  getBooksBalanceAt,
  getStatementColumns,
  startReconciliation,
  getOpenReconciliation,
  getReconciliation,
  reconcileLineAction,
  adjustReconciliation,
  completeReconciliation,
};

export default reconcileService;
