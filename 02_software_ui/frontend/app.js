(() => {
  'use strict';
  const API_BASE = '';
  const STORAGE_KEY = 'smart-locker-mvp-state-v1';
  const initial = { lockers: Array.from({ length: 4 }, (_, i) => ({ id: i + 1, doorOpen: false, items: [] })), actionCount: 0 };
  const $ = (sel) => document.querySelector(sel);
  const els = { form: $('#command-form'), input: $('#command-input'), execute: $('#execute-button'), feedback: $('#feedback'), grid: $('#locker-grid'), template: $('#locker-template'), count: $('#action-count'), log: $('#log-list'), recentDictation: $('#recent-dictation'), recentCommand: $('#recent-command'), connection: $('#connection-label'), mode: $('#mode-pill'), record: $('#record-button'), vision: $('#vision-button'), mediaStatus: $('#media-status'), visionResult: $('#vision-result'), hardwareInfo: $('#hardware-info') };
  let state = loadState();
  let localMode = location.protocol === 'file:';

  function loadState() {
    try { const saved = JSON.parse(localStorage.getItem(STORAGE_KEY)); if (saved && Array.isArray(saved.lockers)) return normalizeState(saved); } catch (_) {}
    return structuredClone(initial);
  }
  function normalizeState(data) {
    const source = Array.isArray(data.lockers) ? data.lockers : Array.isArray(data.compartments) ? data.compartments : [];
    const doors = data.doors ?? {};
    const slots = data.slots ?? {};
    const lockers = initial.lockers.map((fallback, i) => {
      const id = i + 1;
      const found = source.find(x => Number(x.id ?? x.slot ?? x.compartmentId) === id) || source[i] || {};
      const door = doors[String(id)] ?? doors[id] ?? {};
      const slot = slots[String(id)] ?? slots[id] ?? {};
      let items = found.items ?? found.inventory ?? found.contents ?? [];
      if (!items.length && (slot.item || slot.quantity)) items = slot.item ? [`${slot.item}${Number(slot.quantity) > 1 ? ` × ${slot.quantity}` : ''}`] : [];
      if (typeof items === 'string') items = items ? [items] : [];
      if (!Array.isArray(items)) items = items && typeof items === 'object' ? Object.entries(items).filter(([,n]) => Number(n) > 0).map(([name,n]) => `${name} × ${n}`) : [];
      const rawDoor = found.doorOpen ?? found.isOpen ?? found.open ?? door.open ?? (found.door_status === 'open' ? true : found.door_status === 'closed' ? false : null);
      return { id, doorOpen: rawDoor === true ? true : rawDoor === false ? false : null, items: items.map(x => typeof x === 'string' ? x : `${x.name ?? x.item ?? '物品'}${x.quantity > 1 ? ` × ${x.quantity}` : ''}`) };
    });
    return { lockers, actionCount: Number(data.actionCount ?? data.action_count ?? data.actions ?? 0) };
  }
  function persist() { try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {} }
  function setConnection(ok) { els.connection.textContent = localMode ? '本地调试模式' : ok ? '设备已连接' : '接口暂不可用'; els.mode.textContent = localMode ? '本地调试' : ok ? '在线' : '离线'; els.mode.className = `mode-pill ${!ok && !localMode ? 'offline' : ''}`; }
  function render() {
    els.count.textContent = state.actionCount;
    els.grid.replaceChildren();
    state.lockers.forEach(locker => {
      const card = els.template.content.firstElementChild.cloneNode(true);
      card.classList.toggle('is-open', locker.doorOpen === true); card.classList.toggle('is-unknown', locker.doorOpen === null);
      card.querySelector('.locker-number').textContent = `格子 ${locker.id}`;
      card.querySelector('.door-badge').textContent = locker.doorOpen === null ? '门磁未知' : locker.doorOpen ? '门已打开' : '门已关闭';
      card.querySelector('.inventory-value').textContent = locker.items.length ? locker.items.join('、') : '空';
      const actions = card.querySelector('.inventory-actions');
      actions.classList.remove('hidden');
      card.querySelector('.open-door').addEventListener('click', () => runDoorAction(locker.id, '打开'));
      card.querySelector('.close-door').addEventListener('click', () => runDoorAction(locker.id, '关闭'));
      card.querySelector('.confirm-remove').addEventListener('click', () => confirmInventory(locker.id, 'remove'));
      card.querySelector('.confirm-add').addEventListener('click', () => confirmInventory(locker.id, 'add'));
      els.grid.append(card);
    });
    if (els.hardwareInfo && state.hardware) {
      const h = state.hardware;
      els.hardwareInfo.textContent = `模式：${h.hardware_mode || 'sim'} · 协议：${h.protocol || 'pinea-7byte-v1'} · 串口：${h.serial_port || '模拟'}${h.serial_baud ? ` / ${h.serial_baud}` : ''}`;
    }
    persist();
  }
  function addLog(message, kind = 'query') {
    const li = document.createElement('li'); li.className = 'log-entry';
    const icon = document.createElement('span'); icon.className = `log-icon ${kind}`; icon.textContent = kind === 'open' ? '↗' : kind === 'inventory' ? '✓' : '⌕';
    const body = document.createElement('span'); body.className = 'log-body';
    const text = document.createElement('strong'); text.textContent = message;
    const time = document.createElement('small'); time.textContent = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(new Date());
    body.append(text, time); li.append(icon, body); els.log.prepend(li);
    while (els.log.children.length > 30) els.log.lastElementChild.remove();
  }
  function showFeedback(kind, title, detail) {
    els.feedback.className = `feedback ${kind}`;
    els.feedback.replaceChildren();
    const badge = document.createElement('span'); badge.className = 'feedback-symbol'; badge.textContent = kind === 'open' ? '↗' : kind === 'error' ? '!' : '⌕';
    const copy = document.createElement('span'); copy.className = 'feedback-copy';
    const heading = document.createElement('strong'); heading.textContent = title;
    const text = document.createElement('span'); text.textContent = detail;
    copy.append(heading, text); els.feedback.append(badge, copy);
  }
  async function api(path, payload) {
    const response = await fetch(`${API_BASE}${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.message || data.error || `请求失败（${response.status}）`);
    return data;
  }
  function unwrap(data) { return data; }
  function classify(data, command) {
    const d = unwrap(data);
    const type = String(d.type ?? d.intent ?? d.action ?? d.commandType ?? '').toLowerCase();
    const isOpen = ['open', 'unlock', 'door_open'].some(k => type.includes(k)) || d.doorAction === 'open';
    const isClose = ['close', 'door_close'].some(k => type.includes(k)) || d.doorAction === 'close';
    const lockerId = Number(d.lockerId ?? d.slot ?? d.compartmentId ?? d.doorId ?? (command.match(/(?:格|门|号)\s*([1-4一二三四])/u) || [])[1] ?? 0);
    const responseText = d.message ?? d.reply ?? d.response ?? d.answer ?? d.text;
    if (d.state) state = normalizeState(d.state);
    else if (Array.isArray(d.lockers) || Array.isArray(d.compartments) || d.doors || d.slots) state = normalizeState(d);
    if (d.state?.hardware_mode) state.hardware = d.state;
    if (Number.isFinite(Number(d.actionCount ?? d.action_count ?? d.state?.action_count))) state.actionCount = Number(d.actionCount ?? d.action_count ?? d.state.action_count);
    render();
    const h = d.hardware || {};
    if (h.hardware) state.hardware = { ...(state.hardware || {}), protocol: h.protocol, serial_port: h.port, serial_baud: h.baud };
    if (h.sent_frame || h.status_frame || h.ack_frame) {
      const trace = [h.sent_frame && `发送 ${h.sent_frame}`, h.ack_frame && `ACK ${h.ack_frame}`, h.status_frame && `STATUS ${h.status_frame}`].filter(Boolean).join(' · ');
      if (els.hardwareInfo && trace) els.hardwareInfo.textContent = `${h.hardware === 'serial' ? '实体串口' : '模拟硬件'} · ${h.protocol || 'pinea-7byte-v1'}${h.port ? ` · ${h.port}` : ''}${h.baud ? ` / ${h.baud}` : ''} · ${trace}`;
    }
    if (isOpen || isClose) {
      const confirmed = h.confirmed === true || (d.state?.hardware_mode === 'sim' && typeof h.open === 'boolean');
      const verb = isOpen ? '打开' : '关闭';
      showFeedback(confirmed ? (isOpen ? 'open' : 'query') : 'error', confirmed ? `${verb}已确认` : `${verb}状态未确认`, responseText || (confirmed ? `${lockerId}号门磁已反馈${h.open ? '打开' : '关闭'}。` : '控制未获得有效门磁反馈。'));
      addLog(`${confirmed ? '已确认' : '未确认'}${verb}：${lockerId}号门`, isOpen ? 'open' : 'query');
    } else {
      showFeedback('query', '查询完成 · 未触发柜门动作', responseText || '已读取信息，柜门状态没有改变。');
      addLog(`查询：${command}`, 'query');
    }
  }
  async function runDoorAction(slot, action) {
    const command = `${action}${slot}号门`;
    els.input.value = command;
    els.recentCommand.textContent = command;
    els.execute.disabled = true;
    try {
      const data = await api('/api/command', { text: command });
      classify(data, command);
      setConnection(true);
    } catch (err) {
      setConnection(false);
      showFeedback('error', `${action}失败`, `${err.message}；门磁状态按未知处理。`);
      if (state.lockers[slot - 1]) state.lockers[slot - 1].doorOpen = null;
      render();
      addLog(`${action}失败：${slot}号门`, 'query');
    } finally { els.execute.disabled = false; }
  }
  let recording = false;
  async function toggleRecording() {
    if (localMode) {
      showFeedback('error', '需要通过后端打开页面', '录音功能要由运行在电脑上的 Python 服务访问本机麦克风。');
      return;
    }
    try {
      if (!recording) {
        await api('/api/audio/start', {});
        recording = true;
        els.record.classList.add('recording');
        els.record.querySelector('span:last-child').textContent = '结束并听写';
        els.mediaStatus.textContent = '正在录音，请说完后结束';
      } else {
        els.record.disabled = true;
        const data = await api('/api/audio/stop', {});
        recording = false;
        els.record.classList.remove('recording');
        els.record.querySelector('span:last-child').textContent = '开始录音';
        els.input.value = data.text || '';
        els.recentDictation.textContent = data.text || '没有听清';
        els.mediaStatus.textContent = data.text ? '听写完成，请核对文字' : '没有听清，请重录';
      }
    } catch (err) {
      recording = false;
      els.record.classList.remove('recording');
      els.record.querySelector('span:last-child').textContent = '开始录音';
      els.mediaStatus.textContent = '录音失败';
      showFeedback('error', '音频处理失败', err.message);
    } finally {
      els.record.disabled = false;
    }
  }
  async function identifyVision() {
    if (localMode) {
      showFeedback('error', '需要通过后端打开页面', '视觉识别要由 Python 服务访问摄像头。');
      return;
    }
    try {
      els.vision.disabled = true;
      els.mediaStatus.textContent = '正在抓拍并识别…';
      const data = await api('/api/vision/identify', {});
      const result = data.vision || {};
      els.visionResult.className = 'vision-result';
      els.visionResult.textContent = `识别结果：${result.item || '未识别'} · ${result.category || '通用'} · ${result.desc || ''}`;
      els.mediaStatus.textContent = `视觉识别完成（${result.mode || 'mock'}）`;
      addLog(`视觉识别：${result.item || '未识别'}`, 'query');
    } catch (err) {
      els.mediaStatus.textContent = '视觉识别失败';
      showFeedback('error', '视觉处理失败', err.message);
    } finally {
      els.vision.disabled = false;
    }
  }
  els.record.addEventListener('click', toggleRecording);
  els.vision.addEventListener('click', identifyVision);
  els.form.addEventListener('submit', async event => {
    event.preventDefault(); const command = els.input.value.trim(); if (!command) return;
    els.recentCommand.textContent = command; els.recentDictation.textContent = '文字输入';
    els.execute.disabled = true; els.execute.innerHTML = '<span>处理中…</span>';
    try {
      if (localMode) { const result = localCommand(command); classify(result, command); setConnection(true); }
      else { const data = await api('/api/command', { text: command }); classify(data, command); setConnection(true); }
    } catch (err) {
      setConnection(false);
      const doorSlot = Number((command.match(/([1-4])\s*号/) || [])[1]);
      if (doorSlot && /门/u.test(command) && /打开|开门|开启|关闭|关门|关上|关好/u.test(command)) {
        state.lockers[doorSlot - 1].doorOpen = null;
        render();
      }
      showFeedback('error', '命令未能完成', `${err.message}。检查后端服务或实体门磁状态。`); addLog(`失败：${command}`, 'query');
    } finally { els.execute.disabled = false; els.execute.innerHTML = '<span>执行</span><span aria-hidden="true">→</span>'; }
  });
  async function confirmInventory(lockerId, action) {
    const itemText = prompt(action === 'remove' ? `确认从 ${lockerId} 号格取出什么物品？` : `确认存入 ${lockerId} 号格的物品名称？`);
    if (itemText === null || !itemText.trim()) return;
    const item = itemText.trim();
    try {
      if (!localMode) {
        const data = await api('/api/inventory/confirm', { operation: action === 'add' ? 'store' : 'take', slot: lockerId, item, quantity: 1 });
        if (data.state) state = normalizeState(data.state);
      } else {
        const locker = state.lockers[lockerId - 1];
        if (action === 'add') locker.items.push(item);
        else { const idx = locker.items.findIndex(x => x.includes(item)); if (idx >= 0) locker.items.splice(idx, 1); else if (locker.items.length) locker.items.shift(); }
      }
      render(); showFeedback('inventory', action === 'add' ? '已确认存入' : '已确认取出', `${item} · ${lockerId} 号格库存已更新。`); addLog(`${action === 'add' ? '确认存入' : '确认取出'}：${item}（${lockerId} 号格）`, 'inventory');
    } catch (err) { showFeedback('error', '库存确认失败', err.message); }
  }
  function localCommand(command) {
    const text = command.toLowerCase(); const nRaw = (command.match(/(?:格|门|号)\s*([1-4一二三四])/u) || [])[1]; const id = nRaw ? ({一:1,二:2,三:3,四:4}[nRaw] || Number(nRaw)) : null;
    if (/打开|开门|开启|解锁/u.test(text) && id) { state.lockers[id - 1].doorOpen = true; state.actionCount++; return { intent: 'open', lockerId: id, message: `已打开 ${id} 号格。` }; }
    if (/(?:在哪|哪里|放在|有什么|库存|物品)/u.test(text)) {
      const item = state.lockers.flatMap(l => l.items.map(x => ({ x, id: l.id }))).find(v => command.includes(v.x));
      return { intent: 'query', message: item ? `${item.x} 在 ${item.id} 号格。` : id ? `${id} 号格内有：${state.lockers[id - 1].items.join('、') || '暂无物品'}。` : `当前有物品的格子：${state.lockers.filter(l => l.items.length).map(l => `${l.id} 号格（${l.items.join('、')}）`).join('；') || '暂无物品'}。` };
    }
    if (id) return { intent: 'query', lockerId: id, message: `${id} 号格的门目前${state.lockers[id - 1].doorOpen ? '打开' : '关闭'}。` };
    return { intent: 'query', message: '本地调试模式已收到命令。请使用“打开1号门”或“1号门开着吗？”测试交互。' };
  }
  document.querySelectorAll('[data-command]').forEach(button => button.addEventListener('click', () => { els.input.value = button.dataset.command; els.input.focus(); }));
  $('#clear-log').addEventListener('click', () => els.log.replaceChildren());
  if (location.protocol === 'file:') setConnection(true); else { setConnection(true); }
  if (!localMode) fetch('/api/state').then(r => r.json()).then(data => { state = normalizeState(data); state.hardware = data; render(); }).catch(() => {});
  render();
})();

