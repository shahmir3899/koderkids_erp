"""
REST endpoints for the guided reconciliation flow (see ai/reconciliation.py).
Admin only: these create transactions and can post a balance adjustment.
"""

import json
import logging
from decimal import Decimal, InvalidOperation

from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from finance.models import Account

from . import reconciliation as rec
from .column_mapping import SPREADSHEETS, MappingError
from .models import ReconciliationSession
from .undo import recorded, undo

logger = logging.getLogger(__name__)

SUPPORTED_FORMATS =['pdf', 'xlsx', 'xls', 'csv', 'png', 'jpg', 'jpeg']


class _AdminView(APIView):
    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if getattr(request.user, 'role', None) != 'Admin':
            raise PermissionDenied('Only admins can reconcile accounts.')

    def _session(self, pk):
        try:
            return ReconciliationSession.objects.select_related('account').get(pk=pk)
        except ReconciliationSession.DoesNotExist:
            raise NotFound('Reconciliation not found.')

    def _run(self, fn):
        try:
            return fn()
        except rec.ReconciliationError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)


class ReconcileStartView(_AdminView):
    """POST /api/ai/reconcile/start/  (multipart: file, account_id)"""
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        file = request.FILES.get('file')
        account_id = request.data.get('account_id')
        if not file:
            return Response({'error': 'No file provided.'}, status=status.HTTP_400_BAD_REQUEST)
        if not account_id:
            return Response({'error': 'Choose the account this statement belongs to.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            account = Account.objects.get(pk=account_id)
        except (Account.DoesNotExist, ValueError):
            return Response({'error': 'Account not found.'}, status=status.HTTP_404_NOT_FOUND)

        ext = file.name.rsplit('.', 1)[-1].lower() if '.' in file.name else ''
        if ext not in SUPPORTED_FORMATS:
            return Response({'error': f'Unsupported file type: {ext}. Supported: {", ".join(SUPPORTED_FORMATS)}'},
                            status=status.HTTP_400_BAD_REQUEST)

        mapping = request.data.get('mapping')
        try:
            if mapping:
                # The user picked the columns: no guessing.
                from .column_mapping import parse_mapped, read_grid
                if ext not in SPREADSHEETS:
                    return Response({'error': 'Choosing columns works for Excel and CSV files only.'},
                                    status=status.HTTP_400_BAD_REQUEST)
                parsed = parse_mapped(read_grid(file, ext), json.loads(mapping) if isinstance(mapping, str) else mapping)
            else:
                from .file_parser import BankStatementParser
                parsed = BankStatementParser().parse_file(file, ext)
        except MappingError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ImportError as e:
            return Response({'error': f'Missing dependency: {e}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.exception('Could not parse statement %s', file.name)
            return Response({'error': f'Failed to read the statement: {e}'}, status=status.HTTP_400_BAD_REQUEST)

        def go():
            session = rec.start_session(request.user, account, parsed, file.name)
            return Response(rec.serialize_session(session), status=status.HTTP_201_CREATED)
        try:
            return self._run(go)
        except Exception as e:
            # Without this an unexpected error became a bare HTML 500 and the wizard
            # could only show "Could not read the statement".
            logger.exception('Reconciliation start failed for %s (account %s)', file.name, account.pk)
            return Response(
                {'error': f'The statement was read ({len(parsed.get("transactions") or [])} rows) '
                          f'but matching it failed: {type(e).__name__}: {e}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class ReconcileColumnsView(_AdminView):
    """POST /api/ai/reconcile/columns/ (file) -> the sheet's columns, a few sample rows and a guessed mapping."""
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        file = request.FILES.get('file')
        if not file:
            return Response({'error': 'No file provided.'}, status=status.HTTP_400_BAD_REQUEST)
        ext = file.name.rsplit('.', 1)[-1].lower() if '.' in file.name else ''
        if ext not in SPREADSHEETS:
            return Response({'error': 'Choosing columns works for Excel and CSV files only.'},
                            status=status.HTTP_400_BAD_REQUEST)
        from .column_mapping import preview, read_grid
        try:
            grid = read_grid(file, ext)
        except ImportError as e:
            return Response({'error': f'Missing dependency: {e}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.exception('Could not read columns of %s', file.name)
            return Response({'error': f'Could not read the file: {e}'}, status=status.HTTP_400_BAD_REQUEST)
        if not grid:
            return Response({'error': 'The file is empty.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(preview(grid))


class ReconcileOpenView(_AdminView):
    """GET /api/ai/reconcile/open/?account_id=  -> latest unfinished session, or 204."""

    def get(self, request):
        qs = ReconciliationSession.objects.filter(status='open', user=request.user)
        if request.query_params.get('account_id'):
            qs = qs.filter(account_id=request.query_params['account_id'])
        session = qs.select_related('account').first()
        if not session:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(rec.serialize_session(session))


class ReconcileDetailView(_AdminView):
    """GET /api/ai/reconcile/<id>/"""

    def get(self, request, pk):
        return Response(rec.serialize_session(self._session(pk)))

    def delete(self, request, pk):
        """Discard an unfinished reconciliation. Entries already approved stay in the books."""
        session = self._session(pk)
        if session.status != 'open':
            return Response({'error': 'Only an unfinished reconciliation can be discarded.'},
                            status=status.HTTP_400_BAD_REQUEST)
        session.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ReconcileLineActionView(_AdminView):
    """POST /api/ai/reconcile/<id>/lines/<line_id>/<action>/  action = approve | skip | reopen | link"""
    parser_classes = [JSONParser]

    def post(self, request, pk, line_id, action):
        session = self._session(pk)

        def go():
            body = request.data if isinstance(request.data, dict) else {}
            if action == 'approve':
                rec.approve_line(session, line_id, body)
                if body.get('apply_to_similar') is True:
                    bulk = rec.approve_similar(session, line_id, body)
                    return Response({**rec.serialize_session(self._session(pk)), 'bulk_approved': bulk})
            elif action == 'skip':
                rec.skip_line(session, line_id)
            elif action == 'link':
                rec.link_line(session, line_id)
            elif action == 'reopen':
                rec.reopen_line(session, line_id)
            else:
                return Response({'error': 'Unknown action.'}, status=status.HTTP_400_BAD_REQUEST)
            return Response(rec.serialize_session(self._session(pk)))
        return self._run(go)


class ReconcileSkipEarlierView(_AdminView):
    """POST /api/ai/reconcile/<id>/skip-earlier/  -> skip all rows from before the sync point."""
    parser_classes = [JSONParser]

    def post(self, request, pk):
        session = self._session(pk)

        def go():
            skipped = rec.skip_earlier(session)
            return Response({**rec.serialize_session(self._session(pk)), 'skipped_earlier': skipped})
        return self._run(go)


class ReconcileBalanceAtView(_AdminView):
    """GET /api/ai/reconcile/<id>/balance-at/?date=YYYY-MM-DD -> the books' balance at the end of that day."""

    def get(self, request, pk):
        session = self._session(pk)
        from datetime import date as _date
        try:
            day = _date.fromisoformat(request.query_params.get('date', ''))
        except ValueError:
            return Response({'error': 'Give a date as YYYY-MM-DD.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'date': day.isoformat(),
                         'books_balance': float(rec.system_balance_as_of(session.account, day))})


class ReconcileFullReportView(_AdminView):
    """GET /api/ai/reconcile/<id>/full/ -> two-way comparison of the statement and the books (read-only)."""

    def get(self, request, pk):
        from .full_reconciliation import full_report
        return Response(full_report(self._session(pk)))


class ReconcileMergeView(_AdminView):
    """POST /api/ai/reconcile/<id>/merge/ {confirm: true, keep_id, remove_id, date?, category?, notes?}"""
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from .duplicates import merge_duplicate
        from .full_reconciliation import full_report
        session = self._session(pk)
        if request.data.get('confirm') is not True:
            return Response({'error': 'The merge must be explicitly confirmed.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            keep_id, remove_id = int(request.data['keep_id']), int(request.data['remove_id'])
        except (KeyError, TypeError, ValueError):
            return Response({'error': 'Choose which entry to keep.'}, status=status.HTTP_400_BAD_REQUEST)

        def go():
            with recorded(session, request.user, 'Merged a duplicate'):
                merge_duplicate(session, request.user, keep_id, remove_id, request.data)
            return Response(full_report(self._session(pk)))
        return self._run(go)


class ReconcileSplitView(_AdminView):
    """POST /api/ai/reconcile/<id>/split/ {confirm: true, keep: rows | entries, entry_ids: [..], rows: [{line_id, category, notes}]}"""
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from .full_reconciliation import full_report
        from .splits import merge_split
        session = self._session(pk)
        if request.data.get('confirm') is not True:
            return Response({'error': 'The merge must be explicitly confirmed.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            entry_ids = [int(i) for i in request.data['entry_ids']]
            rows = [{**r, 'line_id': int(r['line_id'])} for r in request.data['rows']]
        except (KeyError, TypeError, ValueError):
            return Response({'error': 'Choose the entries to merge.'}, status=status.HTTP_400_BAD_REQUEST)
        keep = request.data.get('keep')
        if keep not in ('rows', 'entries'):
            return Response({'error': 'Choose which entries to keep.'}, status=status.HTTP_400_BAD_REQUEST)

        def go():
            with recorded(session, request.user, 'Merged a split payment'):
                merge_split(session, request.user, entry_ids, rows, keep)
            return Response(full_report(self._session(pk)))
        return self._run(go)


class ReconcileDecideView(_AdminView):
    """
    POST /api/ai/reconcile/<id>/decide/ {kind: keep | not_duplicate, ids: [..], reason?, undo?}
    Remembers (or forgets) a decision about entries; the books are not changed.
    """
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from django.db.models import Q
        from finance.models import Transaction
        from .duplicates import memory_key
        from .full_reconciliation import full_report
        from .models import ReconciliationMemory
        session = self._session(pk)
        kind = request.data.get('kind')
        try:
            ids = sorted({int(i) for i in request.data.get('ids') or []})
        except (TypeError, ValueError):
            ids = []
        if kind not in ('keep', 'not_duplicate') or not ids or len(ids) > 10 or (kind == 'keep' and len(ids) != 1):
            return Response({'error': 'Choose the entries this is about.'}, status=status.HTTP_400_BAD_REQUEST)
        account = session.account
        if Transaction.objects.filter(Q(from_account=account) | Q(to_account=account), pk__in=ids).count() != len(ids):
            return Response({'error': 'That entry is not in this account.'}, status=status.HTTP_400_BAD_REQUEST)
        where = {'account': account, 'kind': kind, 'key': memory_key(ids)}
        if request.data.get('undo') is True:
            ReconciliationMemory.objects.filter(**where).delete()
        else:
            reason = str(request.data.get('reason') or '').strip()[:300]
            ReconciliationMemory.objects.update_or_create(
                **where, defaults={'data': {'reason': reason}, 'user': request.user})
        return Response(full_report(session))


class ReconcileBulkView(_AdminView):
    """
    POST /api/ai/reconcile/<id>/bulk/ {confirm: true, action, items: [..], reason?}
    action = merge_duplicates | merge_splits | add_rows | keep. Returns the full report plus ``bulk``.
    """
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from .bulk import LABELS, MAX_ITEMS, run_bulk
        from .full_reconciliation import full_report
        session = self._session(pk)
        action, items = request.data.get('action'), request.data.get('items')
        if request.data.get('confirm') is not True:
            return Response({'error': 'This must be explicitly confirmed.'}, status=status.HTTP_400_BAD_REQUEST)
        if action not in LABELS or not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
            return Response({'error': f'Choose between 1 and {MAX_ITEMS} items.'}, status=status.HTTP_400_BAD_REQUEST)

        def go():
            result = run_bulk(session, request.user, action, items, str(request.data.get('reason') or '').strip()[:300])
            return Response({**full_report(self._session(pk)), 'bulk': result})
        return self._run(go)


class ReconcileUndoView(_AdminView):
    """POST /api/ai/reconcile/<id>/undo/ {id: <history id>} -> the full report."""
    parser_classes = [JSONParser]

    def post(self, request, pk):
        from .full_reconciliation import full_report
        session = self._session(pk)
        try:
            log_id = int(request.data.get('id'))
        except (TypeError, ValueError):
            return Response({'error': 'Choose what to undo.'}, status=status.HTTP_400_BAD_REQUEST)

        def go():
            undo(session, request.user, log_id)
            return Response(full_report(self._session(pk)))
        return self._run(go)


class ReconcileLearnedView(_AdminView):
    """GET /api/ai/reconcile/learned/?account=<id> -> what is remembered for the account."""

    def get(self, request):
        from .learned import serialize_memory
        try:
            account = Account.objects.get(pk=request.query_params.get('account'))
        except (Account.DoesNotExist, ValueError):
            raise NotFound('Account not found.')
        return Response(serialize_memory(account))


class ReconcileForgetView(_AdminView):
    """DELETE /api/ai/reconcile/learned/<memory id>/ -> forget one; the books are not changed."""

    def delete(self, request, pk):
        from .models import ReconciliationMemory
        if not ReconciliationMemory.objects.filter(pk=pk).delete()[0]:
            raise NotFound('That was already deleted.')
        return Response(status=status.HTTP_204_NO_CONTENT)


class ReconcileAdjustView(_AdminView):
    """POST /api/ai/reconcile/<id>/adjust/  {confirm: true, expected_difference: "123.45"}"""
    parser_classes = [JSONParser]

    def post(self, request, pk):
        session = self._session(pk)
        if request.data.get('confirm') is not True:
            return Response({'error': 'The adjustment must be explicitly confirmed.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            expected = Decimal(str(request.data.get('expected_difference')))
        except (InvalidOperation, TypeError):
            return Response({'error': 'expected_difference is required.'}, status=status.HTTP_400_BAD_REQUEST)

        def go():
            with recorded(session, request.user, 'Added a balance adjustment'):
                rec.create_adjustment(session, expected, request.data.get('date'), str(request.data.get('reason') or ''))
            return Response(rec.serialize_session(self._session(pk)))
        return self._run(go)


class ReconcileCompleteView(_AdminView):
    """POST /api/ai/reconcile/<id>/complete/"""

    def post(self, request, pk):
        session = self._session(pk)

        def go():
            rec.complete_session(session)
            return Response(rec.serialize_session(self._session(pk)))
        return self._run(go)
