/* Offline-First Pharmacy IndexedDB Store & FEFO Engine */
(function (global) {
  'use strict';

  const DB_NAME = 'careplus_pharmacy_offline_v1';
  const DB_VERSION = 1;
  const SQLITE_DB = 'careplus_pharmacy';
  const STORES = ['users', 'suppliers', 'products', 'batches', 'movements', 'settings'];

  let _dbPromise = null;
  let _sqliteReadyPromise = null;

  function getNativeSQLite() {
    const cap = global.Capacitor;
    if (
      cap &&
      typeof cap.isNativePlatform === 'function' &&
      cap.isNativePlatform() &&
      cap.Plugins &&
      cap.Plugins.CapacitorSQLite
    ) {
      return cap.Plugins.CapacitorSQLite;
    }
    return null;
  }

  function getStorageMode() {
    return getNativeSQLite() ? 'Native Device SQLite' : 'Browser IndexedDB';
  }

  const SQLITE_SCHEMAS = `
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL,
      email TEXT,
      phone TEXT,
      role TEXT NOT NULL,
      isActive INTEGER NOT NULL DEFAULT 1,
      passwordHash TEXT NOT NULL,
      createdAt TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS suppliers (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL,
      contact TEXT NOT NULL,
      terms TEXT,
      isActive INTEGER NOT NULL DEFAULT 1,
      createdAt TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS products (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL,
      genericName TEXT,
      category TEXT NOT NULL,
      unit TEXT NOT NULL,
      barcode TEXT,
      reorderLevel INTEGER NOT NULL DEFAULT 10,
      sellingPrice REAL NOT NULL DEFAULT 0,
      isActive INTEGER NOT NULL DEFAULT 1,
      createdAt TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS batches (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      productId INTEGER NOT NULL,
      supplierId INTEGER,
      batchNumber TEXT NOT NULL,
      expiryDate TEXT NOT NULL,
      costPrice REAL NOT NULL DEFAULT 0,
      createdAt TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS movements (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      productId INTEGER NOT NULL,
      batchId INTEGER NOT NULL,
      movementType TEXT NOT NULL,
      quantityDelta INTEGER NOT NULL,
      unitPrice REAL NOT NULL DEFAULT 0,
      reason TEXT,
      reference TEXT,
      performedById INTEGER NOT NULL,
      performedByName TEXT,
      createdAt TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS settings (
      key TEXT PRIMARY KEY,
      valueJson TEXT NOT NULL
    );
  `;

  async function ensureNativeSQLite() {
    const plugin = getNativeSQLite();
    if (!plugin) return null;
    if (_sqliteReadyPromise) return _sqliteReadyPromise;

    _sqliteReadyPromise = (async () => {
      if (typeof plugin.checkConnectionsConsistency === 'function') {
        await plugin.checkConnectionsConsistency({ expTargets: [] }).catch(() => {});
      }
      let isOpen = false;
      if (typeof plugin.isDBOpen === 'function') {
        try {
          const openRes = await plugin.isDBOpen({ database: SQLITE_DB, readonly: false });
          isOpen = Boolean(openRes && openRes.result);
        } catch (_) {
          isOpen = false;
        }
      }
      if (!isOpen) {
        try {
          await plugin.createConnection({
            database: SQLITE_DB,
            encrypted: false,
            mode: 'no-encryption',
            version: 1,
            readonly: false,
          });
        } catch (err) {
          const msg = err && err.message ? err.message : String(err || '');
          if (!/already\s+exists/i.test(msg)) {
            throw err;
          }
        }
        await plugin.open({ database: SQLITE_DB, readonly: false });
      }
      await plugin.execute({ database: SQLITE_DB, statements: SQLITE_SCHEMAS, transaction: true });
      return plugin;
    })().catch((err) => {
      _sqliteReadyPromise = null;
      throw err;
    });

    return _sqliteReadyPromise;
  }

  function sqliteNormalizeRow(storeName, row) {
    if (!row) return row;
    if (storeName === 'settings') {
      let val = null;
      try { val = JSON.parse(row.valueJson); } catch (_) {}
      return { key: row.key, value: val };
    }
    const copy = { ...row };
    if ('isActive' in copy) copy.isActive = Boolean(copy.isActive);
    return copy;
  }

  const SQLITE_COLUMNS = {
    users: ['name', 'email', 'phone', 'role', 'isActive', 'passwordHash', 'createdAt'],
    suppliers: ['name', 'contact', 'terms', 'isActive', 'createdAt'],
    products: ['name', 'genericName', 'category', 'unit', 'barcode', 'reorderLevel', 'sellingPrice', 'isActive', 'createdAt'],
    batches: ['productId', 'supplierId', 'batchNumber', 'expiryDate', 'costPrice', 'createdAt'],
    movements: ['productId', 'batchId', 'movementType', 'quantityDelta', 'unitPrice', 'reason', 'reference', 'performedById', 'performedByName', 'createdAt'],
  };

  function sqliteRowValues(storeName, record, cols) {
    return cols.map((c) => {
      const v = record[c];
      if (c === 'isActive') return v === false || v === 0 ? 0 : 1;
      if (v === undefined) return null;
      return v;
    });
  }

  async function sqlitePutRecord(plugin, storeName, record) {
    if (storeName === 'settings') {
      await plugin.run({
        database: SQLITE_DB,
        statement: 'INSERT OR REPLACE INTO settings (key, valueJson) VALUES (?, ?);',
        values: [record.key, JSON.stringify(record.value === undefined ? null : record.value)],
        transaction: true,
      });
      return record.key;
    }
    const cols = SQLITE_COLUMNS[storeName];
    if (record.id != null) {
      const allCols = ['id', ...cols];
      const placeholders = allCols.map(() => '?').join(', ');
      await plugin.run({
        database: SQLITE_DB,
        statement: `INSERT OR REPLACE INTO ${storeName} (${allCols.join(', ')}) VALUES (${placeholders});`,
        values: [record.id, ...sqliteRowValues(storeName, record, cols)],
        transaction: true,
      });
      return record.id;
    }
    const placeholders = cols.map(() => '?').join(', ');
    const res = await plugin.run({
      database: SQLITE_DB,
      statement: `INSERT INTO ${storeName} (${cols.join(', ')}) VALUES (${placeholders});`,
      values: sqliteRowValues(storeName, record, cols),
      transaction: true,
    });
    return res && res.changes ? res.changes.lastId : null;
  }

  function todayISO() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  function addDaysISO(days) {
    const d = new Date();
    d.setDate(d.getDate() + days);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  function daysBetweenISO(a, b) {
    const da = new Date(a + 'T00:00:00');
    const db = new Date(b + 'T00:00:00');
    return Math.round((db - da) / 86400000);
  }

  function isoToLocalDate(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 10);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  // Pure-JS SHA-256 fallback for contexts without crypto.subtle
  function sha256Fallback(ascii) {
    function rightRotate(value, amount) {
      return (value >>> amount) | (value << (32 - amount));
    }
    const maxWord = Math.pow(2, 32);
    const words = [];
    const asciiBitLength = ascii.length * 8;
    let hash = sha256Fallback.h || [];
    const k = sha256Fallback.k || [];
    let primeCounter = k.length;
    const isComposite = {};
    for (let candidate = 2; primeCounter < 64; candidate++) {
      if (!isComposite[candidate]) {
        for (let i = 0; i < 313; i += candidate) isComposite[i] = candidate;
        hash[primeCounter] = (Math.pow(candidate, 0.5) * maxWord) | 0;
        k[primeCounter++] = (Math.pow(candidate, 1 / 3) * maxWord) | 0;
      }
    }
    sha256Fallback.h = hash;
    sha256Fallback.k = k;
    hash = hash.slice(0, 8);
    ascii += '\x80';
    while ((ascii.length % 64) - 56) ascii += '\x00';
    for (let i = 0; i < ascii.length; i++) {
      const j = ascii.charCodeAt(i);
      words[i >> 2] |= j << (((3 - i) % 4) * 8);
    }
    words[words.length] = (asciiBitLength / maxWord) | 0;
    words[words.length] = asciiBitLength;
    for (let j = 0; j < words.length;) {
      const w = words.slice(j, (j += 16));
      const oldHash = hash.slice(0);
      for (let i = 0; i < 64; i++) {
        const w15 = w[i - 15];
        const w2 = w[i - 2];
        const a = hash[0];
        const e = hash[4];
        const temp1 =
          hash[7] +
          (rightRotate(e, 6) ^ rightRotate(e, 11) ^ rightRotate(e, 25)) +
          ((e & hash[5]) ^ (~e & hash[6])) +
          k[i] +
          (w[i] =
            i < 16
              ? w[i]
              : (w[i - 16] +
                  (rightRotate(w15, 7) ^ rightRotate(w15, 18) ^ (w15 >>> 3)) +
                  w[i - 7] +
                  (rightRotate(w2, 17) ^ rightRotate(w2, 19) ^ (w2 >>> 10))) |
                0);
        const temp2 =
          (rightRotate(a, 2) ^ rightRotate(a, 13) ^ rightRotate(a, 22)) +
          ((a & hash[1]) ^ (a & hash[2]) ^ (hash[1] & hash[2]));
        hash = [(temp1 + temp2) | 0].concat(hash);
        hash[4] = (hash[4] + temp1) | 0;
        hash.pop();
      }
      for (let i = 0; i < 8; i++) hash[i] = (hash[i] + oldHash[i]) | 0;
    }
    let out = '';
    for (let i = 0; i < 8; i++) {
      for (let j = 3; j + 1; j--) {
        const b = (hash[i] >> (j * 8)) & 255;
        out += (b < 16 ? '0' : '') + b.toString(16);
      }
    }
    return out;
  }

  async function sha256Hex(str) {
    if (global.crypto && global.crypto.subtle) {
      const buf = new TextEncoder().encode(str);
      const digest = await global.crypto.subtle.digest('SHA-256', buf);
      return Array.from(new Uint8Array(digest))
        .map((b) => b.toString(16).padStart(2, '0'))
        .join('');
    }
    const utf8 = unescape(encodeURIComponent(str));
    return sha256Fallback(utf8);
  }

  function randomSalt() {
    if (global.crypto && global.crypto.getRandomValues) {
      const arr = new Uint8Array(12);
      global.crypto.getRandomValues(arr);
      return Array.from(arr, (b) => b.toString(16).padStart(2, '0')).join('');
    }
    return Math.random().toString(36).slice(2) + Date.now().toString(36);
  }

  async function hashPassword(password, existingSalt) {
    const salt = existingSalt || randomSalt();
    const digest = await sha256Hex(`${salt}:${password}`);
    return `sha256$${salt}$${digest}`;
  }

  async function verifyPassword(password, storedHash) {
    if (!storedHash || !storedHash.startsWith('sha256$')) return false;
    const parts = storedHash.split('$');
    if (parts.length !== 3) return false;
    const candidate = await hashPassword(password, parts[1]);
    return candidate === storedHash;
  }

  function openDB() {
    if (_dbPromise) return _dbPromise;
    _dbPromise = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = (ev) => {
        const db = ev.target.result;
        if (!db.objectStoreNames.contains('users')) {
          db.createObjectStore('users', { keyPath: 'id', autoIncrement: true });
        }
        if (!db.objectStoreNames.contains('suppliers')) {
          db.createObjectStore('suppliers', { keyPath: 'id', autoIncrement: true });
        }
        if (!db.objectStoreNames.contains('products')) {
          db.createObjectStore('products', { keyPath: 'id', autoIncrement: true });
        }
        if (!db.objectStoreNames.contains('batches')) {
          db.createObjectStore('batches', { keyPath: 'id', autoIncrement: true });
        }
        if (!db.objectStoreNames.contains('movements')) {
          db.createObjectStore('movements', { keyPath: 'id', autoIncrement: true });
        }
        if (!db.objectStoreNames.contains('settings')) {
          db.createObjectStore('settings', { keyPath: 'key' });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('Failed to open local database'));
    });
    return _dbPromise;
  }

  function reqToPromise(req) {
    return new Promise((resolve, reject) => {
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  function txDone(tx) {
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error || new Error('Database transaction failed'));
      tx.onabort = () => reject(tx.error || new Error('Database transaction aborted'));
    });
  }

  async function getAll(storeName) {
    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      const res = await sqlite.query({ database: SQLITE_DB, statement: `SELECT * FROM ${storeName};`, values: [] });
      return (res.values || []).map((r) => sqliteNormalizeRow(storeName, r));
    }
    const db = await openDB();
    const tx = db.transaction(storeName, 'readonly');
    return reqToPromise(tx.objectStore(storeName).getAll());
  }

  async function getByKey(storeName, key) {
    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      const keyCol = storeName === 'settings' ? 'key' : 'id';
      const res = await sqlite.query({
        database: SQLITE_DB,
        statement: `SELECT * FROM ${storeName} WHERE ${keyCol} = ? LIMIT 1;`,
        values: [key],
      });
      const row = res.values && res.values[0];
      return row ? sqliteNormalizeRow(storeName, row) : undefined;
    }
    const db = await openDB();
    const tx = db.transaction(storeName, 'readonly');
    return reqToPromise(tx.objectStore(storeName).get(key));
  }

  async function putRecord(storeName, record) {
    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      return sqlitePutRecord(sqlite, storeName, record);
    }
    const db = await openDB();
    const tx = db.transaction(storeName, 'readwrite');
    const key = await reqToPromise(tx.objectStore(storeName).put(record));
    await txDone(tx);
    return key;
  }

  async function getSetting(key, fallback) {
    const row = await getByKey('settings', key);
    return row ? row.value : fallback;
  }

  function notifyDataChange() {
    if (global.PharmacyCloud && typeof global.PharmacyCloud.scheduleAutoBackup === 'function') {
      global.PharmacyCloud.scheduleAutoBackup();
    }
  }

  async function setSetting(key, value) {
    await putRecord('settings', { key, value });
    if (key === 'pharmacyName' || key === 'currencySymbol') {
      notifyDataChange();
    }
  }

  async function ensureInitialized() {
    const users = await getAll('users');
    if (users.length === 0) {
      const passwordHash = await hashPassword('Password123!');
      await putRecord('users', {
        name: 'Pharmacy Admin',
        email: 'admin@pharmacy.local',
        phone: '',
        role: 'OWNER',
        isActive: true,
        passwordHash,
        createdAt: new Date().toISOString(),
      });
    }
    const pharmacyName = await getSetting('pharmacyName', null);
    if (!pharmacyName) {
      await setSetting('pharmacyName', 'CarePlus Community Pharmacy');
    }
    const currencySymbol = await getSetting('currencySymbol', null);
    if (!currencySymbol) {
      await setSetting('currencySymbol', 'GH₵');
    }
  }

  async function getConfig() {
    const [pharmacyName, currencySymbol] = await Promise.all([
      getSetting('pharmacyName', 'CarePlus Community Pharmacy'),
      getSetting('currencySymbol', 'GH₵'),
    ]);
    return { pharmacyName, currencySymbol };
  }

  async function authenticate(identifier, password) {
    const ident = (identifier || '').trim();
    if (!ident || !password) return null;
    const users = await getAll('users');
    const user = users.find(
      (u) =>
        (u.email && u.email.toLowerCase() === ident.toLowerCase()) ||
        (u.phone && u.phone.trim() === ident)
    );
    if (!user || !user.isActive) return null;
    const ok = await verifyPassword(password, user.passwordHash);
    if (!ok) return null;
    await setSetting('sessionUserId', user.id);
    return user;
  }

  async function getCurrentUser() {
    const uid = await getSetting('sessionUserId', null);
    if (!uid) return null;
    const user = await getByKey('users', uid);
    if (!user || !user.isActive) {
      await setSetting('sessionUserId', null);
      return null;
    }
    return user;
  }

  async function logout() {
    await setSetting('sessionUserId', null);
  }

  async function loadSnapshot() {
    const [users, suppliers, products, batches, movements, config] = await Promise.all([
      getAll('users'),
      getAll('suppliers'),
      getAll('products'),
      getAll('batches'),
      getAll('movements'),
      getConfig(),
    ]);

    const today = todayISO();
    const supplierMap = new Map(suppliers.map((s) => [s.id, s]));
    const productMap = new Map(products.map((p) => [p.id, p]));
    const batchMap = new Map(batches.map((b) => [b.id, b]));

    const batchQtyMap = new Map();
    const prodTotalMap = new Map();
    const prodSellableMap = new Map();

    for (const m of movements) {
      const delta = Number(m.quantityDelta || 0);
      batchQtyMap.set(m.batchId, (batchQtyMap.get(m.batchId) || 0) + delta);
      prodTotalMap.set(m.productId, (prodTotalMap.get(m.productId) || 0) + delta);
      const b = batchMap.get(m.batchId);
      if (b && b.expiryDate > today) {
        prodSellableMap.set(m.productId, (prodSellableMap.get(m.productId) || 0) + delta);
      }
    }

    const enrichedBatches = batches
      .map((b) => {
        const qty = batchQtyMap.get(b.id) || 0;
        const daysLeft = daysBetweenISO(today, b.expiryDate);
        let bucket = 'OK';
        if (daysLeft <= 0) bucket = 'EXPIRED';
        else if (daysLeft <= 30) bucket = 'EXPIRING_30';
        else if (daysLeft <= 60) bucket = 'EXPIRING_60';
        else if (daysLeft <= 90) bucket = 'EXPIRING_90';
        return {
          ...b,
          quantity: qty,
          daysLeft,
          bucket,
          isExpired: daysLeft <= 0,
          product: productMap.get(b.productId) || null,
          supplier: supplierMap.get(b.supplierId) || null,
        };
      })
      .sort((a, b) => (a.expiryDate < b.expiryDate ? -1 : a.expiryDate > b.expiryDate ? 1 : a.id - b.id));

    const enrichedProducts = products
      .map((p) => {
        const sellableStock = prodSellableMap.get(p.id) || 0;
        const currentStock = prodTotalMap.get(p.id) || 0;
        let stockStatus = 'IN_STOCK';
        if (sellableStock <= 0) stockStatus = 'OUT_OF_STOCK';
        else if (sellableStock <= Number(p.reorderLevel || 0)) stockStatus = 'LOW_STOCK';
        return {
          ...p,
          sellableStock,
          currentStock,
          stockStatus,
        };
      })
      .sort((a, b) => a.name.localeCompare(b.name));

    const enrichedMovements = movements
      .map((m) => ({
        ...m,
        product: productMap.get(m.productId) || null,
        batch: batchMap.get(m.batchId) || null,
      }))
      .sort((a, b) => (b.createdAt > a.createdAt ? 1 : b.createdAt < a.createdAt ? -1 : b.id - a.id));

    return {
      today,
      config,
      users: users.sort((a, b) => a.name.localeCompare(b.name)),
      suppliers: suppliers.sort((a, b) => a.name.localeCompare(b.name)),
      products: enrichedProducts,
      batches: enrichedBatches,
      movements: enrichedMovements,
    };
  }

  function previewFefoFromSnapshot(snap, productId, quantity) {
    const qty = Number(quantity);
    if (!Number.isInteger(qty) || qty <= 0) {
      throw new Error('Quantity must be a positive whole number.');
    }
    const available = snap.batches.filter(
      (b) => b.productId === productId && !b.isExpired && b.quantity > 0
    );
    const totalSellable = available.reduce((acc, b) => acc + b.quantity, 0);
    if (totalSellable < qty) {
      const prod = snap.products.find((p) => p.id === productId);
      const name = prod ? prod.name : 'Selected product';
      throw new Error(`Insufficient sellable stock for ${name} (available: ${totalSellable}, requested: ${qty}).`);
    }
    let remaining = qty;
    const allocations = [];
    for (const b of available) {
      if (remaining <= 0) break;
      const take = Math.min(b.quantity, remaining);
      allocations.push({
        batchId: b.id,
        batchNumber: b.batchNumber,
        expiryDate: b.expiryDate,
        available: b.quantity,
        take,
      });
      remaining -= take;
    }
    return { allocations, totalSellable };
  }

  async function saveProduct(data) {
    const products = await getAll('products');
    const name = (data.name || '').trim();
    const category = (data.category || '').trim();
    const barcode = (data.barcode || '').trim();
    const sellingPrice = Number(data.sellingPrice);
    const reorderLevel = Number(data.reorderLevel || 0);
    if (!name) throw new Error('Product name is required.');
    if (!category) throw new Error('Category is required.');
    if (Number.isNaN(sellingPrice) || sellingPrice < 0) throw new Error('Selling price must be 0 or greater.');
    if (barcode) {
      const dup = products.find((p) => p.barcode === barcode && p.id !== data.id);
      if (dup) throw new Error(`Barcode "${barcode}" is already assigned to ${dup.name}.`);
    }

    const existing = data.id ? products.find((p) => p.id === data.id) : null;
    const record = {
      ...(existing || {}),
      name,
      genericName: (data.genericName || '').trim(),
      category,
      unit: data.unit || 'tablet',
      barcode,
      reorderLevel: Math.max(0, Math.floor(reorderLevel)),
      sellingPrice: Number(sellingPrice.toFixed(2)),
      isActive: data.isActive !== false,
      createdAt: existing ? existing.createdAt : new Date().toISOString(),
    };
    const id = await putRecord('products', record);
    notifyDataChange();
    return id;
  }

  async function saveSupplier(data) {
    const suppliers = await getAll('suppliers');
    const name = (data.name || '').trim();
    const contact = (data.contact || '').trim();
    if (!name) throw new Error('Supplier name is required.');
    if (!contact) throw new Error('Supplier contact is required.');
    const dup = suppliers.find((s) => s.name.toLowerCase() === name.toLowerCase() && s.id !== data.id);
    if (dup) throw new Error(`Supplier "${name}" already exists.`);
    const existing = data.id ? suppliers.find((s) => s.id === data.id) : null;
    const record = {
      ...(existing || {}),
      name,
      contact,
      terms: (data.terms || '').trim(),
      isActive: data.isActive !== false,
      createdAt: existing ? existing.createdAt : new Date().toISOString(),
    };
    const id = await putRecord('suppliers', record);
    notifyDataChange();
    return id;
  }

  async function saveUser(data, actor) {
    if (!actor || actor.role !== 'OWNER') throw new Error('Only Admin can manage staff accounts.');
    const users = await getAll('users');
    const name = (data.name || '').trim();
    const email = (data.email || '').trim().toLowerCase();
    const phone = (data.phone || '').trim();
    const role = data.role === 'OWNER' ? 'OWNER' : 'PHARMACIST';
    const isActive = data.isActive !== false;

    if (!name) throw new Error('Full name is required.');
    if (!email && !phone) throw new Error('Provide at least an email address or a phone number.');
    if (email && users.find((u) => u.email && u.email.toLowerCase() === email && u.id !== data.id)) {
      throw new Error('Another user already uses that email.');
    }
    if (phone && users.find((u) => u.phone === phone && u.id !== data.id)) {
      throw new Error('Another user already uses that phone number.');
    }

    const existing = data.id ? users.find((u) => u.id === data.id) : null;
    if (existing && existing.id === actor.id) {
      if (!isActive) throw new Error('You cannot deactivate your own account.');
      if (role !== 'OWNER') throw new Error('You cannot remove your own Admin role.');
    }
    if (!existing && !data.password) {
      throw new Error('Password is required for a new user.');
    }

    let passwordHash = existing ? existing.passwordHash : '';
    if (data.password) {
      if (data.password.length < 6) throw new Error('Password must be at least 6 characters.');
      passwordHash = await hashPassword(data.password);
    }

    const record = {
      ...(existing || {}),
      name,
      email,
      phone,
      role,
      isActive,
      passwordHash,
      createdAt: existing ? existing.createdAt : new Date().toISOString(),
    };
    const id = await putRecord('users', record);
    notifyDataChange();
    return id;
  }

  async function receiveStock(data, user) {
    const productId = Number(data.productId);
    const supplierId = data.supplierId ? Number(data.supplierId) : null;
    const rawBatch = (data.batchNumber || '').trim();
    const batchNumber =
      rawBatch || `STK-${todayISO().replace(/-/g, '')}-${Math.floor(1000 + Math.random() * 9000)}`;
    const expiryDate = (data.expiryDate || '').trim() || addDaysISO(365);
    const quantity = Number(data.quantity);
    const costPrice = Number(data.costPrice || 0);
    const reference = (data.reference || '').trim();
    const notes = (data.notes || '').trim();

    if (!productId) throw new Error('Please choose a product.');
    if (!data.allowExpired && expiryDate <= todayISO()) {
      throw new Error('Expiry date must be in the future when receiving stock.');
    }
    if (!Number.isInteger(quantity) || quantity <= 0) {
      throw new Error('Received quantity must be a positive whole number.');
    }
    if (Number.isNaN(costPrice) || costPrice < 0) {
      throw new Error('Cost price cannot be negative.');
    }

    const batches = await getAll('batches');
    let batch = batches.find(
      (b) => b.productId === productId && b.batchNumber.toLowerCase() === batchNumber.toLowerCase()
    );
    const now = new Date().toISOString();

    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      let batchId;
      if (batch) {
        batch.expiryDate = expiryDate;
        batch.costPrice = Number(costPrice.toFixed(2));
        if (supplierId) batch.supplierId = supplierId;
        batchId = await sqlitePutRecord(sqlite, 'batches', batch);
      } else {
        batchId = await sqlitePutRecord(sqlite, 'batches', {
          productId,
          supplierId,
          batchNumber,
          expiryDate,
          costPrice: Number(costPrice.toFixed(2)),
          createdAt: now,
        });
      }
      await sqlitePutRecord(sqlite, 'movements', {
        productId,
        batchId,
        movementType: 'RECEIVED',
        quantityDelta: quantity,
        unitPrice: Number(costPrice.toFixed(2)),
        reason: notes,
        reference,
        performedById: user.id,
        performedByName: user.name,
        createdAt: now,
      });
      notifyDataChange();
      return batchId;
    }

    const db = await openDB();
    const tx = db.transaction(['batches', 'movements'], 'readwrite');
    const batchStore = tx.objectStore('batches');
    const mvStore = tx.objectStore('movements');

    let batchId;
    if (batch) {
      batch.expiryDate = expiryDate;
      batch.costPrice = Number(costPrice.toFixed(2));
      if (supplierId) batch.supplierId = supplierId;
      batchId = await reqToPromise(batchStore.put(batch));
    } else {
      batchId = await reqToPromise(
        batchStore.add({
          productId,
          supplierId,
          batchNumber,
          expiryDate,
          costPrice: Number(costPrice.toFixed(2)),
          createdAt: now,
        })
      );
    }

    await reqToPromise(
      mvStore.add({
        productId,
        batchId,
        movementType: 'RECEIVED',
        quantityDelta: quantity,
        unitPrice: Number(costPrice.toFixed(2)),
        reason: notes,
        reference,
        performedById: user.id,
        performedByName: user.name,
        createdAt: now,
      })
    );
    await txDone(tx);
    notifyDataChange();
    return batchId;
  }

  async function sellCartFefo(items, reference, notes, user) {
    if (!items || items.length === 0) throw new Error('Add at least one item to complete the sale.');
    const snap = await loadSnapshot();
    const aggregated = new Map();
    for (const item of items) {
      const pid = Number(item.productId);
      const qty = Number(item.quantity);
      if (!pid || !Number.isInteger(qty) || qty <= 0) {
        throw new Error('Each sale item needs a valid product and positive quantity.');
      }
      aggregated.set(pid, (aggregated.get(pid) || 0) + qty);
    }

    const plannedMovements = [];
    const now = new Date().toISOString();
    for (const [productId, totalQty] of aggregated.entries()) {
      const prod = snap.products.find((p) => p.id === productId);
      if (!prod) throw new Error('Selected product was not found.');
      const { allocations } = previewFefoFromSnapshot(snap, productId, totalQty);
      for (const alloc of allocations) {
        plannedMovements.push({
          productId,
          batchId: alloc.batchId,
          movementType: 'SOLD',
          quantityDelta: -alloc.take,
          unitPrice: Number(prod.sellingPrice || 0),
          reason: (notes || '').trim(),
          reference: (reference || '').trim(),
          performedById: user.id,
          performedByName: user.name,
          createdAt: now,
        });
      }
    }

    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      for (const mv of plannedMovements) {
        await sqlitePutRecord(sqlite, 'movements', mv);
      }
      notifyDataChange();
      return plannedMovements.length;
    }

    const db = await openDB();
    const tx = db.transaction('movements', 'readwrite');
    const store = tx.objectStore('movements');
    for (const mv of plannedMovements) {
      await reqToPromise(store.add(mv));
    }
    await txDone(tx);
    notifyDataChange();
    return plannedMovements.length;
  }

  async function adjustStock({ batchId, quantityDelta, reasonCategory, reasonDetail, reference }, user) {
    const snap = await loadSnapshot();
    const batch = snap.batches.find((b) => b.id === Number(batchId));
    if (!batch) throw new Error('Batch not found.');
    const delta = Number(quantityDelta);
    if (!Number.isInteger(delta) || delta === 0) throw new Error('Adjustment quantity cannot be zero.');
    if (!(reasonCategory || '').trim()) throw new Error('Reason is required for stock adjustments.');
    if (batch.quantity + delta < 0) {
      throw new Error(`Adjustment would bring batch below zero (current: ${batch.quantity}).`);
    }
    const reasonText = reasonDetail ? `${reasonCategory}: ${reasonDetail}` : reasonCategory;
    const mv = {
      productId: batch.productId,
      batchId: batch.id,
      movementType: 'ADJUSTED',
      quantityDelta: delta,
      unitPrice: 0,
      reason: reasonText,
      reference: (reference || '').trim(),
      performedById: user.id,
      performedByName: user.name,
      createdAt: new Date().toISOString(),
    };
    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      await sqlitePutRecord(sqlite, 'movements', mv);
      notifyDataChange();
      return;
    }

    const db = await openDB();
    const tx = db.transaction('movements', 'readwrite');
    await reqToPromise(tx.objectStore('movements').add(mv));
    await txDone(tx);
    notifyDataChange();
  }

  async function writeOffExpiredBatch(batchId, user) {
    const snap = await loadSnapshot();
    const batch = snap.batches.find((b) => b.id === Number(batchId));
    if (!batch) throw new Error('Batch not found.');
    if (!batch.isExpired) throw new Error('Only expired batches can be written off.');
    if (batch.quantity <= 0) throw new Error('Batch already has zero quantity.');
    const mv = {
      productId: batch.productId,
      batchId: batch.id,
      movementType: 'EXPIRED',
      quantityDelta: -batch.quantity,
      unitPrice: Number(batch.costPrice || 0),
      reason: `Expired on ${batch.expiryDate}`,
      reference: `EXP-${batch.batchNumber}`,
      performedById: user.id,
      performedByName: user.name,
      createdAt: new Date().toISOString(),
    };
    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      await sqlitePutRecord(sqlite, 'movements', mv);
      notifyDataChange();
      return;
    }

    const db = await openDB();
    const tx = db.transaction('movements', 'readwrite');
    await reqToPromise(tx.objectStore('movements').add(mv));
    await txDone(tx);
    notifyDataChange();
  }

  function buildReports(snap, isOwner) {
    const today = snap.today;
    const activeProducts = snap.products.filter((p) => p.isActive);
    const outOfStock = activeProducts.filter((p) => p.sellableStock <= 0);
    const lowStock = activeProducts.filter((p) => p.sellableStock > 0 && p.sellableStock <= Number(p.reorderLevel || 0));

    const positiveBatches = snap.batches.filter((b) => b.quantity > 0);
    const expiredBatches = positiveBatches.filter((b) => b.bucket === 'EXPIRED');
    const expiring30 = positiveBatches.filter((b) => b.bucket === 'EXPIRING_30');
    const expiring60 = positiveBatches.filter((b) => b.bucket === 'EXPIRING_60');
    const expiring90 = positiveBatches.filter((b) => b.bucket === 'EXPIRING_90');
    const expiryWatchlist = positiveBatches.filter((b) => b.bucket !== 'OK');

    let totalUnits = 0;
    let totalRetailValue = 0;
    let totalCostValue = 0;
    const stockValueRows = [];

    for (const b of positiveBatches) {
      const p = b.product;
      if (!p) continue;
      const retailPrice = Number(p.sellingPrice || 0);
      const costPrice = Number(b.costPrice || 0);
      const retailVal = b.quantity * retailPrice;
      const costVal = b.quantity * costPrice;
      totalUnits += b.quantity;
      totalRetailValue += retailVal;
      totalCostValue += costVal;
      stockValueRows.push({
        product: p.name,
        category: p.category,
        unit: p.unit,
        batchNumber: b.batchNumber,
        expiryDate: b.expiryDate,
        quantity: b.quantity,
        sellingPrice: retailPrice,
        retailValue: retailVal,
        costPrice: isOwner ? costPrice : null,
        costValue: isOwner ? costVal : null,
        profit: isOwner ? retailVal - costVal : null,
      });
    }

    let todaySoldUnits = 0;
    let todaySalesAmount = 0;
    let todayPurchasedUnits = 0;
    let todayPurchasesAmount = 0;
    const dailyMap = new Map();

    for (const m of snap.movements) {
      const dayKey = isoToLocalDate(m.createdAt);
      if (!dayKey || (m.movementType !== 'SOLD' && m.movementType !== 'RECEIVED')) continue;
      let entry = dailyMap.get(dayKey);
      if (!entry) {
        entry = { date: dayKey, unitsSold: 0, salesAmount: 0, unitsBought: 0, purchaseAmount: 0 };
        dailyMap.set(dayKey, entry);
      }
      const qty = Math.abs(Number(m.quantityDelta || 0));
      const amt = qty * Number(m.unitPrice || 0);
      if (m.movementType === 'SOLD') {
        entry.unitsSold += qty;
        entry.salesAmount += amt;
        if (dayKey === today) {
          todaySoldUnits += qty;
          todaySalesAmount += amt;
        }
      } else {
        entry.unitsBought += qty;
        entry.purchaseAmount += amt;
        if (dayKey === today) {
          todayPurchasedUnits += qty;
          todayPurchasesAmount += amt;
        }
      }
    }
    const dailyMoneyRows = Array.from(dailyMap.values()).sort((a, b) => (b.date > a.date ? 1 : -1));

    // Last supplier per product
    const lastSupplierByProduct = new Map();
    for (const m of snap.movements) {
      if (m.movementType === 'RECEIVED' && !lastSupplierByProduct.has(m.productId)) {
        const b = snap.batches.find((x) => x.id === m.batchId);
        if (b && b.supplier) lastSupplierByProduct.set(m.productId, b.supplier.name);
      }
    }

    const lowStockRows = [...outOfStock, ...lowStock].map((p) => ({
      productId: p.id,
      product: p.name,
      category: p.category,
      unit: p.unit,
      sellableStock: p.sellableStock,
      reorderLevel: Number(p.reorderLevel || 0),
      deficit: Math.max(0, Number(p.reorderLevel || 0) - p.sellableStock),
      lastSupplier: lastSupplierByProduct.get(p.id) || '—',
      status: p.sellableStock <= 0 ? 'Out of Stock' : 'Low Stock',
    }));

    const expiryRows = expiryWatchlist.map((b) => ({
      batchId: b.id,
      productId: b.productId,
      product: b.product ? b.product.name : 'Unknown',
      batchNumber: b.batchNumber,
      expiryDate: b.expiryDate,
      daysLeft: b.daysLeft,
      bucket: b.bucket,
      quantity: b.quantity,
      retailValue: b.quantity * Number((b.product && b.product.sellingPrice) || 0),
      costValue: isOwner ? b.quantity * Number(b.costPrice || 0) : null,
    }));

    const buildMovers = (days) => {
      const cutoff = addDaysISO(-days);
      const soldMap = new Map();
      for (const m of snap.movements) {
        if (m.movementType === 'SOLD' && m.createdAt.slice(0, 10) >= cutoff) {
          soldMap.set(m.productId, (soldMap.get(m.productId) || 0) + Math.abs(m.quantityDelta));
        }
      }
      return activeProducts
        .map((p) => {
          const sold = soldMap.get(p.id) || 0;
          const velocity = sold / days;
          const coverDays = velocity > 0 ? Math.round(p.sellableStock / velocity) : null;
          return {
            productId: p.id,
            product: p.name,
            category: p.category,
            unit: p.unit,
            unitsSold: sold,
            dailyVelocity: velocity,
            sellableStock: p.sellableStock,
            coverDays,
          };
        })
        .sort((a, b) => b.unitsSold - a.unitsSold || a.product.localeCompare(b.product));
    };

    return {
      totalProducts: activeProducts.length,
      totalUnits,
      outOfStock,
      lowStock,
      outOfStockCount: outOfStock.length,
      lowStockCount: lowStock.length,
      expiredBatches,
      expiring30,
      expiring60,
      expiring90,
      expiredCount: expiredBatches.length,
      expiring30Count: expiring30.length,
      expiring60Count: expiring60.length,
      expiring90Count: expiring90.length,
      alertBadgeCount: outOfStock.length + lowStock.length + expiryWatchlist.length,
      totalRetailValue,
      totalCostValue: isOwner ? totalCostValue : null,
      potentialProfit: isOwner ? totalRetailValue - totalCostValue : null,
      todaySoldUnits,
      todaySalesAmount,
      todayPurchasedUnits,
      todayPurchasesAmount,
      dailyMoneyRows,
      stockValueRows,
      lowStockRows,
      expiryRows,
      buildMovers,
    };
  }

  async function exportBackupJson() {
    const data = {};
    for (const storeName of STORES) {
      data[storeName] = await getAll(storeName);
    }
    return {
      app: 'CarePlus Pharmacy Offline',
      version: 1,
      exportedAt: new Date().toISOString(),
      data,
    };
  }

  async function importBackupJson(payload) {
    if (!payload || !payload.data || !Array.isArray(payload.data.users)) {
      throw new Error('Invalid backup file format.');
    }
    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      for (const storeName of STORES) {
        await sqlite.run({ database: SQLITE_DB, statement: `DELETE FROM ${storeName};`, values: [], transaction: true });
        const rows = Array.isArray(payload.data[storeName]) ? payload.data[storeName] : [];
        for (const row of rows) {
          await sqlitePutRecord(sqlite, storeName, row);
        }
      }
      await ensureInitialized();
      return;
    }
    const db = await openDB();
    const tx = db.transaction(STORES, 'readwrite');
    for (const storeName of STORES) {
      const store = tx.objectStore(storeName);
      await reqToPromise(store.clear());
      const rows = Array.isArray(payload.data[storeName]) ? payload.data[storeName] : [];
      for (const row of rows) {
        await reqToPromise(store.put(row));
      }
    }
    await txDone(tx);
    await ensureInitialized();
  }

  async function resetToDefaultAdmin() {
    const sqlite = await ensureNativeSQLite();
    if (sqlite) {
      for (const storeName of STORES) {
        await sqlite.run({ database: SQLITE_DB, statement: `DELETE FROM ${storeName};`, values: [], transaction: true });
      }
      await ensureInitialized();
      return getCurrentUser();
    }
    const db = await openDB();
    const tx = db.transaction(STORES, 'readwrite');
    for (const storeName of STORES) {
      await reqToPromise(tx.objectStore(storeName).clear());
    }
    await txDone(tx);
    await ensureInitialized();
    return getCurrentUser();
  }

  async function loadSampleDemoData(user) {
    const snap = await loadSnapshot();
    if (snap.products.length > 0) {
      throw new Error('Catalog already has products. Reset first if you want to load sample data.');
    }
    const s1 = await saveSupplier({ name: 'MedCore Distributors', contact: 'orders@medcore.example | +1-555-0201', terms: 'Net 30' });
    const s2 = await saveSupplier({ name: 'Apex Pharma Supply', contact: 'supply@apexpharma.example | +1-555-0202', terms: 'Net 15' });

    const p1 = await saveProduct({ name: 'Amoxicillin 500mg', genericName: 'Amoxicillin Trihydrate', category: 'Antibiotics', unit: 'strip', barcode: '890100000101', reorderLevel: 20, sellingPrice: 8.5 });
    const p2 = await saveProduct({ name: 'Paracetamol 500mg', genericName: 'Acetaminophen', category: 'Analgesics', unit: 'strip', barcode: '890100000102', reorderLevel: 40, sellingPrice: 3.2 });
    const p3 = await saveProduct({ name: 'Cough Relief Syrup 100ml', genericName: 'Dextromethorphan', category: 'Respiratory', unit: 'bottle', barcode: '890100000104', reorderLevel: 15, sellingPrice: 11.0 });
    const p4 = await saveProduct({ name: 'Azithromycin 250mg', genericName: 'Azithromycin', category: 'Antibiotics', unit: 'strip', barcode: '890100000109', reorderLevel: 15, sellingPrice: 14.5 });

    await receiveStock({ productId: p1, supplierId: s1, batchNumber: 'AMX-2026A', expiryDate: addDaysISO(20), quantity: 18, costPrice: 5.1, reference: 'INV-1001' }, user);
    await receiveStock({ productId: p1, supplierId: s1, batchNumber: 'AMX-2027B', expiryDate: addDaysISO(180), quantity: 50, costPrice: 5.1, reference: 'INV-1004' }, user);
    await receiveStock({ productId: p2, supplierId: s2, batchNumber: 'PCM-045', expiryDate: addDaysISO(45), quantity: 60, costPrice: 1.6, reference: 'INV-1002' }, user);
    await receiveStock({ productId: p3, supplierId: s2, batchNumber: 'CSY-EXP', expiryDate: addDaysISO(-10), quantity: 6, costPrice: 6.8, reference: 'INV-0900', allowExpired: true }, user);
    await receiveStock({ productId: p3, supplierId: s2, batchNumber: 'CSY-NEW', expiryDate: addDaysISO(220), quantity: 8, costPrice: 6.8, reference: 'INV-1007' }, user);

    await sellCartFefo([{ productId: p1, quantity: 6 }, { productId: p2, quantity: 15 }], 'POS-1001', 'Sample walk-in sale', user);
    void p4;
  }

  global.PharmacyDB = {
    todayISO,
    getStorageMode,
    ensureInitialized,
    getConfig,
    getSetting,
    setSetting,
    authenticate,
    getCurrentUser,
    logout,
    loadSnapshot,
    previewFefoFromSnapshot,
    saveProduct,
    saveSupplier,
    saveUser,
    receiveStock,
    sellCartFefo,
    adjustStock,
    writeOffExpiredBatch,
    buildReports,
    exportBackupJson,
    importBackupJson,
    resetToDefaultAdmin,
    loadSampleDemoData,
  };
})(window);
