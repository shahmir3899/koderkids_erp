"""
AI Agent URL Configuration
==========================
"""

from django.urls import path
from .views import (
    AIHealthView,
    AITestView,
    AIExecuteView,
    AIConfirmView,
    AIOverwriteView,
    AIUndoView,
    AIHistoryView,
    AIStatsView,
    AIFileUploadView,
    AIRewriteView,
)
from .reconcile_views import (
    ReconcileStartView,
    ReconcileFullReportView, ReconcileMergeView, ReconcileSplitView, ReconcileBulkView, ReconcileUndoView,
    ReconcileLearnedView, ReconcileForgetView, ReconcileDecideView,
    ReconcileSkipEarlierView,
    ReconcileBalanceAtView,
    ReconcileColumnsView,
    ReconcileOpenView,
    ReconcileDetailView,
    ReconcileLineActionView,
    ReconcileAdjustView,
    ReconcileCompleteView,
)

urlpatterns = [
    # Health check
    path('health/', AIHealthView.as_view(), name='ai-health'),

    # Debug/test endpoint
    path('test/', AITestView.as_view(), name='ai-test'),

    # Main endpoints
    path('execute/', AIExecuteView.as_view(), name='ai-execute'),
    path('confirm/', AIConfirmView.as_view(), name='ai-confirm'),
    path('overwrite/', AIOverwriteView.as_view(), name='ai-overwrite'),
    path('undo/', AIUndoView.as_view(), name='ai-undo'),
    path('upload/', AIFileUploadView.as_view(), name='ai-upload'),

    # History and stats
    path('history/', AIHistoryView.as_view(), name='ai-history'),
    path('stats/', AIStatsView.as_view(), name='ai-stats'),

    # Text rewrite
    path('rewrite/', AIRewriteView.as_view(), name='ai-rewrite'),

    # Guided bank-statement reconciliation
    path('reconcile/start/', ReconcileStartView.as_view(), name='reconcile-start'),
    path('reconcile/columns/', ReconcileColumnsView.as_view(), name='reconcile-columns'),
    path('reconcile/open/', ReconcileOpenView.as_view(), name='reconcile-open'),
    path('reconcile/learned/', ReconcileLearnedView.as_view(), name='reconcile-learned'),
    path('reconcile/learned/<int:pk>/', ReconcileForgetView.as_view(), name='reconcile-forget'),
    path('reconcile/<int:pk>/', ReconcileDetailView.as_view(), name='reconcile-detail'),
    path('reconcile/<int:pk>/lines/<int:line_id>/<str:action>/', ReconcileLineActionView.as_view(),
         name='reconcile-line-action'),
    path('reconcile/<int:pk>/skip-earlier/', ReconcileSkipEarlierView.as_view(), name='reconcile-skip-earlier'),
    path('reconcile/<int:pk>/balance-at/', ReconcileBalanceAtView.as_view(), name='reconcile-balance-at'),
    path('reconcile/<int:pk>/full/', ReconcileFullReportView.as_view(), name='reconcile-full'),
    path('reconcile/<int:pk>/merge/', ReconcileMergeView.as_view(), name='reconcile-merge'),
    path('reconcile/<int:pk>/split/', ReconcileSplitView.as_view(), name='reconcile-split'),
    path('reconcile/<int:pk>/decide/', ReconcileDecideView.as_view(), name='reconcile-decide'),
    path('reconcile/<int:pk>/bulk/', ReconcileBulkView.as_view(), name='reconcile-bulk'),
    path('reconcile/<int:pk>/undo/', ReconcileUndoView.as_view(), name='reconcile-undo'),
    path('reconcile/<int:pk>/adjust/', ReconcileAdjustView.as_view(), name='reconcile-adjust'),
    path('reconcile/<int:pk>/complete/', ReconcileCompleteView.as_view(), name='reconcile-complete'),
]
