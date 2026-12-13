// 揪團詳情與群組聊天室。聊天紀錄存在資料庫；即時更新沿用全站 SSE（有新訊息時自動抓取）。
import { get, post } from '../api.js';
import { esc, avatar, fmtDateTime, fmtTime, fmtDate, errorToast } from '../ui.js';
import {
  statusPill, venuePill, memberMeter, fmtWhen, joinGroup, leaveGroup, cancelGroup, pill,
} from '../groups-ui.js';

const NCCU_ROOM_BOOKING_URL = 'https://rbs.lib.nccu.edu.tw/nccuroom/conew/co_enter';

export async function mount(el, { state, params }) {
  const gid = Number(params[0]);
  let g = await get(`/groups/${gid}`);
  let lastId = 0;
  let chatKey = null;
  let lastDay = null;

  el.innerHTML = `
    <a class="back-link" href="#/groups/lobby">← 返回揪團大廳</a>
    <div class="group-detail">
      <div id="gInfo"></div>
      <section id="gChat" class="card chat-card" aria-label="群組聊天室"></section>
    </div>`;
  const infoEl = el.querySelector('#gInfo');
  const chatEl = el.querySelector('#gChat');

  function renderInfo() {
    document.title = `${g.group_name}｜討論室揪團`;
    const me = g.me;
    const actions = [];
    if (me.can_join) actions.push('<button class="btn btn-primary" data-act="join">我要加入</button>');
    else if (!me.is_member && state.me.user.role === 'student') actions.push(`<button class="btn btn-ghost" disabled>${esc(me.join_block_reason || '無法加入')}</button>`);
    if (me.can_leave) actions.push('<button class="btn btn-ghost-danger" data-act="leave">退出揪團</button>');
    if (me.can_cancel) actions.push('<button class="btn btn-ghost-danger" data-act="cancel">取消揪團</button>');

    let venueExplain = '';
    if (g.status === 'formed' || g.venue.status !== 'none') {
      venueExplain = {
        pending: `揪團已成立，但<strong>討論室尚未完成預約</strong>。請前往政大討論室預約系統完成預約。
          <a class="btn btn-primary btn-sm venue-link" href="${NCCU_ROOM_BOOKING_URL}" target="_blank" rel="noopener noreferrer">前往政大討論室預約系統 ↗</a>`,
        confirmed: '館員已確認討論室預約。',
        failed: '此時段的討論室無法預約，請在群組中討論改期或更換場地。',
        cancelled: '揪團已取消，場地預約申請一併取消。',
      }[g.venue.status] || '';
    }

    infoEl.innerHTML = `
      <section class="card">
        <div class="gdetail-head">
          <h1>${esc(g.group_name)}</h1>
          ${statusPill(g)}
        </div>
        <p class="muted small">發起人：${esc(g.organizer.name)}${me.is_organizer ? '（我）' : ''}・建立於 ${fmtDateTime(g.created_at)}</p>
        <dl class="kv gdetail-kv">
          <div><dt>圖書館</dt><dd>${esc(g.library_name)}</dd></div>
          <div><dt>討論室</dt><dd>${esc(g.room.room_name)}（${esc(g.room.room_no)}）<div class="small muted">使用人數 ${g.room.min_people}～${g.room.capacity} 人</div></dd></div>
          <div><dt>活動日期</dt><dd>${fmtDate(g.starts_at)}</dd></div>
          <div><dt>活動時間</dt><dd>${g.start_time}～${g.end_time}</dd></div>
          <div><dt>招募截止</dt><dd>${fmtDateTime(g.recruitment_deadline)}</dd></div>
          <div><dt>成團時間</dt><dd>${g.formed_at ? fmtDateTime(g.formed_at) : '—'}</dd></div>
        </dl>
        ${memberMeter(g)}
        ${g.description ? `<h2 class="sub-title">活動說明</h2><p class="gdetail-desc">${esc(g.description)}</p>` : ''}
        <div class="venue-box">
          <div class="venue-head"><strong>討論室預約狀態</strong>${venuePill(g)}</div>
          ${venueExplain ? `<p class="small">${venueExplain}</p>` : '<p class="small muted">揪團成團後，系統才會送出場地預約申請。</p>'}
          ${g.venue.external_ref ? `<p class="small">學校預約編號：<span class="mono">${esc(g.venue.external_ref)}</span></p>` : ''}
          ${g.venue.note && g.venue.status !== 'pending' ? `<p class="small muted">${esc(g.venue.note)}</p>` : ''}
        </div>
        ${actions.length ? `<div class="btn-row">${actions.join('')}</div>` : ''}
      </section>
      ${membersCard()}`;
    infoEl.querySelector('[data-act="join"]')?.addEventListener('click', (e) => joinGroup(gid, g.group_name, e.currentTarget).then((r) => r && reload()));
    infoEl.querySelector('[data-act="leave"]')?.addEventListener('click', (e) => leaveGroup(g, e.currentTarget).then((r) => r && reload()));
    infoEl.querySelector('[data-act="cancel"]')?.addEventListener('click', (e) => cancelGroup(g, e.currentTarget).then((r) => r && reload()));
  }

  function membersCard() {
    if (!g.members) {
      return `<section class="card"><h2 class="card-title">群組成員</h2>
        <p class="muted small">目前 ${g.member_count} 人參加。加入後即可查看成員名單。</p></section>`;
    }
    return `<section class="card">
      <h2 class="card-title">群組成員（${g.members.length}）</h2>
      <ul class="member-list">${g.members.map((m) => `
        <li>${avatar(m.name)}<div><strong>${esc(m.name)}</strong>${m.user_id === state.me.user.user_id ? ' <span class="small muted">（我）</span>' : ''}
          ${m.student_id ? `<div class="member-sid">${esc(m.student_id)}</div>` : ''}
          <div class="small muted">${m.member_role === 'organizer' ? '發起人・' : ''}${fmtDateTime(m.joined_at)} 加入</div></div>
          ${m.member_role === 'organizer' ? pill('發起人', 'info') : ''}</li>`).join('')}
      </ul></section>`;
  }

  // ---------------------------------------------------------------- 聊天室
  function renderChatShell() {
    const me = g.me;
    const key = `${me.can_chat}-${me.can_send}`;
    if (key === chatKey) return;
    chatKey = key;
    lastId = 0;
    lastDay = null;
    const head = `<div class="chat-head">
        <div><h2 class="card-title">群組聊天室</h2>
          <p class="small muted">${esc(g.library_name)}・${esc(g.room.room_name)}（${esc(g.room.room_no)}）・${fmtWhen(g)}</p></div>
        ${g.members ? `<div class="avatar-stack" aria-label="成員：${esc(g.members.map((m) => m.name).join('、'))}">${g.members.slice(0, 5).map((m) => avatar(m.name, 'avatar-sm')).join('')}${g.members.length > 5 ? `<span class="small muted">+${g.members.length - 5}</span>` : ''}</div>` : ''}
      </div>`;
    if (!me.can_chat) {
      let msg;
      if (!me.is_member) msg = '只有群組成員可以查看聊天室。';
      else if (g.status === 'recruiting') msg = `達到最低成團人數 ${g.min_members} 人後，系統會自動開放群組聊天室（目前 ${g.member_count} 人）。`;
      else msg = '此揪團沒有成團，未建立群組聊天室。';
      chatEl.innerHTML = `${head}<div class="chat-locked"><div class="empty-icon" aria-hidden="true">💬</div><p>${esc(msg)}</p></div>`;
      return;
    }
    chatEl.innerHTML = `${head}
      <div class="chat-log" id="chatLog" role="log" aria-live="polite" aria-label="聊天訊息"><div class="loading-block small"><span class="spinner"></span>載入訊息…</div></div>
      ${me.can_send ? `<form class="chat-form" id="chatForm">
          <label class="sr-only" for="chatInput">輸入訊息</label>
          <textarea id="chatInput" rows="1" maxlength="1000" placeholder="輸入訊息，Enter 送出、Shift+Enter 換行"></textarea>
          <button class="btn btn-primary" type="submit" id="chatSend">送出</button>
        </form>`
        : '<p class="chat-readonly small muted">此揪團已取消，聊天室僅供查看歷史紀錄。</p>'}`;
    const form = chatEl.querySelector('#chatForm');
    if (form) {
      const input = form.querySelector('#chatInput');
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
      });
      input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = `${Math.min(input.scrollHeight, 140)}px`; });
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const text = input.value.trim();
        if (!text) return;
        const btn = form.querySelector('#chatSend');
        btn.disabled = true;
        try {
          await post(`/groups/${gid}/messages`, { content: text });
          input.value = '';
          input.style.height = 'auto';
          await loadMessages(true);
        } catch (err) { errorToast(err); } finally { btn.disabled = false; input.focus(); }
      });
    }
  }

  let loadingMsgs = false;
  async function loadMessages(forceScroll = false) {
    if (!g.me.can_chat || loadingMsgs) return;
    loadingMsgs = true;
    try {
      const log = chatEl.querySelector('#chatLog');
      const data = await get(`/groups/${gid}/messages${lastId ? `?after_id=${lastId}` : ''}`);
      if (!log.isConnected) return;
      const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
      if (!lastId) log.innerHTML = data.items.length ? '' : '<p class="chat-empty muted small">還沒有訊息，跟大家打聲招呼吧！</p>';
      if (data.items.length) {
        log.querySelector('.chat-empty')?.remove();
        log.insertAdjacentHTML('beforeend', data.items.map(msgHtml).join(''));
        lastId = data.items[data.items.length - 1].message_id;
      }
      if (forceScroll || nearBottom || data.items.length === log.querySelectorAll('.msg').length) log.scrollTop = log.scrollHeight;
    } finally { loadingMsgs = false; }
  }

  function msgHtml(m) {
    const d = fmtDate(m.sent_at);
    const divider = d !== lastDay ? `<div class="chat-day"><span>${d}</span></div>` : '';
    lastDay = d;
    return `${divider}<div class="msg${m.is_mine ? ' mine' : ''}">
      ${m.is_mine ? '' : avatar(m.sender_name, 'avatar-sm')}
      <div class="msg-body">
        <div class="msg-meta">${m.is_mine ? '' : `<strong>${esc(m.sender_name)}</strong>`}<time datetime="${esc(m.sent_at)}" title="${fmtDateTime(m.sent_at)}">${fmtTime(m.sent_at)}</time></div>
        <div class="msg-bubble">${esc(m.content)}</div>
      </div></div>`;
  }

  async function reload() {
    g = await get(`/groups/${gid}`);
    renderInfo();
    renderChatShell();
    await loadMessages();
  }

  renderInfo();
  renderChatShell();
  await loadMessages(true);
  return { refresh: reload };
}
