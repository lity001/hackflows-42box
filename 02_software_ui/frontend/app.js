(() => {
  'use strict';
  const API_BASE = '';
  const STORAGE_KEY = 'smart-locker-mvp-state-v1';
  const NUTRITION_STORAGE_KEY = 'smart-locker-nutrition-v1';
  const HABIT_STORAGE_KEY = 'smart-locker-habits-v1';
  const initial = { lockers: Array.from({ length: 4 }, (_, i) => ({ id: i + 1, doorOpen: false, items: [] })), actionCount: 0 };
  const $ = (sel) => document.querySelector(sel);
  const els = { form: $('#command-form'), input: $('#command-input'), execute: $('#execute-button'), feedback: $('#feedback'), grid: $('#locker-grid'), template: $('#locker-template'), count: $('#action-count'), log: $('#log-list'), recentDictation: $('#recent-dictation'), recentCommand: $('#recent-command'), connection: $('#connection-label'), mode: $('#mode-pill'), record: $('#record-button'), vision: $('#vision-button'), mediaStatus: $('#media-status'), visionResult: $('#vision-result'), hardwareInfo: $('#hardware-info') };
  let state = loadState();
  let localMode = location.protocol === 'file:';
  let nutritionRecords = loadNutritionRecords();
  let barcodeStream = null;
  let barcodeScanning = false;
  let barcodeFrame = 0;
  let habitData = loadHabitData();
  let habitRecognition = null;
  let habitListening = false;
  let editingRoutineId = null;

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
    return habitData.routines
      .map(routine => ({ routine, score: (routine.triggers || []).map(normalizeHabitText).filter(Boolean).filter(trigger => normalized.includes(trigger)).sort((a, b) => b.length - a.length)[0]?.length || 0 }))
      .filter(entry => entry.score > 0)
      .sort((a, b) => b.score - a.score)[0]?.routine || null;
  }
  function recommendHabitRoutine(routine, sourceText) {
    routine.useCount = Number(routine.useCount || 0) + 1;
    routine.lastUsedAt = new Date().toISOString();
    saveHabitData(); renderHabitRoutines();
    const title = $('#habit-reminder-title');
    const context = $('#habit-reminder-context');
    const items = $('#habit-reminder-items');
    title.textContent = `${routine.name} · 出门清单`;
    context.textContent = sourceText ? `识别到“${sourceText}”，为你列出这次常用物品。` : '按你保存的习惯，提醒你检查这些物品。';
    items.replaceChildren();
    (routine.items || []).forEach(itemName => {
      const row = document.createElement('li'); row.className = 'habit-reminder-item';
      const label = document.createElement('span'); label.textContent = itemName;
      const found = state.lockers.flatMap(locker => locker.items.map(item => ({ item, lockerId: locker.id })))
        .find(entry => normalizeHabitText(entry.item).includes(normalizeHabitText(itemName)) || normalizeHabitText(itemName).includes(normalizeHabitText(entry.item)));
      if (found) {
        const location = document.createElement('small'); location.textContent = `在 ${found.lockerId} 号格`;
        const open = document.createElement('button'); open.type = 'button'; open.className = 'door-control'; open.textContent = `打开 ${found.lockerId} 号格`;
        open.addEventListener('click', () => runDoorAction(found.lockerId, '打开'));
        row.append(label, location, open);
      } else {
        const missing = document.createElement('small'); missing.textContent = '库存中还没有登记位置'; row.append(label, missing);
      }
      items.append(row);
    });
    if (!(routine.items || []).length) {
      const empty = document.createElement('li'); empty.className = 'habit-empty'; empty.textContent = '这个场景还没有物品清单，请在“我的习惯与出行场景”中添加。'; items.append(empty);
    }
    const dialog = $('#habit-reminder');
    if (typeof dialog.showModal === 'function' && !dialog.open) dialog.showModal();
  }
  function handleHabitUtterance(text) {
    const wakeName = normalizeHabitText(habitData.wakeName);
    const normalized = normalizeHabitText(text);
    const wakePhrase = wakeName ? `小${wakeName}` : '';
    const woke = Boolean(wakePhrase && normalized.includes(wakePhrase));
    let routine = findHabitRoutine(text);
    if (!routine && woke) {
      routine = [...habitData.routines].sort((a, b) => Number(b.useCount || 0) - Number(a.useCount || 0))[0] || null;
    }
    if (!routine) return false;
    const cleanSource = String(text).trim();
    recommendHabitRoutine(routine, cleanSource || (woke ? '唤醒词' : text));
    return true;
  }
  function setHabitListening(enabled) {
    habitListening = enabled;
    const button = $('#habit-listen-button');
    button.textContent = enabled ? '停止唤醒监听' : '启动唤醒监听';
    button.classList.toggle('recording', enabled);
    $('#habit-listen-status').textContent = enabled ? '正在本机浏览器监听中文语音' : '未启动监听';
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
      if (handleHabitUtterance(text)) addLog(`场景提醒：${text}`, 'inventory');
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
      const empty = document.createElement('li'); empty.className = 'habit-empty'; empty.textContent = '还没有抓拍记录。格门打开且该格有登记物品时会自动触发。'; list.append(empty); return;
    }
    records.forEach(record => {
      const row = document.createElement('li'); row.className = 'face-record';
      const body = document.createElement('div'); body.className = 'face-record-body';
      const heading = document.createElement('strong'); heading.textContent = `${record.slot} 号格 · ${record.item || '有库存物品'}`;
      const time = document.createElement('small'); time.textContent = `抓拍时间：${new Date(record.created_at).toLocaleString('zh-CN')} · 到期清理：${new Date(record.expires_at).toLocaleDateString('zh-CN')}`;
      const status = document.createElement('small');
      status.textContent = ({ pending: '抓拍处理中…', cancelled: '抓拍已取消', captured: `已保存 ${record.images.length} 张人脸裁剪照片`, no_face: '未检测到人脸，未保存照片', failed: '抓拍失败（检查本机摄像头和 OpenCV）' })[record.status] || record.status;
      body.append(heading, time, status); row.append(body);
      (record.images || []).forEach((url, index) => {
        const image = document.createElement('img'); image.src = url; image.alt = `${record.slot}号格抓拍的人脸裁剪照片 ${index + 1}`; image.loading = 'lazy'; image.className = 'face-record-photo'; row.append(image);
      });
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'text-button'; remove.textContent = '立即删除';
      remove.addEventListener('click', async () => {
        try { const result = await api('/api/face-records/delete', { record_id: record.id }); renderFaceRecords(result.records || []); }
        catch (error) { $('#face-capture-status').textContent = `删除失败：${error.message}`; }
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
    } catch (error) { $('#face-capture-status').textContent = `记录服务不可用：${error.message}`; }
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
      $('#face-capture-status').textContent = `设置失败：${error.message}`;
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
    document.querySelectorAll('.wire-door').forEach(button => {
      const slot = Number(button.dataset.slot);
      const door = state.lockers[slot - 1]?.doorOpen;
      button.classList.toggle('door-open', door === true);
      button.classList.toggle('door-unknown', door === null);
      button.setAttribute('aria-label', `${slot}号格，${door === null ? '门磁未知' : door ? '门已打开' : '门已关闭'}；点击切换`);
      button.querySelector('small').textContent = door === null ? '未知' : door ? '已打开' : '已关闭';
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
    if (d.face_record) refreshFaceRecords();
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
        if (data.text && handleHabitUtterance(data.text)) addLog(`场景提醒：${data.text}`, 'inventory');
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
  $('#habit-wake-name').value = habitData.wakeName;
  $('#habit-wake-name').addEventListener('input', event => { habitData.wakeName = event.currentTarget.value.trim(); saveHabitData(); });
  $('#habit-listen-button').addEventListener('click', toggleHabitListening);
  $('#habit-form').addEventListener('submit', saveHabitRoutine);
  $('#habit-example').addEventListener('click', () => { $('#habit-routine-name').value = '开车去公司'; $('#habit-triggers').value = '开车去公司，我要去公司'; $('#habit-items').value = '车钥匙，公司卡'; $('#habit-routine-name').focus(); });
  $('#habit-cancel-edit').addEventListener('click', cancelHabitEdit);
  $('#habit-reminder').addEventListener('click', event => { if (event.target === event.currentTarget) event.currentTarget.close(); });
  $('#face-capture-enabled').addEventListener('change', setFaceCaptureEnabled);
  refreshFaceRecords();
  setInterval(refreshFaceRecords, 10000);
  renderHabitRoutines();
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
  loadNutritionCatalog();
  if (location.protocol === 'file:') setConnection(true); else { setConnection(true); }
  if (!localMode) fetch('/api/state').then(r => r.json()).then(data => { state = normalizeState(data); state.hardware = data; render(); }).catch(() => {});
  render();
})();

