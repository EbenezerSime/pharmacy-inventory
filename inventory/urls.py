from django.urls import path

from . import views

urlpatterns = [
    path('health/', views.health_check_view, name='health_check'),
    path('sw.js', views.service_worker_view, name='service_worker'),
    path('install/', views.install_app_view, name='install_app'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('', views.dashboard_view, name='dashboard'),

    # Products
    path('products/', views.product_list_view, name='product_list'),
    path('products/new/', views.product_create_view, name='product_create'),
    path('products/<int:pk>/', views.product_detail_view, name='product_detail'),
    path('products/<int:pk>/edit/', views.product_edit_view, name='product_edit'),

    # Suppliers
    path('suppliers/', views.supplier_list_view, name='supplier_list'),
    path('suppliers/new/', views.supplier_create_view, name='supplier_create'),
    path('suppliers/<int:pk>/edit/', views.supplier_edit_view, name='supplier_edit'),

    # Batches & Inventory Operations
    path('batches/', views.batch_list_view, name='batch_list'),
    path('batches/<int:batch_id>/write-off/', views.write_off_expired_view, name='write_off_expired'),
    path('stock/receive/', views.receive_stock_view, name='receive_stock'),
    path('stock/sell/', views.sell_stock_view, name='sell_stock'),
    path('api/fefo-preview/', views.fefo_preview_api, name='fefo_preview_api'),

    # Alerts & Reports
    path('alerts/', views.alerts_view, name='alerts'),
    path('reports/', views.reports_hub_view, name='reports_hub'),
    path('reports/<str:report_type>/', views.report_detail_view, name='report_detail'),

    # Owner / Admin Management
    path('users/', views.user_list_view, name='user_list'),
    path('users/new/', views.user_create_view, name='user_create'),
    path('users/<int:pk>/edit/', views.user_edit_view, name='user_edit'),
    path('sync/', views.sync_status_view, name='sync_status'),
    path('backup/download/', views.download_backup_view, name='download_backup'),

    # Server-to-Server Sync API (Bearer token authenticated, zero browser storage)
    path('api/sync/health/', views.api_sync_health, name='api_sync_health'),
    path('api/sync/push/', views.api_sync_push, name='api_sync_push'),
    path('api/sync/pull/', views.api_sync_pull, name='api_sync_pull'),
]
