from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.exceptions import ValidationError
from .permissions import IsAdminUser
from django.utils.timezone import now
from django.db.models import Sum, Q, Count, F
from rest_framework.response import Response
from rest_framework.decorators import api_view, action
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from django.core.cache import cache
from .models import ADJUSTMENT_CATEGORIES, CategoryEntry, Transaction, Loan, Account
from .serializers import CategoryEntrySerializer, TransactionSerializer, LoanSerializer, AccountSerializer, BulkTransactionSerializer
from dateutil.relativedelta import relativedelta
from django.db.models.functions import TruncMonth
from datetime import datetime, timedelta
from decimal import Decimal
from .models import Transaction, Account
from students.models import School
from django.db import transaction as db_transaction
import hashlib


# Custom pagination class for transaction APIs
class StandardResultsSetPagination(LimitOffsetPagination):
    default_limit = 50  # Default to 50 transactions per page
    max_limit = 1000    # Maximum limit to prevent excessive data fetching


class TransactionViewSetMixin:
    """
    Mixin providing common transaction filtering logic.
    Uses select_related to prevent N+1 queries on account/school names.
    """
    serializer_class = TransactionSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    transaction_type = None  # Override in subclass

    def get_queryset(self):
        """Filter transactions with optimized query using select_related."""
        queryset = Transaction.objects.filter(
            transaction_type=self.transaction_type
        ).select_related(
            'from_account', 'to_account', 'school'
        ).order_by("-date")

        # Apply common filters
        params = self.request.query_params

        school_id = params.get("school")
        if school_id and school_id.lower() != "all":
            try:
                school_id_int = int(school_id)
                queryset = queryset.filter(school_id=school_id_int)
            except (ValueError, TypeError):
                raise ValidationError({'school': 'Invalid school ID. Must be a number.'})

        if category := params.get("category"):
            queryset = queryset.filter(category=category)

        if date_gte := params.get("date__gte"):
            try:
                datetime.strptime(date_gte, '%Y-%m-%d')
                queryset = queryset.filter(date__gte=date_gte)
            except ValueError:
                raise ValidationError({'date__gte': 'Invalid date format. Use YYYY-MM-DD'})

        if date_lte := params.get("date__lte"):
            try:
                datetime.strptime(date_lte, '%Y-%m-%d')
                queryset = queryset.filter(date__lte=date_lte)
            except ValueError:
                raise ValidationError({'date__lte': 'Invalid date format. Use YYYY-MM-DD'})

        return queryset


# Income ViewSet
class IncomeViewSet(TransactionViewSetMixin, ModelViewSet):
    """Handles all income-related transactions with pagination."""
    transaction_type = "Income"


# Expense ViewSet
class ExpenseViewSet(TransactionViewSetMixin, ModelViewSet):
    """Handles all expense-related transactions with pagination."""
    transaction_type = "Expense"


# Transfer ViewSet
class TransferViewSet(TransactionViewSetMixin, ModelViewSet):
    """Handles all money transfers with pagination."""
    transaction_type = "Transfer"


# ============================================
# UNIFIED TRANSACTION VIEWSET (Alternative)
# ============================================
class UnifiedTransactionViewSet(ModelViewSet):
    """
    Single ViewSet handling all transaction types via URL parameter.
    URL: /api/transactions/<type>/ where type is 'income', 'expense', or 'transfer'

    Benefits:
    - Single endpoint for all transaction operations
    - Reduced code duplication
    - Supports bulk operations
    """
    serializer_class = TransactionSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination

    TYPE_MAP = {
        'income': 'Income',
        'expense': 'Expense',
        'transfer': 'Transfer',
        'transfers': 'Transfer',
    }

    def get_transaction_type(self):
        """Get transaction type from URL kwargs."""
        url_type = self.kwargs.get('transaction_type', '').lower()
        return self.TYPE_MAP.get(url_type)

    def get_queryset(self):
        """Filter by transaction type from URL with optimized query."""
        txn_type = self.get_transaction_type()
        if not txn_type:
            return Transaction.objects.none()

        queryset = Transaction.objects.filter(
            transaction_type=txn_type
        ).select_related(
            'from_account', 'to_account', 'school'
        ).order_by("-date")

        params = self.request.query_params

        if school_id := params.get("school"):
            if school_id.lower() != "all":
                queryset = queryset.filter(school_id=school_id)

        if category := params.get("category"):
            queryset = queryset.filter(category=category)

        if date_gte := params.get("date__gte"):
            queryset = queryset.filter(date__gte=date_gte)

        if date_lte := params.get("date__lte"):
            queryset = queryset.filter(date__lte=date_lte)

        return queryset

    def perform_create(self, serializer):
        """Set transaction type from URL on create."""
        txn_type = self.get_transaction_type()
        serializer.save(transaction_type=txn_type)

    @action(detail=False, methods=['post'], url_path='bulk')
    def bulk_create(self, request, transaction_type=None):
        """
        Create multiple transactions in a single request.

        POST /api/transactions/<type>/bulk/
        Body: { "transactions": [...] }

        Benefits:
        - Single DB transaction for all creates
        - Reduced network overhead
        - Atomic: all succeed or all fail
        """
        txn_type = self.get_transaction_type()
        if not txn_type:
            return Response(
                {"error": "Invalid transaction type"},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = BulkTransactionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        transactions_data = serializer.validated_data.get('transactions', [])
        if not transactions_data:
            return Response(
                {"error": "No transactions provided"},
                status=status.HTTP_400_BAD_REQUEST
            )

        created = []
        errors = []

        with db_transaction.atomic():
            for idx, txn_data in enumerate(transactions_data):
                txn_data['transaction_type'] = txn_type
                txn_serializer = TransactionSerializer(data=txn_data)

                if txn_serializer.is_valid():
                    txn = txn_serializer.save()
                    created.append(txn_serializer.data)
                else:
                    errors.append({
                        "index": idx,
                        "errors": txn_serializer.errors
                    })
                    # Rollback on any error
                    if errors:
                        raise Exception("Validation errors in bulk create")

        # Invalidate caches
        cache.delete('finance_summary')
        cache.delete('loan_summary')

        return Response({
            "created": len(created),
            "transactions": created
        }, status=status.HTTP_201_CREATED)

# Loan ViewSet
class LoanViewSet(ModelViewSet):
    queryset = Loan.objects.all().order_by('-due_date')
    serializer_class = LoanSerializer
    permission_classes = [IsAuthenticated, IsAdminUser]

# Account ViewSet
class AccountViewSet(ModelViewSet):
    queryset = Account.objects.all().order_by('account_name')
    serializer_class = AccountSerializer
    permission_classes = [IsAuthenticated, IsAdminUser]

    def create(self, request, *args, **kwargs):
        """Ensure new accounts start with zero balance."""
        request.data["current_balance"] = 0
        return super().create(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        """Refuse to delete an account that still has transactions (they would lose their account)."""
        account = self.get_object()
        used = Transaction.objects.filter(Q(from_account=account) | Q(to_account=account)).count()
        if used:
            return Response(
                {"error": f'"{account.account_name}" has {used} transaction(s). Delete or move them first.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)


def _ledger_delta(txn, account_ids):
    """Net effect of a transaction on the given set of accounts (mirrors Transaction._apply_balance_changes)."""
    amt = txn.amount
    f, t = txn.from_account_id, txn.to_account_id
    if txn.category in ("Loan Received", "Loan Paid") and f and t:
        pairs = ((f, -amt), (t, amt))
    elif txn.transaction_type == "Income" and t:
        pairs = ((t, amt),)
    elif txn.transaction_type == "Expense" and f:
        pairs = ((f, -amt),)
    elif txn.transaction_type == "Transfer" and f and t:
        pairs = ((f, -amt), (t, amt))
    else:
        pairs = ()
    return sum((d for acc, d in pairs if acc in account_ids), Decimal("0"))


def _build_ledger(params):
    """
    Shared by the ledger screen and its Excel export so both always show the same numbers.
    params: account ('all' or an id), optional start_date / end_date (YYYY-MM-DD).
    """
    account_param = params.get("account", "all") or "all"
    if account_param == "all":
        account_ids = set(Account.objects.exclude(account_type="Person").values_list("id", flat=True))
    else:
        try:
            account_ids = {int(account_param)}
        except (TypeError, ValueError):
            raise ValidationError({"account": "Must be 'all' or an account id."})
    start = params.get("start_date") or None
    end = params.get("end_date") or None
    for key, val in (("start_date", start), ("end_date", end)):
        if val:
            try:
                datetime.strptime(val, "%Y-%m-%d")
            except ValueError:
                raise ValidationError({key: "Use YYYY-MM-DD."})

    txns = (Transaction.objects
            .filter(Q(from_account_id__in=account_ids) | Q(to_account_id__in=account_ids))
            .select_related("from_account", "to_account", "school")
            .order_by(F("date").asc(nulls_first=True), "id"))
    if end:
        txns = txns.filter(date__lte=end)

    balance = Decimal("0")
    opening = Decimal("0")
    rows = []
    total_dep = total_wd = Decimal("0")
    for txn in txns:
        delta = _ledger_delta(txn, account_ids)
        if delta == 0:
            continue
        balance += delta
        if start and (txn.date is None or str(txn.date) < start):
            opening = balance
            continue
        dep = delta if delta > 0 else Decimal("0")
        wd = -delta if delta < 0 else Decimal("0")
        total_dep += dep
        total_wd += wd
        rows.append({
            "id": txn.id,
            "date": txn.date,
            "type": txn.transaction_type,
            "category": txn.category,
            "from_account": txn.from_account.account_name if txn.from_account else None,
            "to_account": txn.to_account.account_name if txn.to_account else None,
            "school": txn.school.name if txn.school else None,
            # Ids and the raw amount let the ledger edit an entry in place.
            "from_account_id": txn.from_account_id,
            "to_account_id": txn.to_account_id,
            "school_id": txn.school_id,
            "amount": float(txn.amount),
            "notes": txn.notes,
            "withdrawal": float(wd),
            "deposit": float(dep),
            "balance": float(balance),
        })
    return {
        "opening_balance": float(opening),
        "closing_balance": float(balance),
        "total_deposit": float(total_dep),
        "total_withdrawal": float(total_wd),
        "rows": rows,
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsAdminUser])
def ledger(request):
    """
    Combined ledger: withdrawal / deposit / running balance.
    ?account=all (default: all Cash + Bank accounts) or an account id; optional start_date, end_date (YYYY-MM-DD).
    Movements between accounts in the same view cancel out and are skipped.
    """
    return Response(_build_ledger(request.query_params))


def _ledger_description(r):
    if r["type"] == "Transfer":
        return f"Transfer {r['from_account'] or ''} → {r['to_account'] or ''}"
    return r["category"] or ""


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsAdminUser])
def ledger_export(request):
    """Same query params as /ledger/; returns the ledger as an .xlsx file."""
    from io import BytesIO
    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    params = request.query_params
    data = _build_ledger(params)
    account_param = params.get("account", "all") or "all"
    if account_param == "all":
        account_name = "All Cash + Bank accounts (combined)"
    else:
        acc = Account.objects.filter(id=int(account_param)).first()
        account_name = acc.account_name if acc else f"Account {account_param}"
    start = params.get("start_date") or ""
    end = params.get("end_date") or ""
    if start and end:
        range_text = f"{start} to {end}"
    elif start or end:
        range_text = f"From {start}" if start else f"Up to {end}"
    else:
        range_text = "All time"

    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    money = "#,##0.##;-#,##0.##;0"
    bold = Font(bold=True)
    thin = Side(style="thin", color="BBBBBB")

    ws.append(["Ledger - Withdrawal / Deposit / Balance"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Account", account_name])
    ws.append(["Period", range_text])
    ws.append(["Generated", now().strftime("%Y-%m-%d %H:%M")])
    for r in range(2, 5):
        ws.cell(row=r, column=1).font = bold
    ws.append([])

    headers = ["Date", "Type", "Description", "Account", "School", "Notes", "Withdrawal", "Deposit", "Balance"]
    ws.append(headers)
    header_row = ws.max_row
    for col in range(1, len(headers) + 1):
        c = ws.cell(row=header_row, column=col)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1E143C")
        c.alignment = Alignment(horizontal="right" if col >= 7 else "left")
        c.border = Border(bottom=thin)

    if start:
        ws.append([datetime.strptime(start, "%Y-%m-%d").date(), "", "Opening balance", "", "", "", None, None,
                   data["opening_balance"]])
        ws.cell(row=ws.max_row, column=3).font = Font(italic=True)

    for r in data["rows"]:
        acct = "" if r["type"] == "Transfer" else (r["to_account"] or r["from_account"] or "")
        ws.append([
            r["date"], r["type"], _ledger_description(r), acct, r["school"] or "", r["notes"] or "",
            r["withdrawal"] or None, r["deposit"] or None, r["balance"],
        ])

    ws.append(["", "", "Totals / Closing balance", "", "", "",
               data["total_withdrawal"], data["total_deposit"], data["closing_balance"]])
    total_row = ws.max_row
    for col in range(1, len(headers) + 1):
        c = ws.cell(row=total_row, column=col)
        c.font = bold
        c.border = Border(top=thin)

    for row in ws.iter_rows(min_row=header_row + 1, max_row=total_row):
        row[0].number_format = "yyyy-mm-dd"
        for c in row[6:9]:
            c.number_format = money

    if account_param == "all":
        ws.append([])
        ws.append(["Combined view skips transfers between your own Cash/Bank accounts (they don't change the total)."])
        ws.cell(row=ws.max_row, column=1).font = Font(italic=True, color="666666")

    for col, width in zip("ABCDEFGHI", (12, 10, 34, 18, 30, 34, 14, 14, 14)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)

    buf = BytesIO()
    wb.save(buf)
    safe = "".join(ch if ch.isalnum() else "-" for ch in account_name.split(" (")[0]).strip("-")
    period = f"{start or 'start'}_to_{end or 'today'}" if (start or end) else "All-Time"
    filename = f"Ledger_{safe}_{period}.xlsx"
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    resp["Access-Control-Expose-Headers"] = "Content-Disposition"
    return resp

@api_view(["GET"])
def finance_summary(request):
    """Live summary of income, expenses, loans, and account balances (never cached)."""
    # Aggregate straight from the ledger
    total_income = Transaction.objects.filter(
        transaction_type="Income"
    ).exclude(category="Transfer").exclude(category__in=ADJUSTMENT_CATEGORIES).aggregate(total=Sum("amount"))["total"] or 0

    total_loans_received = Transaction.objects.filter(
        transaction_type="Income", category="Loan Received"
    ).aggregate(Sum("amount"))["amount__sum"] or 0

    income = total_income - total_loans_received

    expenses = Transaction.objects.filter(
        transaction_type="Expense"
    ).exclude(category="Transfer").exclude(category__in=ADJUSTMENT_CATEGORIES).aggregate(total=Sum("amount"))["total"] or 0

    total_loans_paid = Transaction.objects.filter(
        transaction_type="Expense", category="Loan Paid"
    ).aggregate(Sum("amount"))["amount__sum"] or 0
    loans = total_loans_received - total_loans_paid

    accounts = Account.objects.order_by("account_name").values("id", "account_name", "account_type", "current_balance")

    summary = {
        "income": income,
        "expenses": expenses,
        "loans": loans,
        "accounts": list(accounts),
    }

    return Response(summary)

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def category_entries(request):
    if request.method == 'GET':
        category_type = request.GET.get('type')
        if category_type not in ['income', 'expense']:
            return Response({"error": "Missing or invalid type (income/expense)"}, status=400)

        categories = CategoryEntry.objects.filter(category_type=category_type).order_by('name')
        serializer = CategoryEntrySerializer(categories, many=True)
        return Response(serializer.data)

    elif request.method == 'POST':
        serializer = CategoryEntrySerializer(data=request.data)
        if serializer.is_valid():
            serializer.save(created_by=request.user)
            return Response(serializer.data, status=201)
        return Response(serializer.errors, status=400)

@api_view(["GET"])
def account_balances(request):
    """Returns the current balance for all accounts using stored balances."""
    accounts = Account.objects.all()
    serializer = AccountSerializer(accounts, many=True)
    return Response(serializer.data)





@api_view(['GET'])
def loan_summary(request):
    """Live summarized loan data for all lenders (never cached)."""
    lenders = Transaction.objects.filter(
        transaction_type="Income",
        category="Loan Received"
    ).values_list("from_account_id", flat=True).distinct()

    persons = Account.objects.filter(id__in=lenders)
    summary_data = []

    for person in persons:
        total_received = Transaction.objects.filter(
            transaction_type="Income",
            category="Loan Received",
            from_account_id=person.id
        ).aggregate(Sum("amount"))["amount__sum"] or 0

        total_paid = Transaction.objects.filter(
            transaction_type="Expense",
            category="Loan Paid",
            to_account_id=person.id
        ).aggregate(Sum("amount"))["amount__sum"] or 0

        balance_outstanding = total_received - total_paid

        summary_data.append({
            "person": person.account_name,
            "total_received": total_received,
            "total_paid": total_paid,
            "balance_outstanding": balance_outstanding
        })

    return Response(summary_data)





# ============================================
# 1. MONTHLY TRENDS
# ============================================
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def monthly_trends(request):
    """
    Get monthly trends for income vs expenses.
    Query params:
    - period: '3months', '6months', or 'custom' (default: '6months')
    - start_date: YYYY-MM-DD (required if period='custom')
    - end_date: YYYY-MM-DD (required if period='custom')
    - school: school_id (optional filter)
    """
    period = request.GET.get('period', '6months')
    school_id = request.GET.get('school')
    end_date = datetime.now().date()  # Use current date; in production, this would be Dec 15, 2025, if mocked

    # Determine date range and months_back
    if period == '3months':
        months_back = 3
    elif period == '6months':
        months_back = 6
    elif period == 'custom':
        start_date_str = request.GET.get('start_date')
        end_date_str = request.GET.get('end_date')
        if not start_date_str or not end_date_str:
            return Response({'error': 'start_date and end_date are required for custom period'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            if start_date > end_date:
                return Response({'error': 'start_date must be before end_date'}, status=status.HTTP_400_BAD_REQUEST)
        except ValueError:
            return Response({'error': 'Invalid date format. Use YYYY-MM-DD'}, status=status.HTTP_400_BAD_REQUEST)
    else:
        return Response({'error': 'Invalid period. Use 3months, 6months, or custom'}, status=status.HTTP_400_BAD_REQUEST)

    # For non-custom periods, calculate start_date (first day of the month N months back)
    if period != 'custom':
        start_date = (end_date - relativedelta(months=months_back - 1)).replace(day=1)

    # Generate complete list of months in the range (starting from the first of each month)
    current = start_date.replace(day=1)
    months = []
    while current <= end_date:
        months.append(current)
        current += relativedelta(months=1)

    # Base queryset for transactions in the date range
    transactions_qs = Transaction.objects.filter(
        date__gte=start_date, date__lte=end_date).exclude(category__in=ADJUSTMENT_CATEGORIES)
    if school_id:
        transactions_qs = transactions_qs.filter(school_id=school_id)

    # Aggregate by month: gross income/expenses, loan received/paid
    aggregated = transactions_qs.annotate(
        month=TruncMonth('date')
    ).values('month').annotate(
        gross_income=Sum('amount', filter=Q(transaction_type='Income')),
        gross_expenses=Sum('amount', filter=Q(transaction_type='Expense')),
        loan_received=Sum('amount', filter=Q(transaction_type='Income', category='Loan Received')),
        loan_paid=Sum('amount', filter=Q(transaction_type='Expense', category='Loan Paid')),
    ).order_by('month')

    # Create a lookup dict for aggregated data
    data_map = {entry['month']: entry for entry in aggregated}

    # Build complete dataset with defaults and operational adjustments
    data = []
    total_operational_income = 0
    total_operational_expenses = 0
    total_net = 0
    best_month = None
    for month_date in months:
        entry = data_map.get(month_date, {
            'gross_income': 0,
            'gross_expenses': 0,
            'loan_received': 0,
            'loan_paid': 0,
        })
        gross_income = entry['gross_income'] or 0
        gross_expenses = entry['gross_expenses'] or 0
        loan_received = entry['loan_received'] or 0
        loan_paid = entry['loan_paid'] or 0

        # Operational adjustments to match finance_summary logic
        operational_income = gross_income - loan_received
        operational_expenses = gross_expenses - loan_paid
        net = operational_income - operational_expenses

        month_entry = {
            'month_label': month_date.strftime('%b %Y'),
            'income': float(operational_income),
            'expenses': float(operational_expenses),
            'net': float(net),
        }
        data.append(month_entry)

        # Accumulate totals
        total_operational_income += operational_income
        total_operational_expenses += operational_expenses
        total_net += net

        # Track best month (highest net)
        if best_month is None or net > best_month['net']:
            best_month = {
                'label': month_entry['month_label'],
                'net': float(net),
            }

    # Calculate averages (over number of months in range, including zeros)
    num_months = len(months)
    avg_monthly_income = total_operational_income / num_months if num_months > 0 else 0
    avg_monthly_expense = total_operational_expenses / num_months if num_months > 0 else 0

    # Response structure matching frontend expectations
    return Response({
        'data': data,
        'summary': {
            'avg_monthly_income': float(avg_monthly_income),
            'avg_monthly_expense': float(avg_monthly_expense),
            'total_net': float(total_net),
            'best_month': best_month if best_month else None,  # None if no data
        }
    })# 2. CASH FLOW ANALYSIS

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def income_categories(request):
    """
    Get income breakdown by category.
    Query params:
    - period: '3months', '6months', or 'custom' (default: '6months')
    - start_date: YYYY-MM-DD (required if period='custom')
    - end_date: YYYY-MM-DD (required if period='custom')
    - category: specific category or 'all' (default: all)
    - school: school_id (optional filter)
    """
    period = request.GET.get('period', '6months')
    category_filter = request.GET.get('category', 'all')
    school_id = request.GET.get('school')
    
    # Determine date range
    end_date = datetime.now().date()  # Current date: December 15, 2025
    
    if period == '3months':
        start_date = end_date - timedelta(days=90)
    elif period == '6months':
        start_date = end_date - timedelta(days=180)
    elif period == 'custom':
        start_date_str = request.GET.get('start_date')
        end_date_str = request.GET.get('end_date')
        
        if not start_date_str or not end_date_str:
            return Response({
                'error': 'start_date and end_date are required for custom period'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            if start_date > end_date:
                return Response({'error': 'start_date must be before end_date'}, status=status.HTTP_400_BAD_REQUEST)
        except ValueError:
            return Response({
                'error': 'Invalid date format. Use YYYY-MM-DD'
            }, status=status.HTTP_400_BAD_REQUEST)
    else:
        return Response({'error': 'Invalid period. Use 3months, 6months, or custom'}, status=status.HTTP_400_BAD_REQUEST)
    
    # Base queryset
    income_qs = Transaction.objects.filter(
        transaction_type='Income',
        date__gte=start_date,
        date__lte=end_date
    ).exclude(category__in=ADJUSTMENT_CATEGORIES)
    
    # Apply filters
    if school_id:
        income_qs = income_qs.filter(school_id=school_id)
    
    if category_filter != 'all':
        income_qs = income_qs.filter(category=category_filter)
    
    # Group by category
    categories = income_qs.values('category').annotate(
        total=Sum('amount'),
        count=Count('id')
    ).order_by('-total')
    
    # Calculate total for percentage
    total_income = income_qs.aggregate(Sum('amount'))['amount__sum'] or 0
    
    # Format data
    data = []
    for cat in categories:
        percentage = (float(cat['total']) / float(total_income) * 100) if total_income > 0 else 0
        data.append({
            'category': cat['category'],
            'total': float(cat['total']),
            'count': cat['count'],
            'percentage': round(percentage, 2),
        })
    
    # Get list of all available categories for Income
    all_categories = Transaction.objects.filter(
        transaction_type='Income'
    ).exclude(category__in=ADJUSTMENT_CATEGORIES).values_list('category', flat=True).distinct()
    
    return Response({
        'data': data,
        'summary': {
            'total_income': float(total_income),
            'category_count': len(data),
            'avg_per_category': float(total_income) / len(data) if data else 0,
        },
        'period': {
            'type': period,
            'start_date': start_date.strftime('%Y-%m-%d'),
            'end_date': end_date.strftime('%Y-%m-%d'),
        },
        'available_categories': list(all_categories),
        'selected_category': category_filter,
    })
# ============================================
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cash_flow(request):
    """
    Get cash flow analysis showing money in/out by month
    Query params:
    - months: number of months (default: 6)
    - school: school_id (optional filter)
    """
    try:
        months = int(request.GET.get('months', 6))
        if months < 1 or months > 24:
            months = 6
    except (ValueError, TypeError):
        months = 6
    school_id = request.GET.get('school')

    end_date = datetime.now()
    start_date = end_date - timedelta(days=months*30)

    # Get transactions
    income_qs = Transaction.objects.filter(
        transaction_type='Income',
        date__gte=start_date,
        date__lte=end_date
    ).exclude(category__in=ADJUSTMENT_CATEGORIES)
    expense_qs = Transaction.objects.filter(
        transaction_type='Expense',
        date__gte=start_date,
        date__lte=end_date
    ).exclude(category__in=ADJUSTMENT_CATEGORIES)
    transfer_qs = Transaction.objects.filter(
        transaction_type='Transfer',
        date__gte=start_date,
        date__lte=end_date
    )
    
    # Apply school filter
    if school_id:
        income_qs = income_qs.filter(school_id=school_id)
        expense_qs = expense_qs.filter(school_id=school_id)
        transfer_qs = transfer_qs.filter(school_id=school_id)
    
    # Group by month
    income_by_month = income_qs.annotate(
        month=TruncMonth('date')
    ).values('month').annotate(
        total=Sum('amount')
    ).order_by('month')
    
    expense_by_month = expense_qs.annotate(
        month=TruncMonth('date')
    ).values('month').annotate(
        total=Sum('amount')
    ).order_by('month')
    
    # Convert to dict
    income_dict = {item['month'].strftime('%Y-%m'): float(item['total']) for item in income_by_month}
    expense_dict = {item['month'].strftime('%Y-%m'): float(item['total']) for item in expense_by_month}
    
    # Calculate cumulative balance
    data = []
    cumulative_balance = 0
    
    current = start_date.replace(day=1)
    end = end_date.replace(day=1)
    
    while current <= end:
        month_key = current.strftime('%Y-%m')
        month_label = current.strftime('%b %Y')
        
        inflow = income_dict.get(month_key, 0)
        outflow = expense_dict.get(month_key, 0)
        net_flow = inflow - outflow
        
        opening_balance = cumulative_balance
        cumulative_balance += net_flow
        closing_balance = cumulative_balance
        
        data.append({
            'month': month_key,
            'month_label': month_label,
            'opening_balance': opening_balance,
            'inflow': inflow,
            'outflow': outflow,
            'net_flow': net_flow,
            'closing_balance': closing_balance,
        })
        
        # Next month
        if current.month == 12:
            current = current.replace(year=current.year + 1, month=1)
        else:
            current = current.replace(month=current.month + 1)
    
    # Calculate totals and averages
    total_inflow = sum(item['inflow'] for item in data)
    total_outflow = sum(item['outflow'] for item in data)
    avg_monthly_inflow = total_inflow / len(data) if data else 0
    avg_monthly_outflow = total_outflow / len(data) if data else 0
    
    # Get current cash position (sum of all account balances)
    total_cash = Account.objects.aggregate(
        total=Sum('current_balance')
    )['total'] or 0
    
    return Response({
        'data': data,
        'summary': {
            'total_inflow': total_inflow,
            'total_outflow': total_outflow,
            'net_cash_flow': total_inflow - total_outflow,
            'avg_monthly_inflow': avg_monthly_inflow,
            'avg_monthly_outflow': avg_monthly_outflow,
            'current_cash_position': float(total_cash),
            'burn_rate': avg_monthly_outflow,
        }
    })


# ============================================
# 3. ACCOUNT BALANCE HISTORY
# ============================================
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def account_balance_history(request):
    """
    Get balance history for a specific account over time.
    
    Query params:
    - account_name: Required - Name of the account
    - timeframe: 'monthly' or 'weekly' (default: monthly)
    - months: Number of months to look back (default: 6)
    
    Returns:
    {
        "account": {
            "name": "Bank Islami",
            "type": "Bank",
            "current_balance": 450000
        },
        "data": [
            {
                "date": "2025-01-31",
                "label": "Jan 2025",
                "balance": 400000
            },
            ...
        ],
        "statistics": {
            "balance_change": 50000,
            "percentage_change": 12.5,
            "data_points": 6
        },
        "timeframe": "monthly"
    }
    """
    
    account_name = request.GET.get('account_name')
    
    if not account_name:
        return Response({
            'error': 'account_name parameter is required'
        }, status=400)
    
    # Get the account
    try:
        account = Account.objects.get(account_name=account_name)
    except Account.DoesNotExist:
        return Response({
            'error': f'Account "{account_name}" not found'
        }, status=404)
    
    timeframe = request.GET.get('timeframe', 'monthly')
    try:
        months = int(request.GET.get('months', 6))
        if months < 1 or months > 24:
            months = 6
    except (ValueError, TypeError):
        months = 6

    # Calculate date range
    end_date = datetime.now()
    start_date = end_date - timedelta(days=months*30)
    
    print(f"Fetching transactions for account: {account_name}")
    print(f"Date range: {start_date.date()} to {end_date.date()}")
    
    # Get all transactions for this account (where it's sender OR receiver)
    transactions = Transaction.objects.filter(
        Q(from_account=account) | Q(to_account=account),
        date__gte=start_date,
        date__lte=end_date
    ).order_by('date')
    
    print(f"Found {transactions.count()} transactions")
    
    if transactions.count() == 0:
        return Response({
            'account': {
                'name': account.account_name,
                'type': account.account_type,
                'current_balance': float(account.current_balance),
            },
            'data': [],
            'statistics': {
                'balance_change': 0,
                'percentage_change': 0,
                'data_points': 0,
            },
            'timeframe': timeframe,
        })
    
    # Calculate running balance
    balance_history = []
    running_balance = Decimal('0.00')
    
    for tx in transactions:
        amount = tx.amount
        
        # Determine if this is credit or debit for this account
        if tx.to_account == account:
            # Money coming IN to this account
            running_balance += amount
        elif tx.from_account == account:
            # Money going OUT from this account
            running_balance -= amount
        
        balance_history.append({
            'date': tx.date,
            'balance': float(running_balance),
            'amount': float(amount),
            'type': tx.transaction_type,
        })
    
    print(f"Calculated {len(balance_history)} balance points")
    
    # Adjust balances to match current balance
    if balance_history:
        last_calculated = Decimal(str(balance_history[-1]['balance']))
        current_actual = account.current_balance
        adjustment = current_actual - last_calculated
        
        print(f"Last calculated balance: {last_calculated}")
        print(f"Current actual balance: {current_actual}")
        print(f"Adjustment needed: {adjustment}")
        
        for item in balance_history:
            item['balance'] = float(Decimal(str(item['balance'])) + adjustment)
    
    # Group by timeframe
    if timeframe == 'monthly':
        grouped_data = group_by_month(balance_history)
    elif timeframe == 'weekly':
        grouped_data = group_by_week(balance_history)
    else:
        return Response({
            'error': 'Invalid timeframe. Use "monthly" or "weekly"'
        }, status=400)
    
    # Calculate statistics
    if len(grouped_data) >= 2:
        first_balance = grouped_data[0]['balance']
        last_balance = grouped_data[-1]['balance']
        balance_change = last_balance - first_balance
        percentage_change = (balance_change / abs(first_balance) * 100) if first_balance != 0 else 0
    else:
        balance_change = 0
        percentage_change = 0
    
    print(f"Returning {len(grouped_data)} data points")
    
    return Response({
        'account': {
            'name': account.account_name,
            'type': account.account_type,
            'current_balance': float(account.current_balance),
        },
        'data': grouped_data,
        'statistics': {
            'balance_change': balance_change,
            'percentage_change': percentage_change,
            'data_points': len(grouped_data),
        },
        'timeframe': timeframe,
    })


def group_by_month(transactions):
    """Group transactions by month, keeping the last balance of each month."""
    grouped = {}
    
    for tx in transactions:
        date = tx['date']
        month_key = date.strftime('%Y-%m')
        month_label = date.strftime('%b %Y')
        
        # Keep the latest transaction in each month
        if month_key not in grouped or date > grouped[month_key]['date']:
            grouped[month_key] = {
                'date': date,
                'label': month_label,
                'balance': tx['balance'],
            }
    
    # Sort by date and format for response
    result = []
    for month_key in sorted(grouped.keys()):
        item = grouped[month_key]
        result.append({
            'date': item['date'].strftime('%Y-%m-%d'),
            'label': item['label'],
            'balance': item['balance'],
        })
    
    return result


def group_by_week(transactions):
    """Group transactions by week, keeping the last balance of each week."""
    grouped = {}
    
    for tx in transactions:
        date = tx['date']
        # Get Monday of the week
        week_start = date - timedelta(days=date.weekday())
        week_key = week_start.strftime('%Y-%m-%d')
        week_label = week_start.strftime('%b %d')
        
        # Keep the latest transaction in each week
        if week_key not in grouped or date > grouped[week_key]['date']:
            grouped[week_key] = {
                'date': date,
                'label': week_label,
                'balance': tx['balance'],
            }
    
    # Sort by date and format for response
    result = []
    for week_key in sorted(grouped.keys()):
        item = grouped[week_key]
        result.append({
            'date': item['date'].strftime('%Y-%m-%d'),
            'label': item['label'],
            'balance': item['balance'],
        })
    
    return result













# ============================================
# 4. EXPENSE CATEGORIES ANALYSIS
# ============================================
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def expense_categories(request):
    """
    Get expense breakdown by category
    Query params:
    - period: '3months', '6months', or 'custom'
    - start_date: YYYY-MM-DD (required if period='custom')
    - end_date: YYYY-MM-DD (required if period='custom')
    - category: specific category or 'all' (default: all)
    - school: school_id (optional filter)
    """
    period = request.GET.get('period', '6months')
    category_filter = request.GET.get('category', 'all')
    school_id = request.GET.get('school')
    
    # Determine date range
    end_date = datetime.now()
    
    if period == '3months':
        start_date = end_date - timedelta(days=90)
    elif period == '6months':
        start_date = end_date - timedelta(days=180)
    elif period == 'custom':
        start_date_str = request.GET.get('start_date')
        end_date_str = request.GET.get('end_date')
        
        if not start_date_str or not end_date_str:
            return Response({
                'error': 'start_date and end_date are required for custom period'
            }, status=400)
        
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d')
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d')
        except ValueError:
            return Response({
                'error': 'Invalid date format. Use YYYY-MM-DD'
            }, status=400)
    else:
        return Response({'error': 'Invalid period. Use 3months, 6months, or custom'}, status=400)
    
    # Base queryset
    expense_qs = Transaction.objects.filter(
        transaction_type='Expense',
        date__gte=start_date,
        date__lte=end_date
    ).exclude(category__in=ADJUSTMENT_CATEGORIES)
    
    # Apply filters
    if school_id:
        expense_qs = expense_qs.filter(school_id=school_id)
    
    if category_filter != 'all':
        expense_qs = expense_qs.filter(category=category_filter)
    
    # Group by category
    categories = expense_qs.values('category').annotate(
        total=Sum('amount'),
        count=Count('id')
    ).order_by('-total')
    
    # Calculate total for percentage
    total_expenses = expense_qs.aggregate(Sum('amount'))['amount__sum'] or 0
    
    # Format data
    data = []
    for cat in categories:
        percentage = (float(cat['total']) / float(total_expenses) * 100) if total_expenses > 0 else 0
        data.append({
            'category': cat['category'],
            'total': float(cat['total']),
            'count': cat['count'],
            'percentage': round(percentage, 2),
        })
    
    # Get list of all available categories
    all_categories = Transaction.objects.filter(
        transaction_type='Expense'
    ).exclude(category__in=ADJUSTMENT_CATEGORIES).values_list('category', flat=True).distinct()
    
    return Response({
        'data': data,
        'summary': {
            'total_expenses': float(total_expenses),
            'category_count': len(data),
            'avg_per_category': float(total_expenses) / len(data) if data else 0,
        },
        'period': {
            'type': period,
            'start_date': start_date.strftime('%Y-%m-%d'),
            'end_date': end_date.strftime('%Y-%m-%d'),
        },
        'available_categories': list(all_categories),
        'selected_category': category_filter,
    })