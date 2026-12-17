/* Hybrid Cloud Auto-Backup Engine (Supabase Storage, S3-Compatible SigV4, Custom Webhook) */
(function (global) {
  'use strict';

  const DEFAULT_CFG = {
    enabled: true,
    provider: 'supabase', // 'supabase' | 's3' | 'webhook'
    intervalMinutes: 10,
    // Supabase Storage
    supabaseUrl: '',
    supabaseBucket: 'pharmacy-backups',
    supabaseKey: '',
    // S3-Compatible (R2 / AWS S3 / B2)
    s3Endpoint: '',
    s3Bucket: '',
    s3Region: 'auto',
    s3AccessKey: '',
    s3SecretKey: '',
    // Shared path prefix
    prefix: 'pharmacy-backups/',
    // Custom HTTPS Webhook
    webhookUrl: '',
    webhookToken: '',
  };

  let _debounceTimer = null;
  let _intervalTimer = null;
  let _inFlight = false;
  let _listeners = [];

  function subscribe(fn) {
    _listeners.push(fn);
    return () => {
      _listeners = _listeners.filter((x) => x !== fn);
    };
  }

  function notify() {
    for (const fn of _listeners) {
      try { fn(); } catch (_) {}
    }
  }

  async function getConfig() {
    const DB = global.PharmacyDB;
    const saved = (await DB.getSetting('cloudBackupConfig', null)) || {};
    return { ...DEFAULT_CFG, ...saved };
  }

  async function saveConfig(partial) {
    const DB = global.PharmacyDB;
    const prev = await getConfig();
    const next = {
      ...prev,
      ...partial,
      prefix: ((partial.prefix != null ? partial.prefix : prev.prefix) || 'pharmacy-backups/')
        .trim()
        .replace(/^\/+/, '')
        .replace(/\/*$/, '/'),
    };
    if (next.prefix === '/') next.prefix = '';
    await DB.setSetting('cloudBackupConfig', next);
    notify();
    return next;
  }

  function isConfigured(cfg) {
    if (!cfg) return false;
    if (cfg.provider === 'supabase') {
      return Boolean(cfg.supabaseUrl && cfg.supabaseBucket && cfg.supabaseKey);
    }
    if (cfg.provider === 's3') {
      return Boolean(cfg.s3Endpoint && cfg.s3Bucket && cfg.s3AccessKey && cfg.s3SecretKey);
    }
    if (cfg.provider === 'webhook') {
      return Boolean(cfg.webhookUrl);
    }
    return false;
  }

  async function getStatus() {
    const DB = global.PharmacyDB;
    const [cfg, meta, fingerprint] = await Promise.all([
      getConfig(),
      DB.getSetting('cloudBackupMeta', {
        status: 'IDLE', // 'IDLE' | 'OK' | 'OFFLINE' | 'PENDING' | 'ERROR' | 'SYNCING'
        lastBackupAt: null,
        lastFingerprint: '',
        lastKey: '',
        message: 'Not backed up yet.',
      }),
      computeDataFingerprint(),
    ]);
    const configured = isConfigured(cfg);
    const hasPendingChanges = configured && meta.lastFingerprint !== fingerprint;
    let effectiveStatus = meta.status || 'IDLE';
    if (_inFlight) {
      effectiveStatus = 'SYNCING';
    } else if (!configured) {
      effectiveStatus = 'UNCONFIGURED';
    } else if (!navigator.onLine) {
      effectiveStatus = hasPendingChanges ? 'PENDING' : 'OFFLINE';
    } else if (hasPendingChanges && effectiveStatus === 'OK') {
      effectiveStatus = 'PENDING';
    }
    return {
      configured,
      enabled: Boolean(cfg.enabled),
      provider: cfg.provider,
      status: effectiveStatus,
      hasPendingChanges,
      lastBackupAt: meta.lastBackupAt,
      lastKey: meta.lastKey || '',
      message: meta.message || '',
      inFlight: _inFlight,
    };
  }

  async function computeDataFingerprint() {
    const DB = global.PharmacyDB;
    const payload = await DB.exportBackupJson();
    // Exclude volatile timestamp exportedAt & cloud settings so fingerprint only reflects pharmacy data
    const stable = {
      users: payload.data.users,
      suppliers: payload.data.suppliers,
      products: payload.data.products,
      batches: payload.data.batches,
      movements: payload.data.movements,
      settings: (payload.data.settings || []).filter(
        (s) => !['sessionUserId', 'cloudBackupMeta', 'cloudBackupConfig'].includes(s.key)
      ),
    };
    const json = JSON.stringify(stable);
    if (global.crypto && global.crypto.subtle) {
      const buf = new TextEncoder().encode(json);
      const digest = await global.crypto.subtle.digest('SHA-256', buf);
      return Array.from(new Uint8Array(digest))
        .map((b) => b.toString(16).padStart(2, '0'))
        .join('');
    }
    return `${json.length}:${stable.movements.length}:${stable.products.length}:${stable.users.length}`;
  }

  function toHex(buffer) {
    return Array.from(new Uint8Array(buffer))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('');
  }

  async function sha256HexBytes(bytes) {
    if (!global.crypto || !global.crypto.subtle) {
      throw new Error('HTTPS (secure context) is required for S3 Signature V4.');
    }
    const digest = await global.crypto.subtle.digest('SHA-256', bytes);
    return toHex(digest);
  }

  async function hmacSha256(keyBytes, message) {
    const cryptoKey = await global.crypto.subtle.importKey(
      'raw',
      keyBytes,
      { name: 'HMAC', hash: 'SHA-256' },
      false,
      ['sign']
    );
    const sig = await global.crypto.subtle.sign('HMAC', cryptoKey, new TextEncoder().encode(message));
    return new Uint8Array(sig);
  }

  async function s3Request(cfg, method, objectKey, bodyBytes = null, contentType = 'application/json') {
    const url = new URL(cfg.s3Endpoint);
    const basePath = url.pathname.replace(/\/+$/, '');
    const encBucket = encodeURIComponent(cfg.s3Bucket);
    const encKey = objectKey
      .replace(/^\/+/, '')
      .split('/')
      .map((s) => encodeURIComponent(s))
      .join('/');
    let canonicalUri = `${basePath}/${encBucket}/${encKey}`;
    if (!canonicalUri.startsWith('/')) canonicalUri = '/' + canonicalUri;

    const now = new Date();
    const amzDate = now.toISOString().replace(/[:-]|\.\d{3}/g, '');
    const dateStamp = amzDate.slice(0, 8);
    const payloadBytes = bodyBytes || new Uint8Array(0);
    const payloadHash = await sha256HexBytes(payloadBytes);
    const region = (cfg.s3Region || 'auto').trim() || 'auto';

    const headerMap = {
      host: url.host,
      'x-amz-content-sha256': payloadHash,
      'x-amz-date': amzDate,
    };
    if (method === 'PUT') {
      headerMap['content-type'] = contentType;
    }

    const sortedKeys = Object.keys(headerMap).sort();
    const canonicalHeaders = sortedKeys.map((k) => `${k}:${headerMap[k]}\n`).join('');
    const signedHeaders = sortedKeys.join(';');
    const canonicalRequest = `${method}\n${canonicalUri}\n\n${canonicalHeaders}\n${signedHeaders}\n${payloadHash}`;

    const reqHash = await sha256HexBytes(new TextEncoder().encode(canonicalRequest));
    const credentialScope = `${dateStamp}/${region}/s3/aws4_request`;
    const stringToSign = `AWS4-HMAC-SHA256\n${amzDate}\n${credentialScope}\n${reqHash}`;

    const enc = new TextEncoder();
    const kDate = await hmacSha256(enc.encode('AWS4' + cfg.s3SecretKey), dateStamp);
    const kRegion = await hmacSha256(kDate, region);
    const kService = await hmacSha256(kRegion, 's3');
    const kSigning = await hmacSha256(kService, 'aws4_request');
    const signature = toHex(await hmacSha256(kSigning, stringToSign));

    const authHeader = `AWS4-HMAC-SHA256 Credential=${cfg.s3AccessKey}/${credentialScope}, SignedHeaders=${signedHeaders}, Signature=${signature}`;
    const targetUrl = `${url.origin}${canonicalUri}`;
    const headers = {
      'x-amz-content-sha256': payloadHash,
      'x-amz-date': amzDate,
      Authorization: authHeader,
    };
    if (method === 'PUT') headers['Content-Type'] = contentType;

    const res = await fetch(targetUrl, {
      method,
      headers,
      body: method === 'PUT' ? payloadBytes : undefined,
    });
    if (!res.ok) {
      const errText = await res.text().catch(() => '');
      throw new Error(`Cloud storage returned HTTP ${res.status}${errText ? ': ' + errText.slice(0, 140) : ''}`);
    }
    return res;
  }

  function supabaseOrigin(rawUrl) {
    try {
      return new URL(rawUrl).origin;
    } catch (_) {
      return (rawUrl || '').replace(/\/(rest|storage)\/v1.*$/i, '').replace(/\/+$/, '');
    }
  }

  async function uploadToSupabase(cfg, objectKey, jsonBytes) {
    const base = supabaseOrigin(cfg.supabaseUrl);
    const cleanKey = objectKey.replace(/^\/+/, '');
    const target = `${base}/storage/v1/object/${encodeURIComponent(cfg.supabaseBucket)}/${cleanKey}`;
    const res = await fetch(target, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${cfg.supabaseKey}`,
        apikey: cfg.supabaseKey,
        'x-upsert': 'true',
        'Content-Type': 'application/json',
      },
      body: jsonBytes,
    });
    if (!res.ok) {
      const errText = await res.text().catch(() => '');
      throw new Error(`Supabase Storage HTTP ${res.status}${errText ? ': ' + errText.slice(0, 140) : ''}`);
    }
  }

  async function downloadFromSupabase(cfg, objectKey) {
    const base = supabaseOrigin(cfg.supabaseUrl);
    const cleanKey = objectKey.replace(/^\/+/, '');
    const target = `${base}/storage/v1/object/${encodeURIComponent(cfg.supabaseBucket)}/${cleanKey}`;
    const res = await fetch(target, {
      method: 'GET',
      headers: {
        Authorization: `Bearer ${cfg.supabaseKey}`,
        apikey: cfg.supabaseKey,
      },
    });
    if (!res.ok) {
      throw new Error(`Could not download backup from Supabase (HTTP ${res.status}).`);
    }
    return res.json();
  }

  async function uploadToWebhook(cfg, jsonText) {
    const headers = { 'Content-Type': 'application/json' };
    if (cfg.webhookToken) {
      headers.Authorization = `Bearer ${cfg.webhookToken}`;
    }
    const res = await fetch(cfg.webhookUrl, {
      method: 'POST',
      headers,
      body: jsonText,
    });
    if (!res.ok) {
      throw new Error(`Webhook returned HTTP ${res.status}.`);
    }
  }

  async function backupNow({ force = false } = {}) {
    const DB = global.PharmacyDB;
    if (_inFlight) return { ok: false, skipped: true, message: 'Backup already in progress.' };

    const cfg = await getConfig();
    if (!isConfigured(cfg)) {
      return { ok: false, configured: false, message: 'Cloud storage is not configured.' };
    }
    if (!navigator.onLine) {
      const prevMeta = (await DB.getSetting('cloudBackupMeta', {})) || {};
      await DB.setSetting('cloudBackupMeta', {
        ...prevMeta,
        status: 'OFFLINE',
        message: 'Waiting for internet connection to upload backup.',
      });
      notify();
      return { ok: false, offline: true, message: 'Currently offline. Backup will run automatically when internet reconnects.' };
    }

    const fingerprint = await computeDataFingerprint();
    const prevMeta = (await DB.getSetting('cloudBackupMeta', {})) || {};
    if (!force && prevMeta.lastFingerprint === fingerprint && prevMeta.status === 'OK') {
      return { ok: true, skipped: true, message: 'Cloud backup is already up to date.' };
    }

    _inFlight = true;
    notify();

    try {
      const payload = await DB.exportBackupJson();
      // Never upload raw cloud secret keys in backup payload if avoidable; keep only pharmacy data
      if (payload.data && Array.isArray(payload.data.settings)) {
        payload.data.settings = payload.data.settings.filter(
          (s) => !['sessionUserId', 'cloudBackupMeta', 'cloudBackupConfig'].includes(s.key)
        );
      }

      const jsonText = JSON.stringify(payload, null, 2);
      const bytes = new TextEncoder().encode(jsonText);
      const stamp = new Date().toISOString().replace(/[:.]/g, '').slice(0, 15) + 'Z';
      const latestKey = `${cfg.prefix}pharmacy-latest.json`;
      const snapshotKey = `${cfg.prefix}pharmacy-backup-${stamp}.json`;

      if (cfg.provider === 'supabase') {
        await uploadToSupabase(cfg, latestKey, bytes);
        await uploadToSupabase(cfg, snapshotKey, bytes);
      } else if (cfg.provider === 's3') {
        await s3Request(cfg, 'PUT', latestKey, bytes, 'application/json');
        await s3Request(cfg, 'PUT', snapshotKey, bytes, 'application/json');
      } else if (cfg.provider === 'webhook') {
        await uploadToWebhook(cfg, jsonText);
      }

      const sizeKb = Math.max(1, Math.round(bytes.length / 1024));
      const nowIso = new Date().toISOString();
      const msg =
        cfg.provider === 'webhook'
          ? `Backed up ${sizeKb} KB to webhook.`
          : `Backed up ${snapshotKey} (${sizeKb} KB).`;

      await DB.setSetting('cloudBackupMeta', {
        status: 'OK',
        lastBackupAt: nowIso,
        lastFingerprint: fingerprint,
        lastKey: cfg.provider === 'webhook' ? cfg.webhookUrl : latestKey,
        message: msg,
      });

      return { ok: true, skipped: false, message: msg };
    } catch (err) {
      const msg = err && err.message ? err.message : 'Cloud backup failed.';
      await DB.setSetting('cloudBackupMeta', {
        ...prevMeta,
        status: 'ERROR',
        message: msg,
      });
      return { ok: false, message: msg };
    } finally {
      _inFlight = false;
      notify();
    }
  }

  async function restoreLatestFromCloud() {
    const DB = global.PharmacyDB;
    const cfg = await getConfig();
    if (!isConfigured(cfg)) throw new Error('Cloud storage is not configured.');
    if (!navigator.onLine) throw new Error('Internet connection required to restore from cloud.');

    const latestKey = `${cfg.prefix}pharmacy-latest.json`;
    let payload;
    if (cfg.provider === 'supabase') {
      payload = await downloadFromSupabase(cfg, latestKey);
    } else if (cfg.provider === 's3') {
      const res = await s3Request(cfg, 'GET', latestKey);
      payload = await res.json();
    } else {
      throw new Error('Restore from cloud is supported for Supabase Storage and S3-compatible buckets.');
    }

    const prevUser = await DB.getCurrentUser();
    await DB.importBackupJson(payload);
    // Preserve active admin session if present in restored backup
    if (prevUser) {
      const snap = await DB.loadSnapshot();
      const matched =
        snap.users.find((u) => prevUser.email && u.email && u.email.toLowerCase() === prevUser.email.toLowerCase()) ||
        snap.users.find((u) => u.id === prevUser.id);
      if (matched && matched.isActive) {
        await DB.setSetting('sessionUserId', matched.id);
      }
    }
    // Preserve current cloud config and mark current state backed up
    await DB.setSetting('cloudBackupConfig', cfg);
    const fingerprint = await computeDataFingerprint();
    await DB.setSetting('cloudBackupMeta', {
      status: 'OK',
      lastBackupAt: new Date().toISOString(),
      lastFingerprint: fingerprint,
      lastKey: latestKey,
      message: `Restored from ${latestKey}.`,
    });
    notify();
    return { ok: true, message: `Restored backup from ${latestKey}.` };
  }

  function scheduleAutoBackup(delayMs = 4000) {
    if (_debounceTimer) clearTimeout(_debounceTimer);
    _debounceTimer = setTimeout(async () => {
      const cfg = await getConfig();
      if (!cfg.enabled || !isConfigured(cfg)) return;
      if (navigator.onLine) {
        await backupNow({ force: false });
      } else {
        notify();
      }
    }, delayMs);
  }

  function startAutoBackupLoop() {
    if (_intervalTimer) clearInterval(_intervalTimer);
    window.addEventListener('online', () => {
      scheduleAutoBackup(1500);
    });
    window.addEventListener('offline', () => {
      notify();
    });
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && navigator.onLine) {
        scheduleAutoBackup(1000);
      }
    });
    window.addEventListener('focus', () => {
      if (navigator.onLine) {
        scheduleAutoBackup(1500);
      }
    });
    setTimeout(() => {
      scheduleAutoBackup(500);
    }, 2500);
    _intervalTimer = setInterval(async () => {
      const cfg = await getConfig();
      if (cfg.enabled && isConfigured(cfg) && navigator.onLine) {
        await backupNow({ force: false });
      }
    }, 5 * 60 * 1000);
  }

  global.PharmacyCloud = {
    getConfig,
    saveConfig,
    isConfigured,
    getStatus,
    backupNow,
    restoreLatestFromCloud,
    scheduleAutoBackup,
    startAutoBackupLoop,
    subscribe,
  };
})(window);
