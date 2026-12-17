import io
from decimal import Decimal

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone
import weasyprint


def _report_columns_and_rows(report_type, data, currency_symbol='GH₵'):
    """Normalize any report payload into (title, headers, formatted_rows, summary_items)."""
    include_costs = data.get('include_costs', False)

    if report_type == 'stock_value':
        title = 'Current Stock Valuation Report'
        headers = [
            'Product', 'Generic Name', 'Category', 'Unit', 'Batch Number',
            'Expiry Date', 'Status', 'Qty', f'Selling Price ({currency_symbol})',
            f'Retail Value ({currency_symbol})',
        ]
        if include_costs:
            headers += [
                f'Cost Price ({currency_symbol})',
                f'Cost Value ({currency_symbol})',
                f'Potential Profit ({currency_symbol})',
                'Margin %',
            ]
        rows = []
        for r in data['rows']:
            row = [
                r['product'], r['generic_name'], r['category'], r['unit'], r['batch_number'],
                r['expiry_date'].isoformat(), r['status'], r['quantity'],
                float(r['selling_price']), float(r['retail_value']),
            ]
            if include_costs:
                row += [
                    float(r['cost_price']),
                    float(r['cost_value']),
                    float(r['potential_profit']),
                    float(r['margin_pct']),
                ]
            rows.append(row)
        s = data['summary']
        summary = [
            ('Total Batches', s['total_batches']),
            ('Total Units', s['total_units']),
            ('Sellable Units', s['sellable_units']),
            ('Expired Units', s['expired_units']),
            ('Total Retail Value', f"{currency_symbol}{s['total_retail_value']:,.2f}"),
        ]
        if include_costs:
            summary += [
                ('Total Cost Value', f"{currency_symbol}{s['total_cost_value']:,.2f}"),
                ('Potential Profit', f"{currency_symbol}{s['total_potential_profit']:,.2f}"),
            ]
        return title, headers, rows, summary

    if report_type == 'low_stock':
        title = 'Low Stock & Out-of-Stock Report'
        headers = [
            'Product', 'Generic Name', 'Category', 'Unit', 'Sellable Stock',
            'Total Stock', 'Reorder Level', 'Deficit', 'Status', 'Last Supplier',
        ]
        rows = [
            [
                r['product'], r['generic_name'], r['category'], r['unit'],
                r['sellable_stock'], r['total_stock'], r['reorder_level'],
                r['deficit'], r['status'], r['last_supplier'],
            ]
            for r in data['rows']
        ]
        s = data['summary']
        summary = [
            ('Flagged Products', s['total_flagged']),
            ('Out of Stock', s['out_of_stock_count']),
            ('Low Stock', s['low_stock_count']),
        ]
        return title, headers, rows, summary

    if report_type == 'expiry':
        title = f"Near-Expiry & Expired Stock Report (<= {data['window_days']} Days)"
        headers = [
            'Product', 'Category', 'Unit', 'Batch Number', 'Supplier',
            'Expiry Date', 'Days Left', 'Alert Window', 'Qty', f'Retail Value ({currency_symbol})',
        ]
        if include_costs:
            headers.append(f'Cost Value ({currency_symbol})')
        rows = []
        for r in data['rows']:
            row = [
                r['product'], r['category'], r['unit'], r['batch_number'], r['supplier'],
                r['expiry_date'].isoformat(), r['days_left'], r['bucket_label'],
                r['quantity'], float(r['retail_value']),
            ]
            if include_costs:
                row.append(float(r['cost_value']))
            rows.append(row)
        s = data['summary']
        summary = [
            ('Batches Flagged', s['total_batches']),
            ('Expired', s['counts']['EXPIRED']),
            ('Expiring in 30 Days', s['counts']['EXPIRING_30']),
            ('Expiring in 60 Days', s['counts']['EXPIRING_60']),
            ('Expiring in 90 Days', s['counts']['EXPIRING_90']),
            ('Retail Value at Risk', f"{currency_symbol}{s['retail_at_risk']:,.2f}"),
        ]
        if include_costs:
            summary.append(('Cost Value at Risk', f"{currency_symbol}{s['cost_at_risk']:,.2f}"))
        return title, headers, rows, summary

    if report_type == 'movers':
        title = f"Fast & Slow Movers Report (Last {data['days']} Days)"
        headers = [
            'Product', 'Generic Name', 'Category', 'Unit', 'Units Sold',
            'Sale Entries', f'Revenue ({currency_symbol})', 'Avg Daily Velocity',
            'Sellable Stock', 'Days of Cover', 'Classification',
        ]
        rows = [
            [
                r['product'], r['generic_name'], r['category'], r['unit'],
                r['units_sold'], r['tx_count'], float(r['revenue']),
                r['daily_velocity'], r['sellable_stock'],
                r['days_of_cover'] if r['days_of_cover'] is not None else '—',
                r['classification'],
            ]
            for r in data['rows']
        ]
        s = data['summary']
        summary = [
            ('Total Units Sold', s['total_units_sold']),
            ('Total Sales Revenue', f"{currency_symbol}{s['total_revenue']:,.2f}"),
            ('Fast Movers', s['fast_count']),
            ('Slow / Non-Movers', s['slow_count']),
        ]
        return title, headers, rows, summary

    if report_type == 'movement_history':
        title = 'Stock Movement History Report'
        headers = [
            'Timestamp', 'Product', 'Unit', 'Batch Number', 'Expiry Date',
            'Type', 'Qty Change', 'Reference', 'Reason', 'Performed By',
        ]
        rows = [
            [
                timezone.localtime(r['created_at']).strftime('%Y-%m-%d %H:%M'),
                r['product'], r['unit'], r['batch_number'], r['expiry_date'].isoformat(),
                r['movement_label'], r['quantity_delta'], r['reference'],
                r['reason'], r['performed_by'],
            ]
            for r in data['rows']
        ]
        s = data['summary']
        summary = [
            ('Movements Shown', s['count']),
            ('Total Stock In', f"+{s['total_in']}"),
            ('Total Stock Out', f"-{s['total_out']}"),
            ('Net Change', f"{s['net_delta']:+d}"),
        ]
        return title, headers, rows, summary

    raise ValueError(f'Unknown report type: {report_type}')


def export_report_excel(report_type, data, generated_by):
    currency = getattr(settings, 'CURRENCY_SYMBOL', 'GH₵')
    pharmacy_name = getattr(settings, 'PHARMACY_NAME', 'CarePlus Community Pharmacy')
    title, headers, rows, summary = _report_columns_and_rows(report_type, data, currency_symbol=currency)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Report'

    header_fill = PatternFill(start_color='0F766E', end_color='0F766E', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True, size=11)
    title_font = Font(bold=True, size=14, color='0F172A')
    meta_font = Font(size=10, color='475569')

    ws.append([pharmacy_name])
    ws['A1'].font = title_font
    ws.append([title])
    ws['A2'].font = Font(bold=True, size=12, color='0F766E')
    ws.append([
        f"Generated: {timezone.localtime().strftime('%Y-%m-%d %H:%M')} | By: {generated_by.name}"
    ])
    ws['A3'].font = meta_font
    ws.append([])

    # Summary strip
    for label, val in summary:
        ws.append([label, str(val) if isinstance(val, Decimal) else val])
    ws.append([])

    header_row_idx = ws.max_row + 1
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row_idx, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='left', vertical='center')

    for row in rows:
        ws.append(row)

    for col_idx in range(1, len(headers) + 1):
        col_letter = get_column_letter(col_idx)
        max_len = len(str(headers[col_idx - 1]))
        for r_idx in range(header_row_idx + 1, ws.max_row + 1):
            val = ws.cell(row=r_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[col_letter].width = min(max_len + 4, 42)

    ws.freeze_panes = f'A{header_row_idx + 1}'

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = f'{report_type}_{timezone.localdate().isoformat()}.xlsx'
    response = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


def export_report_pdf(report_type, data, generated_by):
    currency = getattr(settings, 'CURRENCY_SYMBOL', 'GH₵')
    pharmacy_name = getattr(settings, 'PHARMACY_NAME', 'CarePlus Community Pharmacy')
    title, headers, rows, summary = _report_columns_and_rows(report_type, data, currency_symbol=currency)

    html = render_to_string(
        'inventory/report_pdf.html',
        {
            'pharmacy_name': pharmacy_name,
            'title': title,
            'headers': headers,
            'rows': rows,
            'summary': summary,
            'generated_at': timezone.localtime(),
            'generated_by': generated_by,
        },
    )
    pdf_bytes = weasyprint.HTML(string=html).write_pdf()
    filename = f'{report_type}_{timezone.localdate().isoformat()}.pdf'
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
