from django.urls import path

from . import views

app_name = 'performance'

urlpatterns = [
    path('', views.performance_list, name='list'),
    path('my/', views.performance_my, name='my'),
    path('config/', views.performance_config, name='config'),
    path('explainer/', views.performance_explainer, name='explainer'),
    path('<int:teacher_id>/', views.performance_detail, name='detail'),
]
