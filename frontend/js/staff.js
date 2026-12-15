// 圖書館管理員端（/staff/）：共用帳號登入 → 檢舉案件列表 → 案件詳細 → 開始處理／釋出座位。
// 與學生端是不同的頁面與 cookie；所有狀態判斷都由後端決定，前端只負責呈現與二次確認。
import { get, post } from './api.js';
import { esc, fmtDateTime, elapsed, startTicker, toast, errorToast, confirmDialog, withBusy, emptyState } from './ui.js';

const STATUS = {
  pending: { label: '待處理', tone: 'critical' },
  processing: { label: '處理中', tone: 'warn' },
  released: { label: '已釋出', tone: 'good' },
  revoked: { label: '已處理・檢舉不成立', tone: 'info' },
  ended: { label: '已結束', tone: 'neutral' },
};
const FILTERS = [['', '全部'], ['pending', '待處理'], ['processing', '處理中'], ['released', '已釋出'],
  ['revoked', '檢舉不成立'], ['ended', '已結束']];
const SESSION_STATUS = { occupied: '使用中', away: '暫離中', ended: '已結束' };
const END_REASON = { leave: '使用者主動離座', switch: '使用者換座', admin_release: '館員釋出' };
const ACTIONS = {
  sit: '入座', away: '暫離', return: '返回座位', leave: '主動離座', switch: '換座',
  away_overdue: '暫離超時', report_filed: '同學提出檢舉', reported: '被檢舉，等待館員處理',
  admin_start_processing: '管理員開始處理', admin_confirm_report: '管理員確認並釋出座位',
  admin_release: '座位已釋出', admin_revoke_report: '檢舉不成立，已撤銷', admin_demo_fast_forward: '示範工具：時間快轉',
};

const app = document.getElementById('app');
const nav = document.getElementById('nav');
const ui = { me: null, filter: '', current: null, timer: null };

const pill = (status, big = false) => {
  const s = STATUS[status];
  return `<span class="pill tone-${s.tone}${big ? ' pill-lg' : ''}">${s.label}</span>`;
};
const place = (seat) => [seat.floor ? `${seat.floor}` : '', seat.zone || ''].filter(Boolean).join('・') || '未設定';

// ---------------------------------------------------------------- 導覽列
function renderNav() {
  nav.innerHTML = `
    <div class="nav-inner">
      <a class="brand" href="#/">${logo()}<span class="brand-name staff-brand">政大圖書館<span class="staff-tag">管理員端</span></span></a>
      ${ui.me ? `<div class="nav-right">
        <span class="small muted staff-who">${esc(ui.me.name)}</span>
        <button type="button" class="btn btn-sm btn-ghost" id="logoutBtn">登出</button>
      </div>` : ''}
    </div>`;
  nav.querySelector('#logoutBtn')?.addEventListener('click', logout);
}

function logo() {
  return `<svg class="logo" viewBox="0 0 32 32" width="32" height="32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="currentColor"/><path d="M8 21h16v3H8zM10 12h12v8H10z" fill="#fff"/><circle cx="16" cy="8" r="2.4" fill="#f2c14e"/></svg>`;
}

// ---------------------------------------------------------------- 登入
function renderLogin(message = '') {
  ui.me = null;
  stopPolling();
  renderNav();
  document.title = '登入｜圖書館管理員端';
  app.innerHTML = `
    <section class="staff-login">
      <div class="card login-card">
        <p class="eyebrow">Library Staff</p>
        <h1>圖書館管理員端</h1>
        <p class="muted">處理同學提交的「超時離席檢舉」：查看案件、前往現場確認，並在收走物品後釋出座位。</p>
        <form id="staffLogin" class="form" novalidate>
          <label class="field">帳號<input name="username" autocomplete="username" required data-autofocus></label>
          <label class="field">密碼<input name="password" type="password" autocomplete="current-password" required></label>
          <p class="form-error" id="loginError" role="alert" ${message ? '' : 'hidden'}>${esc(message)}</p>
          <button type="submit" class="btn btn-primary btn-block btn-lg" id="loginBtn">登入</button>
        </form>
        <p class="small muted staff-login-foot">使用圖書館提供的共用管理員帳號登入。學生請由 <a href="/">座位共享系統</a> 登入。</p>
      </div>
    </section>`;
  const form = app.querySelector('#staffLogin');
  form.elements.username.focus();
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const err = app.querySelector('#loginError');
    const username = form.elements.username.value.trim();
    const password = form.elements.password.value;
    if (!username || !password) { err.textContent = '請輸入帳號與密碼'; err.hidden = false; return; }
    withBusy(app.querySelector('#loginBtn'), async () => {
      try {
        const res = await post('/staff/login', { username, password });
        ui.me = { name: res.name };
        toast('登入成功', 'success');
        if (!location.hash || location.hash === '#/login') location.hash = '#/';
        else render();
      } catch (e2) {
        err.textContent = e2.message;
        err.hidden = false;
        form.elements.password.value = '';
      }
    });
  });
}

async function logout() {
  try { await post('/staff/logout'); } catch { /* 已過期也視為登出 */ }
  toast('已登出', 'info');
  location.hash = '#/';
  renderLogin();
}

// ---------------------------------------------------------------- 案件列表
async function renderList() {
  document.title = '檢舉案件｜圖書館管理員端';
  const qs = ui.filter ? `?status=${ui.filter}` : '';
  const data = await get(`/staff/reports${qs}`);
  const c = data.counts;
  app.innerHTML = `
    <section class="page-head">
      <div><p class="eyebrow">超時離席檢舉</p><h1>檢舉案件</h1></div>
      <p class="small muted">每 10 秒自動更新・最後更新 ${fmtDateTime(data.server_time)}</p>
    </section>
    <div class="staff-stats">
      ${statTile('pending', c.pending, '等待管理員前往')}
      ${statTile('processing', c.processing, '已前往現場確認')}
      ${statTile('released', c.released, '座位已重新開放')}
    </div>
    <div class="chips staff-filters" role="group" aria-label="案件狀態篩選">
      ${FILTERS.map(([k, label]) => `<button type="button" class="chip${ui.filter === k ? ' active' : ''}" data-filter="${k}" aria-pressed="${ui.filter === k}">${label}${k && k !== 'ended' ? ` <span class="num">${c[k]}</span>` : ''}</button>`).join('')}
    </div>
    ${data.items.length ? `<ul class="case-list">${data.items.map(caseCard).join('')}</ul>`
      : emptyState(ui.filter === 'pending' ? '目前沒有待處理的檢舉案件' : '沒有符合條件的檢舉案件', '✓')}`;
  app.querySelectorAll('[data-filter]').forEach((b) => b.addEventListener('click', () => {
    ui.filter = b.dataset.filter;
    renderList().catch(showError);
  }));
}

function statTile(status, value, sub) {
  const s = STATUS[status];
  return `<button type="button" class="stat-tile staff-stat staff-stat-${status}${status === 'pending' && value ? ' has-pending' : ''}" data-filter="${status}">
    <span class="stat-label"><i class="staff-dot tone-${s.tone}" aria-hidden="true"></i>${s.label}</span>
    <span class="stat-value num">${value}</span><span class="stat-sub">${sub}</span></button>`;
}

function caseCard(k) {
  const s = k.seat;
  return `<li class="case-card case-${k.case_status}">
    <a href="#/reports/${k.report_id}" class="case-link" aria-label="檢舉 #${k.report_id}，${esc(s.library_name)} ${esc(s.seat_no)} 號座位，${k.case_status_label}">
      <div class="case-top">
        ${pill(k.case_status)}
        <span class="small muted">#${k.report_id}・${fmtDateTime(k.created_at)}</span>
      </div>
      <h2 class="case-seat">${esc(s.library_name)} <strong>${esc(s.seat_no)} 號</strong></h2>
      <p class="small muted case-place">樓層／區域：${esc(place(s))}</p>
      <dl class="case-meta">
        <div><dt>原使用者</dt><dd>${esc(k.owner.name)}</dd></div>
        ${k.case_status === 'pending' || k.case_status === 'processing'
          ? `<div><dt>已暫離</dt><dd>${k.session.away_elapsed_seconds != null ? elapsed(k.session.away_elapsed_seconds) : '—'}</dd></div>`
          : ''}
        ${k.processing_started_at ? `<div><dt>開始處理</dt><dd>${fmtDateTime(k.processing_started_at)}</dd></div>` : ''}
        ${k.released_at ? `<div><dt>釋出時間</dt><dd>${fmtDateTime(k.released_at)}</dd></div>` : ''}
        ${k.case_status === 'revoked' && k.reviewed_at ? `<div><dt>處理時間</dt><dd>${fmtDateTime(k.reviewed_at)}</dd></div>` : ''}
      </dl>
      ${k.reporter_note ? `<p class="case-note">「${esc(k.reporter_note)}」</p>` : ''}
      ${k.ended_reason ? `<p class="small muted">${esc(k.ended_reason)}</p>` : ''}
    </a>
  </li>`;
}

// ---------------------------------------------------------------- 案件詳細
async function renderDetail(id) {
  const { case: k, logs } = await get(`/staff/reports/${id}`);
  const s = k.seat, ss = k.session;
  document.title = `檢舉 #${k.report_id}｜圖書館管理員端`;
  let banner = '';
  if (k.case_status === 'released') {
    banner = `<div class="banner banner-good"><strong>座位已釋出</strong>${esc(s.library_name)} ${esc(s.seat_no)} 號已恢復為空位，其他同學可以入座。</div>`;
  } else if (k.case_status === 'revoked') {
    banner = `<div class="banner banner-info"><strong>此檢舉已處理：檢舉不成立</strong>被檢舉者已回座，${esc(s.library_name)} ${esc(s.seat_no)} 號座位保留給原使用者、維持使用中，不記違規。</div>`;
  } else if (k.case_status === 'ended') {
    banner = `<div class="banner banner-info"><strong>此案件已結束，不需要處理</strong>${esc(k.ended_reason || '')}</div>`;
  } else if (k.case_status === 'pending') {
    banner = `<div class="banner banner-critical"><strong>待處理</strong>請按「開始處理」並前往現場確認座位狀況。</div>`;
  } else if (!k.can_release) {
    banner = `<div class="banner banner-info"><strong>座位狀態已改變</strong>使用者已不在暫離狀態，無法釋出。</div>`;
  } else {
    banner = `<div class="banner banner-warn"><strong>處理中</strong>請依現場狀況選擇：收走物品並釋出座位，或確認被檢舉者已回座並撤銷檢舉。</div>`;
  }
  const processing = k.case_status === 'processing';
  app.innerHTML = `
    <a class="back-link small" href="#/">← 返回案件列表</a>
    <section class="page-head compact">
      <div><p class="eyebrow">檢舉 #${k.report_id}</p><h1>${esc(s.library_name)} ${esc(s.seat_no)} 號座位</h1></div>
      ${pill(k.case_status, true)}
    </section>
    ${banner}
    <div class="grid-2">
      <div class="card">
        <h2 class="card-title">座位資訊</h2>
        <dl class="kv">
          <div><dt>座位編號</dt><dd>${esc(s.seat_no)} 號</dd></div>
          <div><dt>圖書館</dt><dd>${esc(s.library_name)}</dd></div>
          <div><dt>樓層</dt><dd>${esc(s.floor || '未設定')}</dd></div>
          <div><dt>區域</dt><dd>${esc(s.zone || '未設定')}</dd></div>
        </dl>
        <h3 class="sub-title">原本的座位使用狀態</h3>
        <dl class="kv">
          <div><dt>使用者</dt><dd>${esc(k.owner.name)}<div class="small muted">${esc(k.owner.student_no)}</div></dd></div>
          <div><dt>目前狀態</dt><dd>${esc(SESSION_STATUS[ss.status] || ss.status)}${ss.end_reason ? `（${esc(END_REASON[ss.end_reason] || ss.end_reason)}）` : ''}</dd></div>
          <div><dt>入座時間</dt><dd>${fmtDateTime(ss.started_at)}</dd></div>
          <div><dt>暫離開始</dt><dd>${fmtDateTime(ss.away_since)}</dd></div>
          ${ss.away_elapsed_seconds != null ? `<div><dt>已暫離</dt><dd class="text-critical">${elapsed(ss.away_elapsed_seconds)}</dd></div>` : ''}
          ${ss.ended_at ? `<div><dt>座位紀錄結束</dt><dd>${fmtDateTime(ss.ended_at)}</dd></div>` : ''}
        </dl>
      </div>
      <div class="card">
        <h2 class="card-title">檢舉與處理紀錄</h2>
        <dl class="kv">
          <div><dt>檢舉時間</dt><dd>${fmtDateTime(k.created_at)}</dd></div>
          <div><dt>檢舉人</dt><dd>${esc(k.reporter_name)}</dd></div>
          <div><dt>開始處理</dt><dd>${fmtDateTime(k.processing_started_at)}</dd></div>
          ${k.case_status === 'revoked'
            ? `<div><dt>處理結果</dt><dd>檢舉不成立，已撤銷（不記違規）</dd></div>
               <div><dt>處理時間</dt><dd>${fmtDateTime(k.reviewed_at)}</dd></div>`
            : `<div><dt>釋出時間</dt><dd>${fmtDateTime(k.released_at)}</dd></div>`}
        </dl>
        <h3 class="sub-title">補充說明</h3>
        <p class="${k.reporter_note ? 'case-note' : 'muted small'}">${k.reporter_note ? esc(k.reporter_note) : '檢舉人沒有填寫補充說明'}</p>
        <h3 class="sub-title">座位紀錄</h3>
        <ol class="timeline compact">${logs.map((l) => `<li class="tl-item">
          <span class="tl-dot tone-${/admin_confirm|admin_release/.test(l.action) ? 'good' : /report|overdue/.test(l.action) ? 'serious' : 'info'}" aria-hidden="true"></span>
          <div class="tl-body"><div class="tl-top"><strong>${esc(ACTIONS[l.action] || l.action)}</strong><time>${fmtDateTime(l.created_at)}</time></div>
          ${l.detail ? `<div class="small muted">${esc(l.detail)}</div>` : ''}</div></li>`).join('')}</ol>
      </div>
    </div>
    ${k.can_start || (processing && (k.can_release || k.can_revoke)) ? `
      <div class="staff-actions">
        ${k.can_start ? '<button type="button" class="btn btn-warn btn-lg" id="startBtn">開始處理</button>' : ''}
        ${processing && k.can_release ? '<button type="button" class="btn btn-danger btn-lg staff-release" id="releaseBtn">已檢查並收走物品，釋出座位</button>' : ''}
        ${processing && k.can_revoke ? '<button type="button" class="btn btn-primary btn-lg" id="revokeBtn">被檢舉者已回座，撤銷檢舉</button>' : ''}
      </div>` : ''}`;

  app.querySelector('#startBtn')?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    try {
      await post(`/staff/reports/${k.report_id}/start`);
      toast('已開始處理，請前往現場確認', 'success');
    } catch (err) { errorToast(err); }
    await render();
  }));
  app.querySelector('#releaseBtn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const ok = await confirmDialog({
      title: '釋出座位',
      message: `請確認已完成現場檢查及物品處理，確定要釋出此座位嗎？\n\n${s.library_name} ${s.seat_no} 號座位`,
      confirmLabel: '確定釋出座位', danger: true,
    });
    if (!ok) return;
    await withBusy(btn, async () => {
      try {
        await post(`/staff/reports/${k.report_id}/release`, { confirm: true });
        toast(`${s.library_name} ${s.seat_no} 號座位已釋出`, 'success', 5000);
      } catch (err) { errorToast(err); }
      await render();
    });
  });
  app.querySelector('#revokeBtn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const ok = await confirmDialog({
      title: '撤銷檢舉',
      message: `請確認被檢舉者已回到座位，確定要撤銷此檢舉嗎？座位會保留給原使用者、維持使用中，不記違規。\n\n${s.library_name} ${s.seat_no} 號座位`,
      confirmLabel: '確定撤銷檢舉',
    });
    if (!ok) return;
    await withBusy(btn, async () => {
      try {
        await post(`/staff/reports/${k.report_id}/revoke`, { confirm: true });
        toast('檢舉已撤銷，座位維持原使用者使用', 'success', 5000);
      } catch (err) { errorToast(err); }
      await render();
    });
  });
}

// ---------------------------------------------------------------- 路由與更新
function showError(e) {
  if (e.status === 401) { renderLogin('登入已過期，請重新登入'); return; }
  app.innerHTML = `<div class="card error-card"><h2>載入失敗</h2><p>${esc(e.message)}</p>
    <button class="btn btn-primary" onclick="location.reload()">重新整理</button></div>`;
}

async function render() {
  if (!ui.me) {
    try { ui.me = await get('/staff/me'); } catch (e) {
      if (e.status === 401) { renderLogin(); return; }
      showError(e); return;
    }
  }
  renderNav();
  const m = (location.hash || '#/').match(/^#\/reports\/(\d+)$/);
  ui.current = m ? { view: 'detail', id: Number(m[1]) } : { view: 'list' };
  try {
    if (ui.current.view === 'detail') await renderDetail(ui.current.id);
    else await renderList();
    startPolling();
  } catch (e) { showError(e); }
}

function startPolling() {
  stopPolling();
  ui.timer = setInterval(() => {
    // 確認視窗開啟、或分頁在背景時不更新，避免打斷操作
    if (document.visibilityState !== 'visible' || document.body.classList.contains('modal-open')) return;
    const y = window.scrollY;
    (ui.current?.view === 'detail' ? renderDetail(ui.current.id) : renderList())
      .then(() => window.scrollTo(0, y)).catch(showError);
  }, 10000);
}
function stopPolling() { clearInterval(ui.timer); ui.timer = null; }

window.addEventListener('app:unauthorized', () => { if (ui.me) renderLogin('登入已過期，請重新登入'); });
window.addEventListener('hashchange', () => { window.scrollTo(0, 0); render(); });
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && ui.me) render(); });
startTicker();
render();
