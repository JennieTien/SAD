// 討論室揪團：尋找討論室、揪團大廳、我的揪團、（館員）場地預約確認。
import { get, post } from '../api.js';
import { esc, fmtDateTime, emptyState, errorToast, toast, confirmDialog, withBusy } from '../ui.js';
import {
  MOCK_BANNER, groupCard, bindJoinButtons, openCreateForm, myGroupsHtml, bindMineChips, fmtDay, pill,
} from '../groups-ui.js';

const TABS = [['rooms', '尋找討論室'], ['lobby', '揪團大廳'], ['mine', '我的揪團']];
const BOOKING_STATUS = {
  pending: ['待確認', 'warn'], confirmed: ['已確認', 'good'], failed: ['預約失敗', 'critical'], cancelled: ['已取消', 'neutral'],
};

// 篩選條件在切換分頁、即時更新時保留
const filters = {
  rooms: { library_id: '', date: '', start: '', end: '', min_capacity: '', onlyFree: false },
  lobby: { library_id: '', date: '', scope: 'open', q: '' },
  mine: 'all',
  bookings: 'pending',
};

export async function mount(el, { state, params, navigate }) {
  const isAdmin = state.me.user.role === 'admin';
  const tabs = isAdmin ? [...TABS.filter(([k]) => k !== 'mine'), ['bookings', '場地預約確認']] : TABS;
  const tab = tabs.some(([k]) => k === params[0]) ? params[0] : 'lobby';
  document.title = `${tabs.find(([k]) => k === tab)[1]}｜討論室揪團`;
  const meta = await get('/discussion/meta');
  if (!filters.rooms.date) filters.rooms.date = meta.today;

  async function load() {
    let body = '';
    if (tab === 'rooms') body = await roomsTab();
    if (tab === 'lobby') body = await lobbyTab();
    if (tab === 'mine') body = await mineTab();
    if (tab === 'bookings') body = await bookingsTab();
    const focusId = document.activeElement?.id;
    el.innerHTML = `
      <section class="page-head">
        <div>
          <h1>討論室揪團</h1>
          <p class="muted">找同學一起租借討論室。人數達到門檻會自動成團並開啟群組聊天室。</p>
        </div>
        ${isAdmin ? '' : '<button class="btn btn-primary" id="newGroup">＋ 發起揪團</button>'}
      </section>
      ${MOCK_BANNER(meta.notice)}
      <nav class="tabs" aria-label="討論室揪團分頁">
        ${tabs.map(([k, label]) => `<a class="tab${k === tab ? ' active' : ''}" href="#/groups/${k}" ${k === tab ? 'aria-current="page"' : ''}>${label}</a>`).join('')}
      </nav>
      <section class="tab-body">${body}</section>`;
    bind();
    if (focusId) document.getElementById(focusId)?.focus();
  }

  // ---------------------------------------------------------------- 尋找討論室
  async function roomsTab() {
    const f = filters.rooms;
    const q = new URLSearchParams();
    ['library_id', 'date', 'min_capacity'].forEach((k) => f[k] && q.set(k, f[k]));
    let slotError = '';
    if (f.start && f.end) {
      if (f.start < f.end) { q.set('start', f.start); q.set('end', f.end); } else slotError = '結束時間必須晚於開始時間';
    }
    const data = await get(`/discussion/rooms?${q}`);
    const slot = data.slot;
    const rooms = f.onlyFree ? data.rooms.filter((r) => (slot ? r.slot_available : r.free_ranges.length)) : data.rooms;
    const times = [];
    for (let h = 8; h <= 22; h += 1) for (const mm of ['00', '30']) { if (h === 22 && mm === '30') continue; times.push(`${String(h).padStart(2, '0')}:${mm}`); }
    const opt = (v, cur) => `<option value="${v}"${v === cur ? ' selected' : ''}>${v || '不限'}</option>`;
    return `
      <div class="card">
        <form class="filters gfilters" id="roomFilters">
          <label class="inline-field">圖書館
            <select name="library_id" id="rf-lib"><option value="">全部</option>
              ${meta.libraries.map((l) => `<option value="${l.library_id}"${String(l.library_id) === f.library_id ? ' selected' : ''}>${esc(l.name)}</option>`).join('')}
            </select></label>
          <label class="inline-field">日期
            <input type="date" name="date" id="rf-date" value="${f.date}" min="${meta.today}" max="${meta.last_date}"></label>
          <label class="inline-field">時段
            <select name="start" id="rf-start">${['', ...times.slice(0, -1)].map((v) => opt(v, f.start)).join('')}</select>
            <span aria-hidden="true">～</span>
            <select name="end" id="rf-end" aria-label="結束時間">${['', ...times.slice(1)].map((v) => opt(v, f.end)).join('')}</select></label>
          <label class="inline-field">容納人數
            <select name="min_capacity" id="rf-cap">
              ${['', '4', '6', '8', '10', '12'].map((v) => `<option value="${v}"${v === f.min_capacity ? ' selected' : ''}>${v ? `${v} 人以上` : '不限'}</option>`).join('')}
            </select></label>
          <label class="check"><input type="checkbox" name="onlyFree" id="rf-free" ${f.onlyFree ? 'checked' : ''}>只顯示可預約</label>
        </form>
        ${slotError ? `<p class="inline-alert tone-critical">${slotError}</p>` : ''}
        <p class="small muted">${fmtDay(data.date)}${slot ? ` ${slot.start}～${slot.end}` : ''}・共 ${rooms.length} 間討論室・開放時間 ${data.open_time}～${data.close_time}</p>
      </div>
      ${rooms.length ? `<div class="room-grid">${rooms.map((r) => roomCard(r, data)).join('')}</div>` : emptyState('沒有符合條件的討論室，請調整篩選條件')}`;
  }

  function roomCard(r, data) {
    const [o, c] = [data.open_time, data.close_time].map(toMin);
    const span = c - o;
    const seg = (b) => `<span class="rt-seg rt-${b.kind}" style="left:${((toMin(b.start) - o) / span) * 100}%;width:${((toMin(b.end) - toMin(b.start)) / span) * 100}%" title="${esc(`${b.start}～${b.end} ${b.label}`)}"></span>`;
    const tone = r.booking_status === 'available' ? 'good' : r.booking_status === 'full' ? 'neutral' : 'critical';
    const prefill = { library_id: r.library_id, room_id: r.room_id, date: r.date, ...(data.slot || {}) };
    return `
      <article class="card room-card">
        <header class="gcard-head">
          <div><h3>${esc(r.room_name)} <span class="pill tone-neutral">${esc(r.room_no)}</span></h3>
            <p class="small muted">${esc(r.library_name)}</p></div>
          ${pill(r.booking_status_label, tone)}
        </header>
        <dl class="gcard-info">
          <div><dt>可容納</dt><dd>${r.capacity} 人</dd></div>
          <div><dt>日期</dt><dd>${fmtDay(r.date)}</dd></div>
          <div class="span-2"><dt>設備</dt><dd class="small">${esc(r.description || '—')}</dd></div>
        </dl>
        <div class="room-timeline" role="img" aria-label="${esc(`${data.open_time} 到 ${data.close_time} 的占用情形：${r.busy.map((b) => `${b.start}～${b.end} ${b.label}`).join('、') || '全天空閒'}`)}">
          <div class="rt-track">${r.busy.map(seg).join('')}${data.slot ? `<span class="rt-slot" style="left:${((toMin(data.slot.start) - o) / span) * 100}%;width:${((toMin(data.slot.end) - toMin(data.slot.start)) / span) * 100}%"></span>` : ''}</div>
          <div class="rt-scale small muted"><span>${data.open_time}</span><span>12:00</span><span>17:00</span><span>${data.close_time}</span></div>
        </div>
        <div class="small"><strong>可預約時段：</strong>${r.free_ranges.length ? r.free_ranges.map((x) => `<span class="slot-chip">${x.start}～${x.end}</span>`).join('') : '<span class="muted">本日已無空檔</span>'}</div>
        ${r.busy.length ? `<ul class="busy-list small">${r.busy.map((b) => `<li><span class="dot rt-${b.kind}"></span>${b.start}～${b.end} ${b.kind === 'group' ? `<a href="#/groups/${b.group_id}">${esc(b.label)}</a>` : esc(b.label)}</li>`).join('')}</ul>` : ''}
        <p class="small">${r.open_for_group ? `${pill('開放揪團中', 'info')} 有同學正在揪團，可直接加入` : '<span class="muted">目前沒有同學在這間揪團</span>'}</p>
        <div class="btn-row">
          ${r.open_groups.map((g) => `<a class="btn btn-ghost btn-sm" href="#/groups/${g.group_id}">查看揪團 ${g.start}～${g.end}</a>`).join('')}
          ${isAdmin ? '' : `<button class="btn btn-primary btn-sm" data-create='${esc(JSON.stringify(prefill))}' ${(data.slot ? r.slot_available : r.free_ranges.length) ? '' : 'disabled'}>用這間發起揪團</button>`}
        </div>
      </article>`;
  }

  // ---------------------------------------------------------------- 揪團大廳
  async function lobbyTab() {
    const f = filters.lobby;
    const q = new URLSearchParams({ scope: f.scope });
    ['library_id', 'date', 'q'].forEach((k) => f[k] && q.set(k, f[k]));
    const { items } = await get(`/groups?${q}`);
    return `
      <div class="card">
        <form class="filters gfilters" id="lobbyFilters">
          <div class="chips" role="group" aria-label="招募狀態">
            <button type="button" class="chip${f.scope === 'open' ? ' active' : ''}" data-scope="open" aria-pressed="${f.scope === 'open'}">即將舉行</button>
            <button type="button" class="chip${f.scope === 'all' ? ' active' : ''}" data-scope="all" aria-pressed="${f.scope === 'all'}">全部（含已結束）</button>
          </div>
          <label class="inline-field">圖書館
            <select id="lf-lib"><option value="">全部</option>
              ${meta.libraries.map((l) => `<option value="${l.library_id}"${String(l.library_id) === f.library_id ? ' selected' : ''}>${esc(l.name)}</option>`).join('')}
            </select></label>
          <label class="inline-field">日期 <input type="date" id="lf-date" value="${f.date}"></label>
          <label class="inline-field">搜尋 <input type="search" id="lf-q" value="${esc(f.q)}" placeholder="名稱或說明" maxlength="60"></label>
          ${f.library_id || f.date || f.q ? '<button type="button" class="btn btn-sm btn-ghost" id="lf-clear">清除篩選</button>' : ''}
        </form>
      </div>
      ${items.length ? `<div class="group-grid">${items.map((g) => groupCard(g, { showJoin: !isAdmin })).join('')}</div>`
        : emptyState(f.scope === 'open' ? '目前沒有正在招募的揪團，發起第一個吧！' : '沒有符合條件的揪團')}`;
  }

  // ---------------------------------------------------------------- 我的揪團
  async function mineTab() {
    const { items } = await get('/groups/mine');
    return `<div class="card">${myGroupsHtml(items, filters.mine)}</div>`;
  }

  // ---------------------------------------------------------------- 館員：場地預約確認
  async function bookingsTab() {
    const st = filters.bookings;
    const { items } = await get(`/discussion/bookings${st ? `?status=${st}` : ''}`);
    return `
      <div class="card">
        <div class="section-head">
          <h2 class="card-title">場地預約確認</h2>
          <div class="chips" role="group" aria-label="預約狀態">
            ${[['pending', '待確認'], ['confirmed', '已確認'], ['failed', '失敗'], ['', '全部']].map(([k, l]) => `<button type="button" class="chip${k === st ? ' active' : ''}" data-bstatus="${k}" aria-pressed="${k === st}">${l}</button>`).join('')}
          </div>
        </div>
        <p class="small muted">尚未串接政大討論室預約系統。成團後的預約申請會停在「待確認」，請至學校系統確認或完成預約後，在此標示結果；系統會通知所有成員。</p>
        ${items.length ? `<div class="table-wrap"><table class="table">
          <thead><tr><th>揪團</th><th>討論室</th><th>時間</th><th>人數</th><th>狀態</th><th>操作</th></tr></thead>
          <tbody>${items.map((b) => {
            const [label, tone] = BOOKING_STATUS[b.booking_status];
            return `<tr>
              <td><a href="#/groups/${b.group_id}">${esc(b.group_name)}</a><div class="small muted">發起人：${esc(b.organizer_name)}</div></td>
              <td>${esc(b.library_name)}<div class="small">${esc(b.room_name)}（${esc(b.room_no)}）</div></td>
              <td>${fmtDay(b.booking_date)}<div class="small">${b.start_time}～${b.end_time}</div></td>
              <td class="num">${b.member_count} / ${b.max_members}</td>
              <td>${pill(label, tone)}${b.external_ref ? `<div class="small muted">編號 ${esc(b.external_ref)}</div>` : ''}
                ${b.status_note ? `<div class="small muted">${esc(b.status_note)}</div>` : ''}
                ${b.reviewer_name ? `<div class="small muted">${esc(b.reviewer_name)}・${fmtDateTime(b.updated_at)}</div>` : ''}</td>
              <td class="nowrap">${b.booking_status === 'pending' ? `
                <button class="btn btn-sm btn-primary" data-review="confirm" data-bid="${b.booking_id}" data-name="${esc(b.group_name)}">確認成功</button>
                <button class="btn btn-sm btn-ghost-danger" data-review="reject" data-bid="${b.booking_id}" data-name="${esc(b.group_name)}">標示失敗</button>` : '—'}</td>
            </tr>`;
          }).join('')}</tbody></table></div>` : emptyState('沒有符合條件的預約申請')}
      </div>`;
  }

  async function review(btn) {
    const action = btn.dataset.review;
    const ok = await confirmDialog({
      title: action === 'confirm' ? '確認場地預約成功' : '標示場地預約失敗',
      message: `「${btn.dataset.name}」`,
      confirmLabel: action === 'confirm' ? '確認預約成功' : '標示為失敗',
      danger: action === 'reject',
      extraHtml: `${action === 'confirm' ? '<label class="field">學校系統預約編號（選填）<input name="external_ref" maxlength="60"></label>' : ''}
        <label class="field">備註${action === 'reject' ? '（原因，會通知成員）' : '（選填）'}<textarea name="note" rows="2" maxlength="300"></textarea></label>`,
    });
    if (!ok) return;
    await withBusy(btn, async () => {
      try {
        await post(`/discussion/bookings/${btn.dataset.bid}/review`, { action, external_ref: ok.external_ref || null, note: ok.note || null });
        toast(action === 'confirm' ? '已確認預約，已通知所有成員' : '已標示失敗，已通知所有成員', 'success');
        await load();
      } catch (e) { errorToast(e); }
    });
  }

  // ---------------------------------------------------------------- 事件
  function bind() {
    el.querySelector('#newGroup')?.addEventListener('click', () => openCreateForm({ onCreated: (g) => navigate(`#/groups/${g.group_id}`) }));
    el.querySelectorAll('[data-create]').forEach((b) => b.addEventListener('click', () =>
      openCreateForm({ prefill: JSON.parse(b.dataset.create), onCreated: (g) => navigate(`#/groups/${g.group_id}`) })));
    bindJoinButtons(el, { onDone: () => load() });

    const rf = el.querySelector('#roomFilters');
    if (rf) {
      const map = { 'rf-lib': 'library_id', 'rf-date': 'date', 'rf-start': 'start', 'rf-end': 'end', 'rf-cap': 'min_capacity' };
      Object.entries(map).forEach(([id, key]) => rf.querySelector(`#${id}`).addEventListener('change', (e) => {
        filters.rooms[key] = e.target.value || (key === 'date' ? meta.today : '');
        load().catch(errorToast);
      }));
      rf.querySelector('#rf-free').addEventListener('change', (e) => { filters.rooms.onlyFree = e.target.checked; load().catch(errorToast); });
      rf.addEventListener('submit', (e) => e.preventDefault());
    }

    const lf = el.querySelector('#lobbyFilters');
    if (lf) {
      lf.addEventListener('submit', (e) => e.preventDefault());
      lf.querySelectorAll('[data-scope]').forEach((b) => b.addEventListener('click', () => { filters.lobby.scope = b.dataset.scope; load().catch(errorToast); }));
      lf.querySelector('#lf-lib').addEventListener('change', (e) => { filters.lobby.library_id = e.target.value; load().catch(errorToast); });
      lf.querySelector('#lf-date').addEventListener('change', (e) => { filters.lobby.date = e.target.value; load().catch(errorToast); });
      let t = null;
      lf.querySelector('#lf-q').addEventListener('input', (e) => {
        clearTimeout(t);
        t = setTimeout(() => { filters.lobby.q = e.target.value.trim(); load().catch(errorToast); }, 350);
      });
      lf.querySelector('#lf-clear')?.addEventListener('click', () => { Object.assign(filters.lobby, { library_id: '', date: '', q: '' }); load().catch(errorToast); });
    }

    bindMineChips(el, (k) => { filters.mine = k; load().catch(errorToast); });
    el.querySelectorAll('[data-bstatus]').forEach((b) => b.addEventListener('click', () => { filters.bookings = b.dataset.bstatus; load().catch(errorToast); }));
    el.querySelectorAll('[data-review]').forEach((b) => b.addEventListener('click', () => review(b)));
  }

  await load();
  return {
    // 搜尋框輸入中不要被即時更新打斷
    refresh: () => (document.activeElement?.id === 'lf-q' ? null : load()),
  };
}

function toMin(t) { const [h, m] = t.split(':').map(Number); return h * 60 + m; }
