// 個人檔案：基本資訊、我的座位、操作紀錄、檢舉紀錄、違規紀錄、通知。
import { get, post } from '../api.js';
import {
  esc, avatar, fmtDateTime, fmtDate, ACTION_LABELS, ACTION_TONE, reportBadge, END_REASON, emptyState, errorToast,
} from '../ui.js';
import { mySeatCard, bindMySeatCard } from '../components.js';
import { myGroupsHtml, bindMineChips } from '../groups-ui.js';

const ALL_TABS = [
  ['overview', '總覽'], ['seat', '我的座位'], ['groups', '我的揪團'], ['history', '操作紀錄'], ['reports', '檢舉紀錄'],
  ['violations', '違規紀錄'], ['notifications', '通知'],
];

export async function mount(el, { state, params, reloadMe }) {
  // 館員帳號不能參加揪團，不顯示「我的揪團」
  const TABS = state.me.user.role === 'admin' ? ALL_TABS.filter(([k]) => k !== 'groups') : ALL_TABS;
  const tab = TABS.some(([k]) => k === params[0]) ? params[0] : 'overview';
  document.title = `${TABS.find(([k]) => k === tab)[1]}｜我的個人檔案`;
  let historyFilter = 'all';
  let groupsFilter = 'all';

  async function load() {
    const me = state.me;
    const u = me.user;
    let body = '';
    if (tab === 'overview') body = await overview(me);
    if (tab === 'seat') body = mySeatCard(me);
    if (tab === 'groups') body = await groupsTab();
    if (tab === 'history') body = await historyTab();
    if (tab === 'reports') body = await reportsTab();
    if (tab === 'violations') body = await violationsTab();
    if (tab === 'notifications') body = await notificationsTab();

    el.innerHTML = `
      <section class="profile-head card">
        ${avatar(u.name, 'avatar-lg')}
        <div>
          <h1>${esc(u.name)}</h1>
          <p class="muted">${u.role === 'admin' ? '圖書館管理員' : '學生'}・學號 ${esc(u.student_no_masked)}</p>
        </div>
        <div class="profile-violation ${u.violation_count ? 'has' : ''}">
          <span class="num">${u.violation_count}</span><small>累積違規</small>
        </div>
      </section>
      <nav class="tabs" aria-label="個人檔案分頁">
        ${TABS.map(([k, label]) => `<a class="tab${k === tab ? ' active' : ''}" href="#/profile${k === 'overview' ? '' : '/' + k}" ${k === tab ? 'aria-current="page"' : ''}>${label}${k === 'notifications' && me.unread_notifications ? ` <span class="count">${me.unread_notifications}</span>` : ''}</a>`).join('')}
      </nav>
      <section class="tab-body">${body}</section>`;
    bindMySeatCard(el, me);
    bind();
  }

  async function overview(me) {
    const u = me.user;
    return `
      <div class="grid-2">
        <div class="card">
          <h2 class="card-title">基本資料</h2>
          <dl class="kv">
            <div><dt>姓名</dt><dd>${esc(u.name)}</dd></div>
            <div><dt>學號</dt><dd>${esc(u.student_no_masked)}</dd></div>
            <div><dt>身分</dt><dd>${u.role === 'admin' ? '圖書館管理員' : '學生'}</dd></div>
            <div><dt>登入方式</dt><dd>${u.email_verified_at ? '政大信箱驗證碼' : '測試帳號（示範模式）'}</dd></div>
            <div><dt>政大信箱</dt><dd>${u.email ? esc(u.email) : '<span class="muted">尚未驗證</span>'}</dd></div>
            <div><dt>註冊時間</dt><dd>${fmtDate(u.created_at)}</dd></div>
            <div><dt>累積違規</dt><dd>${u.violation_count} 次 <a class="small" href="#/profile/violations">查看</a></dd></div>
          </dl>
        </div>
        ${mySeatCard(me)}
      </div>`;
  }

  async function groupsTab() {
    const { items } = await get('/groups/mine');
    return `
      <div class="card">
        <div class="section-head"><h2 class="card-title">我的揪團</h2>
          <a class="btn btn-sm btn-ghost" href="#/groups/lobby">前往揪團大廳</a></div>
        <p class="muted small">我發起與參加的討論室揪團，點選可查看活動詳情或進入群組聊天室。活動結束後紀錄與聊天內容會保留。</p>
        ${myGroupsHtml(items, groupsFilter)}
      </div>`;
  }

  async function historyTab() {
    const { items } = await get('/me/history');
    const types = [...new Set(items.map((i) => i.action))];
    const shown = historyFilter === 'all' ? items : items.filter((i) => i.action === historyFilter);
    return `
      <div class="card">
        <div class="section-head">
          <h2 class="card-title">操作紀錄</h2>
          <label class="inline-field">類型
            <select id="historyFilter">
              <option value="all">全部</option>
              ${types.map((t) => `<option value="${t}" ${t === historyFilter ? 'selected' : ''}>${esc(ACTION_LABELS[t] || t)}</option>`).join('')}
            </select>
          </label>
        </div>
        ${shown.length ? `<ol class="timeline">
          ${shown.map((h) => `
            <li class="tl-item">
              <span class="tl-dot tone-${ACTION_TONE[h.action] || 'neutral'}" aria-hidden="true"></span>
              <div class="tl-body">
                <div class="tl-top"><strong>${esc(ACTION_LABELS[h.action] || h.action)}</strong><time>${fmtDateTime(h.created_at)}</time></div>
                <div class="muted small">${h.library_name ? `${esc(h.library_name)} ${esc(h.seat_no)} 號座位` : ''}
                  ${h.actor_role === 'admin' && h.action.startsWith('admin') ? `・執行者：${esc(h.actor_name)}` : ''}
                  ${h.action === 'auto_release' || h.action === 'flagged' || h.action === 'away_overdue' || h.action === 'reported' ? '・系統' : ''}</div>
                ${h.detail ? `<div class="small">${esc(h.detail)}</div>` : ''}
              </div>
            </li>`).join('')}
        </ol>` : emptyState('目前沒有操作紀錄')}
      </div>`;
  }

  async function reportsTab() {
    const { items, received = [] } = await get('/me/reports');
    // 被檢舉者看到的狀態（與檢舉人視角不同的說明文字）
    const RECEIVED = {
      pending: ['待館員處理', 'serious', '請儘快返回座位，館員確認後可能釋出座位並記違規一次'],
      upheld: ['檢舉成立・座位已釋出', 'critical', '館員已收走物品並釋出座位，記違規一次；物品請洽圖書館櫃台'],
      revoked: ['檢舉不成立', 'good', '館員確認你已回座，座位保留給你、維持使用中，不記違規'],
      cleared: ['已回座・檢舉解除', 'good', '你在館員處理前已回座，不記違規'],
      closed: ['已離座・結束', 'neutral', '你在館員處理前已離座，不記違規'],
    };
    const receivedCard = received.length ? `
      <div class="card">
        <h2 class="card-title">被檢舉紀錄</h2>
        <div class="table-wrap"><table class="table">
          <thead><tr><th>檢舉時間</th><th>圖書館</th><th>座位</th><th>處理結果</th></tr></thead>
          <tbody>${received.map((r) => {
            const [label, tone, desc] = RECEIVED[r.status] || [r.status, 'neutral', ''];
            return `<tr>
              <td>${fmtDateTime(r.created_at)}</td><td>${esc(r.library_name)}</td><td>${esc(r.seat_no)} 號</td>
              <td><span class="pill tone-${tone}">${esc(label)}</span>
                ${desc ? `<div class="small muted">${esc(desc)}</div>` : ''}
                ${r.reviewed_at && (r.status === 'upheld' || r.status === 'revoked') ? `<div class="small muted">處理時間：${fmtDateTime(r.reviewed_at)}</div>` : ''}</td>
            </tr>`;
          }).join('')}</tbody></table></div>
      </div>` : '';
    return receivedCard + `
      <div class="card">
        <h2 class="card-title">我的檢舉紀錄</h2>
        ${items.length ? `<div class="table-wrap"><table class="table">
          <thead><tr><th>檢舉時間</th><th>圖書館</th><th>座位</th><th>狀態</th></tr></thead>
          <tbody>${items.map((r) => `<tr>
            <td>${fmtDateTime(r.created_at)}</td><td>${esc(r.library_name)}</td><td>${esc(r.seat_no)} 號</td>
            <td>${reportBadge(r.status)}
              ${r.status === 'upheld' ? '<div class="small muted">館員已收走物品並釋出座位，被檢舉者記違規一次</div>' : ''}
              ${r.status === 'revoked' ? '<div class="small muted">被檢舉者已回座，座位保留給原使用者、維持使用中，不記違規</div>' : ''}
              ${r.reviewed_at && (r.status === 'upheld' || r.status === 'revoked') ? `<div class="small muted">處理時間：${fmtDateTime(r.reviewed_at)}</div>` : ''}
              ${r.review_note ? `<div class="small muted">館員備註：${esc(r.review_note)}</div>` : ''}</td>
          </tr>`).join('')}</tbody></table></div>` : emptyState('你還沒有提出任何檢舉')}
      </div>`;
  }

  async function violationsTab() {
    const { items, violation_count } = await get('/me/violations');
    return `
      <div class="card">
        <div class="section-head"><h2 class="card-title">違規紀錄</h2>
          <span class="pill tone-${violation_count ? 'critical' : 'good'}">累積 ${violation_count} 次</span></div>
        <p class="muted small">違規次數由系統依據資料自動計算；館員撤銷誤檢舉時會一併撤銷對應的違規。</p>
        ${items.length ? `<div class="table-wrap"><table class="table">
          <thead><tr><th>違規時間</th><th>座位</th><th>原因</th><th>狀態</th></tr></thead>
          <tbody>${items.map((v) => `<tr class="${v.revoked_at ? 'row-muted' : ''}">
            <td>${fmtDateTime(v.created_at)}</td>
            <td>${esc(v.library_name)} ${esc(v.seat_no)} 號<div class="small muted">${END_REASON[v.end_reason] || ''}</div></td>
            <td>${esc(v.reason)}</td>
            <td>${v.revoked_at ? `<span class="pill tone-neutral">已撤銷</span><div class="small muted">${fmtDateTime(v.revoked_at)}</div>` : '<span class="pill tone-critical">有效</span>'}</td>
          </tr>`).join('')}</tbody></table></div>` : emptyState('沒有違規紀錄，請繼續保持！', '✓')}
      </div>`;
  }

  async function notificationsTab() {
    const { items, unread } = await get('/me/notifications');
    return `
      <div class="card">
        <div class="section-head"><h2 class="card-title">通知</h2>
          ${unread ? '<button class="btn btn-sm btn-ghost" id="readAll">全部標為已讀</button>' : ''}</div>
        ${items.length ? `<ul class="notif-list">${items.map((n) => `
          <li class="notif ${n.read_at ? '' : 'unread'} notif-${esc(n.type)}">
            <div class="notif-top"><strong>${esc(n.title)}</strong><time>${fmtDateTime(n.created_at)}</time></div>
            <p>${esc(n.body)}</p>
            ${/^#\/[\w/-]+$/.test(n.link || '') ? `<a class="btn btn-sm btn-ghost" href="${esc(n.link)}" data-open-link="${n.read_at ? '' : n.notification_id}">查看活動</a>` : ''}
            ${n.read_at ? '' : `<button class="btn btn-sm btn-ghost" data-read="${n.notification_id}">標為已讀</button>`}
          </li>`).join('')}</ul>` : emptyState('目前沒有通知')}
      </div>`;
  }

  function bind() {
    bindMineChips(el, (k) => { groupsFilter = k; load(); });
    // 從通知點進活動時順便標為已讀
    el.querySelectorAll('[data-open-link]').forEach((a) => a.addEventListener('click', () => {
      if (a.dataset.openLink) post(`/me/notifications/${a.dataset.openLink}/read`).then(reloadMe).catch(() => null);
    }));
    el.querySelector('#historyFilter')?.addEventListener('change', (e) => { historyFilter = e.target.value; load(); });
    el.querySelector('#readAll')?.addEventListener('click', async () => {
      try { await post('/me/notifications/read-all'); await reloadMe(); await load(); } catch (e) { errorToast(e); }
    });
    el.querySelectorAll('[data-read]').forEach((b) => b.addEventListener('click', async () => {
      try { await post(`/me/notifications/${b.dataset.read}/read`); await reloadMe(); await load(); } catch (e) { errorToast(e); }
    }));
  }

  await load();
  return { refresh: load };
}
