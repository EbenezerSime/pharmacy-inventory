/* Offline-First Pharmacy Inventory SPA */
(function () {
  'use strict';

  const DB = window.PharmacyDB;
  const Cloud = window.PharmacyCloud;
  const UNITS = [
    ['tablet', 'Tablet'],
    ['bottle', 'Bottle'],
    ['strip', 'Strip'],
    ['capsule', 'Capsule'],
    ['box', 'Box'],
    ['tube', 'Tube'],
    ['vial', 'Vial'],
    ['sachet', 'Sachet'],
  ];
  const ADJUSTMENT_REASONS = ['Damage', 'Theft', 'Count Correction', 'Breakage / Spillage', 'Other'];

  const state = {
    user: null,
    snap: null,
    reports: null,
    route: 'dashboard',
    routeParam: null,
    flash: [],
    deferredInstallPrompt: null,
    swReady: false,
    online: navigator.onLine,
    showInstallHelp: false,
    productFilters: { q: '', category: '', status: '' },
    batchFilter: 'all',
    moverDays: 30,
    movementFilters: { productId: '', type: '' },
    editProductId: null,
    editSupplierId: null,
    editUserId: null,
    showFormModal: null, // 'product' | 'supplier' | 'user' | null
    cloudCfg: null,
    cloudStatus: null,
    cloudProviderDraft: null,
  };

  function esc(val) {
    return String(val == null ? '' : val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function money(val) {
    const sym = (state.snap && state.snap.config.currencySymbol) || 'GH₵';
    const num = Number(val || 0);
    return `${esc(sym)}${num.toFixed(2)}`;
  }

  function addFlash(type, text) {
    state.flash.push({ type, text });
  }

  function isNativeApp() {
    return Boolean(
      window.Capacitor &&
      typeof window.Capacitor.isNativePlatform === 'function' &&
      window.Capacitor.isNativePlatform()
    );
  }

  function isStandalone() {
    return (
      isNativeApp() ||
      (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
      window.navigator.standalone === true
    );
  }

  function parseHash() {
    const raw = (window.location.hash || '#dashboard').replace(/^#/, '');
    const parts = raw.split('/');
    state.route = parts[0] || 'dashboard';
    state.routeParam = parts[1] || null;
  }

  function navigate(hash) {
    if (window.location.hash !== '#' + hash) {
      window.location.hash = '#' + hash;
    } else {
      parseHash();
      render();
    }
  }

  async function refreshData() {
    state.user = await DB.getCurrentUser();
    state.snap = await DB.loadSnapshot();
    const isOwner = state.user && state.user.role === 'OWNER';
    state.reports = DB.buildReports(state.snap, isOwner);
    if (Cloud) {
      const [cfg, st] = await Promise.all([Cloud.getConfig(), Cloud.getStatus()]);
      state.cloudCfg = cfg;
      state.cloudStatus = st;
    }
    document.title = state.snap.config.pharmacyName || 'CarePlus Community Pharmacy';
  }

  function installBannerHTML() {
    if (isStandalone()) {
      return '';
    }
    const btnText = state.deferredInstallPrompt ? 'Install App Now (One-Click)' : 'Install App on Laptop or Phone';
    const ua = navigator.userAgent || '';
    const isIOS = /iPhone|iPad|iPod/i.test(ua);
    const isAndroid = /Android/i.test(ua);
    const guideHtml = state.showInstallHelp
      ? `<div style="margin-top:10px;padding:12px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);font-size:12.5px;text-align:left;color:var(--text-secondary);line-height:1.55;">
          ${isIOS ? `<div style="background:var(--primary-soft);padding:8px;border-radius:6px;margin-bottom:6px;"><strong>iPhone / iPad (Safari):</strong> Tap <strong>Share</strong> (&#x21E7;) &rarr; <strong>Add to Home Screen</strong> &rarr; <strong>Add</strong>.</div>` : ''}
          ${isAndroid ? `<div style="background:var(--primary-soft);padding:8px;border-radius:6px;margin-bottom:6px;"><strong>Android (Chrome):</strong> Tap menu (<strong>&vellip;</strong>) &rarr; <strong>Install app</strong> / <strong>Add to Home screen</strong>.</div>` : ''}
          <div><strong>Windows / Mac / Linux (Chrome or Edge):</strong> Click the <strong>Install</strong> icon in the address bar (or menu &rarr; <strong>Install CarePlus Community Pharmacy</strong>). Once installed, it opens without internet.</div>
        </div>`
      : '';
    return `
      <div style="margin-top:14px;text-align:center;">
        <button type="button" id="pwa-install-btn" class="btn" style="width:100%;">${esc(btnText)}</button>
        ${guideHtml}
      </div>
    `;
  }

  function renderLogin() {
    const cfg = state.snap.config;
    const alertsHtml = state.flash
      .map((f) => `<div class="alert alert-${esc(f.type)}"><span>${esc(f.text)}</span><button type="button" class="alert-close" onclick="this.parentElement.remove()">&times;</button></div>`)
      .join('');
    state.flash = [];

    document.getElementById('app-root').innerHTML = `
      <div class="login-page">
        <div class="login-card">
          <div style="display:flex;align-items:center;gap:12px;margin-bottom:20px;">
            <img src="./img/icon-192.png" alt="Rx" width="44" height="44" style="border-radius:10px;border:1px solid var(--border);flex-shrink:0;">
            <div>
              <div style="font-weight:700;font-size:18px;letter-spacing:-0.01em;">${esc(cfg.pharmacyName)}</div>
              <div class="muted" style="font-size:12.5px;">Sign in to your pharmacy workspace</div>
            </div>
          </div>

          ${alertsHtml}

          <form id="login-form">
            <div class="field">
              <label for="login-ident">Email or Phone Number</label>
              <input type="text" id="login-ident" placeholder="Enter email or phone" autocomplete="username" required autofocus>
            </div>
            <div class="field">
              <label for="login-pass">Password</label>
              <input type="password" id="login-pass" placeholder="Enter password" autocomplete="current-password" required>
            </div>
            <button type="submit" class="btn btn-primary" style="width:100%;padding:10px;margin-top:4px;font-size:14px;">Sign In</button>
          </form>

          ${installBannerHTML()}

          <p class="muted" style="font-size:12px;margin-top:16px;margin-bottom:0;text-align:center;">
            Use the email or phone number assigned by your administrator.
          </p>
        </div>
      </div>
    `;

    document.getElementById('login-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const ident = document.getElementById('login-ident').value;
      const pass = document.getElementById('login-pass').value;
      const user = await DB.authenticate(ident, pass);
      if (!user) {
        addFlash('error', 'Invalid email/phone or password, or account is inactive.');
        render();
        return;
      }
      await refreshData();
      navigate('dashboard');
    });

    bindInstallButton();
  }

  function bindInstallButton() {
    const btn = document.getElementById('pwa-install-btn');
    if (!btn) return;
    btn.addEventListener('click', async () => {
      if (state.deferredInstallPrompt) {
        state.deferredInstallPrompt.prompt();
        const res = await state.deferredInstallPrompt.userChoice;
        state.deferredInstallPrompt = null;
        if (res && res.outcome === 'accepted') {
          addFlash('success', 'App installed! You can now open it anytime without internet.');
        }
        render();
      } else {
        state.showInstallHelp = !state.showInstallHelp;
        render();
      }
    });
  }

  function isOwner() {
    return state.user && state.user.role === 'OWNER';
  }

  function pageTitleForRoute() {
    const map = {
      dashboard: 'Dashboard',
      sell: 'Sell / Dispense',
      receive: 'Receive Stock',
      alerts: 'Stock & Expiry Alerts',
      products: 'Products & Prices',
      product: 'Product Details',
      batches: 'Batches & Expiry',
      suppliers: 'Suppliers',
      reports: 'Reports & Exports',
      report: 'Report View',
      users: 'Staff & Roles',
      backup: 'Install, Share & Backup',
    };
    return map[state.route] || 'Dashboard';
  }

  function badgeForExpiry(bucket) {
    if (bucket === 'EXPIRED') return `<span class="badge badge-danger">Expired</span>`;
    if (bucket === 'EXPIRING_30') return `<span class="badge badge-danger">Expiring in 30d</span>`;
    if (bucket === 'EXPIRING_60') return `<span class="badge badge-warn">Expiring in 60d</span>`;
    if (bucket === 'EXPIRING_90') return `<span class="badge badge-info">Expiring in 90d</span>`;
    return `<span class="badge badge-ok">OK</span>`;
  }

  function renderDashboard() {
    const r = state.reports;
    const snap = state.snap;
    const alertRows = [];
    r.expiredBatches.slice(0, 3).forEach((b) => {
      alertRows.push(`<tr><td><a href="#product/${b.productId}" class="cell-title">${esc(b.product ? b.product.name : '')}</a><div class="cell-sub">Batch ${esc(b.batchNumber)} · Expired ${esc(b.expiryDate)}</div></td><td class="num"><strong>${b.quantity}</strong></td><td><span class="badge badge-danger">Expired</span></td></tr>`);
    });
    r.expiring30.slice(0, 3).forEach((b) => {
      alertRows.push(`<tr><td><a href="#product/${b.productId}" class="cell-title">${esc(b.product ? b.product.name : '')}</a><div class="cell-sub">Batch ${esc(b.batchNumber)} · Exp ${esc(b.expiryDate)}</div></td><td class="num"><strong>${b.quantity}</strong></td><td><span class="badge badge-warn">Expiring in 30d</span></td></tr>`);
    });
    r.outOfStock.slice(0, 3).forEach((p) => {
      alertRows.push(`<tr><td><a href="#product/${p.id}" class="cell-title">${esc(p.name)}</a><div class="cell-sub">Reorder level: ${p.reorderLevel}</div></td><td class="num"><strong>0</strong></td><td><span class="badge badge-danger">Out of Stock</span></td></tr>`);
    });
    r.lowStock.slice(0, 3).forEach((p) => {
      alertRows.push(`<tr><td><a href="#product/${p.id}" class="cell-title">${esc(p.name)}</a><div class="cell-sub">Reorder level: ${p.reorderLevel}</div></td><td class="num"><strong>${p.sellableStock}</strong></td><td><span class="badge badge-warn">Low Stock</span></td></tr>`);
    });

    const recentMvs = snap.movements.slice(0, 8).map((m) => {
      const sign = m.quantityDelta > 0 ? `+${m.quantityDelta}` : `${m.quantityDelta}`;
      const cls = m.quantityDelta > 0 ? 'in' : 'out';
      const dt = m.createdAt ? m.createdAt.slice(0, 16).replace('T', ' ') : '';
      return `
        <div class="activity-item">
          <div>
            <div class="cell-title">${esc(m.product ? m.product.name : 'Item')} <span class="badge badge-muted" style="margin-left:4px;">${esc(m.movementType)}</span></div>
            <div class="cell-sub">Batch ${esc(m.batch ? m.batch.batchNumber : '')} · ${esc(m.performedByName || '')} · ${esc(dt)}</div>
          </div>
          <span class="activity-delta ${cls}">${esc(sign)}</span>
        </div>`;
    }).join('');

    return `
      <div class="page-header">
        <div>
          <div style="font-size:20px;font-weight:700;letter-spacing:-0.02em;">Welcome back, ${esc(state.user.name)}</div>
          <div class="page-subtitle">Running locally on this device — works anytime with or without internet.</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <a href="#sell" class="btn btn-primary">+ Sell / Dispense</a>
          <a href="#receive" class="btn">+ Receive Stock</a>
        </div>
      </div>

      <div class="grid-4">
        <a href="#products" class="stat-card">
          <div class="stat-top"><span class="stat-label">Active Products</span><span class="badge badge-muted">Catalog</span></div>
          <div class="stat-val">${r.totalProducts}</div>
          <div class="stat-sub">${r.totalUnits} units in stock</div>
        </a>
        <a href="#alerts" class="stat-card">
          <div class="stat-top"><span class="stat-label">Low / Out of Stock</span><span class="badge ${r.outOfStockCount + r.lowStockCount ? 'badge-danger' : 'badge-ok'}">${r.outOfStockCount + r.lowStockCount ? 'Action needed' : 'Healthy'}</span></div>
          <div class="stat-val" style="color:${r.outOfStockCount + r.lowStockCount ? 'var(--danger)' : 'var(--ok)'};">${r.outOfStockCount + r.lowStockCount}</div>
          <div class="stat-sub">${r.outOfStockCount} out of stock · ${r.lowStockCount} low</div>
        </a>
        <a href="#alerts" class="stat-card">
          <div class="stat-top"><span class="stat-label">Expiring in 90 Days</span><span class="badge ${r.expiredCount + r.expiring30Count ? 'badge-warn' : 'badge-ok'}">${r.expiredCount + r.expiring30Count ? 'Check batches' : 'Clear'}</span></div>
          <div class="stat-val" style="color:${r.expiredCount + r.expiring30Count ? 'var(--warn)' : 'var(--ok)'};">${r.expiredCount + r.expiring30Count + r.expiring60Count + r.expiring90Count}</div>
          <div class="stat-sub">${r.expiredCount} expired · ${r.expiring30Count} within 30d</div>
        </a>
        <a href="#report/daily_summary" class="stat-card">
          <div class="stat-top"><span class="stat-label">Today's Sales &amp; Purchases</span><span class="badge badge-info">Today</span></div>
          <div style="display:flex;gap:14px;flex-wrap:wrap;align-items:baseline;">
            <div><div class="muted" style="font-size:11px;">Sold</div><div class="stat-val" style="font-size:21px;">${money(r.todaySalesAmount)}</div></div>
            <div><div class="muted" style="font-size:11px;">Bought</div><div class="stat-val" style="font-size:21px;">${money(r.todayPurchasesAmount)}</div></div>
          </div>
          <div class="stat-sub">${r.todaySoldUnits} units sold &middot; ${r.todayPurchasedUnits} units bought today</div>
        </a>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h2 class="card-title">Stock &amp; Expiry Alerts</h2><a href="#alerts" class="btn btn-sm">View all</a></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Item</th><th class="num">Qty</th><th>Alert</th></tr></thead>
              <tbody>${alertRows.length ? alertRows.join('') : '<tr><td colspan="3" class="empty-state">No urgent alerts right now.</td></tr>'}</tbody>
            </table>
          </div>
        </div>
        <div class="card">
          <div class="card-header"><h2 class="card-title">Recent Stock Activity</h2><a href="#report/movement_history" class="btn btn-sm">History</a></div>
          <div class="activity-list">${recentMvs || '<div class="empty-state">No stock movements yet. Start by adding a product or receiving stock.</div>'}</div>
        </div>
      </div>
    `;
  }

  function renderSell() {
    const products = state.snap.products.filter((p) => p.isActive);
    const recentSales = state.snap.movements.filter((m) => m.movementType === 'SOLD').slice(0, 8);
    const optionsHtml = products
      .map(
        (p) => `<option value="${p.id}" data-price="${p.sellingPrice}" data-stock="${p.sellableStock}" data-barcode="${esc(p.barcode)}">${esc(p.name)} (${esc(p.unit)}) — ${p.sellableStock} available</option>`
      )
      .join('');

    const salesHtml = recentSales
      .map(
        (m) => `<div class="activity-item"><div><div class="cell-title">${esc(m.product ? m.product.name : '')}</div><div class="cell-sub">Batch ${esc(m.batch ? m.batch.batchNumber : '')} (Exp ${esc(m.batch ? m.batch.expiryDate : '')}) · ${esc(m.reference || 'Walk-in')} · ${esc(m.createdAt.slice(0, 16).replace('T', ' '))}</div></div><span class="activity-delta out">${m.quantityDelta}</span></div>`
      )
      .join('');

    return `
      <div class="card">
        <div class="toolbar">
          <div>
            <div class="card-title">New Sale / Prescription Dispense</div>
            <div class="cell-sub">Oldest non-expired batches are automatically selected first (FEFO).</div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <input type="text" id="barcode-input" placeholder="Scan or type barcode &amp; press Enter..." style="width:240px;flex:1 1 200px;">
            <button type="button" id="add-row-btn" class="btn">+ Add Row</button>
          </div>
        </div>

        <form id="sell-form">
          <div class="table-wrap">
            <table class="mobile-card-table">
              <thead>
                <tr><th style="width:34%;">Product</th><th style="width:12%;">Qty</th><th style="width:12%;" class="num">Price</th><th style="width:34%;">Auto Batch Selection (FEFO)</th><th style="width:8%;"></th></tr>
              </thead>
              <tbody id="sell-rows">
                <tr class="sell-row">
                  <td data-label="Product"><select class="product-select" style="width:100%;" required><option value="">— Choose medication / item —</option>${optionsHtml}</select></td>
                  <td data-label="Qty"><input type="number" class="qty-input" value="1" min="1" style="width:100%;" required></td>
                  <td data-label="Unit Price" class="num price-cell">—</td>
                  <td data-label="Auto Batch Selection" class="fefo-preview muted">Select an item to preview batches</td>
                  <td style="text-align:right;"><button type="button" class="btn btn-sm btn-ghost remove-row-btn">Remove</button></td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="form-grid" style="margin-top:18px;">
            <div class="field"><label for="sell-ref">Receipt / Prescription Ref (optional)</label><input type="text" id="sell-ref" placeholder="e.g. RX-1042"></div>
            <div class="field"><label for="sell-notes">Notes (optional)</label><input type="text" id="sell-notes" placeholder="Optional dispensing notes"></div>
          </div>

          <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;padding-top:12px;border-top:1px solid var(--border);">
            <div><span class="muted" style="font-size:12.5px;">Estimated Total</span><div id="sale-total" style="font-size:22px;font-weight:800;">${money(0)}</div></div>
            <button type="submit" class="btn btn-primary" style="padding:10px 20px;font-size:14px;">Complete Sale</button>
          </div>
        </form>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Recent Sales</h2></div>
        <div class="activity-list">${salesHtml || '<div class="empty-state">No sales recorded yet.</div>'}</div>
      </div>
    `;
  }

  function bindSellEvents() {
    const tbody = document.getElementById('sell-rows');
    const templateRow = tbody.querySelector('.sell-row').cloneNode(true);

    function updateTotal() {
      let total = 0;
      tbody.querySelectorAll('.sell-row').forEach((row) => {
        const sel = row.querySelector('.product-select');
        const opt = sel.options[sel.selectedIndex];
        const price = parseFloat((opt && opt.dataset.price) || '0');
        const qty = parseInt(row.querySelector('.qty-input').value || '0', 10);
        if (price > 0 && qty > 0) total += price * qty;
      });
      document.getElementById('sale-total').textContent = money(total);
    }

    function refreshRow(row) {
      const sel = row.querySelector('.product-select');
      const qtyInput = row.querySelector('.qty-input');
      const priceCell = row.querySelector('.price-cell');
      const previewCell = row.querySelector('.fefo-preview');
      const pid = Number(sel.value);
      const qty = Math.max(1, parseInt(qtyInput.value || '1', 10));
      updateTotal();
      if (!pid) {
        priceCell.textContent = '—';
        previewCell.innerHTML = '<span class="muted">Select an item to preview batches</span>';
        return;
      }
      const opt = sel.options[sel.selectedIndex];
      priceCell.textContent = money(opt.dataset.price || 0);
      try {
        const { allocations } = DB.previewFefoFromSnapshot(state.snap, pid, qty);
        previewCell.innerHTML = allocations
          .map((a) => `<span class="badge badge-info" style="margin:2px 4px 2px 0;">${esc(a.batchNumber)} (${esc(a.expiryDate)}): -${a.take}</span>`)
          .join('');
      } catch (err) {
        previewCell.innerHTML = `<span class="badge badge-danger">${esc(err.message)}</span>`;
      }
    }

    function wireRow(row) {
      row.querySelector('.product-select').addEventListener('change', () => refreshRow(row));
      row.querySelector('.qty-input').addEventListener('input', () => refreshRow(row));
      row.querySelector('.remove-row-btn').addEventListener('click', () => {
        if (tbody.querySelectorAll('.sell-row').length > 1) {
          row.remove();
          updateTotal();
        }
      });
    }

    tbody.querySelectorAll('.sell-row').forEach(wireRow);

    document.getElementById('add-row-btn').addEventListener('click', () => {
      const clone = templateRow.cloneNode(true);
      clone.querySelector('.product-select').value = '';
      clone.querySelector('.qty-input').value = '1';
      clone.querySelector('.price-cell').textContent = '—';
      clone.querySelector('.fefo-preview').innerHTML = '<span class="muted">Select an item to preview batches</span>';
      tbody.appendChild(clone);
      wireRow(clone);
    });

    const barcodeInput = document.getElementById('barcode-input');
    barcodeInput.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      const code = barcodeInput.value.trim();
      if (!code) return;
      const prod = state.snap.products.find((p) => p.barcode && p.barcode === code);
      if (!prod) {
        addFlash('warning', `No product found with barcode "${code}".`);
        render();
        return;
      }
      let targetRow = Array.from(tbody.querySelectorAll('.sell-row')).find((r) => !r.querySelector('.product-select').value);
      if (!targetRow) {
        document.getElementById('add-row-btn').click();
        targetRow = tbody.lastElementChild;
      }
      targetRow.querySelector('.product-select').value = String(prod.id);
      refreshRow(targetRow);
      barcodeInput.value = '';
    });

    document.getElementById('sell-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const items = [];
      tbody.querySelectorAll('.sell-row').forEach((row) => {
        const pid = Number(row.querySelector('.product-select').value);
        const qty = Number(row.querySelector('.qty-input').value);
        if (pid && qty > 0) items.push({ productId: pid, quantity: qty });
      });
      try {
        await DB.sellCartFefo(
          items,
          document.getElementById('sell-ref').value,
          document.getElementById('sell-notes').value,
          state.user
        );
        addFlash('success', 'Sale completed and FEFO stock deducted.');
        await refreshData();
        render();
      } catch (err) {
        addFlash('error', err.message);
        render();
      }
    });
  }

  function renderReceive() {
    const products = state.snap.products.filter((p) => p.isActive);
    const suppliers = state.snap.suppliers.filter((s) => s.isActive);
    const preProduct = state.routeParam || '';
    const minExp = new Date();
    minExp.setDate(minExp.getDate() + 1);
    const defaultExp = new Date();
    defaultExp.setDate(defaultExp.getDate() + 180);
    const receivedMvs = state.snap.movements.filter((m) => m.movementType === 'RECEIVED').slice(0, 25);

    return `
      <div class="card" style="max-width:760px;">
        <div class="card-header">
          <div>
            <h2 class="card-title">Receive Stock</h2>
            <div class="cell-sub">Updates automatically whenever you stock a product here or in Products &amp; Prices.</div>
          </div>
          <a href="#products" class="btn btn-sm">Add New Product</a>
        </div>
        <form id="receive-form">
          <div class="form-grid">
            <div class="field">
              <label for="rec-product">Product</label>
              <select id="rec-product" required>
                <option value="">— Choose product —</option>
                ${products.map((p) => `<option value="${p.id}" ${String(p.id) === String(preProduct) ? 'selected' : ''}>${esc(p.name)} (${esc(p.unit)})</option>`).join('')}
              </select>
            </div>
            <div class="field">
              <label for="rec-supplier">Supplier (optional)</label>
              <select id="rec-supplier">
                <option value="">— Select supplier —</option>
                ${suppliers.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}
              </select>
            </div>
            <div class="field"><label for="rec-qty">Quantity Received</label><input type="number" id="rec-qty" min="1" value="1" required></div>
            <div class="field"><label for="rec-cost">Cost Price per Unit</label><input type="number" id="rec-cost" min="0" step="0.01" value="0.00" required></div>
            <div class="field"><label for="rec-batch">Batch Number (optional)</label><input type="text" id="rec-batch" placeholder="Auto-generated if left blank"></div>
            <div class="field"><label for="rec-expiry">Expiry Date</label><input type="date" id="rec-expiry" value="${defaultExp.toISOString().slice(0, 10)}" min="${minExp.toISOString().slice(0, 10)}" required></div>
            <div class="field"><label for="rec-ref">Invoice / Delivery Ref</label><input type="text" id="rec-ref" placeholder="Optional reference"></div>
            <div class="field"><label for="rec-notes">Notes</label><input type="text" id="rec-notes" placeholder="Optional notes"></div>
          </div>
          <button type="submit" class="btn btn-primary">Add to Stock</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Received Stock Log</h2><a href="#batches" class="btn btn-sm">View Batches</a></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Product</th><th>Batch</th><th class="num">Qty</th><th class="num">Unit Cost</th><th class="num">Total Cost</th><th>By</th></tr></thead>
            <tbody>
              ${
                receivedMvs.length
                  ? receivedMvs
                      .map((m) => {
                        const totalCost = Math.abs(Number(m.quantityDelta || 0)) * Number(m.unitPrice || 0);
                        return `<tr>
                          <td>${esc(m.createdAt.slice(0, 16).replace('T', ' '))}</td>
                          <td><a href="#product/${m.productId}" class="cell-title">${esc(m.product ? m.product.name : 'Item')}</a></td>
                          <td class="mono">${esc(m.batch ? m.batch.batchNumber : '')}</td>
                          <td class="num"><strong>+${m.quantityDelta}</strong></td>
                          <td class="num">${money(m.unitPrice)}</td>
                          <td class="num">${money(totalCost)}</td>
                          <td>${esc(m.performedByName || '')}</td>
                        </tr>`;
                      })
                      .join('')
                  : '<tr><td colspan="7" class="empty-state">No received stock entries yet.</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderAlerts() {
    const r = state.reports;
    return `
      <div class="grid-4">
        <div class="stat-card"><div class="stat-top"><span class="stat-label">Out of Stock</span></div><div class="stat-val" style="color:var(--danger);">${r.outOfStockCount}</div></div>
        <div class="stat-card"><div class="stat-top"><span class="stat-label">Low Stock</span></div><div class="stat-val" style="color:var(--warn);">${r.lowStockCount}</div></div>
        <div class="stat-card"><div class="stat-top"><span class="stat-label">Expired / 30 Days</span></div><div class="stat-val" style="color:var(--danger);">${r.expiredCount + r.expiring30Count}</div><div class="stat-sub">${r.expiredCount} expired · ${r.expiring30Count} within 30d</div></div>
        <div class="stat-card"><div class="stat-top"><span class="stat-label">60 / 90 Days</span></div><div class="stat-val" style="color:var(--info);">${r.expiring60Count + r.expiring90Count}</div><div class="stat-sub">${r.expiring60Count} in 60d · ${r.expiring90Count} in 90d</div></div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Low Stock &amp; Out-of-Stock</h2><a href="#report/low_stock" class="btn btn-sm">Report</a></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th class="num">Sellable</th><th class="num">Reorder At</th><th>Last Supplier</th><th>Status</th><th></th></tr></thead>
            <tbody>
              ${
                r.lowStockRows.length
                  ? r.lowStockRows
                      .map(
                        (row) => `<tr>
                    <td><a href="#product/${row.productId}" class="cell-title">${esc(row.product)}</a><div class="cell-sub">${esc(row.category)} · ${esc(row.unit)}</div></td>
                    <td class="num"><strong>${row.sellableStock}</strong></td>
                    <td class="num">${row.reorderLevel}</td>
                    <td>${esc(row.lastSupplier)}</td>
                    <td><span class="badge ${row.status === 'Out of Stock' ? 'badge-danger' : 'badge-warn'}">${esc(row.status)}</span></td>
                    <td style="text-align:right;"><a href="#receive/${row.productId}" class="btn btn-sm btn-primary">Receive</a></td>
                  </tr>`
                      )
                      .join('')
                  : '<tr><td colspan="6" class="empty-state">All products are stocked above reorder levels.</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Expiry Watchlist (Expired, 30, 60, 90 Days)</h2><a href="#report/expiry" class="btn btn-sm">Report</a></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product &amp; Batch</th><th>Expiry</th><th>Window</th><th class="num">Qty</th><th class="num">Retail Value</th>${isOwner() ? '<th class="num">Cost Value</th>' : ''}<th></th></tr></thead>
            <tbody>
              ${
                r.expiryRows.length
                  ? r.expiryRows
                      .map(
                        (row) => `<tr>
                    <td><a href="#product/${row.productId}" class="cell-title">${esc(row.product)}</a><div class="cell-sub">Batch <span class="mono">${esc(row.batchNumber)}</span></div></td>
                    <td><div>${esc(row.expiryDate)}</div><div class="cell-sub">${row.daysLeft}d</div></td>
                    <td>${badgeForExpiry(row.bucket)}</td>
                    <td class="num"><strong>${row.quantity}</strong></td>
                    <td class="num">${money(row.retailValue)}</td>
                    ${isOwner() ? `<td class="num">${money(row.costValue)}</td>` : ''}
                    <td style="text-align:right;">${row.bucket === 'EXPIRED' ? `<button type="button" class="btn btn-sm btn-danger writeoff-btn" data-batch-id="${row.batchId}">Write Off</button>` : '<span class="muted" style="font-size:12px;">Sell oldest first</span>'}</td>
                  </tr>`
                      )
                      .join('')
                  : '<tr><td colspan="7" class="empty-state">No batches expiring within 90 days.</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderProducts() {
    const { q, category, status } = state.productFilters;
    const categories = Array.from(new Set(state.snap.products.map((p) => p.category))).sort();
    const filtered = state.snap.products.filter((p) => {
      if (q && !`${p.name} ${p.genericName} ${p.barcode}`.toLowerCase().includes(q.toLowerCase())) return false;
      if (category && p.category !== category) return false;
      if (status === 'LOW' && !(p.sellableStock > 0 && p.sellableStock <= p.reorderLevel)) return false;
      if (status === 'OUT' && p.sellableStock > 0) return false;
      if (status === 'IN' && p.sellableStock <= p.reorderLevel) return false;
      return true;
    });

    const editTarget = state.editProductId ? state.snap.products.find((p) => p.id === state.editProductId) : null;
    const suppliers = state.snap.suppliers.filter((s) => s.isActive);
    const minExp = new Date();
    minExp.setDate(minExp.getDate() + 1);
    const defaultExp = new Date();
    defaultExp.setDate(defaultExp.getDate() + 365);
    const formCard =
      state.showFormModal === 'product'
        ? `<div class="card">
            <div class="card-header"><h2 class="card-title">${editTarget ? 'Edit &amp; Stock Product' : 'Add &amp; Stock Product'}</h2><button type="button" class="btn btn-sm btn-ghost" id="close-modal-btn">Cancel</button></div>
            <form id="product-form">
              <div class="form-grid">
                <div class="field"><label>Product / Brand Name</label><input type="text" id="prod-name" value="${esc(editTarget ? editTarget.name : '')}" required></div>
                <div class="field"><label>Generic Name</label><input type="text" id="prod-generic" value="${esc(editTarget ? editTarget.genericName : '')}"></div>
                <div class="field"><label>Category</label><input type="text" id="prod-cat" value="${esc(editTarget ? editTarget.category : '')}" placeholder="e.g. Antibiotics" required></div>
                <div class="field"><label>Unit</label><select id="prod-unit">${UNITS.map(([v, lbl]) => `<option value="${v}" ${(editTarget ? editTarget.unit : 'tablet') === v ? 'selected' : ''}>${lbl}</option>`).join('')}</select></div>
                <div class="field"><label>Barcode (optional)</label><input type="text" id="prod-barcode" value="${esc(editTarget ? editTarget.barcode : '')}"></div>
                <div class="field"><label>Reorder Level</label><input type="number" id="prod-reorder" min="0" value="${editTarget ? editTarget.reorderLevel : 10}" required></div>
                <div class="field"><label>Selling Price</label><input type="number" id="prod-price" min="0" step="0.01" value="${editTarget ? editTarget.sellingPrice : '0.00'}" required></div>
                <div class="field" style="justify-content:center;"><label style="display:flex;align-items:center;gap:8px;cursor:pointer;"><input type="checkbox" id="prod-active" ${!editTarget || editTarget.isActive ? 'checked' : ''}> Active in catalog</label></div>
              </div>
              <div style="margin:12px 0 14px;padding:12px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);">
                <div style="font-weight:600;font-size:13px;margin-bottom:8px;">Add Stock (Automatically updates Receive Stock)</div>
                <div class="form-grid">
                  <div class="field"><label for="prod-stock-qty">Quantity to Stock</label><input type="number" id="prod-stock-qty" min="0" value="0" placeholder="0"></div>
                  <div class="field"><label for="prod-cost">Cost / Buying Price per Unit</label><input type="number" id="prod-cost" min="0" step="0.01" value="0.00"></div>
                  <div class="field"><label for="prod-batch">Batch Number (optional)</label><input type="text" id="prod-batch" placeholder="Auto-generated if blank"></div>
                  <div class="field"><label for="prod-expiry">Expiry Date</label><input type="date" id="prod-expiry" value="${defaultExp.toISOString().slice(0, 10)}" min="${minExp.toISOString().slice(0, 10)}"></div>
                  <div class="field"><label for="prod-supplier">Supplier (optional)</label><select id="prod-supplier"><option value="">— Select supplier —</option>${suppliers.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></div>
                </div>
              </div>
              <button type="submit" class="btn btn-primary">${editTarget ? 'Save &amp; Update Stock' : 'Create &amp; Stock Product'}</button>
            </form>
          </div>`
        : '';

    return `
      ${formCard}
      <div class="card">
        <div class="toolbar">
          <div style="display:flex;gap:8px;flex-wrap:wrap;flex:1;">
            <input type="text" id="prod-search" placeholder="Search name, generic, barcode..." value="${esc(q)}" style="min-width:200px;">
            <select id="prod-cat-filter"><option value="">All Categories</option>${categories.map((c) => `<option value="${esc(c)}" ${c === category ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>
            <select id="prod-status-filter"><option value="">All Statuses</option><option value="IN" ${status === 'IN' ? 'selected' : ''}>In Stock</option><option value="LOW" ${status === 'LOW' ? 'selected' : ''}>Low Stock</option><option value="OUT" ${status === 'OUT' ? 'selected' : ''}>Out of Stock</option></select>
          </div>
          <button type="button" id="new-product-btn" class="btn btn-primary">+ Add Product</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th>Category</th><th>Unit</th><th class="num">Sellable</th><th class="num">Selling Price</th><th>Status</th><th></th></tr></thead>
            <tbody>
              ${
                filtered.length
                  ? filtered
                      .map((p) => {
                        const badge = p.stockStatus === 'OUT_OF_STOCK' ? '<span class="badge badge-danger">Out of Stock</span>' : p.stockStatus === 'LOW_STOCK' ? '<span class="badge badge-warn">Low Stock</span>' : '<span class="badge badge-ok">In Stock</span>';
                        return `<tr>
                          <td><a href="#product/${p.id}" class="cell-title">${esc(p.name)}</a><div class="cell-sub">${esc(p.genericName || '—')}${p.barcode ? ` · <span class="mono">${esc(p.barcode)}</span>` : ''}</div></td>
                          <td>${esc(p.category)}</td>
                          <td>${esc(p.unit)}</td>
                          <td class="num"><strong>${p.sellableStock}</strong></td>
                          <td class="num">${money(p.sellingPrice)}</td>
                          <td>${badge}</td>
                          <td style="text-align:right;white-space:nowrap;">
                            <button type="button" class="btn btn-sm btn-primary stock-product-btn" data-id="${p.id}">+ Stock</button>
                            <button type="button" class="btn btn-sm edit-product-btn" data-id="${p.id}">Edit</button>
                          </td>
                        </tr>`;
                      })
                      .join('')
                  : '<tr><td colspan="7" class="empty-state">No products match yet. Click "+ Add Product" to add one.</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderProductDetail() {
    const pid = Number(state.routeParam);
    const product = state.snap.products.find((p) => p.id === pid);
    if (!product) return '<div class="card"><div class="empty-state">Product not found. <a href="#products">Back to products</a></div></div>';
    const batches = state.snap.batches.filter((b) => b.productId === pid);
    const movements = state.snap.movements.filter((m) => m.productId === pid).slice(0, 30);

    return `
      <div class="page-header">
        <div>
          <div style="font-size:20px;font-weight:700;">${esc(product.name)}</div>
          <div class="page-subtitle">${esc(product.genericName || 'No generic name')} · ${esc(product.category)} · ${esc(product.unit)} · Price: ${money(product.sellingPrice)}</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <a href="#receive/${product.id}" class="btn btn-primary">+ Receive Batch</a>
          <a href="#products" class="btn">Back</a>
        </div>
      </div>

      <div class="grid-3">
        <div class="stat-card"><div class="stat-top"><span class="stat-label">Sellable Stock</span></div><div class="stat-val">${product.sellableStock}</div><div class="stat-sub">Reorder level: ${product.reorderLevel}</div></div>
        <div class="stat-card"><div class="stat-top"><span class="stat-label">Total Stock (incl. expired)</span></div><div class="stat-val">${product.currentStock}</div></div>
        <div class="stat-card"><div class="stat-top"><span class="stat-label">Barcode</span></div><div class="stat-val" style="font-size:18px;">${esc(product.barcode || '—')}</div></div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Batches &amp; Quick Adjustment</h2></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Batch</th><th>Supplier</th><th>Expiry</th><th class="num">Qty</th>${isOwner() ? '<th class="num">Cost</th>' : ''}<th>Status</th></tr></thead>
            <tbody>
              ${
                batches.length
                  ? batches
                      .map((b) => `<tr><td class="mono">${esc(b.batchNumber)}</td><td>${esc(b.supplier ? b.supplier.name : '—')}</td><td>${esc(b.expiryDate)}</td><td class="num"><strong>${b.quantity}</strong></td>${isOwner() ? `<td class="num">${money(b.costPrice)}</td>` : ''}<td>${badgeForExpiry(b.bucket)}</td></tr>`)
                      .join('')
                  : '<tr><td colspan="6" class="empty-state">No batches received yet.</td></tr>'
              }
            </tbody>
          </table>
        </div>
        ${
          batches.length
            ? `<form id="adjust-form" style="margin-top:16px;padding-top:14px;border-top:1px solid var(--border);">
                <div class="form-grid">
                  <div class="field"><label>Batch to Adjust</label><select id="adj-batch" required>${batches.map((b) => `<option value="${b.id}">${esc(b.batchNumber)} (Exp ${esc(b.expiryDate)}, Qty: ${b.quantity})</option>`).join('')}</select></div>
                  <div class="field"><label>Change (+ or -)</label><input type="number" id="adj-delta" placeholder="e.g. -2 or 5" required></div>
                  <div class="field"><label>Reason</label><select id="adj-reason">${ADJUSTMENT_REASONS.map((r) => `<option value="${esc(r)}">${esc(r)}</option>`).join('')}</select></div>
                  <div class="field"><label>Details</label><input type="text" id="adj-detail" placeholder="Short explanation"></div>
                </div>
                <button type="submit" class="btn btn-sm btn-primary">Post Stock Adjustment</button>
              </form>`
            : ''
        }
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Recent Movements</h2></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Type</th><th>Batch</th><th class="num">Delta</th><th>Ref / Reason</th><th>By</th></tr></thead>
            <tbody>
              ${
                movements.length
                  ? movements.map((m) => `<tr><td>${esc(m.createdAt.slice(0, 16).replace('T', ' '))}</td><td><span class="badge badge-muted">${esc(m.movementType)}</span></td><td class="mono">${esc(m.batch ? m.batch.batchNumber : '')}</td><td class="num"><strong>${m.quantityDelta > 0 ? `+${m.quantityDelta}` : m.quantityDelta}</strong></td><td>${esc(m.reference || m.reason || '—')}</td><td>${esc(m.performedByName)}</td></tr>`).join('')
                  : '<tr><td colspan="6" class="empty-state">No movements yet.</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderBatches() {
    const f = state.batchFilter;
    const batches = state.snap.batches.filter((b) => {
      if (f === 'in_stock') return b.quantity > 0;
      if (f === 'expiring') return b.quantity > 0 && b.bucket !== 'OK';
      return true;
    });
    return `
      <div class="card">
        <div class="toolbar">
          <div style="display:flex;gap:8px;">
            <select id="batch-filter-sel">
              <option value="all" ${f === 'all' ? 'selected' : ''}>All Batches</option>
              <option value="in_stock" ${f === 'in_stock' ? 'selected' : ''}>In Stock Only</option>
              <option value="expiring" ${f === 'expiring' ? 'selected' : ''}>Expired &amp; Expiring (90d)</option>
            </select>
          </div>
          <a href="#receive" class="btn btn-primary">+ Receive Stock</a>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th>Batch</th><th>Supplier</th><th>Expiry</th><th class="num">Qty</th>${isOwner() ? '<th class="num">Cost</th>' : ''}<th>Status</th></tr></thead>
            <tbody>
              ${
                batches.length
                  ? batches
                      .map((b) => `<tr><td><a href="#product/${b.productId}" class="cell-title">${esc(b.product ? b.product.name : '')}</a></td><td class="mono">${esc(b.batchNumber)}</td><td>${esc(b.supplier ? b.supplier.name : '—')}</td><td>${esc(b.expiryDate)} (${b.daysLeft}d)</td><td class="num"><strong>${b.quantity}</strong></td>${isOwner() ? `<td class="num">${money(b.costPrice)}</td>` : ''}<td>${badgeForExpiry(b.bucket)}</td></tr>`)
                      .join('')
                  : '<tr><td colspan="7" class="empty-state">No batches found.</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderSuppliers() {
    const editTarget = state.editSupplierId ? state.snap.suppliers.find((s) => s.id === state.editSupplierId) : null;
    const formCard =
      state.showFormModal === 'supplier'
        ? `<div class="card">
            <div class="card-header"><h2 class="card-title">${editTarget ? 'Edit Supplier' : 'Add Supplier'}</h2><button type="button" class="btn btn-sm btn-ghost" id="close-modal-btn">Cancel</button></div>
            <form id="supplier-form">
              <div class="form-grid">
                <div class="field"><label>Supplier Name</label><input type="text" id="sup-name" value="${esc(editTarget ? editTarget.name : '')}" required></div>
                <div class="field"><label>Contact (Phone / Email)</label><input type="text" id="sup-contact" value="${esc(editTarget ? editTarget.contact : '')}" required></div>
                <div class="field"><label>Payment / Delivery Terms</label><input type="text" id="sup-terms" value="${esc(editTarget ? editTarget.terms : '')}" placeholder="e.g. Net 30"></div>
                <div class="field" style="justify-content:center;"><label style="display:flex;align-items:center;gap:8px;"><input type="checkbox" id="sup-active" ${!editTarget || editTarget.isActive ? 'checked' : ''}> Active</label></div>
              </div>
              <button type="submit" class="btn btn-primary">${editTarget ? 'Save Changes' : 'Create Supplier'}</button>
            </form>
          </div>`
        : '';

    return `
      ${formCard}
      <div class="card">
        <div class="card-header"><h2 class="card-title">Suppliers</h2><button type="button" id="new-supplier-btn" class="btn btn-primary">+ Add Supplier</button></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Contact</th><th>Terms</th><th>Status</th><th></th></tr></thead>
            <tbody>
              ${
                state.snap.suppliers.length
                  ? state.snap.suppliers
                      .map((s) => `<tr><td class="cell-title">${esc(s.name)}</td><td>${esc(s.contact)}</td><td>${esc(s.terms || '—')}</td><td><span class="badge ${s.isActive ? 'badge-ok' : 'badge-muted'}">${s.isActive ? 'Active' : 'Inactive'}</span></td><td style="text-align:right;"><button type="button" class="btn btn-sm edit-supplier-btn" data-id="${s.id}">Edit</button></td></tr>`)
                      .join('')
                  : '<tr><td colspan="5" class="empty-state">No suppliers added yet.</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderReportsHub() {
    const cards = [
      ['daily_summary', 'Daily Money', 'badge-info', 'Daily Buy & Sell Summary', 'Money spent buying stock and money received from sales per day.'],
      ['low_stock', 'Replenishment', 'badge-warn', 'Low Stock & Out-of-Stock', 'Items at or below reorder threshold with deficit counts.'],
      ['expiry', 'Expiry Risk', 'badge-danger', 'Near-Expiry & Expired', 'Batches expired or expiring within 30, 60, and 90 days.'],
      ['movers', 'Sales Velocity', 'badge-ok', 'Fast & Slow Movers', 'Units sold, daily velocity, and days of stock cover.'],
      ['movement_history', 'Audit Trail', 'badge-muted', 'Movement History', 'Complete ledger of receipts, sales, adjustments & write-offs.'],
    ];
    return `
      <div class="page-header"><div><div style="font-size:18px;font-weight:700;">Pharmacy Reports</div><div class="page-subtitle">View offline reports on screen, download CSV (Excel), or Print / Save PDF.</div></div></div>
      <div class="grid-3">
        ${cards
          .map(
            ([id, tag, cls, title, desc]) => `<div class="card">
              <div class="badge ${cls}" style="margin-bottom:10px;">${tag}</div>
              <h2 class="card-title" style="margin-bottom:6px;">${title}</h2>
              <p class="muted" style="margin-top:0;">${desc}</p>
              <div style="display:flex;gap:8px;margin-top:14px;"><a href="#report/${id}" class="btn btn-primary btn-sm">View Report</a></div>
            </div>`
          )
          .join('')}
      </div>
    `;
  }

  function getReportTableData(type) {
    const r = state.reports;
    if (type === 'daily_summary' || type === 'stock_value') {
      return {
        title: 'Daily Buy & Sell Summary',
        cols: ['Date', 'Units Sold', 'Sales Amount (Sold)', 'Units Bought', 'Purchase Amount (Bought)'],
        rows: r.dailyMoneyRows.map((x) => [
          x.date,
          x.unitsSold,
          x.salesAmount.toFixed(2),
          x.unitsBought,
          x.purchaseAmount.toFixed(2),
        ]),
      };
    }
    if (type === 'low_stock') {
      return {
        title: 'Low Stock & Out-of-Stock',
        cols: ['Product', 'Category', 'Unit', 'Sellable', 'Reorder At', 'Deficit', 'Last Supplier', 'Status'],
        rows: r.lowStockRows.map((x) => [x.product, x.category, x.unit, x.sellableStock, x.reorderLevel, x.deficit, x.lastSupplier, x.status]),
      };
    }
    if (type === 'expiry') {
      const cols = ['Product', 'Batch', 'Expiry', 'Days Left', 'Window', 'Qty', 'Retail Value'];
      if (isOwner()) cols.push('Cost Value');
      const rows = r.expiryRows.map((x) => {
        const base = [x.product, x.batchNumber, x.expiryDate, x.daysLeft, x.bucket, x.quantity, x.retailValue.toFixed(2)];
        if (isOwner()) base.push(x.costValue.toFixed(2));
        return base;
      });
      return { title: 'Near-Expiry & Expired Stock', cols, rows };
    }
    if (type === 'movers') {
      const movers = r.buildMovers(state.moverDays);
      return {
        title: `Fast & Slow Movers (${state.moverDays} Days)`,
        cols: ['Product', 'Category', 'Units Sold', 'Daily Velocity', 'Sellable Stock', 'Est. Cover (Days)'],
        rows: movers.map((x) => [x.product, x.category, x.unitsSold, x.dailyVelocity.toFixed(2), x.sellableStock, x.coverDays == null ? '—' : x.coverDays]),
      };
    }
    const mvs = state.snap.movements.filter((m) => {
      if (state.movementFilters.productId && String(m.productId) !== String(state.movementFilters.productId)) return false;
      if (state.movementFilters.type && m.movementType !== state.movementFilters.type) return false;
      return true;
    });
    return {
      title: 'Stock Movement History',
      cols: ['Date', 'Type', 'Product', 'Batch', 'Delta', 'Reference', 'Reason', 'User'],
      rows: mvs.map((m) => [
        m.createdAt.slice(0, 16).replace('T', ' '),
        m.movementType,
        m.product ? m.product.name : '',
        m.batch ? m.batch.batchNumber : '',
        m.quantityDelta,
        m.reference || '',
        m.reason || '',
        m.performedByName || '',
      ]),
    };
  }

  function renderReportDetail() {
    const type = state.routeParam || 'daily_summary';
    const data = getReportTableData(type);
    const filterBar =
      type === 'movers'
        ? `<select id="mover-days-sel" class="no-print"><option value="7" ${state.moverDays === 7 ? 'selected' : ''}>Last 7 Days</option><option value="30" ${state.moverDays === 30 ? 'selected' : ''}>Last 30 Days</option><option value="90" ${state.moverDays === 90 ? 'selected' : ''}>Last 90 Days</option></select>`
        : type === 'movement_history'
          ? `<select id="mv-prod-filter" class="no-print"><option value="">All Products</option>${state.snap.products.map((p) => `<option value="${p.id}" ${String(p.id) === String(state.movementFilters.productId) ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select>
             <select id="mv-type-filter" class="no-print"><option value="">All Types</option>${['RECEIVED', 'SOLD', 'ADJUSTED', 'EXPIRED', 'RETURNED'].map((t) => `<option value="${t}" ${t === state.movementFilters.type ? 'selected' : ''}>${t}</option>`).join('')}</select>`
          : '';

    return `
      <div class="card">
        <div class="toolbar">
          <div><h2 class="card-title">${esc(data.title)}</h2><div class="cell-sub">${data.rows.length} row(s)</div></div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;" class="no-print">
            ${filterBar}
            <button type="button" id="export-csv-btn" class="btn btn-primary btn-sm">Download CSV (Excel)</button>
            <button type="button" onclick="window.print()" class="btn btn-sm">Print / PDF</button>
            <a href="#reports" class="btn btn-sm">Back</a>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>${data.cols.map((c) => `<th>${esc(c)}</th>`).join('')}</tr></thead>
            <tbody>
              ${
                data.rows.length
                  ? data.rows.map((row) => `<tr>${row.map((cell) => `<td>${esc(cell)}</td>`).join('')}</tr>`).join('')
                  : `<tr><td colspan="${data.cols.length}" class="empty-state">No records for this report.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderUsers() {
    if (!isOwner()) return '<div class="card"><div class="empty-state">Admin access required.</div></div>';
    const editTarget = state.editUserId ? state.snap.users.find((u) => u.id === state.editUserId) : null;
    const formCard =
      state.showFormModal === 'user'
        ? `<div class="card">
            <div class="card-header"><h2 class="card-title">${editTarget ? 'Edit Staff Account' : 'Add Staff Account'}</h2><button type="button" class="btn btn-sm btn-ghost" id="close-modal-btn">Cancel</button></div>
            <form id="user-form">
              <div class="form-grid">
                <div class="field"><label>Full Name</label><input type="text" id="usr-name" value="${esc(editTarget ? editTarget.name : '')}" required></div>
                <div class="field"><label>Email</label><input type="email" id="usr-email" value="${esc(editTarget ? editTarget.email : '')}"></div>
                <div class="field"><label>Phone</label><input type="text" id="usr-phone" value="${esc(editTarget ? editTarget.phone : '')}"></div>
                <div class="field"><label>Role</label><select id="usr-role"><option value="PHARMACIST" ${!editTarget || editTarget.role === 'PHARMACIST' ? 'selected' : ''}>Pharmacist</option><option value="OWNER" ${editTarget && editTarget.role === 'OWNER' ? 'selected' : ''}>Admin</option></select></div>
                <div class="field"><label>${editTarget ? 'New Password (leave blank to keep)' : 'Password'}</label><input type="password" id="usr-pass" ${editTarget ? '' : 'required'} minlength="6"></div>
                <div class="field" style="justify-content:center;"><label style="display:flex;align-items:center;gap:8px;"><input type="checkbox" id="usr-active" ${!editTarget || editTarget.isActive ? 'checked' : ''}> Active</label></div>
              </div>
              <button type="submit" class="btn btn-primary">${editTarget ? 'Save Changes' : 'Create User'}</button>
            </form>
          </div>`
        : '';

    return `
      ${formCard}
      <div class="card">
        <div class="card-header"><h2 class="card-title">Staff &amp; Roles</h2><button type="button" id="new-user-btn" class="btn btn-primary">+ Add Staff</button></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Email / Phone</th><th>Role</th><th>Status</th><th></th></tr></thead>
            <tbody>
              ${state.snap.users
                .map(
                  (u) => `<tr><td class="cell-title">${esc(u.name)}</td><td>${esc(u.email || u.phone || '—')}</td><td><span class="badge badge-info">${u.role === 'OWNER' ? 'Admin' : 'Pharmacist'}</span></td><td><span class="badge ${u.isActive ? 'badge-ok' : 'badge-muted'}">${u.isActive ? 'Active' : 'Inactive'}</span></td><td style="text-align:right;"><button type="button" class="btn btn-sm edit-user-btn" data-id="${u.id}">Edit</button></td></tr>`
                )
                .join('')}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function cloudStatusBadgeHTML(cs) {
    if (!cs || !cs.configured) return '<span class="badge badge-muted">Not Configured</span>';
    if (cs.status === 'SYNCING') return '<span class="badge badge-info">Backing Up…</span>';
    if (cs.status === 'OK') return '<span class="badge badge-ok">Backed Up</span>';
    if (cs.status === 'PENDING' || cs.status === 'OFFLINE') return '<span class="badge badge-warn">Waiting for Internet</span>';
    if (cs.status === 'ERROR') return '<span class="badge badge-danger">Backup Error</span>';
    return '<span class="badge badge-info">Ready</span>';
  }

  function renderBackup() {
    if (!isOwner()) return '<div class="card"><div class="empty-state">Admin access required.</div></div>';
    const shareUrl = window.location.href.split('#')[0];
    const cfg = state.snap.config;
    const ccfg = state.cloudCfg || {};
    const cs = state.cloudStatus || {};
    const activeProvider = state.cloudProviderDraft || ccfg.provider || 'supabase';
    const lastAt = cs.lastBackupAt ? cs.lastBackupAt.slice(0, 16).replace('T', ' ') + ' UTC' : '';

    let providerFields = '';
    if (activeProvider === 'supabase') {
      providerFields = `
        <div class="form-grid">
          <div class="field"><label for="cb-supa-url">Supabase Project URL</label><input type="url" id="cb-supa-url" value="${esc(ccfg.supabaseUrl || '')}" placeholder="https://yourproject.supabase.co"></div>
          <div class="field"><label for="cb-supa-bucket">Storage Bucket Name</label><input type="text" id="cb-supa-bucket" value="${esc(ccfg.supabaseBucket || 'pharmacy-backups')}" placeholder="pharmacy-backups"></div>
          <div class="field"><label for="cb-supa-key">Supabase API Key / Token ${ccfg.supabaseKey ? '<span class="badge badge-ok">Saved</span>' : ''}</label><input type="password" id="cb-supa-key" placeholder="${ccfg.supabaseKey ? 'Leave blank to keep saved key' : 'Enter Supabase service_role or bucket key'}"></div>
          <div class="field"><label for="cb-prefix">Folder Prefix</label><input type="text" id="cb-prefix" value="${esc(ccfg.prefix || 'pharmacy-backups/')}" placeholder="pharmacy-backups/"></div>
        </div>`;
    } else if (activeProvider === 's3') {
      providerFields = `
        <div class="form-grid">
          <div class="field"><label for="cb-s3-endpoint">S3 Endpoint URL</label><input type="url" id="cb-s3-endpoint" value="${esc(ccfg.s3Endpoint || '')}" placeholder="https://<account>.r2.cloudflarestorage.com"></div>
          <div class="field"><label for="cb-s3-bucket">Bucket Name</label><input type="text" id="cb-s3-bucket" value="${esc(ccfg.s3Bucket || '')}" placeholder="pharmacy-backups"></div>
          <div class="field"><label for="cb-s3-region">Region</label><input type="text" id="cb-s3-region" value="${esc(ccfg.s3Region || 'auto')}" placeholder="auto or us-east-1"></div>
          <div class="field"><label for="cb-prefix">Folder Prefix</label><input type="text" id="cb-prefix" value="${esc(ccfg.prefix || 'pharmacy-backups/')}" placeholder="pharmacy-backups/"></div>
          <div class="field"><label for="cb-s3-access">Access Key ID</label><input type="text" id="cb-s3-access" value="${esc(ccfg.s3AccessKey || '')}" placeholder="Access Key ID"></div>
          <div class="field"><label for="cb-s3-secret">Secret Access Key ${ccfg.s3SecretKey ? '<span class="badge badge-ok">Saved</span>' : ''}</label><input type="password" id="cb-s3-secret" placeholder="${ccfg.s3SecretKey ? 'Leave blank to keep saved secret' : 'Enter Secret Access Key'}"></div>
        </div>
        <div class="muted" style="font-size:12px;margin-bottom:10px;">Tip: For direct browser uploads to Cloudflare R2 / AWS S3 / Backblaze B2, allow <span class="mono">PUT</span> and <span class="mono">GET</span> in the bucket CORS policy.</div>`;
    } else {
      providerFields = `
        <div class="form-grid">
          <div class="field"><label for="cb-wh-url">HTTPS Backup Endpoint URL</label><input type="url" id="cb-wh-url" value="${esc(ccfg.webhookUrl || '')}" placeholder="https://your-backup-endpoint.example/backup"></div>
          <div class="field"><label for="cb-wh-token">Bearer Token (optional) ${ccfg.webhookToken ? '<span class="badge badge-ok">Saved</span>' : ''}</label><input type="password" id="cb-wh-token" placeholder="${ccfg.webhookToken ? 'Leave blank to keep saved token' : 'Optional authorization token'}"></div>
        </div>`;
    }

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title" style="font-size:16px;">Hybrid Cloud Auto-Backup</h2>
            <div class="cell-sub">Works 100% offline on this device and automatically backs up to cloud storage whenever internet is connected.</div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            ${cs.configured ? `<button type="button" id="cloud-backup-now-btn" class="btn btn-primary" ${cs.inFlight ? 'disabled' : ''}>${cs.inFlight ? 'Backing Up…' : 'Backup to Cloud Now'}</button>` : ''}
            ${cs.configured && activeProvider !== 'webhook' ? '<button type="button" id="cloud-restore-btn" class="btn">Restore Latest from Cloud</button>' : ''}
          </div>
        </div>

        <div class="grid-3" style="margin-bottom:16px;">
          <div style="padding:12px;border:1px solid var(--border);border-radius:var(--radius-sm);">
            <div class="muted" style="font-size:12px;">Connection &amp; Storage</div>
            <div style="font-weight:700;font-size:15px;margin-top:2px;">${state.online ? '<span class="badge badge-ok">Online</span>' : '<span class="badge badge-warn">Offline</span>'}</div>
            <div class="muted" style="font-size:11.5px;margin-top:4px;">Engine: <strong>${esc(DB.getStorageMode())}</strong></div>
          </div>
          <div style="padding:12px;border:1px solid var(--border);border-radius:var(--radius-sm);">
            <div class="muted" style="font-size:12px;">Cloud Backup Status</div>
            <div style="margin-top:2px;">${cloudStatusBadgeHTML(cs)}</div>
          </div>
          <div style="padding:12px;border:1px solid var(--border);border-radius:var(--radius-sm);">
            <div class="muted" style="font-size:12px;">Last Cloud Snapshot</div>
            <div style="font-size:12.5px;margin-top:4px;">${lastAt ? `<strong>${esc(lastAt)}</strong><br>` : ''}<span class="muted">${esc(cs.message || 'Configure a cloud bucket below.')}</span></div>
          </div>
        </div>

        <form id="cloud-backup-form">
          <div class="form-grid">
            <div class="field" style="justify-content:center;">
              <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
                <input type="checkbox" id="cb-enabled" ${ccfg.enabled !== false ? 'checked' : ''}>
                Automatically backup when internet is connected
              </label>
              <span class="helptext">Uploads changes automatically after edits or when reconnecting online.</span>
            </div>
            <div class="field">
              <label for="cb-provider">Cloud Storage Provider</label>
              <select id="cb-provider">
                <option value="supabase" ${activeProvider === 'supabase' ? 'selected' : ''}>Supabase Storage (Recommended)</option>
                <option value="s3" ${activeProvider === 's3' ? 'selected' : ''}>S3-Compatible (Cloudflare R2 / AWS S3 / B2)</option>
                <option value="webhook" ${activeProvider === 'webhook' ? 'selected' : ''}>Custom HTTPS Webhook</option>
              </select>
            </div>
          </div>
          ${providerFields}
          <button type="submit" class="btn btn-primary btn-sm">Save Cloud Backup Settings</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title" style="font-size:16px;">Install &amp; Share App Link</h2>
            <div class="cell-sub">Anyone opening this link can install the app on Laptop, Computer, Android, or iPhone.</div>
          </div>
        </div>
        <div class="field">
          <label for="share-url-inp">App Link</label>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <input type="text" id="share-url-inp" value="${esc(shareUrl)}" readonly class="mono" style="flex:1;min-width:200px;">
            <button type="button" class="btn btn-primary" id="copy-share-btn">Copy Link</button>
          </div>
        </div>
        ${installBannerHTML()}
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Pharmacy Settings &amp; Local File Backup</h2></div>
        <form id="settings-form" style="margin-bottom:16px;padding-bottom:16px;border-bottom:1px solid var(--border);">
          <div class="form-grid">
            <div class="field"><label>Pharmacy Name</label><input type="text" id="cfg-name" value="${esc(cfg.pharmacyName)}" required></div>
            <div class="field"><label>Currency Symbol</label><input type="text" id="cfg-currency" value="${esc(cfg.currencySymbol)}" required></div>
          </div>
          <button type="submit" class="btn btn-primary btn-sm">Save Settings</button>
        </form>

        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <button type="button" id="export-backup-btn" class="btn btn-primary">Download Backup (.json)</button>
          <label class="btn" style="cursor:pointer;">Restore Backup (.json)<input type="file" id="import-backup-input" accept=".json,application/json" style="display:none;"></label>
          <button type="button" id="load-sample-btn" class="btn">Load Sample Pharmacy Data</button>
          <button type="button" id="reset-app-btn" class="btn btn-danger">Clear Everything &amp; Reset to Default Admin</button>
        </div>
      </div>
    `;
  }

  function renderAppShell() {
    const r = state.reports;
    const cfg = state.snap.config;
    const alertsHtml = state.flash
      .map((f) => `<div class="alert alert-${esc(f.type)}"><span>${esc(f.text)}</span><button type="button" class="alert-close" onclick="this.parentElement.remove()">&times;</button></div>`)
      .join('');
    state.flash = [];

    let bodyHtml = '';
    if (state.route === 'dashboard') bodyHtml = renderDashboard();
    else if (state.route === 'sell') bodyHtml = renderSell();
    else if (state.route === 'receive') bodyHtml = renderReceive();
    else if (state.route === 'alerts') bodyHtml = renderAlerts();
    else if (state.route === 'products') bodyHtml = renderProducts();
    else if (state.route === 'product') bodyHtml = renderProductDetail();
    else if (state.route === 'batches') bodyHtml = renderBatches();
    else if (state.route === 'suppliers') bodyHtml = renderSuppliers();
    else if (state.route === 'reports') bodyHtml = renderReportsHub();
    else if (state.route === 'report') bodyHtml = renderReportDetail();
    else if (state.route === 'users') bodyHtml = renderUsers();
    else if (state.route === 'backup') bodyHtml = renderBackup();
    else bodyHtml = renderDashboard();

    const active = (name) => (state.route === name || (name === 'products' && state.route === 'product') || (name === 'reports' && state.route === 'report') ? 'active' : '');
    const cs = state.cloudStatus;
    let netBadge;
    if (cs && cs.configured) {
      if (cs.status === 'SYNCING') netBadge = '<span class="role-chip" style="background:var(--info-soft);color:var(--info);">Backing Up…</span>';
      else if (cs.status === 'OK') netBadge = '<span class="role-chip" style="background:var(--ok-soft);color:var(--ok);">Cloud Backed Up</span>';
      else if (cs.status === 'ERROR') netBadge = '<span class="role-chip" style="background:var(--danger-soft);color:var(--danger);">Backup Error</span>';
      else netBadge = '<span class="role-chip" style="background:var(--warn-soft);color:var(--warn);">Backup Pending</span>';
    } else {
      netBadge = state.online ? '<span class="role-chip">Online</span>' : '<span class="role-chip" style="background:var(--ok-soft);color:var(--ok);">Offline</span>';
    }

    document.getElementById('app-root').innerHTML = `
      <div class="sidebar-backdrop" id="sidebar-backdrop"></div>
      <div class="app-shell">
        <aside class="sidebar" id="app-sidebar">
          <div class="brand">
            <div class="brand-mark">Rx</div>
            <div style="min-width:0;flex:1;">
              <div class="brand-title">${esc(cfg.pharmacyName)}</div>
              <div class="brand-sub">Offline Pharmacy App</div>
            </div>
            <button type="button" class="sidebar-close" id="close-sidebar-btn">&times;</button>
          </div>
          <div class="nav-group">
            <div class="nav-label">Daily Work</div>
            <a class="nav-link ${active('dashboard')}" href="#dashboard"><span class="nav-link-inner">Dashboard</span></a>
            <a class="nav-link ${active('sell')}" href="#sell"><span class="nav-link-inner">Sell / Dispense</span></a>
            <a class="nav-link ${active('receive')}" href="#receive"><span class="nav-link-inner">Receive Stock</span></a>
            <a class="nav-link ${active('alerts')}" href="#alerts"><span class="nav-link-inner">Alerts</span>${r.alertBadgeCount ? `<span class="nav-pill">${r.alertBadgeCount}</span>` : ''}</a>
          </div>
          <div class="nav-group">
            <div class="nav-label">Stock Control</div>
            <a class="nav-link ${active('products')}" href="#products"><span class="nav-link-inner">Products &amp; Prices</span></a>
            <a class="nav-link ${active('batches')}" href="#batches"><span class="nav-link-inner">Batches &amp; Expiry</span></a>
            <a class="nav-link ${active('suppliers')}" href="#suppliers"><span class="nav-link-inner">Suppliers</span></a>
          </div>
          <div class="nav-group">
            <div class="nav-label">Reports &amp; Admin</div>
            <a class="nav-link ${active('reports')}" href="#reports"><span class="nav-link-inner">Reports &amp; Exports</span></a>
            ${
              isOwner()
                ? `<a class="nav-link ${active('users')}" href="#users"><span class="nav-link-inner">Staff &amp; Roles</span></a>
                   <a class="nav-link ${active('backup')}" href="#backup"><span class="nav-link-inner">Install, Share &amp; Backup</span></a>`
                : ''
            }
          </div>
          <div class="sidebar-footer">
            <div style="font-weight:600;color:var(--text);">${esc(state.user.name)}</div>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-top:4px;">
              <span>${isOwner() ? 'Admin' : 'Pharmacist'}</span>
              ${netBadge}
            </div>
          </div>
        </aside>

        <div class="main-col">
          <header class="topbar">
            <div class="topbar-left">
              <button type="button" class="menu-toggle" id="open-sidebar-btn">&#9776;</button>
              <h1 class="topbar-title">${esc(pageTitleForRoute())}</h1>
            </div>
            <div class="user-bar">
              ${!isStandalone() ? '<button type="button" id="topbar-install-btn" class="btn btn-sm btn-primary">Install App</button>' : ''}
              <span class="hide-sm">${netBadge}</span>
              <div class="user-meta">
                <div class="user-avatar">${esc(state.user.name.slice(0, 1).toUpperCase())}</div>
                <span class="hide-sm"><strong>${esc(state.user.name)}</strong></span>
              </div>
              <button type="button" id="logout-btn" class="btn btn-sm btn-ghost">Sign out</button>
            </div>
          </header>
          <main class="content">
            ${alertsHtml ? `<div class="messages">${alertsHtml}</div>` : ''}
            ${bodyHtml}
          </main>
        </div>
      </div>

      <nav class="mobile-bottom-nav">
        <a href="#dashboard" class="mobile-nav-item ${active('dashboard')}"><span>Home</span></a>
        <a href="#sell" class="mobile-nav-item ${active('sell')}"><span>Sell</span></a>
        <a href="#receive" class="mobile-nav-item ${active('receive')}"><span>Receive</span></a>
        <a href="#products" class="mobile-nav-item ${active('products')}"><span>Stock</span></a>
        <a href="#alerts" class="mobile-nav-item ${active('alerts')}"><span>Alerts${r.alertBadgeCount ? ` (${r.alertBadgeCount})` : ''}</span></a>
      </nav>
    `;

    bindShellEvents();
  }

  function bindShellEvents() {
    const sidebar = document.getElementById('app-sidebar');
    const backdrop = document.getElementById('sidebar-backdrop');
    const closeNav = () => {
      sidebar.classList.remove('open');
      backdrop.classList.remove('open');
    };
    document.getElementById('open-sidebar-btn').addEventListener('click', () => {
      sidebar.classList.add('open');
      backdrop.classList.add('open');
    });
    document.getElementById('close-sidebar-btn').addEventListener('click', closeNav);
    backdrop.addEventListener('click', closeNav);
    sidebar.querySelectorAll('.nav-link').forEach((el) => el.addEventListener('click', closeNav));

    const topInstall = document.getElementById('topbar-install-btn');
    if (topInstall) {
      topInstall.addEventListener('click', async () => {
        if (state.deferredInstallPrompt) {
          state.deferredInstallPrompt.prompt();
          await state.deferredInstallPrompt.userChoice;
          state.deferredInstallPrompt = null;
          render();
        } else {
          state.showInstallHelp = true;
          navigate('backup');
        }
      });
    }

    document.getElementById('logout-btn').addEventListener('click', async () => {
      await DB.logout();
      await refreshData();
      render();
    });

    if (state.route === 'sell') bindSellEvents();

    const recForm = document.getElementById('receive-form');
    if (recForm) {
      recForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await DB.receiveStock(
            {
              productId: document.getElementById('rec-product').value,
              supplierId: document.getElementById('rec-supplier').value,
              batchNumber: document.getElementById('rec-batch').value,
              expiryDate: document.getElementById('rec-expiry').value,
              quantity: document.getElementById('rec-qty').value,
              costPrice: document.getElementById('rec-cost').value,
              reference: document.getElementById('rec-ref').value,
              notes: document.getElementById('rec-notes').value,
            },
            state.user
          );
          addFlash('success', 'Stock added and Receive Stock updated.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message);
          render();
        }
      });
    }

    document.querySelectorAll('.writeoff-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await DB.writeOffExpiredBatch(btn.dataset.batchId, state.user);
          addFlash('success', 'Expired batch written off.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message);
          render();
        }
      });
    });

    const closeModal = document.getElementById('close-modal-btn');
    if (closeModal) {
      closeModal.addEventListener('click', () => {
        state.showFormModal = null;
        state.editProductId = null;
        state.editSupplierId = null;
        state.editUserId = null;
        render();
      });
    }

    const newProdBtn = document.getElementById('new-product-btn');
    if (newProdBtn) {
      newProdBtn.addEventListener('click', () => {
        state.editProductId = null;
        state.showFormModal = 'product';
        render();
      });
    }
    document.querySelectorAll('.edit-product-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.editProductId = Number(btn.dataset.id);
        state.showFormModal = 'product';
        render();
      });
    });
    document.querySelectorAll('.stock-product-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.editProductId = Number(btn.dataset.id);
        state.showFormModal = 'product';
        render();
        const qtyEl = document.getElementById('prod-stock-qty');
        if (qtyEl) {
          qtyEl.value = '';
          qtyEl.focus();
        }
      });
    });
    const prodForm = document.getElementById('product-form');
    if (prodForm) {
      prodForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          const productId = await DB.saveProduct({
            id: state.editProductId,
            name: document.getElementById('prod-name').value,
            genericName: document.getElementById('prod-generic').value,
            category: document.getElementById('prod-cat').value,
            unit: document.getElementById('prod-unit').value,
            barcode: document.getElementById('prod-barcode').value,
            reorderLevel: document.getElementById('prod-reorder').value,
            sellingPrice: document.getElementById('prod-price').value,
            isActive: document.getElementById('prod-active').checked,
          });
          const stockQty = parseInt(document.getElementById('prod-stock-qty').value || '0', 10);
          if (stockQty > 0) {
            await DB.receiveStock(
              {
                productId,
                supplierId: document.getElementById('prod-supplier').value,
                batchNumber: document.getElementById('prod-batch').value,
                expiryDate: document.getElementById('prod-expiry').value,
                quantity: stockQty,
                costPrice: document.getElementById('prod-cost').value,
                reference: 'AUTO-STOCK',
                notes: 'Stocked from Products',
              },
              state.user
            );
          }
          state.showFormModal = null;
          state.editProductId = null;
          addFlash('success', stockQty > 0 ? `Product saved and ${stockQty} units added to Receive Stock.` : 'Product saved.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message);
          render();
        }
      });
    }

    const prodSearch = document.getElementById('prod-search');
    if (prodSearch) {
      prodSearch.addEventListener('input', (e) => {
        state.productFilters.q = e.target.value;
        render();
        const el = document.getElementById('prod-search');
        if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
      });
      document.getElementById('prod-cat-filter').addEventListener('change', (e) => {
        state.productFilters.category = e.target.value;
        render();
      });
      document.getElementById('prod-status-filter').addEventListener('change', (e) => {
        state.productFilters.status = e.target.value;
        render();
      });
    }

    const adjForm = document.getElementById('adjust-form');
    if (adjForm) {
      adjForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await DB.adjustStock(
            {
              batchId: document.getElementById('adj-batch').value,
              quantityDelta: document.getElementById('adj-delta').value,
              reasonCategory: document.getElementById('adj-reason').value,
              reasonDetail: document.getElementById('adj-detail').value,
            },
            state.user
          );
          addFlash('success', 'Stock adjustment recorded.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message);
          render();
        }
      });
    }

    const batchFilter = document.getElementById('batch-filter-sel');
    if (batchFilter) {
      batchFilter.addEventListener('change', (e) => {
        state.batchFilter = e.target.value;
        render();
      });
    }

    const newSupBtn = document.getElementById('new-supplier-btn');
    if (newSupBtn) {
      newSupBtn.addEventListener('click', () => {
        state.editSupplierId = null;
        state.showFormModal = 'supplier';
        render();
      });
    }
    document.querySelectorAll('.edit-supplier-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.editSupplierId = Number(btn.dataset.id);
        state.showFormModal = 'supplier';
        render();
      });
    });
    const supForm = document.getElementById('supplier-form');
    if (supForm) {
      supForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await DB.saveSupplier({
            id: state.editSupplierId,
            name: document.getElementById('sup-name').value,
            contact: document.getElementById('sup-contact').value,
            terms: document.getElementById('sup-terms').value,
            isActive: document.getElementById('sup-active').checked,
          });
          state.showFormModal = null;
          state.editSupplierId = null;
          addFlash('success', 'Supplier saved.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message);
          render();
        }
      });
    }

    const moverSel = document.getElementById('mover-days-sel');
    if (moverSel) {
      moverSel.addEventListener('change', (e) => {
        state.moverDays = Number(e.target.value);
        render();
      });
    }
    const mvProd = document.getElementById('mv-prod-filter');
    if (mvProd) {
      mvProd.addEventListener('change', (e) => {
        state.movementFilters.productId = e.target.value;
        render();
      });
      document.getElementById('mv-type-filter').addEventListener('change', (e) => {
        state.movementFilters.type = e.target.value;
        render();
      });
    }
    const csvBtn = document.getElementById('export-csv-btn');
    if (csvBtn) {
      csvBtn.addEventListener('click', () => {
        const data = getReportTableData(state.routeParam || 'stock_value');
        const lines = [data.cols, ...data.rows].map((row) =>
          row.map((cell) => `"${String(cell == null ? '' : cell).replace(/"/g, '""')}"`).join(',')
        );
        const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `pharmacy-${state.routeParam || 'report'}-${DB.todayISO()}.csv`;
        a.click();
      });
    }

    const newUsrBtn = document.getElementById('new-user-btn');
    if (newUsrBtn) {
      newUsrBtn.addEventListener('click', () => {
        state.editUserId = null;
        state.showFormModal = 'user';
        render();
      });
    }
    document.querySelectorAll('.edit-user-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.editUserId = Number(btn.dataset.id);
        state.showFormModal = 'user';
        render();
      });
    });
    const usrForm = document.getElementById('user-form');
    if (usrForm) {
      usrForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await DB.saveUser(
            {
              id: state.editUserId,
              name: document.getElementById('usr-name').value,
              email: document.getElementById('usr-email').value,
              phone: document.getElementById('usr-phone').value,
              role: document.getElementById('usr-role').value,
              password: document.getElementById('usr-pass').value,
              isActive: document.getElementById('usr-active').checked,
            },
            state.user
          );
          state.showFormModal = null;
          state.editUserId = null;
          addFlash('success', 'Staff account saved.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message);
          render();
        }
      });
    }

    if (state.route === 'backup') {
      bindInstallButton();
      const cbProvider = document.getElementById('cb-provider');
      if (cbProvider) {
        cbProvider.addEventListener('change', (e) => {
          state.cloudProviderDraft = e.target.value;
          render();
        });
      }
      const cbForm = document.getElementById('cloud-backup-form');
      if (cbForm && Cloud) {
        cbForm.addEventListener('submit', async (e) => {
          e.preventDefault();
          const provider = document.getElementById('cb-provider').value;
          const prev = state.cloudCfg || {};
          const patch = {
            enabled: document.getElementById('cb-enabled').checked,
            provider,
          };
          const prefixEl = document.getElementById('cb-prefix');
          if (prefixEl) patch.prefix = prefixEl.value;
          if (provider === 'supabase') {
            patch.supabaseUrl = document.getElementById('cb-supa-url').value.trim().replace(/\/+$/, '');
            patch.supabaseBucket = document.getElementById('cb-supa-bucket').value.trim();
            const k = document.getElementById('cb-supa-key').value.trim();
            patch.supabaseKey = k || prev.supabaseKey || '';
          } else if (provider === 's3') {
            patch.s3Endpoint = document.getElementById('cb-s3-endpoint').value.trim().replace(/\/+$/, '');
            patch.s3Bucket = document.getElementById('cb-s3-bucket').value.trim();
            patch.s3Region = document.getElementById('cb-s3-region').value.trim() || 'auto';
            patch.s3AccessKey = document.getElementById('cb-s3-access').value.trim();
            const sk = document.getElementById('cb-s3-secret').value.trim();
            patch.s3SecretKey = sk || prev.s3SecretKey || '';
          } else {
            patch.webhookUrl = document.getElementById('cb-wh-url').value.trim();
            const tk = document.getElementById('cb-wh-token').value.trim();
            patch.webhookToken = tk || prev.webhookToken || '';
          }
          state.cloudProviderDraft = null;
          await Cloud.saveConfig(patch);
          addFlash('success', 'Cloud backup settings saved.');
          await refreshData();
          render();
          if (patch.enabled && navigator.onLine) {
            Cloud.scheduleAutoBackup(400);
          }
        });
      }
      const cbNowBtn = document.getElementById('cloud-backup-now-btn');
      if (cbNowBtn && Cloud) {
        cbNowBtn.addEventListener('click', async () => {
          const res = await Cloud.backupNow({ force: true });
          addFlash(res.ok ? 'success' : 'error', res.message);
          await refreshData();
          render();
        });
      }
      const cbRestoreBtn = document.getElementById('cloud-restore-btn');
      if (cbRestoreBtn && Cloud) {
        cbRestoreBtn.addEventListener('click', async () => {
          if (!window.confirm('Replace this device’s local data with the latest cloud backup?')) return;
          try {
            const res = await Cloud.restoreLatestFromCloud();
            addFlash('success', res.message);
            await refreshData();
            render();
          } catch (err) {
            addFlash('error', err.message || 'Cloud restore failed.');
            render();
          }
        });
      }

      const copyBtn = document.getElementById('copy-share-btn');
      if (copyBtn) {
        copyBtn.addEventListener('click', () => {
          const inp = document.getElementById('share-url-inp');
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(inp.value);
          } else {
            inp.select();
            document.execCommand('copy');
          }
          addFlash('success', 'App link copied!');
          render();
        });
      }
      document.getElementById('settings-form').addEventListener('submit', async (e) => {
        e.preventDefault();
        await DB.setSetting('pharmacyName', document.getElementById('cfg-name').value.trim() || 'CarePlus Community Pharmacy');
        await DB.setSetting('currencySymbol', document.getElementById('cfg-currency').value.trim() || 'GH₵');
        addFlash('success', 'Pharmacy settings saved.');
        await refreshData();
        render();
      });
      document.getElementById('export-backup-btn').addEventListener('click', async () => {
        const payload = await DB.exportBackupJson();
        const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `pharmacy-offline-backup-${DB.todayISO()}.json`;
        a.click();
      });
      document.getElementById('import-backup-input').addEventListener('change', async (e) => {
        const file = e.target.files[0];
        if (!file) return;
        try {
          const payload = JSON.parse(await file.text());
          await DB.importBackupJson(payload);
          addFlash('success', 'Backup restored successfully.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message || 'Could not restore backup file.');
          render();
        }
      });
      document.getElementById('load-sample-btn').addEventListener('click', async () => {
        try {
          await DB.loadSampleDemoData(state.user);
          addFlash('success', 'Sample pharmacy products and batches loaded.');
          await refreshData();
          render();
        } catch (err) {
          addFlash('error', err.message);
          render();
        }
      });
      document.getElementById('reset-app-btn').addEventListener('click', async () => {
        if (!window.confirm('Clear all products, sales, batches, and extra users, and reset to admin@pharmacy.local?')) return;
        await DB.resetToDefaultAdmin();
        addFlash('success', 'Cleared everything and reset to default Admin (admin@pharmacy.local / Password123!).');
        await refreshData();
        render();
      });
    }
  }

  function render() {
    if (!state.user) renderLogin();
    else renderAppShell();
  }

  async function boot() {
    if ('serviceWorker' in navigator && !isNativeApp()) {
      const hadController = Boolean(navigator.serviceWorker.controller);
      let refreshing = false;
      navigator.serviceWorker.addEventListener('controllerchange', () => {
        if (hadController && !refreshing) {
          refreshing = true;
          window.location.reload();
        }
      });
      navigator.serviceWorker
        .register('./sw.js', { scope: './', updateViaCache: 'none' })
        .then((reg) => {
          state.swReady = true;
          reg.update().catch(() => {});
        })
        .catch(() => {});
    }

    window.addEventListener('beforeinstallprompt', (e) => {
      e.preventDefault();
      state.deferredInstallPrompt = e;
      render();
    });
    window.addEventListener('online', () => {
      state.online = true;
      render();
    });
    window.addEventListener('offline', () => {
      state.online = false;
      render();
    });
    window.addEventListener('hashchange', () => {
      parseHash();
      state.showFormModal = null;
      render();
    });

    try {
      await DB.ensureInitialized();
      await refreshData();
      parseHash();
      render();
    } catch (err) {
      document.getElementById('app-root').innerHTML = `
        <div class="login-page">
          <div class="login-card">
            <h2 style="margin:0 0 8px;font-size:17px;color:var(--danger);">Local Database Error</h2>
            <p class="muted" style="font-size:13px;margin:0 0 12px;">${esc(err && err.message ? err.message : String(err))}</p>
            <button type="button" class="btn btn-primary" onclick="window.location.reload()">Retry</button>
          </div>
        </div>
      `;
      return;
    }

    if (Cloud) {
      Cloud.subscribe(async () => {
        const [cfg, st] = await Promise.all([Cloud.getConfig(), Cloud.getStatus()]);
        state.cloudCfg = cfg;
        state.cloudStatus = st;
        const tag = document.activeElement && document.activeElement.tagName;
        if (!['INPUT', 'SELECT', 'TEXTAREA'].includes(tag)) {
          render();
        }
      });
      Cloud.startAutoBackupLoop();
    }
  }

  boot();
})();
