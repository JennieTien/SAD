// SPA 進入點：路由、導覽列、登入狀態、即時更新（SSE）。
import { get, post } from './api.js';
import { esc, avatar, startTicker, closeAllModals, toast } from './ui.js';
import * as loginView from './views/login.js';
import * as dashboardView from './views/dashboard.js';
import * as libraryView from './views/library.js';
import * as qrView from './views/qr.js';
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
  } catch (e) {
    if (e.status === 401) return;
    el.innerHTML = `<div class="card error-card"><h2>載入失敗</h2><p>${esc(e.message)}</p>
      <button class="btn btn-primary" onclick="location.reload()">重新整理</button></div>`;
  }
}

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
    nav.innerHTML = `<div class="nav-inner"><a class="brand" href="#/login">${logo()}<span class="brand-name">政大圖書館座位共享系統</span></a></div>`;
    return;
  }
  const u = me.user;
  const isAdmin = u.role === 'admin';
  const libHref = `#/libraries${state.lastLibraryId ? '/' + state.lastLibraryId : ''}`;
  const active = (re) => (re.test(hash) ? ' active' : '');
  nav.innerHTML = `
    <div class="nav-inner">
      <a class="brand" href="#/">${logo()}<span class="brand-name">政大圖書館座位共享系統</span></a>
      <nav class="nav-links" aria-label="主要導覽">
        <a class="nav-link${active(/^#\/(dashboard)?$/)}" href="#/">首頁</a>
        <a class="nav-link${active(/^#\/libraries/)}" href="${libHref}">圖書館座位</a>
        <a class="nav-link${active(/^#\/groups/)}" href="#/groups">討論室揪團</a>
        ${isAdmin ? `<a class="nav-link${active(/^#\/admin/)}" href="#/admin">館員後台</a>` : ''}
      </nav>
      <div class="nav-right">
        <a class="icon-btn bell" href="#/profile/notifications" aria-label="通知，${me.unread_notifications} 則未讀">
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="currentColor" d="M12 22a2.5 2.5 0 0 0 2.45-2h-4.9A2.5 2.5 0 0 0 12 22Zm7-6V11a7 7 0 0 0-5.5-6.84V3a1.5 1.5 0 0 0-3 0v1.16A7 7 0 0 0 5 11v5l-2 2v1h18v-1Z"/></svg>
          ${me.unread_notifications ? `<span class="dot-count">${me.unread_notifications > 99 ? '99+' : me.unread_notifications}</span>` : ''}
        </a>
        <div class="user-menu">
          <button type="button" class="user-btn" id="userMenuBtn" aria-haspopup="menu" aria-expanded="false">
            ${avatar(u.name)}<span class="user-name">${esc(u.name)}</span><span class="caret" aria-hidden="true">▾</span>
          </button>
          <div class="dropdown" id="userMenu" role="menu" hidden>
            <div class="dropdown-head">${esc(u.name)}<small>${isAdmin ? '圖書館管理員' : '學生'}・${esc(u.student_no_masked)}</small></div>
            <a role="menuitem" href="#/profile">我的個人檔案</a>
            ${isAdmin ? '<a role="menuitem" href="#/admin">館員管理後台</a>' : '<a role="menuitem" href="#/profile/seat">我的座位</a>'}
            ${isAdmin ? '' : '<a role="menuitem" href="#/profile/groups">我的揪團</a>'}
            <a role="menuitem" href="#/profile/history">操作紀錄</a>
            <a role="menuitem" href="#/profile/reports">檢舉紀錄</a>
            <a role="menuitem" href="#/profile/notifications">通知${me.unread_notifications ? `（${me.unread_notifications}）` : ''}</a>
            <button type="button" role="menuitem" class="danger" id="logoutBtn">登出</button>
          </div>
        </div>
      </div>
    </div>`;
  const btn = nav.querySelector('#userMenuBtn');
  const menu = nav.querySelector('#userMenu');
  const toggle = (open) => { menu.hidden = !open; btn.setAttribute('aria-expanded', String(open)); };
  btn.addEventListener('click', (e) => { e.stopPropagation(); toggle(menu.hidden); });
  menu.addEventListener('click', (e) => { if (e.target.closest('a')) toggle(false); });
  nav.querySelector('#logoutBtn').addEventListener('click', logout);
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
function scheduleRefresh() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(async () => {
    if (!state.me) return;
    const prevUnread = state.me?.unread_notifications ?? 0;
    await reloadMe().catch(() => null);
    if (state.me && state.me.unread_notifications > prevUnread) {
      toast('你有新的通知', 'warn');
    }
    try { await state.current?.refresh?.(); } catch (e) { /* 單次更新失敗不影響畫面 */ }
  }, 250);
}

function connectEvents() {
  if (state.events || !state.me || !('EventSource' in window)) return;
  // 無頭瀏覽器（自動化截圖測試）不開長連線，改用下方定時同步
  if (/Headless/.test(navigator.userAgent)) return;
  const es = new EventSource('/api/events');
  let first = true;
  es.addEventListener('change', () => { if (first) { first = false; return; } scheduleRefresh(); });
  es.onerror = () => { /* 瀏覽器會自動重連；另有定時同步作為備援 */ };
  state.events = es;
}
function disconnectEvents() { state.events?.close(); state.events = null; }

window.addEventListener('app:refresh', scheduleRefresh);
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
