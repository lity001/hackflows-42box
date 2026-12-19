(() => {
  'use strict';
  const API_BASE = '';
  const STORAGE_KEY = 'smart-locker-mvp-state-v1';
  const NUTRITION_STORAGE_KEY = 'smart-locker-nutrition-v1';
  const HABIT_STORAGE_KEY = 'smart-locker-habits-v1';
  const HABIT_OUTBOX_KEY = 'smart-locker-habit-outbox-v1';
  const LOCAL_MEMORY_KEY = 'smart-locker-local-memory-v1';
  let localMemoryRecords = [];
  try { localMemoryRecords = JSON.parse(localStorage.getItem(LOCAL_MEMORY_KEY) || '[]'); if (!Array.isArray(localMemoryRecords)) localMemoryRecords = []; } catch (_) { localMemoryRecords = []; }
  const initial = { lockers: Array.from({ length: 4 }, (_, i) => ({ id: i + 1, doorOpen: false, items: [] })), actionCount: 0 };
  const $ = (sel) => document.querySelector(sel);
  const els = { form: $('#command-form'), input: $('#command-input'), execute: $('#execute-button'), feedback: $('#feedback'), grid: $('#locker-grid'), template: $('#locker-template'), count: $('#action-count'), log: $('#log-list'), recentDictation: $('#recent-dictation'), recentCommand: $('#recent-command'), connection: $('#connection-label'), mode: $('#mode-pill'), mobileDeviceStatus: $('#mobile-device-status'), record: $('#record-button'), vision: $('#vision-button'), mediaStatus: $('#media-status'), visionResult: $('#vision-result'), hardwareInfo: $('#hardware-info') };
  let state = loadState();
  let localMode = location.protocol === 'file:';
  let nutritionRecords = loadNutritionRecords();
  let barcodeStream = null;
  let barcodeScanning = false;
  let barcodeFrame = 0;
  let habitData = loadHabitData();
  let habitRevision = 0;
  let habitSyncBusy = false;
  let habitRecognition = null;
  let habitListening = false;
  let editingRoutineId = null;
  let activeHabitScene = null;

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
      if (!Array.isArray(items)) items = items && typeof items === 'object' ? Object.entries(items).filter(([,n]) => Number(n) > 0).map(([name,n]) => `${name}${Number(n) > 1 ? ` × ${n}` : ''}`) : [];
      const rawDoor = found.doorOpen ?? found.isOpen ?? found.open ?? door.open ?? (found.door_status === 'open' ? true : found.door_status === 'closed' ? false : null);
      const rawQuantity = found.quantity ?? slot.quantity ?? (items.length ? items.reduce((sum, entry) => sum + Number((String(typeof entry === 'string' ? entry : entry.name ?? entry.item).match(/×\s*(\d+)/u) || [])[1] || 1), 0) : 0);
      return {
        ...found, ...slot,
        id, doorOpen: rawDoor === true ? true : rawDoor === false ? false : null,
        items: items.map(x => typeof x === 'string' ? x : `${x.name ?? x.item ?? '物品'}${x.quantity > 1 ? ` × ${x.quantity}` : ''}`),
        tracked_item: String(found.tracked_item ?? slot.tracked_item ?? slot.item ?? ''),
        quantity: Number(rawQuantity) || 0,
        low_stock_threshold: Number(found.low_stock_threshold ?? slot.low_stock_threshold ?? 0),
        expiry_date: String(found.expiry_date ?? slot.expiry_date ?? ''),
        expiry_alert_days: Number(found.expiry_alert_days ?? slot.expiry_alert_days ?? 7)
      };
    });
    return {
      ...data, lockers, actionCount: Number(data.actionCount ?? data.action_count ?? data.actions ?? 0),
      tasks: Array.isArray(data.tasks) ? data.tasks : [], alerts: Array.isArray(data.alerts) ? data.alerts : [],
      door_open_seconds: data.door_open_seconds && typeof data.door_open_seconds === 'object' ? data.door_open_seconds : Number(data.door_open_seconds) || 0,
      door_alert_after_seconds: data.door_alert_after_seconds ?? 0
    };
  }
  function persist() { try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {} }
  function loadNutritionRecords() {
    try { const saved = JSON.parse(localStorage.getItem(NUTRITION_STORAGE_KEY) || '{}'); return saved && typeof saved === 'object' ? saved : {}; } catch (_) { return {}; }
  }
  function persistNutritionRecords() { try { localStorage.setItem(NUTRITION_STORAGE_KEY, JSON.stringify(nutritionRecords)); } catch (_) {} }
  function renderNutritionCatalog() {
    const list = $('#nutrition-list');
    if (!list) return;
    list.replaceChildren();
    const entries = Object.entries(nutritionRecords);
    if (!entries.length) { const empty = document.createElement('li'); empty.textContent = '暂无食品参数'; list.append(empty); return; }
    entries.sort(([a], [b]) => a.localeCompare(b, 'zh-CN')).forEach(([name, record]) => {
      const item = document.createElement('li');
      item.textContent = `${name} · ${record.kcal_per_100g} 千卡/100克`;
      item.title = record.source ? `来源：${record.source}` : '点击填入食品名称';
      item.tabIndex = 0;
      const select = () => {
        $('#nutrition-food').value = name;
        $('#nutrition-kcal').value = record.kcal_per_100g;
        $('#nutrition-source').value = record.source || '';
      };
      item.addEventListener('click', select);
      item.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') select(); });
      list.append(item);
    });
  }
  function loadHabitData() {
    try {
      const saved = JSON.parse(localStorage.getItem(HABIT_STORAGE_KEY) || '{}');
      return { wakeName: String(saved.wakeName || ''), routines: Array.isArray(saved.routines) ? saved.routines.filter(x => x && x.id && x.name) : [] };
    } catch (_) { return { wakeName: '', routines: [] }; }
  }
  function saveHabitData() {
    try { localStorage.setItem(HABIT_STORAGE_KEY, JSON.stringify(habitData)); } catch (_) {}
    if (!localMode) queueHabitSnapshot();
  }
  function readHabitOutbox() {
    try { const rows = JSON.parse(localStorage.getItem(HABIT_OUTBOX_KEY) || '[]'); return Array.isArray(rows) ? rows : []; }
    catch (_) { return []; }
  }
  function writeHabitOutbox(rows) {
    try { localStorage.setItem(HABIT_OUTBOX_KEY, JSON.stringify(rows)); } catch (_) {}
  }
  function queueHabitSnapshot() {
    const queue = readHabitOutbox();
    const eventId = `habit-ui-${crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`}`;
    queue.push({ event_id: eventId, expected_revision: habitRevision + queue.length,
      habits: JSON.parse(JSON.stringify(habitData)) });
    writeHabitOutbox(queue);
    void syncHabitOutbox();
  }
  async function syncHabitOutbox() {
    if (habitSyncBusy || localMode || !navigator.onLine) return;
    habitSyncBusy = true;
    try {
      const queue = readHabitOutbox();
      while (queue.length) {
        const event = queue[0];
        const response = await fetch('/api/habits', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(event), cache: 'no-store' });
        const data = await response.json().catch(() => ({}));
        if (response.status === 409) {
          $('#habit-listen-status').textContent = `习惯同步有版本冲突（盒端版本 ${data.current_revision ?? '?'}），本机修改仍已保留。`;
          return;
        }
        if (!response.ok) throw new Error(data.message || data.error || `请求失败（${response.status}）`);
        habitRevision = Number(data.revision ?? habitRevision + 1);
        queue.shift();
        writeHabitOutbox(queue);
      }
      $('#habit-listen-status').textContent = '习惯清单已保存到盒子本地记忆';
    } catch (_) {
      $('#habit-listen-status').textContent = '盒子暂时离线；习惯修改保存在本机，联网后会重试';
    } finally { habitSyncBusy = false; }
  }
  async function initializeHabitSync() {
    if (localMode) return;
    try {
      const response = await fetch('/api/habits', { cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '习惯记忆读取失败');
      habitRevision = Number(data.revision || 0);
      if (readHabitOutbox().length) { void syncHabitOutbox(); return; }
      const remote = data.habits && typeof data.habits === 'object' ? data.habits : { wakeName: '', routines: [] };
      if (habitRevision > 0 || !habitData.routines.length) {
        habitData = { wakeName: String(remote.wakeName || ''), routines: Array.isArray(remote.routines) ? remote.routines : [] };
        try { localStorage.setItem(HABIT_STORAGE_KEY, JSON.stringify(habitData)); } catch (_) {}
        renderHabitRoutines();
      } else {
        queueHabitSnapshot();
      }
    } catch (_) {
      $('#habit-listen-status').textContent = '盒子记忆服务暂不可用；当前浏览器仍保留本机习惯清单';
    }
  }
  function splitHabitList(value) {
    return [...new Set(String(value || '').split(/[,，、\n]/u).map(x => x.trim()).filter(Boolean))];
  }
  function renderHabitRoutines() {
    const list = $('#habit-routine-list');
    if (!list) return;
    list.replaceChildren();
    if (!habitData.routines.length) {
      const empty = document.createElement('li'); empty.className = 'habit-empty';
      empty.textContent = '还没有保存场景。可添加“开车去公司”以及“车钥匙、公司卡”。'; list.append(empty);
    }
    habitData.routines.forEach(routine => {
      const row = document.createElement('li'); row.className = 'habit-routine';
      const copy = document.createElement('span'); copy.className = 'habit-routine-copy';
      const title = document.createElement('strong'); title.textContent = routine.name;
      const details = document.createElement('small'); details.textContent = `${(routine.items || []).join('、')} · 触发：${(routine.triggers || []).join('、')}`;
      copy.append(title, details);
      const edit = document.createElement('button'); edit.type = 'button'; edit.className = 'text-button'; edit.textContent = '编辑';
      edit.addEventListener('click', () => {
        editingRoutineId = routine.id;
        $('#habit-routine-name').value = routine.name;
        $('#habit-triggers').value = (routine.triggers || []).join('，');
        $('#habit-items').value = (routine.items || []).join('，');
        $('#habit-cancel-edit').classList.remove('hidden');
        $('#habit-routine-name').focus();
      });
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'text-button'; remove.textContent = '删除';
      remove.addEventListener('click', () => {
        habitData.routines = habitData.routines.filter(item => item.id !== routine.id);
        saveHabitData(); renderHabitRoutines();
      });
      row.append(copy, edit, remove); list.append(row);
    });
  }
  function normalizeHabitText(value) { return String(value || '').toLocaleLowerCase().replace(/[\s，,。.!！?？、：:]/gu, ''); }
  function findHabitRoutine(text) {
    const normalized = normalizeHabitText(text);
    const scored = habitData.routines
      .map(routine => ({ routine, score: (routine.triggers || []).map(normalizeHabitText).filter(Boolean).filter(trigger => normalized.includes(trigger)).sort((a, b) => b.length - a.length)[0]?.length || 0 }))
      .filter(entry => entry.score > 0);
    if (!scored.length) return null;
    const best = Math.max(...scored.map(entry => entry.score));
    const winners = scored.filter(entry => entry.score === best);
    return new Set(winners.map(entry => entry.routine.id)).size === 1 ? winners[0].routine : null;
  }
  function suppressedHabitUtterance(text) {
    const normalized = normalizeHabitText(text);
    return ['不出门', '不要出门', '别出门', '不想出门', '先不出门', '取消出门', '不去了', '不去公司',
      '不要开门', '别开门', '先别开', '不要打开', '吗', '是不是', '要不要', '能不能', '可不可以', '是否', '怎么办']
      .some(phrase => normalized.includes(normalizeHabitText(phrase)));
  }
  function localHabitSuggestions(routine) {
    return (routine.items || []).map(requestedItem => {
      const target = normalizeHabitText(requestedItem);
      const rows = state.lockers.flatMap(locker => {
        const remembered = String(locker.tracked_item || locker.item || '').trim();
        const listed = (locker.items || []).map(item => String(item).replace(/\s*[×x]\s*\d+$/u, ''));
        const names = [...new Set([...(remembered ? [remembered] : []), ...listed])];
        return names.map(name => ({ slot: locker.id, item: name, quantity: Number(locker.quantity || 0),
          normalized: normalizeHabitText(name) })).filter(entry => entry.normalized && target &&
          (entry.normalized === target || entry.normalized.includes(target) || target.includes(entry.normalized)));
      });
      const exact = rows.filter(entry => entry.normalized === target);
      const candidates = exact.length ? exact : rows;
      const unique = [...new Map(candidates.map(item => [item.slot, item])).values()];
      if (!exact.length && unique.length) return { requested_item: requestedItem, status: 'ambiguous_location',
        candidates: unique.map(item => item.slot), candidate_items: unique.map(item => item.item) };
      if (unique.length > 1) return { requested_item: requestedItem, status: 'ambiguous_location',
        candidates: unique.map(item => item.slot), candidate_items: unique.map(item => item.item) };
      if (!unique.length) return { requested_item: requestedItem, status: 'unregistered_location', candidates: [] };
      const entry = unique[0];
      return { requested_item: requestedItem, status: entry.quantity > 0 ? 'found' : 'missing',
        slot: entry.slot, item: entry.item, quantity: entry.quantity, candidates: [entry.slot] };
    });
  }
  function recommendHabitRoutine(routine, sourceText, persistUsage = false, suggestionsArg = null, planId = null) {
    if (persistUsage) {
      routine.useCount = Number(routine.useCount || 0) + 1;
      routine.lastUsedAt = new Date().toISOString();
      saveHabitData(); renderHabitRoutines();
    }
    const suggestions = Array.isArray(suggestionsArg) ? suggestionsArg : localHabitSuggestions(routine);
    const targetSlots = [...new Set(suggestions.filter(entry => entry.status === 'found' && Number.isInteger(Number(entry.slot))).map(entry => Number(entry.slot)))].sort((a, b) => a - b);
    activeHabitScene = { routineId: routine.id, planId, suggestions, targetSlots, eventId: null, local: localMode };
    $('#habit-reminder-title').textContent = `${routine.name} · 出门清单`;
    $('#habit-reminder-context').textContent = sourceText ? `识别到“${sourceText}”，以下位置来自盒端库存记忆。` : '以下位置来自盒端库存记忆。';
    const items = $('#habit-reminder-items');
    items.replaceChildren();
    const labels = {
      found: entry => `已找到 · ${entry.slot} 号格 · 库存 ${entry.quantity}`,
      missing: entry => `缺失 · 记忆位置 ${entry.slot} 号格，当前库存为 0`,
      unregistered_location: () => '未登记位置',
      ambiguous_location: entry => `需要核对物品/位置 · ${(entry.candidates || []).map((slot, index) => `${slot} 号格${entry.candidate_items?.[index] ? `（${entry.candidate_items[index]}）` : ''}`).join('、')}`
    };
    suggestions.forEach(entry => {
      const row = document.createElement('li'); row.className = 'habit-reminder-item';
      const label = document.createElement('span'); label.textContent = entry.requested_item;
      const status = document.createElement('small'); status.textContent = (labels[entry.status] || (() => '位置未知'))(entry);
      row.dataset.status = entry.status || 'unknown';
      row.append(label, status); items.append(row);
    });
    if (!suggestions.length) {
      const empty = document.createElement('li'); empty.className = 'habit-empty';
      empty.textContent = '这个场景还没有物品清单，请在“我的习惯与出行场景”中添加。'; items.append(empty);
    }
    const open = $('#habit-open-scene');
    open.disabled = targetSlots.length === 0 || (!localMode && !planId);
    open.textContent = targetSlots.length ? '确认打开清单对应柜门' : '没有可打开的已找到物品';
    open.onclick = confirmHabitSceneOpen;
    $('#habit-door-results').replaceChildren();
    $('#habit-door-results').classList.add('hidden');
    const dialog = $('#habit-reminder');
    if (typeof dialog.showModal === 'function' && !dialog.open) dialog.showModal();
  }
  function renderHabitDoorResults(doors, simulated = false) {
    const list = $('#habit-door-results');
    list.replaceChildren();
    const statuses = { opened: '门磁确认已打开', already_open: '门原本已打开', blocked: '受任务锁定，未执行开门', mismatch: '门磁反馈与目标不一致', unknown: '实际状态未知' };
    doors.forEach(door => {
      const row = document.createElement('li'); row.className = 'habit-door-result';
      const title = document.createElement('strong'); title.textContent = `${door.slot} 号格`;
      const detail = document.createElement('small');
      const actual = door.open === true ? '实际：打开' : door.open === false ? '实际：关闭' : '实际：未知';
      detail.textContent = `${statuses[door.status] || '状态未知'} · ${actual}${door.message ? ` · ${door.message}` : ''}`;
      row.append(title, detail); list.append(row);
    });
    if (simulated) {
      const note = document.createElement('li'); note.className = 'habit-door-result simulated-note';
      note.textContent = '本机浏览器模拟结果，不是实体柜门反馈。'; list.append(note);
    }
    list.classList.remove('hidden');
  }
  async function confirmHabitSceneOpen() {
    const scene = activeHabitScene;
    const button = $('#habit-open-scene');
    if (!scene || !scene.targetSlots.length || button.disabled) return;
    button.disabled = true;
    button.textContent = '正在逐格核验门状态…';
    const eventId = scene.eventId || `scene-${crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`}`;
    scene.eventId = eventId;
    try {
      let result;
      if (scene.local) {
        const doors = [];
        for (const slot of scene.targetSlots) {
          const locker = state.lockers[slot - 1];
          const activeTask = (state.tasks || []).slice().reverse().find(task => Number(task.slot) === slot && task.status !== 'finished');
          if (activeTask && !taskReady(activeTask)) {
            doors.push({ slot, open: locker.doorOpen, status: 'blocked', message: '该格仍处于任务锁定。' });
          } else {
            locker.doorOpen = true; state.actionCount += 1;
            doors.push({ slot, open: true, status: 'opened', message: '本机模拟门已打开。' });
          }
        }
        persist(); render(); result = { doors, message: '本机模拟场景已完成。' };
        renderHabitDoorResults(doors, true);
      } else {
        result = await api('/api/habits/open', { plan_id: scene.planId, confirmed_by_user: true, event_id: eventId });
        if (result.state) { state = normalizeState(result.state); render(); }
        renderHabitDoorResults(result.doors || [], result.hardware_mode === 'sim');
      }
      showFeedback('query', '出门模式执行结果', result.message || '已返回每格柜门的实际状态。');
      addLog(`出门场景逐格结果：${(result.doors || []).map(door => `${door.slot}号格 ${door.status}`).join('；')}`, 'open');
      button.textContent = result.recovery_required ? '请先查询柜门状态' : '场景清单已执行';
      button.disabled = true;
    } catch (error) {
      const stale = error.status === 400 || error.status === 409;
      button.textContent = stale ? '请重新识别场景' : '重试同一确认请求';
      button.disabled = stale;
      showFeedback('error', '出门场景未完成', `${error.message}；未确认的柜门状态按未知处理。`);
    }
  }
  async function handleHabitUtterance(text) {
    if (localMode) {
      if (suppressedHabitUtterance(text)) return false;
      const routine = findHabitRoutine(text);
      if (!routine) return false;
      recommendHabitRoutine(routine, String(text).trim(), true);
      return true;
    }
    const response = await fetch('/api/habits/match', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }), cache: 'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.message || data.error || `场景识别失败（${response.status}）`);
    if (data.intent !== 'habit_reminder' || !data.routine) return false;
    if (data.state) { state = normalizeState(data.state); render(); }
    recommendHabitRoutine(data.routine, String(text).trim(), false, data.suggestions, data.plan_id);
    return true;
  }
  function setHabitListening(enabled) {
    habitListening = enabled;
    const button = $('#habit-listen-button');
    button.textContent = enabled ? '停止唤醒监听' : '启动唤醒监听';
    button.classList.toggle('recording', enabled);
    $('#habit-listen-status').textContent = enabled ? '正在使用浏览器语音识别；离线能力取决于浏览器' : '未启动监听';
  }
  function toggleHabitListening() {
    if (habitListening) {
      setHabitListening(false);
      try { habitRecognition?.stop(); } catch (_) {}
      return;
    }
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      $('#habit-listen-status').textContent = '此浏览器不支持语音唤醒，请使用录音听写按钮';
      return;
    }
    habitRecognition = new Recognition();
    habitRecognition.lang = 'zh-CN';
    habitRecognition.continuous = true;
    habitRecognition.interimResults = false;
    habitRecognition.onresult = event => {
      const result = event.results[event.results.length - 1];
      if (!result?.isFinal) return;
      const text = result[0]?.transcript || '';
      if (!text) return;
      els.recentDictation.textContent = text;
      els.mediaStatus.textContent = `听到：${text}`;
      void handleHabitUtterance(text).then(matched => { if (matched) addLog(`场景提醒：${text}`, 'inventory'); })
        .catch(error => { $('#habit-listen-status').textContent = `场景识别失败：${error.message}`; });
    };
    habitRecognition.onerror = event => {
      if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
        setHabitListening(false);
        $('#habit-listen-status').textContent = '麦克风权限未开启';
      }
    };
    habitRecognition.onend = () => {
      if (habitListening) { try { habitRecognition.start(); } catch (_) {} }
    };
    try { habitRecognition.start(); setHabitListening(true); }
    catch (_) { setHabitListening(false); $('#habit-listen-status').textContent = '无法启动语音监听，请检查麦克风权限'; }
  }
  function saveHabitRoutine(event) {
    event.preventDefault();
    const name = $('#habit-routine-name').value.trim();
    const triggers = splitHabitList($('#habit-triggers').value);
    const items = splitHabitList($('#habit-items').value);
    if (!name || !triggers.length || !items.length) return;
    const id = editingRoutineId || `routine-${Date.now()}`;
    const existing = habitData.routines.find(item => item.id === id) || {};
    const next = { ...existing, id, name, triggers, items };
    habitData.routines = [...habitData.routines.filter(item => item.id !== id), next];
    editingRoutineId = null;
    event.currentTarget.reset();
    $('#habit-cancel-edit').classList.add('hidden');
    saveHabitData(); renderHabitRoutines();
    $('#habit-listen-status').textContent = `已记住“${name}”场景`;
  }
  function cancelHabitEdit() {
    editingRoutineId = null;
    $('#habit-form').reset();
    $('#habit-cancel-edit').classList.add('hidden');
  }

  function renderFaceRecords(records) {
    const list = $('#face-record-list');
    list.replaceChildren();
    if (!records.length) {
      const empty = document.createElement('li'); empty.className = 'capture-empty'; empty.innerHTML = '<span class="capture-empty-icon" aria-hidden="true">⌑</span><strong>还没有抓拍记录</strong><small>开启自动抓拍后，确认取出物品时会在这里留下记录。</small>'; list.append(empty); return;
    }
    records.forEach(record => {
      const row = document.createElement('li'); row.className = 'face-record';
      const body = document.createElement('div'); body.className = 'face-record-body';
      const heading = document.createElement('strong'); heading.textContent = `${record.slot} 号格 · ${record.item || '已确认取出'}${record.quantity ? ` × ${record.quantity}` : ''}`;
      const ids = document.createElement('small'); ids.textContent = `照片记录编号：${record.id || '未知'} · 存取操作编号：${record.operation_id || '未知'}`;
      const time = document.createElement('small'); time.textContent = `取出时间：${new Date(record.taken_at || record.created_at).toLocaleString('zh-CN')} · 到期清理：${new Date(record.expires_at).toLocaleDateString('zh-CN')}`;
      const source = document.createElement('small'); source.textContent = `操作来源：${record.source || '未标明'}`;
      const status = document.createElement('small');
      status.textContent = ({ pending: '抓拍状态：本机拍照处理中…', paused: '抓拍状态：已暂停，本次只记录操作，没有拍照', cancelled: '抓拍状态：拍照已暂停或取消', captured: `抓拍状态：已保存 ${(record.images || []).length} 张本机照片`, no_face: '抓拍状态：未发现可保存的照片', failed: '抓拍状态：拍照失败（检查本机摄像头和 OpenCV）' })[record.status] || `抓拍状态：${record.status || '未知'}`;
      body.append(heading, ids, time, source, status);
      row.append(body);
      (record.images || []).forEach((url, index) => {
        const image = document.createElement('img'); image.src = url; image.alt = `${record.slot}号格确认取出时的本机照片 ${index + 1}`; image.loading = 'lazy'; image.className = 'face-record-photo'; row.append(image);
      });
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'text-button'; remove.textContent = '立即删除';
      remove.addEventListener('click', async () => {
        try { const result = await api('/api/face-records/delete', { record_id: record.id }); renderFaceRecords(result.records || []); }
        catch (error) { $('#face-capture-status').textContent = '删除失败，请检查连接后重试。'; }
      });
      row.append(remove); list.append(row);
    });
  }
  async function refreshFaceRecords() {
    try {
      const response = await fetch('/api/face-records', { cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `请求失败（${response.status}）`);
      $('#face-capture-enabled').checked = Boolean(data.config.enabled);
      $('#face-capture-status').textContent = data.config.enabled ? `已启用 · 本机摄像头 ${data.config.camera_index} · 自动清理周期 ${data.config.retention_days} 天` : '自动抓拍已关闭';
      renderFaceRecords(data.records || []);
    } catch (error) { $('#face-capture-status').textContent = '暂时无法连接记录服务，请检查设备与服务连接。'; renderFaceRecords([]); }
  }
  async function setFaceCaptureEnabled(event) {
    const checkbox = event.currentTarget;
    checkbox.disabled = true;
    try {
      const config = await api('/api/face-recording/config', { enabled: checkbox.checked });
      checkbox.checked = Boolean(config.enabled);
      $('#face-capture-status').textContent = config.enabled ? `已启用 · 本机摄像头 ${config.camera_index} · 自动清理周期 ${config.retention_days} 天` : '自动抓拍已关闭';
    } catch (error) {
      checkbox.checked = !checkbox.checked;
      $('#face-capture-status').textContent = '设置未保存，请检查连接后重试。';
    } finally { checkbox.disabled = false; }
  }

  function renderFood3D(food, grams, note) {
    const orb = $('.food-orb');
    const icon = $('#food-3d-icon');
    const caption = $('#food-3d-caption');
    if (!orb || !icon || !caption) return;
    const text = String(food || '').toLowerCase();
    let emoji = '🍱';
    if (/苹果|梨|桃|橙|柑|水果|apple|orange|pear/u.test(text)) emoji = '🍎';
    else if (/香蕉|banana/u.test(text)) emoji = '🍌';
    else if (/面包|馒头|米饭|主食|bread|rice/u.test(text)) emoji = '🍞';
    else if (/饮料|牛奶|酸奶|水|drink|milk/u.test(text)) emoji = '🥛';
    else if (/肉|鸡|鱼|蛋|meat|chicken|fish/u.test(text)) emoji = '🍗';
    else if (/蔬菜|菜|vegetable/u.test(text)) emoji = '🥦';
    const scale = Number.isFinite(Number(grams)) ? Math.max(52, Math.min(126, 52 + Number(grams) * 0.22)) : 68;
    orb.style.setProperty('--food-size', `${Math.round(scale)}px`);
    icon.textContent = emoji;
    caption.textContent = `${food || '食品'} · ${grams ? `${Math.round(grams)} 克` : '份量待估'}${note ? ` · ${note}` : ''}`;
  }
  function showVisionFoodEstimate(result) {
    const panel = $('#nutrition-ai-result');
    if (!panel) return;
    if (!result?.is_food) {
      panel.classList.add('hidden');
      return;
    }
    const pMin = Number(result.portion_grams_min), pMax = Number(result.portion_grams_max);
    const kMin = Number(result.kcal_per_100g_min), kMax = Number(result.kcal_per_100g_max);
    if ([pMin, pMax, kMin, kMax].every(Number.isFinite) && pMax >= pMin && kMax >= kMin) {
      const kcalMin = Math.round(pMin * kMin / 100);
      const kcalMax = Math.round(pMax * kMax / 100);
      const confidence = Number.isFinite(Number(result.confidence)) ? Math.round(Number(result.confidence) * 100) : null;
      panel.textContent = `AI 视觉粗估：${result.category || '食品'}，份量约 ${Math.round(pMin)}–${Math.round(pMax)} 克；热量约 ${kcalMin}–${kcalMax} 千卡${confidence === null ? '' : `（模型置信度约 ${confidence}%）`}。单张照片无法精准测重，建议核对包装或称重。`;
      panel.classList.remove('hidden');
      $('#nutrition-food').value = result.item || '';
      $('#nutrition-grams').value = Math.round((pMin + pMax) / 2);
      renderFood3D(result.item || result.category, (pMin + pMax) / 2, `AI 估算 ${Math.round(pMin)}–${Math.round(pMax)} 克`);
    } else {
      panel.textContent = `AI 识别为${result.category || '食品'}：${result.item || ''}。当前模型没有返回可靠的份量区间，请称重或手动填写。`;
      panel.classList.remove('hidden');
      $('#nutrition-food').value = result.item || '';
    }
  }
  function extractBarcode(rawValue) {
    const value = String(rawValue || '').trim();
    if (/^\d{8,14}$/.test(value)) return value;
    const matches = value.match(/\d{8,14}/g);
    return matches ? matches[matches.length - 1] : '';
  }
  async function lookupFoodBarcode() {
    const code = extractBarcode($('#food-barcode').value);
    const status = $('#barcode-status');
    if (!code) { status.textContent = '未识别到 8 到 14 位商品条码，请检查后重新输入。'; return; }
    $('#food-barcode').value = code;
    status.textContent = '正在查询食品数据库…';
    try {
      const data = await api('/api/nutrition/barcode', { code });
      $('#nutrition-food').value = data.food || '';
      $('#nutrition-source').value = data.source || '';
      if (data.kcal_per_100g !== null && data.kcal_per_100g !== undefined) $('#nutrition-kcal').value = data.kcal_per_100g;
      if (data.suggested_grams) $('#nutrition-grams').value = data.suggested_grams;
      if (data.kcal_per_100g !== null && data.kcal_per_100g !== undefined) {
        nutritionRecords[data.food] = { kcal_per_100g: data.kcal_per_100g, source: data.source || '', updated_at: new Date().toLocaleString('zh-CN') };
        renderNutritionCatalog();
      }
      status.textContent = `${data.brand ? `${data.brand} · ` : ''}${data.category || '食品'}${data.package_quantity ? ` · 包装：${data.package_quantity}` : ''}${data.kcal_per_100g == null ? ' · 未查到热量，请看包装标签' : ` · ${data.kcal_per_100g} 千卡/100克`}`;
      $('#nutrition-ai-result').textContent = data.notice || '商品信息已载入，请核对包装标示和实际食用重量。';
      $('#nutrition-ai-result').classList.remove('hidden');
      renderFood3D(data.food, data.suggested_grams || 100, '条码商品包装示意');
    } catch (err) {
      status.textContent = err.message || '商品查询失败；可手动录入包装上的热量。';
    }
  }
  async function stopBarcodeScanner() {
    barcodeScanning = false;
    if (barcodeFrame) cancelAnimationFrame(barcodeFrame);
    barcodeFrame = 0;
    if (barcodeStream) barcodeStream.getTracks().forEach(track => track.stop());
    barcodeStream = null;
    const video = $('#barcode-video');
    if (video) video.srcObject = null;
    $('#barcode-scanner').classList.add('hidden');
  }
  async function startBarcodeScanner() {
    const status = $('#barcode-status');
    if (!('BarcodeDetector' in window)) {
      status.textContent = '此浏览器未提供条码识别功能；请在上方手动输入商品条码。';
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      status.textContent = '当前页面无法访问摄像头，请使用 localhost/HTTPS 并检查浏览器权限。';
      return;
    }
    try {
      const available = await window.BarcodeDetector.getSupportedFormats();
      const formats = ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'qr_code'].filter(format => available.includes(format));
      if (!formats.length) { status.textContent = '当前设备不支持常见商品条码格式，请手动输入条码。'; return; }
      barcodeStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false });
      const video = $('#barcode-video');
      video.srcObject = barcodeStream;
      $('#barcode-scanner').classList.remove('hidden');
      await video.play();
      const detector = new window.BarcodeDetector({ formats });
      barcodeScanning = true;
      status.textContent = '将商品条码放入摄像头画面中…';
      const scanFrame = async () => {
        if (!barcodeScanning) return;
        try {
          const found = await detector.detect(video);
          if (found.length) {
            const code = extractBarcode(found[0].rawValue);
            if (code) {
              $('#food-barcode').value = code;
              await stopBarcodeScanner();
              await lookupFoodBarcode();
              return;
            }
          }
        } catch (_) {}
        barcodeFrame = requestAnimationFrame(scanFrame);
      };
      barcodeFrame = requestAnimationFrame(scanFrame);
    } catch (err) {
      await stopBarcodeScanner();
      status.textContent = `无法启动扫码摄像头：${err.message}。也可手动输入商品条码。`;
    }
  }
  async function loadNutritionCatalog() {
    if (!localMode) {
      try {
        const response = await fetch('/api/nutrition');
        if (response.ok) { const data = await response.json(); nutritionRecords = data.foods || {}; }
      } catch (_) {}
    }
    renderNutritionCatalog();
  }
  async function estimateNutrition(event) {
    event.preventDefault();
    const food = $('#nutrition-food').value.trim();
    const grams = Number($('#nutrition-grams').value);
    const kcalText = $('#nutrition-kcal').value.trim();
    const kcalPer100g = kcalText === '' ? null : Number(kcalText);
    const source = $('#nutrition-source').value.trim();
    const button = $('#nutrition-form button[type="submit"]');
    const result = $('#nutrition-result');
    button.disabled = true;
    result.textContent = '正在计算…';
    try {
      let data;
      if (!localMode) {
        data = await api('/api/nutrition/estimate', { food, grams, kcal_per_100g: kcalPer100g, source });
        const catalog = await fetch('/api/nutrition').then(response => response.json());
        nutritionRecords = catalog.foods || {};
      } else {
        if (kcalPer100g !== null) {
          if (!Number.isFinite(kcalPer100g) || kcalPer100g < 0 || kcalPer100g > 1500) throw new Error('每 100 克热量需在 0 到 1500 千卡之间');
          nutritionRecords[food] = { kcal_per_100g: kcalPer100g, source, updated_at: new Date().toLocaleString('zh-CN') };
          persistNutritionRecords();
        }
        const saved = nutritionRecords[food];
        if (!saved) throw new Error('这项食品还没有热量参数，请填写每 100 克热量后估算');
        if (!food || !Number.isFinite(grams) || grams <= 0 || grams > 50000) throw new Error('请填写食品名称和有效的食用重量');
        data = { food, grams, kcal_per_100g: saved.kcal_per_100g, estimated_kcal: Math.round(saved.kcal_per_100g * grams) / 100, source: saved.source, notice: '估算值取决于所填参数及实际份量，请以食品包装标示为准。' };
      }
      result.replaceChildren();
      const lead = document.createElement('span'); lead.textContent = `${data.food} · ${data.grams} 克，约 `;
      const value = document.createElement('strong'); value.textContent = `${data.estimated_kcal} 千卡`;
      const detail = document.createElement('span'); detail.textContent = `（${data.kcal_per_100g} 千卡/100克）`;
      const notice = document.createElement('small'); notice.textContent = data.notice;
      result.append(lead, value, detail, document.createElement('br'), notice);
      renderNutritionCatalog();
      addLog(`食品热量估算：${data.food} ${data.grams}克，约${data.estimated_kcal}千卡`, 'query');
    } catch (err) {
      result.textContent = err.message || '热量估算失败';
    } finally { button.disabled = false; }
  }
  function setConnection(ok) {
    const mode = state.hardware?.hardware_mode;
    const check = state.hardware?.hardware_check || {};
    els.connection.textContent = localMode ? '浏览器本地模拟' : !ok ? '本机服务不可用' : mode === 'serial' ? '本机服务已连接 · 串口模式' : '本机服务已连接 · 模拟模式';
    els.mode.textContent = localMode ? '本地模拟' : !ok ? '服务离线' : mode === 'serial' ? (check.status_valid === true ? '串口回包有效' : '串口未验证') : '模拟硬件';
    els.mode.className = `mode-pill ${!ok && !localMode ? 'offline' : ''}`;
    if (els.mobileDeviceStatus) {
      const label = localMode ? '浏览器本地模拟' : !ok ? '服务离线' : mode === 'serial'
        ? check.status_valid === true ? '串口回包有效' : '串口未验证'
        : '模拟硬件';
      els.mobileDeviceStatus.textContent = label;
      const pill = els.mobileDeviceStatus.closest('.profile-status');
      if (pill) {
        pill.classList.toggle('offline', !ok && !localMode);
        pill.classList.toggle('simulated', localMode || mode !== 'serial');
      }
    }
  }
  function render() {
    els.count.textContent = state.actionCount;
    els.grid.replaceChildren();
    state.lockers.forEach(locker => {
      const card = els.template.content.firstElementChild.cloneNode(true);
      card.classList.toggle('is-open', locker.doorOpen === true); card.classList.toggle('is-unknown', locker.doorOpen === null);
      card.querySelector('.locker-number').textContent = `格子 ${locker.id}`;
      card.querySelector('.door-badge').textContent = locker.doorOpen === null ? '门磁未知' : locker.doorOpen ? '门已打开' : '门已关闭';
      card.querySelector('.inventory-value').textContent = locker.items.length ? locker.items.join('、') : '空';
      const reminder = card.querySelector('.reminder-summary');
      reminder.textContent = `提醒对象 ${locker.tracked_item || locker.items[0] || '待存入物品'} · 库存低于 ${locker.low_stock_threshold ?? 0} 件提醒 · 有效期 ${locker.expiry_date || '未设置'}（提前 ${locker.expiry_alert_days ?? 7} 天）`;
      const actions = card.querySelector('.inventory-actions');
      actions.classList.remove('hidden');
      card.querySelector('.open-door').addEventListener('click', () => runDoorAction(locker.id, '打开'));
      card.querySelector('.close-door').addEventListener('click', () => runDoorAction(locker.id, '关闭'));
      card.querySelector('.confirm-remove').addEventListener('click', () => confirmInventory(locker.id, 'remove'));
      card.querySelector('.confirm-add').addEventListener('click', () => confirmInventory(locker.id, 'add'));
      card.querySelector('.set-reminders').addEventListener('click', () => setInventoryReminders(locker));
      els.grid.append(card);
    });
    document.querySelectorAll('.wire-door').forEach(button => {
      const slot = Number(button.dataset.slot);
      const door = state.lockers[slot - 1]?.doorOpen;
      button.classList.toggle('door-open', door === true);
      button.classList.toggle('door-unknown', door === null);
      button.setAttribute('aria-label', `${slot}号格，${door === null ? '门磁未知' : door ? '门已打开' : '门已关闭'}；点击切换`);
      button.querySelector('small').textContent = door === null ? '未知' : door ? '已打开' : '已关闭';
    });
    if (els.hardwareInfo) {
      const h = state.hardware || {};
      const c = h.hardware_check || {};
      const validText = value => value === true ? '有效' : value === false ? '无效' : '不适用/未测';
      const hardwareMode = localMode ? '浏览器本地模拟（没有后端）' : h.hardware_mode === 'serial' ? '串口模式（实体设备尚未确认）' : '模拟硬件模式（未连接实体设备）';
      els.hardwareInfo.textContent = [
        `当前模式：${hardwareMode}`,
        `协议版本：${c.protocol_version || h.protocol || 'pinea-7byte-v1'}`,
        `串口端口：${c.port || h.serial_port || '模拟/未设置'} · 波特率：${c.baud || h.serial_baud || '不适用'}`,
        `发送帧：${c.sent_frame || '暂无'} · 接收帧：${c.received_frame || '暂无'}`,
        `ACK 是否有效：${validText(c.ack_valid)} · STATUS 是否有效：${validText(c.status_valid)}`,
        `门磁状态：${c.door_sensor_status || '未知'} · 检查格号：${c.slot || '暂无'}`,
        `错误原因：${c.error_reason || '无'}`,
      ].join('\n');
    }
    renderTaskSlotOptions();
    renderTasks();
    renderAlerts();
    persist();
  }
  function renderTaskSlotOptions() {
    const select = $('#task-slot');
    if (!select) return;
    const chosen = select.value;
    select.replaceChildren();
    const placeholder = document.createElement('option'); placeholder.value = ''; placeholder.textContent = '请选择格号'; select.append(placeholder);
    const ordered = [...state.lockers].sort((a, b) => Number(Boolean(b.items.length)) - Number(Boolean(a.items.length)) || a.id - b.id);
    ordered.forEach(locker => {
      const option = document.createElement('option'); option.value = String(locker.id);
      option.textContent = `${locker.id} 号格${locker.items.length ? ` · 有物品：${locker.items.join('、')}` : ' · 空格'}`;
      select.append(option);
    });
    if ([...select.options].some(option => option.value === chosen)) select.value = chosen;
  }
  function taskRemaining(task) {
    const unlock = Date.parse(task.unlock_at || '');
    return Number.isFinite(unlock) ? Math.max(0, Math.ceil((unlock - Date.now()) / 1000)) : 0;
  }
  function taskReady(task) {
    return task.task_done === true && task.status === 'ready' && taskRemaining(task) === 0;
  }
  function renderTasks() {
    const list = $('#task-list');
    if (!list) return;
    list.replaceChildren();
    const tasks = Array.isArray(state.tasks) ? state.tasks : [];
    if (!tasks.length) { const empty = document.createElement('li'); empty.className = 'memory-empty'; empty.textContent = '当前没有任务。'; list.append(empty); return; }
    tasks.slice().reverse().forEach(task => {
      const row = document.createElement('li'); row.className = 'task-row';
      const body = document.createElement('div'); body.className = 'task-copy';
      const title = document.createElement('strong'); title.textContent = `${task.name || '专注任务'} · ${task.slot} 号格${task.item ? ` · ${task.item}` : ''}`;
      const remaining = taskRemaining(task);
      const status = document.createElement('small');
      const statusText = task.status === 'finished' ? '已结束' : taskReady(task) ? '已完成，可申请开门' : task.task_done ? '完成已登记，等待服务端授权状态' : remaining > 0 ? `等待中 · 剩余 ${Math.floor(remaining / 60)}分${remaining % 60}秒` : '等待时间已到 · 请标记任务完成';
      status.textContent = `${statusText} · ${localMode ? '本地模拟' : '软件端状态'}`;
      body.append(title, status); row.append(body);
      if (!task.task_done && task.status !== 'finished') {
        const complete = document.createElement('button'); complete.type = 'button'; complete.className = 'secondary-action'; complete.textContent = '标记任务完成'; complete.disabled = remaining > 0;
        complete.addEventListener('click', () => completeTask(task)); row.append(complete);
      }
      if (taskReady(task)) {
        const request = document.createElement('button'); request.type = 'button'; request.className = 'primary-action'; request.textContent = '任务完成，申请开门';
        request.addEventListener('click', () => requestTaskOpen(task)); row.append(request);
      }
      list.append(row);
    });
  }
  function renderAlerts() {
    const list = $('#alerts-list');
    if (!list) return;
    list.replaceChildren();
    const alerts = Array.isArray(state.alerts) ? state.alerts : [];
    if (!alerts.length) { const empty = document.createElement('li'); empty.className = 'memory-empty'; empty.textContent = '当前没有后端提醒。提醒状态由软件端轮询提供。'; list.append(empty); return; }
    alerts.forEach(alert => {
      const row = document.createElement('li'); row.className = 'alert-row';
      row.textContent = `${alert.message || alert.type || '状态提醒'}${alert.slot ? ` · ${alert.slot} 号格` : ''}${alert.item ? ` · ${alert.item}` : ''}`;
      list.append(row);
    });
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
    if (!response.ok) {
      const error = new Error(data.message || data.error || `请求失败（${response.status}）`);
      error.payload = data;
      error.status = response.status;
      throw error;
    }
    return data;
  }
  function unwrap(data) { return data; }
  function classify(data, command) {
    const d = unwrap(data);
    const type = String(d.type ?? d.intent ?? d.action ?? d.commandType ?? '').toLowerCase();
    const isOpen = ['open', 'unlock', 'door_open'].some(k => type.includes(k)) || d.doorAction === 'open';
    const isClose = ['close', 'door_close'].some(k => type.includes(k)) || d.doorAction === 'close';
    const isBlocked = type.includes('blocked') || d.blocked === true;
    const commandSlot = command.match(/([1-4一二三四])\s*号/u)?.[1];
    const lockerId = Number(d.lockerId ?? d.slot ?? d.compartmentId ?? d.doorId ?? ({ 一: 1, 二: 2, 三: 3, 四: 4 }[commandSlot] || commandSlot || 0));
    const responseText = d.message ?? d.reply ?? d.response ?? d.answer ?? d.text;
    if (type === 'blocked' || type === 'clarify') {
      if (d.state) state = normalizeState(d.state);
      render();
      showFeedback('error', type === 'blocked' ? '开门申请被拦截' : '需要明确操作', responseText || '本次没有执行柜门动作。');
      addLog(`未执行：${responseText || command}`, 'query');
      return;
    }
    if (type === 'habit_reminder' && d.routine) {
      if (d.state) state = normalizeState(d.state);
      state.hardware = d.state || state.hardware;
      render();
      recommendHabitRoutine(d.routine, command, false, d.suggestions, d.plan_id);
      showFeedback('query', '出行清单提醒', responseText || '已根据盒子本地记忆列出常用物品。');
      addLog(`场景提醒：${command}`, 'inventory');
      return;
    }
    if (d.state) state = normalizeState(d.state);
    else if (Array.isArray(d.lockers) || Array.isArray(d.compartments) || d.doors || d.slots) state = normalizeState(d);
    if (d.state?.hardware_mode) state.hardware = d.state;
    if (Number.isFinite(Number(d.actionCount ?? d.action_count ?? d.state?.action_count))) state.actionCount = Number(d.actionCount ?? d.action_count ?? d.state.action_count);
    render();
    if (d.face_record) refreshFaceRecords();
    const h = d.hardware || {};
    if (h.hardware) state.hardware = { ...(state.hardware || {}), protocol: h.protocol, serial_port: h.port, serial_baud: h.baud };
    if (h.sent_frame || h.status_frame || h.ack_frame) {
      const trace = [h.sent_frame && `发送 ${h.sent_frame}`, h.ack_frame && `ACK ${h.ack_frame}`, h.status_frame && `STATUS ${h.status_frame}`].filter(Boolean).join(' · ');
      if (els.hardwareInfo && trace) els.hardwareInfo.textContent = `${h.hardware === 'serial' ? '实体串口' : '模拟硬件'} · ${h.protocol || 'pinea-7byte-v1'}${h.port ? ` · ${h.port}` : ''}${h.baud ? ` / ${h.baud}` : ''} · ${trace}`;
    }
    if (isBlocked) {
      showFeedback('error', '开门申请被拦截', responseText || '该格仍处于任务锁定状态。');
      addLog(`开门被拦截：${lockerId}号门`, 'query');
    } else if (isOpen || isClose) {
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
    if (action === '打开') {
      const activeTask = (state.tasks || []).slice().reverse().find(task => Number(task.slot) === Number(slot) && task.status !== 'finished');
      if (activeTask && !taskReady(activeTask)) {
        showFeedback('error', '开门申请被拦截', `“${activeTask.name || '专注任务'}”尚未完成等待并确认；此时没有发送开门请求。`);
        addLog(`开门被拦截：${slot}号格仍处于任务锁定`, 'query');
        return;
      }
    }
    const command = `${action}${slot}号门`;
    els.input.value = command;
    els.recentCommand.textContent = command;
    els.execute.disabled = true;
    try {
      if (localMode) { const data = localCommand(command); classify(data, command); setConnection(true); }
      else if (await handleHabitUtterance(command)) { els.recentCommand.textContent = command; setConnection(true); }
      else { const data = await api('/api/command', { text: command }); classify(data, command); setConnection(true); }
    } catch (err) {
      if (err.payload?.state) { state = normalizeState(err.payload.state); state.hardware = err.payload.state; setConnection(true); }
      else { setConnection(false); if (state.lockers[slot - 1]) state.lockers[slot - 1].doorOpen = null; }
      showFeedback('error', `${action}失败`, `${err.message}；门磁状态按未知处理。`);
      render();
      addLog(`${action}失败：${slot}号门`, 'query');
    } finally { els.execute.disabled = false; }
  }
  async function setInventoryReminders(locker) {
    const low = prompt(`${locker.id} 号格低库存提醒值（数量；0 表示关闭）`, String(locker.low_stock_threshold || 0));
    if (low === null) return;
    const threshold = Number(low);
    if (!Number.isInteger(threshold) || threshold < 0) { showFeedback('error', '提醒设置无效', '低库存阈值必须是大于或等于 0 的整数。'); return; }
    const expiry = prompt('有效期（YYYY-MM-DD；留空表示未设置）', locker.expiry_date || '');
    if (expiry === null) return;
    if (expiry && !/^\d{4}-\d{2}-\d{2}$/u.test(expiry)) { showFeedback('error', '日期格式无效', '请按 YYYY-MM-DD 输入有效期。'); return; }
    const daysText = prompt('提前多少天提醒临期？', String(locker.expiry_alert_days ?? 7));
    if (daysText === null) return;
    const days = Number(daysText);
    if (!Number.isInteger(days) || days < 0) { showFeedback('error', '提醒设置无效', '临期提醒天数必须是大于或等于 0 的整数。'); return; }
    try {
      if (localMode) {
        locker.low_stock_threshold = threshold; locker.expiry_date = expiry; locker.expiry_alert_days = days;
      } else {
        const result = await api('/api/inventory/reminders', { slot: locker.id, low_stock_threshold: threshold, expiry_alert_days: days, expiry_date: expiry });
        if (result.state) state = normalizeState(result.state);
        else { locker.low_stock_threshold = threshold; locker.expiry_date = expiry; locker.expiry_alert_days = days; }
      }
      render(); showFeedback('inventory', '提醒已保存', `${locker.id} 号格：低库存阈值 ${threshold}，有效期 ${expiry || '未设置'}。`);
      await refreshState();
    } catch (error) { showFeedback('error', '提醒保存失败', error.message); }
  }
  async function createTask(event) {
    event.preventDefault();
    const name = $('#task-name').value.trim(); const slot = Number($('#task-slot').value); const duration = Number($('#task-duration').value);
    if (!name || !Number.isInteger(slot) || slot < 1 || slot > 4 || !Number.isInteger(duration) || duration < 0 || duration > 1440) return;
    try {
      let task;
      if (localMode) {
        const locker = state.lockers[slot - 1];
        if (!locker.items.length) throw new Error(`请先在 ${slot} 号格登记物品，再开始任务锁定。`);
        if (locker.doorOpen !== false) throw new Error(`请先确认 ${slot} 号格门已关闭。`);
        if ((state.tasks || []).some(entry => Number(entry.slot) === slot && entry.status !== 'finished')) throw new Error(`${slot} 号格已有未完成任务。`);
        const now = Date.now();
        task = { id: `local-${now}`, name, slot, item: locker.items[0] || '', created_at: new Date(now).toISOString(), unlock_at: new Date(now + duration * 60000).toISOString(), task_done: false, status: 'active' };
        state.tasks = [...(state.tasks || []), task];
      } else {
        const result = await api('/api/tasks', { slot, name, duration_minutes: duration });
        task = result.task;
        if (result.state) state = normalizeState(result.state);
        if (task && !(state.tasks || []).some(entry => entry.id === task.id)) state.tasks = [...(state.tasks || []), task];
      }
      $('#task-form').reset(); $('#task-duration').value = '25';
      render(); showFeedback('query', '任务锁定已开始', '计时结束后请点“标记任务完成”；任务不会自动开门。');
      await refreshState();
    } catch (error) { showFeedback('error', '无法开始任务锁定', error.message); }
  }
  async function completeTask(task) {
    if (taskRemaining(task) > 0) { showFeedback('error', '等待时间未到', '计时结束后才能标记任务完成。'); return; }
    try {
      if (localMode) {
        task.task_done = true; task.status = 'ready';
      } else {
        const result = await api('/api/tasks/complete', { task_id: task.id });
        if (result.state) state = normalizeState(result.state);
        if (result.task) state.tasks = (state.tasks || []).map(entry => entry.id === result.task.id ? result.task : entry);
      }
      render(); showFeedback('query', '任务完成状态已提交', '如服务端确认任务已就绪，可点击“任务完成，申请开门”。');
      await refreshState();
    } catch (error) { showFeedback('error', '任务完成登记失败', error.message); }
  }
  async function requestTaskOpen(task) {
    if (!taskReady(task)) { showFeedback('error', '暂不能申请开门', '必须等待时间结束并由服务端确认任务已完成。'); return; }
    await runDoorAction(Number(task.slot), '打开');
  }
  async function refreshState() {
    if (localMode) { render(); return; }
    try {
      const response = await fetch('/api/state', { cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.message || data.error || `请求失败（${response.status}）`);
      state = normalizeState(data); state.hardware = data; setConnection(true); render();
    } catch (_) {
      state.lockers.forEach(locker => { locker.doorOpen = null; });
      setConnection(false); render();
    }
  }
  async function queryMemory(event) {
    event.preventDefault();
    const item = $('#memory-item-filter').value.trim(); const slot = $('#memory-slot-filter').value;
    const results = $('#memory-results'); results.replaceChildren();
    try {
      let records;
      if (localMode) records = localMemoryRecords.slice();
      else {
        const query = new URLSearchParams(); if (item) query.set('item', item); if (slot) query.set('slot', slot);
        const response = await fetch(`/api/memory?${query.toString()}`, { cache: 'no-store' });
        const data = await response.json(); if (!response.ok) throw new Error(data.message || data.error || `请求失败（${response.status}）`);
        records = Array.isArray(data.records) ? data.records : [];
      }
      records = records.filter(record => (!item || String(record.item || '').includes(item)) && (!slot || Number(record.slot) === Number(slot)));
      if (!records.length) { const empty = document.createElement('li'); empty.className = 'memory-empty'; empty.textContent = '没有符合条件的存取记录。'; results.append(empty); return; }
      records.forEach(record => {
        const row = document.createElement('li'); row.className = 'memory-row';
        const title = document.createElement('strong'); title.textContent = `${record.operation === 'store' ? '存入' : record.operation === 'take' ? '取出' : record.operation || '操作'} · ${record.item || '未命名物品'} × ${record.quantity ?? 1}`;
        const detail = document.createElement('small'); detail.textContent = `${record.time ? new Date(record.time).toLocaleString('zh-CN') : '时间未知'} · ${record.slot} 号格 · 结果：${record.result || '未知'} · 来源：${record.source || '未标明'}${record.task_id ? ` · 任务 ${record.task_id}` : ''}${record.id ? ` · 记录 ${record.id}` : ''}`;
        row.append(title, detail); results.append(row);
      });
    } catch (error) { const row = document.createElement('li'); row.className = 'memory-empty'; row.textContent = `查询失败：${error.message}`; results.append(row); }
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
        els.mediaStatus.textContent = data.text ? '本地听写完成，正在由盒端离线规则处理' : '没有听清，请重录';
        if (data.text) {
          els.recentCommand.textContent = data.text;
          const result = await api('/api/voice/command', { text: data.text });
          classify(result, data.text); setConnection(true);
        }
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
      if (result.item) $('#nutrition-food').value = result.item;
      showVisionFoodEstimate(result);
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
  const assistantMessages = $('#assistant-messages');
  const assistantInput = $('#assistant-input');
  const assistantForm = $('#assistant-form');
  function addAssistantMessage(text, who) {
    const message = document.createElement('div');
    message.className = `assistant-message ${who === 'user' ? 'assistant-user' : 'assistant-bot'}`;
    message.textContent = text;
    assistantMessages.append(message);
    assistantMessages.scrollTop = assistantMessages.scrollHeight;
    return message;
  }
  async function sendAssistantMessage(text) {
    const question = String(text || '').trim();
    if (!question) return;
    assistantInput.value = '';
    addAssistantMessage(question, 'user');
    const pending = addAssistantMessage('我正在查看柜子里的最新记录…', 'bot');
    const sendButton = $('#assistant-send');
    sendButton.disabled = true;
    try {
      const data = await api('/api/assistant/chat', { message: question });
      pending.textContent = data.reply || '暂时没有收到回答。';
      $('#assistant-api-status').textContent = '已连接';
    } catch (error) {
      pending.textContent = error.message;
      $('#assistant-api-status').textContent = error.status === 409 ? '需配置 API' : '连接异常';
    } finally { sendButton.disabled = false; assistantInput.focus(); }
  }
  assistantForm?.addEventListener('submit', event => { event.preventDefault(); void sendAssistantMessage(assistantInput.value); });
  document.querySelectorAll('[data-assistant-question]').forEach(button => button.addEventListener('click', () => void sendAssistantMessage(button.dataset.assistantQuestion)));
  async function loadAssistantConfig() {
    try {
      const response = await fetch('/api/pineacam/config', { cache: 'no-store' });
      if (!response.ok) throw new Error('读取失败');
      const config = await response.json();
      $('#assistant-api-url').value = config.base_url || '';
      $('#assistant-api-model').value = config.model || '';
      $('#assistant-api-status').textContent = config.enabled ? '已连接' : '需配置 API';
      $('#assistant-config-status').textContent = config.enabled ? `已启用 · ${config.model}` : '尚未启用';
    } catch (_) { $('#assistant-api-status').textContent = '服务未连接'; }
  }
  $('#assistant-config-form')?.addEventListener('submit', async event => {
    event.preventDefault();
    const status = $('#assistant-config-status');
    const submit = event.currentTarget.querySelector('[type="submit"]');
    submit.disabled = true; status.textContent = '正在保存…';
    try {
      const data = await api('/api/pineacam/config', { enabled: true, base_url: $('#assistant-api-url').value.trim(), model: $('#assistant-api-model').value.trim(), api_key: $('#assistant-api-key').value });
      $('#assistant-api-key').value = '';
      status.textContent = `已启用 · ${data.model}`;
      $('#assistant-api-status').textContent = '已连接';
    } catch (error) { status.textContent = error.message; }
    finally { submit.disabled = false; }
  });
  $('#assistant-api-disable')?.addEventListener('click', async () => {
    try { await api('/api/pineacam/config', { enabled: false }); $('#assistant-api-status').textContent = '需配置 API'; $('#assistant-config-status').textContent = 'AI 已停用'; }
    catch (error) { $('#assistant-config-status').textContent = error.message; }
  });
  void loadAssistantConfig();

  $('#habit-wake-name').value = habitData.wakeName;
  const habitStorageBadge = document.querySelector('#habit-storage-badge');
  if (habitStorageBadge && localMode) habitStorageBadge.textContent = '本机浏览器预览，不同步到盒端';
  $('#habit-wake-name').addEventListener('input', event => { habitData.wakeName = event.currentTarget.value.trim(); saveHabitData(); });
  $('#habit-listen-button').addEventListener('click', toggleHabitListening);
  $('#habit-form').addEventListener('submit', saveHabitRoutine);
  $('#habit-example').addEventListener('click', () => { $('#habit-routine-name').value = '出门'; $('#habit-triggers').value = '我要出门，出门，准备出门'; $('#habit-items').value = '钥匙，钱包'; $('#habit-routine-name').focus(); });
  $('#home-outing-button').addEventListener('click', async () => {
    const button = $('#home-outing-button'); button.disabled = true;
    try {
      const matched = await handleHabitUtterance('我要出门');
      if (!matched) {
        $('#settings').open = true;
        document.querySelector('.mobile-nav a[href="#settings"]')?.click();
        showFeedback('query', '先设置出门清单', '添加常带物品和触发说法，保存后就能从首页使用出门模式。');
        $('#habit-form').scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    } catch (error) { showFeedback('error', '出门清单读取失败', error.message); }
    finally { button.disabled = false; }
  });
  $('#habit-cancel-edit').addEventListener('click', cancelHabitEdit);
  $('#habit-reminder').addEventListener('click', event => { if (event.target === event.currentTarget) event.currentTarget.close(); });
  $('#face-capture-enabled').addEventListener('change', setFaceCaptureEnabled);
  $('#task-form').addEventListener('submit', createTask);
  $('#memory-form').addEventListener('submit', queryMemory);
  refreshFaceRecords();
  setInterval(refreshFaceRecords, 10000);
  renderHabitRoutines();
  window.addEventListener('online', () => { void syncHabitOutbox(); });
  void initializeHabitSync();
  els.vision.addEventListener('click', identifyVision);
  els.form.addEventListener('submit', async event => {
    event.preventDefault(); const command = els.input.value.trim(); if (!command) return;
    els.recentCommand.textContent = command; els.recentDictation.textContent = '文字输入';
    els.execute.disabled = true; els.execute.innerHTML = '<span>处理中…</span>';
    try {
      if (localMode) { const result = localCommand(command); classify(result, command); setConnection(true); }
      else if (await handleHabitUtterance(command)) { els.recentCommand.textContent = command; setConnection(true); }
      else { const data = await api('/api/command', { text: command }); classify(data, command); setConnection(true); }
    } catch (err) {
      if (err.payload?.state) { state = normalizeState(err.payload.state); state.hardware = err.payload.state; setConnection(true); }
      else { setConnection(false); }
      const commandSlot = command.match(/([1-4一二三四])\s*号/u)?.[1];
      const doorSlot = Number(({ 一: 1, 二: 2, 三: 3, 四: 4 }[commandSlot] || commandSlot || 0));
      if (doorSlot && /(?:门|柜门)/u.test(command)) {
        if (!err.payload?.state) state.lockers[doorSlot - 1].doorOpen = null;
        render();
      }
      showFeedback('error', '命令未能完成', `${err.message}。检查本机服务或串口/门磁状态。`); addLog(`失败：${command}`, 'query');
    } finally { els.execute.disabled = false; els.execute.innerHTML = '<span>执行</span><span aria-hidden="true">→</span>'; }
  });
  async function confirmInventory(lockerId, action) {
    const locker = state.lockers[lockerId - 1];
    const itemText = prompt(action === 'remove' ? `确认取出 ${lockerId} 号格中的哪件物品？请准确输入现有名称。` : `确认存入 ${lockerId} 号格的物品名称？`);
    if (itemText === null || !itemText.trim()) return;
    const item = itemText.trim();
    const quantityText = prompt('本次数量（正整数）', '1');
    if (quantityText === null) return;
    const quantity = Number(quantityText);
    if (!Number.isInteger(quantity) || quantity < 1) { showFeedback('error', '数量无效', '数量必须是大于 0 的整数。'); return; }
    let expiry_date = '';
    if (action === 'add') {
      const enteredExpiry = prompt('本批次有效期（YYYY-MM-DD；没有或不清楚可留空）', '');
      if (enteredExpiry === null) return;
      if (enteredExpiry && !/^\d{4}-\d{2}-\d{2}$/u.test(enteredExpiry)) { showFeedback('error', '日期格式无效', '请按 YYYY-MM-DD 输入有效期。'); return; }
      expiry_date = enteredExpiry;
    }
    try {
      let data = null; let reminderError = '';
      if (!localMode) {
        data = await api('/api/inventory/confirm', { operation: action === 'add' ? 'store' : 'take', slot: lockerId, item, quantity });
        if (data.state) state = normalizeState(data.state);
        else if (data.inventory) state = normalizeState({ ...state, slots: data.inventory });
        if (action === 'add' && expiry_date) {
          const current = state.lockers[lockerId - 1] || locker;
          try {
            const reminderResult = await api('/api/inventory/reminders', { slot: lockerId, low_stock_threshold: current.low_stock_threshold || 0, expiry_alert_days: current.expiry_alert_days ?? 7, expiry_date });
            if (reminderResult.state) state = normalizeState(reminderResult.state);
          } catch (error) { reminderError = error.message; }
        }
      } else {
        const matchIndex = locker.items.findIndex(value => String(value).split(/\s*[×x]\s*/u)[0].trim() === item);
        if (action === 'remove' && matchIndex < 0) throw new Error(`“${item}”不在 ${lockerId} 号格；库存未更改。请核对物品名称。`);
        if (action === 'add') {
          const existing = locker.items.findIndex(value => String(value).split(/\s*[×x]\s*/u)[0].trim() === item);
          if (existing >= 0) locker.items[existing] = `${item} × ${quantity + Number((String(locker.items[existing]).match(/[×x]\s*(\d+)/u) || [])[1] || 1)}`;
          else locker.items.push(quantity > 1 ? `${item} × ${quantity}` : item);
          if (expiry_date) locker.expiry_date = expiry_date;
        } else {
          const current = Number((String(locker.items[matchIndex]).match(/[×x]\s*(\d+)/u) || [])[1] || 1);
          if (quantity > current) throw new Error(`“${item}”当前数量为 ${current}，不能取出 ${quantity} 件。`);
          if (quantity === current) locker.items.splice(matchIndex, 1);
          else locker.items[matchIndex] = `${item} × ${current - quantity}`;
        }
        locker.quantity = locker.items.reduce((sum, value) => sum + Number((String(value).match(/[×x]\s*(\d+)/u) || [])[1] || 1), 0);
        const event = { id: `local-${Date.now()}`, operation: action === 'add' ? 'store' : 'take', slot: lockerId, item, quantity, time: new Date().toISOString(), result: 'success', source: '用户确认（本地模拟）' };
        localMemoryRecords.unshift(event); try { localStorage.setItem(LOCAL_MEMORY_KEY, JSON.stringify(localMemoryRecords)); } catch (_) {}
      }
      render(); showFeedback('inventory', action === 'add' ? '已确认存入' : '已确认取出', `${item} × ${quantity} · ${lockerId} 号格库存已更新。${reminderError ? `有效期提醒未保存：${reminderError}` : ''}`); addLog(`${action === 'add' ? '确认存入' : '确认取出'}：${item} × ${quantity}（${lockerId} 号格）`, 'inventory');
      if (action === 'remove' && data?.face_record) refreshFaceRecords();
      await refreshState();
    } catch (err) { showFeedback('error', '库存确认失败', err.message); }
  }
  function localCommand(command) {
    const text = command.toLowerCase();
    const slots = [...command.matchAll(/([1-4一二三四])\s*号/gu)].map(match => ({ 一:1, 二:2, 三:3, 四:4 }[match[1]] || Number(match[1]))).filter(Number.isInteger);
    const uniqueSlots = [...new Set(slots)]; const id = uniqueSlots[0] || null;
    const mentionsAction = /打开|开门|开启|解锁|关闭|关门|关上|关好/u.test(text);
    const negative = /不要|先不要|别|先别|不想|不希望|并不想|不需要|不打算|不许|不得|禁止|如果|假如|假设/u.test(text);
    const asksQuestion = /吗|是否|开着|关着|开没开|状态|看看|查一下|可以吗|能不能/u.test(text) || /[？?]$/u.test(text);
    if (mentionsAction && uniqueSlots.length > 1) return { intent: 'clarify', message: '这句话提到了多个柜门，请只指定一个柜门后再操作；本次没有触发门动作。' };
    if (mentionsAction && negative) return { intent: 'clarify', message: '这句话包含否定或假设条件，请明确说明是否现在执行门动作；本次没有触发门动作。' };
    if (asksQuestion && mentionsAction) return { intent: 'clarify', message: '这是在询问还是要求执行开关门？请说明清楚；本次没有触发门动作。' };
    if (/打开|开门|开启|解锁/u.test(text) && id) {
      const activeTask = (state.tasks || []).slice().reverse().find(task => Number(task.slot) === id && task.status !== 'finished');
      if (activeTask && !taskReady(activeTask)) return { intent: 'blocked', lockerId: id, message: `“${activeTask.name || '专注任务'}”尚未等待结束并标记完成；本地模拟没有执行开门。` };
      state.lockers[id - 1].doorOpen = true; state.actionCount++; return { intent: 'open', lockerId: id, message: `本地模拟：已打开 ${id} 号格。` };
    }
    if (/(?:在哪|哪里|放在|有什么|库存|物品)/u.test(text)) {
      const item = state.lockers.flatMap(l => l.items.map(x => ({ x, id: l.id }))).find(v => command.includes(v.x));
      return { intent: 'query', message: item ? `${item.x} 在 ${item.id} 号格。` : id ? `${id} 号格内有：${state.lockers[id - 1].items.join('、') || '暂无物品'}。` : `当前有物品的格子：${state.lockers.filter(l => l.items.length).map(l => `${l.id} 号格（${l.items.join('、')}）`).join('；') || '暂无物品'}。` };
    }
    if (id) { const door = state.lockers[id - 1].doorOpen; return { intent: 'query', lockerId: id, message: `${id} 号格的门目前${door === null ? '状态未知' : door ? '打开' : '关闭'}。` }; }
    return { intent: 'query', message: '本地调试模式已收到命令。请使用“打开1号门”或“1号门开着吗？”测试交互。' };
  }
  document.querySelectorAll('[data-command]').forEach(button => button.addEventListener('click', () => { els.input.value = button.dataset.command; els.input.focus(); }));
  $('#clear-log').addEventListener('click', () => els.log.replaceChildren());
  $('#nutrition-form').addEventListener('submit', estimateNutrition);
  $('#lookup-food-barcode').addEventListener('click', lookupFoodBarcode);
  $('#scan-food-barcode').addEventListener('click', startBarcodeScanner);
  $('#stop-barcode-scanner').addEventListener('click', stopBarcodeScanner);
  $('#food-barcode').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); lookupFoodBarcode(); } });
  document.querySelectorAll('.wire-door').forEach(button => button.addEventListener('click', () => {
    const slot = Number(button.dataset.slot);
    const door = state.lockers[slot - 1]?.doorOpen;
    runDoorAction(slot, door === true ? '关闭' : '打开');
  }));
  const mobileNavLinks = [...document.querySelectorAll('.mobile-nav a')];
  function setMobileNavActive(hash) {
    const selected = mobileNavLinks.find(link => link.getAttribute('href') === hash) || mobileNavLinks[0];
    const tabNames = { '#overview': 'home', '#lockers': 'cabinet', '#records': 'records', '#captures': 'captures', '#settings': 'profile' };
    const selectedHash = selected.getAttribute('href');
    document.body.dataset.mobileTab = tabNames[selectedHash] || 'home';
    const assistantPanel = $('#assistant-panel');
    if (assistantPanel) {
      const isHome = selectedHash === '#overview';
      assistantPanel.hidden = !isHome;
      assistantPanel.setAttribute('aria-hidden', String(!isHome));
    }
    mobileNavLinks.forEach(link => {
      const active = link === selected;
      link.classList.toggle('is-active', active);
      if (active) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
    });
  }
  mobileNavLinks.forEach(link => link.addEventListener('click', () => { setMobileNavActive(link.getAttribute('href')); window.scrollTo({ top: 0, behavior: 'smooth' }); }));
  window.addEventListener('hashchange', () => setMobileNavActive(location.hash));
  setMobileNavActive(location.hash || '#overview');
  if (window.matchMedia('(max-width: 760px)').matches) requestAnimationFrame(() => requestAnimationFrame(() => window.scrollTo(0, 0)));
  loadNutritionCatalog();
  setConnection(false);
  render();
  if (!localMode) { refreshState(); setInterval(refreshState, 5000); } else { setInterval(render, 1000); }
})();
