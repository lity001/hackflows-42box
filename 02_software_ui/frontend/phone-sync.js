/* Offline-safe management sync helper for a companion phone client.
 * Door commands and inventory in/out are intentionally not queueable.
 * Configure an HTTPS or private-VPN API origin and inject the bearer token at runtime.
 */
(() => {
  'use strict';
  const SAFE_TYPES = new Set(['habits.replace', 'item.update', 'reminders.set']);
  const DB_NAME = 'smart-locker-phone-sync-v1';
  const STORE_NAME = 'outbox';

  class LockerPhoneSync {
    constructor({ baseUrl, token, fetchImpl = fetch } = {}) {
      this.baseUrl = String(baseUrl || '').replace(/\/$/u, '');
      this.token = String(token || '');
      this.fetchImpl = fetchImpl;
      this.dbPromise = null;
      this.flushing = false;
      if (!/^https:\/\//iu.test(this.baseUrl) && !/^http:\/\/localhost(?::\d+)?$/iu.test(this.baseUrl)
          && !/^http:\/\/127\.0\.0\.1(?::\d+)?$/iu.test(this.baseUrl)) {
        throw new Error('同步地址必须使用 HTTPS 或本机 localhost');
      }
      if (!this.token) throw new Error('缺少 Agent API 令牌');
    }

    _open() {
      if (!this.dbPromise) {
        this.dbPromise = new Promise((resolve, reject) => {
          const request = indexedDB.open(DB_NAME, 1);
          request.onupgradeneeded = () => {
            const db = request.result;
            if (!db.objectStoreNames.contains(STORE_NAME)) {
              const store = db.createObjectStore(STORE_NAME, { keyPath: 'event_id' });
              store.createIndex('created_at', 'created_at', { unique: false });
            }
          };
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error || new Error('无法打开本机离线队列'));
        });
      }
      return this.dbPromise;
    }

    async _transaction(mode, callback) {
      const db = await this._open();
      return new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_NAME, mode);
        const store = tx.objectStore(STORE_NAME);
        let result;
        try { result = callback(store); } catch (error) { reject(error); return; }
        tx.oncomplete = () => resolve(result);
        tx.onerror = () => reject(tx.error || new Error('离线队列操作失败'));
        tx.onabort = () => reject(tx.error || new Error('离线队列操作已中止'));
      });
    }

    async enqueue(type, payload, expected_revision, event_id) {
      if (!SAFE_TYPES.has(type)) throw new Error('此操作不允许离线重放');
      if (!Number.isSafeInteger(expected_revision) || expected_revision < 0) {
        throw new Error('expected_revision 必须是非负整数');
      }
      if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Error('payload 必须是对象');
      const id = event_id || `phone-${crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`}`;
      if (!/^[A-Za-z0-9._:-]{1,128}$/u.test(id)) throw new Error('event_id 格式无效');
      const event = { event_id: id, type, expected_revision, payload: JSON.parse(JSON.stringify(payload)),
        created_at: new Date().toISOString(), blocked: false };
      const existing = await this.get(id);
      if (existing) {
        const oldShape = JSON.stringify([existing.type, existing.expected_revision, existing.payload]);
        const newShape = JSON.stringify([event.type, event.expected_revision, event.payload]);
        if (oldShape !== newShape) throw new Error('event_id 已对应其他内容');
        return existing;
      }
      await this._transaction('readwrite', store => store.add(event));
      return event;
    }

    async get(eventId) {
      const db = await this._open();
      return new Promise((resolve, reject) => {
        const request = db.transaction(STORE_NAME, 'readonly').objectStore(STORE_NAME).get(eventId);
        request.onsuccess = () => resolve(request.result || null);
        request.onerror = () => reject(request.error || new Error('读取离线事件失败'));
      });
    }

    async listPending() {
      const db = await this._open();
      return new Promise((resolve, reject) => {
        const request = db.transaction(STORE_NAME, 'readonly').objectStore(STORE_NAME).getAll();
        request.onsuccess = () => resolve((request.result || []).sort((a, b) => a.created_at.localeCompare(b.created_at)));
        request.onerror = () => reject(request.error || new Error('读取离线队列失败'));
      });
    }

    async discard(eventId) {
      await this._transaction('readwrite', store => store.delete(eventId));
    }

    async flush() {
      if (this.flushing) return { sent: 0, pending: (await this.listPending()).length, blocked: false };
      this.flushing = true;
      let sent = 0;
      try {
        const pending = (await this.listPending()).filter(event => !event.blocked).slice(0, 100);
        if (!pending.length) return { sent, pending: (await this.listPending()).length, blocked: false };
        const response = await this.fetchImpl(`${this.baseUrl}/agent/sync`, {
          method: 'POST',
          headers: { 'Authorization': `Bearer ${this.token}`, 'Content-Type': 'application/json' },
          body: JSON.stringify({ events: pending.map(({ event_id, type, expected_revision, payload }) =>
            ({ event_id, type, expected_revision, payload })) }),
          cache: 'no-store'
        });
        const body = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(body.error || `同步请求失败（${response.status}）`);
        for (const result of body.results || []) {
          if (result.status === 'applied' || result.status === 'duplicate') {
            await this.discard(result.event_id);
            sent += 1;
            continue;
          }
          const event = await this.get(result.event_id);
          if (event) {
            event.blocked = true;
            event.last_result = result;
            await this._transaction('readwrite', store => store.put(event));
          }
          break;
        }
        const remaining = await this.listPending();
        return { sent, pending: remaining.length, blocked: remaining.some(event => event.blocked), results: body.results || [] };
      } finally { this.flushing = false; }
    }
  }

  globalThis.LockerPhoneSync = LockerPhoneSync;
})();
