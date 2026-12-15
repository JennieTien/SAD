// 共用 UI 工具：跳脫、時間格式、倒數計時、Toast、Modal、確認視窗。

export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const pad = (n) => String(n).padStart(2, '0');

export function fmtClock(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

export function fmtMinutes(sec) {
  sec = Math.max(0, Math.floor(sec));
  const m = Math.floor(sec / 60);
  return m >= 60 ? `${Math.floor(m / 60)} 小時 ${m % 60} 分` : `${m} 分`;
}

const TZ = 'Asia/Taipei';
export function fmtDateTime(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('zh-TW', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false });
}
export function fmtTime(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleTimeString('zh-TW', { timeZone: TZ, hour: '2-digit', minute: '2-digit', hour12: false });
}
export function fmtDate(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleDateString('zh-TW', { timeZone: TZ, year: 'numeric', month: 'long', day: 'numeric' });
}
export function todayLong() {
  return new Date().toLocaleDateString('zh-TW', { timeZone: TZ, year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' });
}

export const STATUS = {
  available: { label: '空位', cls: 'available', desc: '可以入座' },
  occupied: { label: '使用中', cls: 'occupied', desc: '有同學正在使用' },
  away: { label: '暫離中', cls: 'away', desc: '使用者暫時離開，未超過暫離時間' },
  reportable: { label: '可檢舉', cls: 'reportable', desc: '暫離已超時，同學可以檢舉' },
};

// 畫面上的座位狀態：後端只有 away，暫離超時（is_overdue）時顯示為「可檢舉」
export function seatStatus(s) {
  if (!s || !s.status) return 'available';
  return s.status === 'away' && s.is_overdue ? 'reportable' : s.status;
}

export function statusBadge(status, extra = '') {
  const s = STATUS[status] || { label: status, cls: '' };
  return `<span class="badge st-${s.cls}">${esc(s.label)}${extra}</span>`;
}

export const ACTION_LABELS = {
  sit: '入座', away: '暫離', return: '返回座位', leave: '主動離座', switch: '換座（釋出原座位）',
  auto_release: '系統自動釋出（舊制）', admin_release: '館員釋出座位', away_overdue: '暫離超時（可檢舉）',
  reported: '被檢舉，等待館員處理', flagged: '被檢舉達門檻（舊制）', report_filed: '提出檢舉',
  admin_revoke_report: '檢舉不成立，已撤銷', admin_confirm_report: '館員確認檢舉',
  admin_demo_fast_forward: '示範工具：時間快轉',
  admin_start_processing: '管理員開始處理檢舉', admin_staff_login: '管理員端登入',
};
export const ACTION_TONE = {
  sit: 'good', return: 'good', away: 'warn', away_overdue: 'warn', reported: 'serious', flagged: 'serious', leave: 'neutral',
  switch: 'neutral', auto_release: 'critical', admin_release: 'serious', report_filed: 'info',
  admin_revoke_report: 'info', admin_confirm_report: 'info', admin_demo_fast_forward: 'neutral',
  admin_start_processing: 'info', admin_staff_login: 'neutral',
};

export const REPORT_STATUS = {
  pending: { label: '待館員處理', tone: 'serious' },
  escalated: { label: '待館員處理', tone: 'serious' },
  cleared: { label: '使用者已回座・解除', tone: 'good' },
  upheld: { label: '已處理・座位已釋出', tone: 'critical' },
  revoked: { label: '已處理・檢舉不成立', tone: 'neutral' },
  closed: { label: '使用者已離座・結束', tone: 'neutral' },
};
export function reportBadge(status) {
  const s = REPORT_STATUS[status] || { label: status, tone: 'neutral' };
  return `<span class="pill tone-${s.tone}">${esc(s.label)}</span>`;
}

export const END_REASON = {
  leave: '主動離座', switch: '換座', auto_release: '系統自動釋出（舊制）', admin_release: '館員釋出',
};

// ---------------------------------------------------------------- 倒數計時
// 剩餘秒數由後端計算；前端只負責在兩次同步之間每秒遞減顯示。
export function countdown(seconds, { refresh = false, cls = '' } = {}) {
  const end = Date.now() + Math.max(0, seconds) * 1000;
  return `<span class="countdown ${cls}" data-cd-end="${end}"${refresh ? ' data-cd-refresh="1"' : ''}>${fmtClock(seconds)}</span>`;
}
export function elapsed(seconds, { cls = '' } = {}) {
  const start = Date.now() - Math.max(0, seconds) * 1000;
  return `<span class="countdown ${cls}" data-cd-start="${start}">${fmtClock(seconds)}</span>`;
}

let tickerStarted = false;
export function startTicker() {
  if (tickerStarted) return;
  tickerStarted = true;
  setInterval(() => {
    const now = Date.now();
    let zero = false;
    document.querySelectorAll('[data-cd-end]').forEach((el) => {
      const left = (Number(el.dataset.cdEnd) - now) / 1000;
      el.textContent = fmtClock(Math.ceil(left));
      if (left <= 0) {
        el.classList.add('done');
        if (el.dataset.cdRefresh === '1') { el.dataset.cdRefresh = 'fired'; zero = true; }
      }
    });
    document.querySelectorAll('[data-cd-start]').forEach((el) => {
      el.textContent = fmtClock((now - Number(el.dataset.cdStart)) / 1000);
    });
    // 倒數歸零時向後端重新同步（真正的狀態轉換由後端決定）
    if (zero) setTimeout(() => window.dispatchEvent(new CustomEvent('app:refresh')), 1200);
  }, 1000);
}

// ---------------------------------------------------------------- Toast
export function toast(message, type = 'info', ms = 3800) {
  const box = document.getElementById('toasts');
  const el = document.createElement('div');
  el.className = `toast toast-${type}`;
  el.innerHTML = `<span class="toast-icon" aria-hidden="true">${{ success: '✓', error: '!', warn: '!', info: 'i' }[type] || 'i'}</span><span>${esc(message)}</span>`;
  box.appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  setTimeout(() => { el.classList.remove('show'); setTimeout(() => el.remove(), 300); }, ms);
}

export function errorToast(e) {
  toast(e?.message || '發生錯誤', 'error', 5000);
}

// ---------------------------------------------------------------- Modal
let modalStack = [];
const FOCUSABLE = 'a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])';

export function openModal({ title, body = '', footer = '', wide = false, onClose } = {}) {
  const wrap = document.createElement('div');
  wrap.className = 'modal-backdrop';
  wrap.innerHTML = `
    <div class="modal ${wide ? 'modal-wide' : ''}" role="dialog" aria-modal="true" aria-labelledby="modal-title-${modalStack.length}">
      <div class="modal-head">
        <h2 id="modal-title-${modalStack.length}" class="modal-title">${esc(title)}</h2>
        <button type="button" class="icon-btn" data-close aria-label="關閉">✕</button>
      </div>
      <div class="modal-body">${body}</div>
      <div class="modal-foot">${footer}</div>
    </div>`;
  document.body.appendChild(wrap);
  document.body.classList.add('modal-open');
  const prevFocus = document.activeElement;
  const api = {
    el: wrap,
    body: wrap.querySelector('.modal-body'),
    foot: wrap.querySelector('.modal-foot'),
    setTitle(t) { wrap.querySelector('.modal-title').textContent = t; },
    setBody(html) { api.body.innerHTML = html; },
    setFooter(html) { api.foot.innerHTML = html; },
    close() {
      if (!wrap.isConnected) return;
      wrap.remove();
      modalStack = modalStack.filter((m) => m !== api);
      if (!modalStack.length) document.body.classList.remove('modal-open');
      document.removeEventListener('keydown', onKey);
      prevFocus?.focus?.();
      onClose?.();
    },
  };
  const onKey = (e) => {
    if (modalStack[modalStack.length - 1] !== api) return;
    if (e.key === 'Escape') api.close();
    // 焦點鎖定：Tab／Shift+Tab 只在視窗內循環，鍵盤使用者不會跑到背景頁面
    if (e.key === 'Tab') {
      const items = [...wrap.querySelectorAll(FOCUSABLE)].filter((x) => !x.disabled && x.offsetParent !== null);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (e.shiftKey && (document.activeElement === first || !wrap.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (document.activeElement === last || !wrap.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
    }
  };
  document.addEventListener('keydown', onKey);
  wrap.addEventListener('click', (e) => {
    if (e.target === wrap || e.target.closest('[data-close]')) api.close();
  });
  modalStack.push(api);
  requestAnimationFrame(() => {
    wrap.classList.add('show');
    (wrap.querySelector('[data-autofocus]') || wrap.querySelector('.modal-foot .btn-primary, .modal-foot .btn-danger') || wrap.querySelector('[data-close]'))?.focus();
  });
  return api;
}

export function closeAllModals() { [...modalStack].forEach((m) => m.close()); }

export function confirmDialog({ title = '請確認', message = '', confirmLabel = '確認', cancelLabel = '取消', danger = false, extraHtml = '' } = {}) {
  return new Promise((resolve) => {
    let decided = false;
    const m = openModal({
      title,
      body: `<p class="confirm-msg">${esc(message)}</p>${extraHtml}`,
      footer: `<button type="button" class="btn btn-ghost" data-close>${esc(cancelLabel)}</button>
               <button type="button" class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-ok>${esc(confirmLabel)}</button>`,
      onClose: () => { if (!decided) resolve(null); },
    });
    m.foot.querySelector('[data-ok]').addEventListener('click', () => {
      decided = true;
      const values = {};
      m.body.querySelectorAll('[name]').forEach((el) => { values[el.name] = el.type === 'checkbox' ? el.checked : el.value; });
      m.close();
      resolve(values);
    });
  });
}

// 按鈕執行中狀態，避免重複送出
export async function withBusy(btn, fn) {
  if (!btn) return fn();
  if (btn.dataset.busy) return;
  btn.dataset.busy = '1';
  btn.disabled = true;
  btn.classList.add('is-busy');
  try { return await fn(); } finally {
    delete btn.dataset.busy;
    btn.disabled = false;
    btn.classList.remove('is-busy');
  }
}

export function emptyState(text, icon = '○') {
  return `<div class="empty"><div class="empty-icon" aria-hidden="true">${icon}</div><p>${esc(text)}</p></div>`;
}

// ---------------------------------------------------------------- 淺色／深色模式
// 使用者選擇存在 localStorage('theme')：'light' | 'dark'；沒有選擇時跟隨系統設定。
// index.html 的 <head> 有一段同樣邏輯的內嵌程式，在 CSS 套用前就設定好，避免閃爍。
const THEME_KEY = 'theme';
export function savedTheme() {
  try { const v = localStorage.getItem(THEME_KEY); return v === 'light' || v === 'dark' ? v : null; } catch { return null; }
}
export function effectiveTheme() {
  return savedTheme() || (window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
}
export function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem(THEME_KEY, theme); } catch { /* 無痕模式：只在本次有效 */ }
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#1a2028' : '#1d4f7c');
}
export function toggleTheme() {
  const next = effectiveTheme() === 'dark' ? 'light' : 'dark';
  setTheme(next);
  return next;
}

export function avatar(name, size = '') {
  const ch = (name || '?').replace(/^測試學生\s*/, '').trim().slice(-1) || '?';
  return `<span class="avatar ${size}" aria-hidden="true">${esc(ch)}</span>`;
}

// 人流量（使用中人數 ÷ 座位數）分級：< 40% 人少、< 75% 適中、其餘擁擠
export function crowdLevel(rate) {
  const pct = Math.round((rate || 0) * 100);
  if (pct < 40) return { pct, label: '人少', tone: 'good' };
  if (pct < 75) return { pct, label: '適中', tone: 'warn' };
  return { pct, label: '擁擠', tone: 'critical' };
}

export function crowdMeter(rate, { label = '目前人流量' } = {}) {
  const c = crowdLevel(rate);
  return `<div class="crowd" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${c.pct}" aria-label="${label} ${c.pct}%，${c.label}">
      <div class="crowd-head"><span class="crowd-label">${label}</span>
        <span class="crowd-pct num">${c.pct}%</span><span class="pill tone-${c.tone}">${c.label}</span></div>
      <div class="crowd-track"><span class="crowd-fill" style="width:${c.pct}%"></span></div>
    </div>`;
}
