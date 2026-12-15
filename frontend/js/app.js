// SPA 進入點：路由、導覽列、登入狀態、即時更新（SSE）。
import { get, post } from './api.js';
import { esc, avatar, startTicker, closeAllModals, toast, effectiveTheme, toggleTheme } from './ui.js';
import * as loginView from './views/login.js';
import * as dashboardView from './views/dashboard.js';
import * as libraryView from './views/library.js';
import * as qrView from './views/qr.js';
import * as scanView from './views/scan.js';
import * as profileView from './views/profile.js';
import * as adminView from './views/admin.js';
import * as groupsView from './views/groups.js';
import * as groupDetailView from './views/group-detail.js';

export const state = { me: null, current: null, events: null, lastLibraryId: null };

const routes = [
  { re: /^#\/login$/, view: loginView, public: true },
  { re: /^#\/(?:dashboard)?$/, view: dashboardView },
  { re: /^#\/libraries\/(\d+)$/, view: libraryView },
  { re: /^#\/libraries$/, view: libraryView },
  { re: /^#\/seat\/qr\/([\w-]+)$/, view: qrView },
  { re: /^#\/scan(?:\/(\d+))?$/, view: scanView },
  { re: /^#\/groups\/(\d+)$/, view: groupDetailView },
  { re: /^#\/groups(?:\/(rooms|lobby|mine|bookings))?$/, view: groupsView },
  { re: /^#\/profile(?:\/(\w+))?$/, view: profileView },
  { re: /^#\/admin(?:\/(\w+))?$/, view: adminView, admin: true },
];

export function navigate(hash) {
  if (location.hash === hash) render();
  else location.hash = hash;
}

export async function reloadMe() {
  try {
    state.me = await get('/me');
  } catch (e) {
    if (e.status === 401) state.me = null;
    else throw e;
  }
  renderNav();
  return state.me;
}

function currentHash() {
  const h = location.hash || '#/';
  return h === '#' ? '#/' : h;
}

let renderSeq = 0;
let firstRender = true;
async function render() {
  const seq = ++renderSeq;
  const hash = currentHash();
  const route = routes.find((r) => r.re.test(hash.split('?')[0])) || routes[1];
  const params = hash.split('?')[0].match(route.re)?.slice(1) || [];

  if (!route.public && !state.me) {
    await reloadMe().catch(() => null);
    if (!state.me) {
      sessionStorageSafeSet('nextHash', hash);
      location.hash = '#/login';
      return;
    }
  }
  if (route.view === loginView && state.me) { location.hash = '#/'; return; }
  if (route.admin && state.me?.user.role !== 'admin') {
    toast('需要圖書館管理員權限', 'error');
    location.hash = '#/';
    return;
  }

  closeAllModals();
  state.current?.destroy?.();
  state.current = null;
  renderNav();
  connectEvents();
  const el = document.getElementById('app');
  el.innerHTML = '<div class="loading-block"><span class="spinner" aria-hidden="true"></span>載入中…</div>';
  window.scrollTo(0, 0);
  try {
    const instance = await route.view.mount(el, { state, params, navigate, reloadMe });
    if (seq !== renderSeq) { instance?.destroy?.(); return; }
    state.current = instance || null;
    // 換頁後把焦點移到主內容，鍵盤與螢幕報讀器使用者不必從導覽列重新開始
    if (!firstRender && !document.querySelector('.modal-backdrop')) {
      (el.querySelector('[data-autofocus]') || el).focus({ preventScroll: true });
    }
  } catch (e) {
    if (e.status === 401) return;
    el.innerHTML = `<div class="card error-card"><h2>載入失敗</h2><p>${esc(e.message)}</p>
      <button class="btn btn-primary" onclick="location.reload()">重新整理</button></div>`;
  } finally {
    firstRender = false;
  }
}

document.getElementById('skipLink')?.addEventListener('click', () => {
  const main = document.getElementById('app');
  main.focus();
  main.scrollIntoView();
});

function sessionStorageSafeSet(k, v) { try { sessionStorage.setItem(k, v); } catch { /* 無痕模式 */ } }
export function takeNextHash() {
  try { const v = sessionStorage.getItem('nextHash'); sessionStorage.removeItem('nextHash'); return v; } catch { return null; }
}

// ---------------------------------------------------------------- 導覽列
function renderNav() {
  const nav = document.getElementById('nav');
  const me = state.me;
  const hash = currentHash();
  if (!me) {
    nav.innerHTML = `<div class="nav-inner"><a class="brand" href="#/login" aria-label="政大圖書館座位共享系統">${logo()}<span class="brand-name">政大圖書館座位共享系統</span></a>
      <div class="nav-right">${themeButton()}</div></div>`;
    bindThemeButton(nav);
    return;
  }
  const u = me.user;
  const isAdmin = u.role === 'admin';
  const libHref = `#/libraries${state.lastLibraryId ? '/' + state.lastLibraryId : ''}`;
  const active = (re) => (re.test(hash) ? ' active' : '');
  nav.innerHTML = `
    <div class="nav-inner">
      <a class="brand" href="#/" aria-label="政大圖書館座位共享系統首頁">${logo()}<span class="brand-name">政大圖書館座位共享系統</span></a>
      <nav class="nav-links" aria-label="主要導覽">
        <a class="nav-link${active(/^#\/(dashboard)?$/)}" href="#/">首頁</a>
        <a class="nav-link${active(/^#\/libraries/)}" href="${libHref}">圖書館座位</a>
        <a class="nav-link${active(/^#\/groups/)}" href="#/groups">討論室揪團</a>
        ${isAdmin ? `<a class="nav-link${active(/^#\/admin/)}" href="#/admin">館員後台</a>`
    : `<a class="nav-link${active(/^#\/(scan|seat\/qr)/)}" href="#/scan">掃描入座</a>`}
      </nav>
      <div class="nav-right">
        ${themeButton()}
        <a class="icon-btn bell" href="#/profile/notifications" aria-label="通知，${me.unread_notifications} 則未讀">
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="currentColor" d="M12 22a2.5 2.5 0 0 0 2.45-2h-4.9A2.5 2.5 0 0 0 12 22Zm7-6V11a7 7 0 0 0-5.5-6.84V3a1.5 1.5 0 0 0-3 0v1.16A7 7 0 0 0 5 11v5l-2 2v1h18v-1Z"/></svg>
          ${me.unread_notifications ? `<span class="dot-count">${me.unread_notifications > 99 ? '99+' : me.unread_notifications}</span>` : ''}
        </a>
        <div class="user-menu">
          <button type="button" class="user-btn" id="userMenuBtn" aria-haspopup="menu" aria-expanded="false" aria-label="${esc(u.name)}的帳號選單">
            ${avatar(u.name)}<span class="user-name">${esc(u.name)}</span><span class="caret" aria-hidden="true">▾</span>
          </button>
          <div class="dropdown" id="userMenu" role="menu" hidden>
            <div class="dropdown-head">${esc(u.name)}<small>${isAdmin ? '圖書館管理員' : '學生'}・${esc(u.student_no_masked)}</small></div>
            <a role="menuitem" href="#/profile">我的個人檔案</a>
            ${isAdmin ? '<a role="menuitem" href="#/admin">館員管理後台</a>' : '<a role="menuitem" href="#/profile/seat">我的座位</a><a role="menuitem" href="#/scan">掃描 QR Code 入座</a>'}
            ${isAdmin ? '' : '<a role="menuitem" href="#/profile/groups">我的揪團</a>'}
            <a role="menuitem" href="#/profile/history">操作紀錄</a>
            <a role="menuitem" href="#/profile/reports">檢舉紀錄</a>
            <a role="menuitem" href="#/profile/notifications">通知${me.unread_notifications ? `（${me.unread_notifications}）` : ''}</a>
            <button type="button" role="menuitem" class="danger" id="logoutBtn">登出</button>
          </div>
        </div>
      </div>
    </div>`;
  bindThemeButton(nav);
  const btn = nav.querySelector('#userMenuBtn');
  const menu = nav.querySelector('#userMenu');
  const items = () => [...menu.querySelectorAll('[role="menuitem"]')];
  const toggle = (open, focusFirst = false) => {
    menu.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
    if (open && focusFirst) items()[0]?.focus();
  };
  btn.addEventListener('click', (e) => { e.stopPropagation(); toggle(menu.hidden, e.detail === 0); });
  // 鍵盤操作：↓ 開啟並移到第一項、↑↓ 在選項間移動、Esc 關閉並回到按鈕
  btn.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); toggle(true, true); }
  });
  menu.addEventListener('keydown', (e) => {
    const list = items();
    const i = list.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); list[(i + 1) % list.length].focus(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); list[(i - 1 + list.length) % list.length].focus(); }
    if (e.key === 'Home') { e.preventDefault(); list[0].focus(); }
    if (e.key === 'End') { e.preventDefault(); list[list.length - 1].focus(); }
    if (e.key === 'Escape') { toggle(false); btn.focus(); }
    if (e.key === 'Tab') toggle(false);
  });
  menu.addEventListener('click', (e) => { if (e.target.closest('a')) toggle(false); });
  nav.querySelector('#logoutBtn').addEventListener('click', logout);
}

function themeButton() {
  const dark = effectiveTheme() === 'dark';
  const icon = dark
    ? '<path fill="currentColor" d="M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10Zm0-5 1.5 3h-3L12 2Zm0 20-1.5-3h3L12 22ZM2 12l3-1.5v3L2 12Zm20 0-3 1.5v-3l3 1.5ZM4.9 4.9l3.2 1-2.1 2.1-1.1-3.1Zm14.2 14.2-3.2-1 2.1-2.1 1.1 3.1Zm0-14.2-1 3.2L16 6l3.1-1.1ZM4.9 19.1l1-3.2L8 18l-3.1 1.1Z"/>'
    : '<path fill="currentColor" d="M20.7 14.6A8.5 8.5 0 0 1 9.4 3.3 8.5 8.5 0 1 0 20.7 14.6Z"/>';
  const label = dark ? '切換為淺色模式' : '切換為深色模式';
  return `<button type="button" class="icon-btn" id="themeBtn" aria-label="${label}" title="${label}">
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">${icon}</svg></button>`;
}
function bindThemeButton(nav) {
  nav.querySelector('#themeBtn')?.addEventListener('click', () => {
    const next = toggleTheme();
    renderNav();
    document.getElementById('themeBtn')?.focus();
    toast(next === 'dark' ? '已切換為深色模式' : '已切換為淺色模式', 'info', 1800);
  });
}

document.addEventListener('click', (e) => {
  const menu = document.getElementById('userMenu');
  if (menu && !menu.hidden && !e.target.closest('.user-menu')) {
    menu.hidden = true;
    document.getElementById('userMenuBtn')?.setAttribute('aria-expanded', 'false');
  }
});

function logo() {
  return `<svg class="logo" viewBox="0 0 32 32" width="32" height="32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="currentColor"/><path d="M8 21h16v3H8zM10 12h12v8H10z" fill="#fff"/><circle cx="16" cy="8" r="2.4" fill="#f2c14e"/></svg>`;
}

async function logout() {
  try { await post('/auth/logout'); } catch { /* 已過期也視為登出 */ }
  state.me = null;
  disconnectEvents();
  toast('已登出', 'info');
  location.hash = '#/login';
}

// ---------------------------------------------------------------- 即時更新
let refreshTimer = null;
let refreshDue = 0;
// delay：自己的操作 250ms；SSE 通知另加隨機延遲（見 connectEvents）。
// 已經排定更早的更新時不延後它——那次更新一樣會拿到最新資料。
function scheduleRefresh(delay = 250) {
  const due = Date.now() + delay;
  if (refreshTimer && refreshDue <= due) return;
  clearTimeout(refreshTimer);
  refreshDue = due;
  refreshTimer = setTimeout(async () => {
    refreshTimer = null;
    if (!state.me) return;
    const prevUnread = state.me?.unread_notifications ?? 0;
    const prevRevoked = state.me?.current_seat?.report_revoked?.report_id ?? null;
    const prevResults = new Set((state.me?.report_results || []).map((r) => r.report_id));
    const prevReleased = state.me?.seat_released?.session_id ?? null;
    await reloadMe().catch(() => null);
    const released = state.me?.seat_released;
    const nowRevoked = state.me?.current_seat?.report_revoked?.report_id ?? null;
    const newResult = (state.me?.report_results || []).find((r) => !prevResults.has(r.report_id));
    if (released && released.session_id !== prevReleased) {
      toast(`你在${released.library_name} ${released.seat_no} 號的座位已被館員釋出，違規次數 +1`, 'error', 8000);
    } else if (nowRevoked && nowRevoked !== prevRevoked) {
      toast('檢舉不成立：館員已確認你在座位上，座位保留給你、維持使用中，不記違規', 'success', 6000);
    } else if (newResult) {
      toast(`你的檢舉已處理：${newResult.library_name} ${newResult.seat_no} 號座位`
        + (newResult.result === 'released' ? '已釋出，現在可以入座' : '的使用者已回座，檢舉不成立'), 'success', 6000);
    } else if (state.me && state.me.unread_notifications > prevUnread) {
      toast('你有新的通知', 'warn');
    }
    try { await state.current?.refresh?.(); } catch (e) { /* 單次更新失敗不影響畫面 */ }
  }, delay);
}

function connectEvents() {
  if (state.events || !state.me || !('EventSource' in window)) return;
  // 無頭瀏覽器（自動化截圖測試）不開長連線，改用下方定時同步
  if (/Headless/.test(navigator.userAgent)) return;
  const es = new EventSource('/api/events');
  let first = true;
  // 任何寫入都會通知所有人。若大家都在同一瞬間重抓，伺服器會排隊數秒（中正座位圖上千筆），
  // 因此：① 加 0～1.25 秒隨機延遲把請求錯開；② 頁面在背景時不抓，回到前景時（visibilitychange）再同步一次。
  es.addEventListener('change', () => {
    if (first) { first = false; return; }
    if (document.visibilityState !== 'visible') return;
    scheduleRefresh(250 + Math.random() * 1250);
  });
  es.onerror = () => { /* 瀏覽器會自動重連；另有定時同步作為備援 */ };
  state.events = es;
}
function disconnectEvents() { state.events?.close(); state.events = null; }

window.addEventListener('app:refresh', () => scheduleRefresh());
window.addEventListener('app:unauthorized', () => {
  if (!state.me) return;
  state.me = null;
  disconnectEvents();
  toast('登入已過期，請重新登入', 'warn');
  location.hash = '#/login';
});
// 備援：每 20 秒與後端同步一次（SSE 不可用時仍能更新）
setInterval(() => { if (state.me && document.visibilityState === 'visible') scheduleRefresh(); }, 20000);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') scheduleRefresh(); });

window.addEventListener('hashchange', render);
startTicker();
render();
