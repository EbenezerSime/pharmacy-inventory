from django.contrib import admin

from .models import AuditLog, Batch, Product, StockMovement, StockTake, StockTakeLine, Supplier, User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ('name', 'email', 'phone', 'role', 'is_active', 'date_joined')
    list_filter = ('role', 'is_active')
    search_fields = ('name', 'email', 'phone')


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ('name', 'contact', 'terms', 'is_active')
    search_fields = ('name', 'contact')


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'generic_name', 'category', 'unit', 'barcode', 'reorder_level', 'selling_price', 'is_active')
    list_filter = ('category', 'unit', 'is_active')
    search_fields = ('name', 'generic_name', 'barcode')


@admin.register(Batch)
class BatchAdmin(admin.ModelAdmin):
    list_display = ('product', 'batch_number', 'expiry_date', 'supplier', 'cost_price')
    list_filter = ('expiry_date',)
    search_fields = ('batch_number', 'product__name')


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'product', 'batch', 'movement_type', 'quantity_delta', 'performed_by', 'reference')
    list_filter = ('movement_type', 'created_at')
    search_fields = ('product__name', 'batch__batch_number', 'reference', 'reason')

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(StockTake)
admin.site.register(StockTakeLine)
admin.site.register(AuditLog)
