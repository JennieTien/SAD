// 討論室揪團共用元件：揪團卡片、我的揪團分類、發起揪團表單、加入／退出／取消操作。
// 所有規則由後端判斷（me.can_join 等），前端只負責呈現與確認。
import { get, post } from './api.js';
import { esc, fmtDateTime, openModal, confirmDialog, toast, errorToast, withBusy, emptyState } from './ui.js';

const WEEK = ['日', '一', '二', '三', '四', '五', '六'];
const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));

export function fmtDay(dateStr) {
  const [y, m, d] = dateStr.split('-').map(Number);
  const wd = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
  return `${m}/${d}（${WEEK[wd]}）`;
}
export const fmtWhen = (g) => `${fmtDay(g.activity_date)} ${g.start_time}～${g.end_time}`;

export function pill(label, tone) {
  return `<span class="pill tone-${tone}">${esc(label)}</span>`;
}
export const statusPill = (g) => pill(g.status_label, g.status_tone);
export const venuePill = (g) => pill(g.venue.label, g.venue.tone);


// 人數進度：目前人數 / 最高人數，並標出最低成團門檻
export function memberMeter(g) {
  const pct = Math.min(100, Math.round((g.member_count / g.max_members) * 100));
  const minPct = Math.round((g.min_members / g.max_members) * 100);
  const reached = g.member_count >= g.min_members;
  return `<div class="gmeter" role="meter" aria-valuemin="0" aria-valuemax="${g.max_members}" aria-valuenow="${g.member_count}"
      aria-label="目前 ${g.member_count} 人，最低成團 ${g.min_members} 人，最高 ${g.max_members} 人">
    <div class="gmeter-head"><span><strong class="num">${g.member_count}</strong> / ${g.max_members} 人</span>
      <span class="small ${reached ? 'tone-text-good' : 'muted'}">${reached ? '已達成團門檻' : `還差 ${g.min_members - g.member_count} 人成團`}</span></div>
    <div class="gmeter-track"><span class="gmeter-fill ${reached ? 'ok' : ''}" style="width:${pct}%"></span>
      <i class="gmeter-min" style="left:${minPct}%" title="最低成團 ${g.min_members} 人"></i></div>
    <div class="gmeter-foot small muted"><span>最低成團 ${g.min_members} 人</span><span>最高 ${g.max_members} 人</span></div>
  </div>`;
}

export function groupCard(g, { showJoin = true } = {}) {
  const me = g.me;
  let action = '';
  if (showJoin) {
    if (me.can_join) action = `<button class="btn btn-primary" data-join="${g.group_id}" data-name="${esc(g.group_name)}">我要加入</button>`;
    else if (me.is_member) action = `<a class="btn btn-ghost" href="#/groups/${g.group_id}">${me.can_chat ? '進入群組聊天室' : '我已加入'}</a>`;
    else action = `<button class="btn btn-ghost" disabled title="${esc(me.join_block_reason || '')}">${esc(me.join_block_reason || '無法加入')}</button>`;
  }
  return `
    <article class="card gcard">
      <header class="gcard-head">
        <h3><a href="#/groups/${g.group_id}">${esc(g.group_name)}</a></h3>
        ${statusPill(g)}
      </header>
      <p class="gcard-org small muted">發起人：${esc(g.organizer.name)}${me.is_organizer ? '（我）' : ''}</p>
      <dl class="gcard-info">
        <div><dt>地點</dt><dd>${esc(g.library_name)}・${esc(g.room.room_name)} <span class="muted">${esc(g.room.room_no)}</span></dd></div>
        <div><dt>時間</dt><dd>${fmtWhen(g)}</dd></div>
        <div><dt>招募截止</dt><dd>${fmtDateTime(g.recruitment_deadline)}</dd></div>
        <div><dt>場地</dt><dd>${venuePill(g)}</dd></div>
      </dl>
      ${memberMeter(g)}
      ${g.description ? `<p class="gcard-desc">${esc(g.description)}</p>` : ''}
      <div class="btn-row">
        <a class="btn btn-ghost" href="#/groups/${g.group_id}">查看詳情</a>
        ${action}
      </div>
    </article>`;
}

// 綁定容器內所有「我要加入」按鈕
export function bindJoinButtons(root, { onDone } = {}) {
  root.querySelectorAll('[data-join]').forEach((btn) => btn.addEventListener('click', () =>
    joinGroup(Number(btn.dataset.join), btn.dataset.name, btn).then((r) => r && onDone?.(r))));
}

export async function joinGroup(groupId, name, btn) {
  const ok = await confirmDialog({
    title: '加入揪團', message: `確定要加入「${name}」嗎？\n達到最低成團人數後，系統會自動建立群組聊天室並通知所有成員。`,
    confirmLabel: '確認加入',
  });
  if (!ok) return null;
  return withBusy(btn, async () => {
    try {
      const g = await post(`/groups/${groupId}/join`);
      if (g.formed_now) toast(`「${g.group_name}」已成團！群組聊天室已開放`, 'success', 5000);
      else if (g.status === 'formed') toast('已加入，可以進入群組聊天室', 'success');
      else toast(`已加入，目前 ${g.member_count} 人，還差 ${Math.max(0, g.min_members - g.member_count)} 人成團`, 'success');
      refresh();
      return g;
    } catch (e) { errorToast(e); refresh(); return null; }
  });
}

export async function leaveGroup(g, btn) {
  const ok = await confirmDialog({ title: '退出揪團', message: `確定要退出「${g.group_name}」嗎？`, confirmLabel: '確認退出', danger: true });
  if (!ok) return null;
  return withBusy(btn, async () => {
    try { const r = await post(`/groups/${g.group_id}/leave`); toast('已退出揪團', 'success'); refresh(); return r; }
    catch (e) { errorToast(e); return null; }
  });
}

export async function cancelGroup(g, btn) {
  const ok = await confirmDialog({
    title: '取消揪團',
    message: `確定要取消「${g.group_name}」嗎？\n所有成員都會收到通知，場地預約申請也會一併取消。歷史紀錄與聊天內容會保留。`,
    confirmLabel: '確認取消揪團', danger: true,
  });
  if (!ok) return null;
  return withBusy(btn, async () => {
    try { const r = await post(`/groups/${g.group_id}/cancel`); toast('揪團已取消', 'success'); refresh(); return r; }
    catch (e) { errorToast(e); return null; }
  });
}

// ---------------------------------------------------------------- 我的揪團
export const MINE_FILTERS = [
  ['all', '全部'], ['organized', '我發起的'], ['joined', '我參加的'], ['recruiting', '招募中'],
  ['formed', '已成團'], ['closed', '未成團／已取消'], ['past', '過去的活動'],
];
const MINE_TEST = {
  all: () => true,
  organized: (g) => g.me.is_organizer,
  joined: (g) => !g.me.is_organizer,
  recruiting: (g) => g.status === 'recruiting',
  formed: (g) => g.status === 'formed' && g.phase !== 'ended',
  closed: (g) => g.status === 'failed' || g.status === 'cancelled',
  past: (g) => g.phase === 'ended' && g.status === 'formed',
};

export function myGroupsHtml(items, filter = 'all') {
  const counts = Object.fromEntries(MINE_FILTERS.map(([k]) => [k, items.filter(MINE_TEST[k]).length]));
  const shown = items.filter(MINE_TEST[filter] || MINE_TEST.all);
  return `
    <div class="chips mine-chips" role="group" aria-label="篩選我的揪團">
      ${MINE_FILTERS.map(([k, label]) => `<button type="button" class="chip${k === filter ? ' active' : ''}" data-mine-filter="${k}" aria-pressed="${k === filter}">${label} <span class="num">${counts[k]}</span></button>`).join('')}
    </div>
    ${shown.length ? `<ul class="mine-list">${shown.map(mineRow).join('')}</ul>`
      : emptyState(items.length ? '這個分類沒有揪團' : '你還沒有發起或參加任何揪團，到「揪團大廳」看看吧！')}`;
}

function mineRow(g) {
  return `<li><a class="mine-row" href="#/groups/${g.group_id}">
    <div class="mine-main">
      <strong>${esc(g.group_name)}</strong>
      <span class="small muted">${esc(g.library_name)}・${esc(g.room.room_name)}（${esc(g.room.room_no)}）・${fmtWhen(g)}</span>
    </div>
    <div class="mine-tags">
      ${g.me.is_organizer ? pill('發起人', 'info') : pill('參加者', 'neutral')}
      ${statusPill(g)}
      ${g.status === 'formed' ? venuePill(g) : ''}
      <span class="small muted num">${g.member_count}/${g.max_members} 人</span>
      ${g.me.can_chat ? '<span class="pill tone-good">聊天室</span>' : ''}
    </div>
  </a></li>`;
}

export function bindMineChips(root, onChange) {
  root.querySelectorAll('[data-mine-filter]').forEach((b) => b.addEventListener('click', () => onChange(b.dataset.mineFilter)));
}

// ---------------------------------------------------------------- 發起揪團表單
function timeOptions(meta, selected, { from, to } = {}) {
  const [oh, om] = meta.open_time.split(':').map(Number);
  const [ch, cm] = meta.close_time.split(':').map(Number);
  const out = [];
  for (let t = oh * 60 + om; t <= ch * 60 + cm; t += meta.slot_minutes) {
    const v = `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`;
    if ((from && v < from) || (to && v > to)) continue;
    out.push(`<option value="${v}"${v === selected ? ' selected' : ''}>${v}</option>`);
  }
  return out.join('');
}

function addDays(dateStr, n) {
  const [y, m, d] = dateStr.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + n));
  return dt.toISOString().slice(0, 10);
}

// 預設招募截止：活動前一天 22:00；若已經過去，改為活動開始前 1 小時
function defaultDeadline(date, start, todayStr) {
  if (date > todayStr) return `${addDays(date, -1)}T22:00`;
  const [h, m] = start.split(':').map(Number);
  const t = Math.max(0, h * 60 + m - 60);
  return `${date}T${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`;
}

export async function openCreateForm({ prefill = {}, onCreated } = {}) {
  const meta = await get('/discussion/meta');
  const libs = meta.libraries;
  const p = {
    library_id: prefill.library_id || libs[0]?.library_id,
    room_id: prefill.room_id || '',
    activity_date: prefill.date || addDays(meta.today, 1),
    start_time: prefill.start || '14:00',
    end_time: prefill.end || '17:00',
  };
  const m = openModal({
    title: '發起討論室揪團', wide: true,
    body: `
      <form id="groupForm" class="gform" novalidate>
        <label class="field gform-full"><span>揪團名稱 <span class="req">*</span></span>
          <input name="group_name" maxlength="60" required placeholder="例如：115-2 統計學期末考讀書團" data-autofocus></label>
        <label class="field"><span>目標圖書館 <span class="req">*</span></span>
          <select name="library_id">${libs.map((l) => `<option value="${l.library_id}"${l.library_id === p.library_id ? ' selected' : ''}>${esc(l.name)}（${l.room_count} 間）</option>`).join('')}</select></label>
        <label class="field"><span>日期 <span class="req">*</span></span>
          <input type="date" name="activity_date" value="${p.activity_date}" min="${meta.today}" max="${meta.last_date}" required></label>
        <label class="field"><span>開始時間 <span class="req">*</span></span>
          <select name="start_time">${timeOptions(meta, p.start_time, { to: '21:00' })}</select></label>
        <label class="field"><span>結束時間 <span class="req">*</span></span>
          <select name="end_time">${timeOptions(meta, p.end_time, { from: '09:00' })}</select></label>
        <label class="field"><span>最低成團人數（含發起人） <span class="req">*</span></span>
          <input type="number" name="min_members" min="2" max="${meta.max_members_limit}" value="3" required>
          <span class="small muted">達到此人數才算成團。選定討論室後，系統會依圖書館規定自動帶入該室的最低與最高人數。</span></label>
        <label class="field"><span>最高參與人數 <span class="req">*</span></span>
          <input type="number" name="max_members" min="2" max="${meta.max_members_limit}" value="6" required></label>
        <label class="field gform-full"><span>討論室</span>
          <select name="room_id"><option value="">讓系統推薦（符合人數規定且該時段空閒）</option></select>
          <span class="small" id="roomHint" aria-live="polite"></span></label>
        <label class="field gform-full"><span>招募截止時間 <span class="req">*</span></span>
          <input type="datetime-local" name="recruitment_deadline" required>
          <span class="small muted">截止時仍未達最低人數，揪團會標示為「未成團」並通知已加入的同學。</span></label>
        <label class="field gform-full"><span>活動說明</span>
          <textarea name="description" rows="3" maxlength="500" placeholder="例如：一起準備統計學期末考，互相討論題目。"></textarea></label>
        <p class="note gform-full">你會自動成為第一位團員並計入人數。人數達到最低門檻時，系統會自動建立群組聊天室。
          <strong>成團不代表討論室已預約成功</strong>：成團後請至政大討論室預約系統完成預約。</p>
        <p class="form-error gform-full" id="formError" role="alert" hidden></p>
      </form>`,
    footer: `<button type="button" class="btn btn-ghost" data-close>取消</button>
             <button type="submit" form="groupForm" class="btn btn-primary" id="submitGroup">發起揪團</button>`,
  });
  const form = m.body.querySelector('#groupForm');
  const f = (n) => form.elements[n];
  f('recruitment_deadline').value = defaultDeadline(p.activity_date, p.start_time, meta.today);
  let deadlineTouched = false;
  f('recruitment_deadline').addEventListener('input', () => { deadlineTouched = true; });

  let seq = 0;
  let roomList = [];
  async function refreshRooms() {
    const my = ++seq;
    const hint = m.body.querySelector('#roomHint');
    const lib = f('library_id').value, date = f('activity_date').value;
    const start = f('start_time').value, end = f('end_time').value;
    const maxM = Number(f('max_members').value) || 2;
    const minM = Number(f('min_members').value) || 2;
    if (!deadlineTouched) f('recruitment_deadline').value = defaultDeadline(date, start, meta.today);
    if (!date || start >= end) { hint.textContent = start >= end ? '結束時間必須晚於開始時間' : ''; return; }
    try {
      const q = new URLSearchParams({ library_id: lib, date, start, end });
      const [rooms, rec] = await Promise.all([
        get(`/discussion/rooms?${q}`),
        get(`/discussion/recommend?${q}&max_members=${Math.max(2, maxM)}&min_members=${Math.max(2, minM)}`),
      ]);
      if (my !== seq) return;
      roomList = rooms.rooms;
      const keep = f('room_id').value || String(p.room_id || '');
      p.room_id = '';
      // 人數不符不再停用選項：選了討論室後，系統會自動把人數設成該討論室的規定範圍
      f('room_id').innerHTML = `<option value="">讓系統推薦（符合人數規定且該時段空閒）</option>` + rooms.rooms.map((r) => {
        const bad = !r.slot_available ? '此時段已被占用' : '';
        return `<option value="${r.room_id}"${bad ? ' disabled' : ''}${String(r.room_id) === keep && !bad ? ' selected' : ''}>${esc(r.room_name)}（${esc(r.room_no)}・${r.min_people}～${r.capacity} 人）${bad ? `－${bad}` : ''}</option>`;
      }).join('');
      if (applyRoomLimits()) return;
      const lost = keep && rooms.rooms.find((r) => String(r.room_id) === keep);
      if (lost && !lost.slot_available) {
        hint.className = 'small tone-text-critical';
        hint.textContent = `${lost.room_name}（${lost.room_no}）在 ${start}～${end} 已被占用，請改選時段或其他討論室`;
        // 手機上討論室欄位常在畫面下方，改時間時看不到這段提示：捲到看得見的位置（已在畫面內就不動）
        hint.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        return;
      }
      hint.className = `small ${rec.room ? 'tone-text-good' : 'tone-text-critical'}`;
      hint.textContent = rec.room ? `系統推薦：${rec.message.replace(/^推薦 /, '')}` : rec.message;
    } catch (e) { if (my === seq) { hint.className = 'small tone-text-critical'; hint.textContent = e.message; } }
  }
  // 選定討論室時，依政大圖書館討論空間借用要點自動帶入該室的最低／最高人數，
  // 並把兩個欄位限制在該室範圍內（最低成團人數仍至少 2 人，因為含發起人）。
  let appliedRoom = '';
  function applyRoomLimits() {
    const r = roomList.find((x) => String(x.room_id) === f('room_id').value);
    const lo = r ? Math.max(2, r.min_people) : 2;
    const hi = r ? Math.min(r.capacity, meta.max_members_limit) : meta.max_members_limit;
    ['min_members', 'max_members'].forEach((n) => { f(n).min = lo; f(n).max = hi; });
    const id = r ? String(r.room_id) : '';
    if (r && id !== appliedRoom) { f('min_members').value = lo; f('max_members').value = hi; }
    appliedRoom = id;
    if (!r) return false;
    const hint = m.body.querySelector('#roomHint');
    hint.className = 'small muted';
    hint.textContent = `已指定${r.room_name}：依圖書館規定須 ${r.min_people}～${r.capacity} 人使用，已自動設定最低成團 ${lo} 人、最高 ${hi} 人`;
    return true;
  }
  ['library_id', 'activity_date', 'start_time', 'end_time', 'min_members', 'max_members'].forEach((n) => f(n).addEventListener('change', refreshRooms));
  f('room_id').addEventListener('change', () => { if (!applyRoomLimits()) refreshRooms(); });
  refreshRooms();

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const err = m.body.querySelector('#formError');
    err.hidden = true;
    const dl = f('recruitment_deadline').value;
    const body = {
      group_name: f('group_name').value.trim(),
      library_id: Number(f('library_id').value),
      room_id: f('room_id').value ? Number(f('room_id').value) : null,
      activity_date: f('activity_date').value,
      start_time: f('start_time').value,
      end_time: f('end_time').value,
      min_members: Number(f('min_members').value),
      max_members: Number(f('max_members').value),
      description: f('description').value.trim(),
      recruitment_deadline: dl ? `${dl}:00+08:00` : '',
    };
    const fail = (msg) => {
      err.textContent = msg; err.hidden = false;
      err.scrollIntoView({ block: 'nearest', behavior: 'smooth' });   // 錯誤訊息在表單底部，捲到看得見的位置
    };
    if (!body.group_name) return fail('請填寫揪團名稱');
    if (!body.activity_date) return fail('請選擇日期');
    if (body.start_time >= body.end_time) return fail('結束時間必須晚於開始時間');
    if (body.min_members < 2) return fail('最低成團人數至少 2 人（含發起人）');
    if (body.max_members < body.min_members) return fail('最高參與人數不能少於最低成團人數');
    const chosen = roomList.find((r) => r.room_id === body.room_id);
    if (chosen && body.min_members < chosen.min_people) {
      return fail(`依圖書館規定，${chosen.room_name}須 ${chosen.min_people}～${chosen.capacity} 人使用，最低成團人數不能少於 ${chosen.min_people} 人`);
    }
    if (chosen && body.max_members > chosen.capacity) {
      return fail(`依圖書館規定，${chosen.room_name}最多 ${chosen.capacity} 人使用，最高參與人數不能超過 ${chosen.capacity} 人`);
    }
    if (!dl) return fail('請填寫招募截止時間');
    await withBusy(m.foot.querySelector('#submitGroup'), async () => {
      try {
        const g = await post('/groups', body);
        m.close();
        toast(`已發起「${g.group_name}」，地點：${g.library_name} ${g.room.room_name}`, 'success', 5000);
        refresh();
        onCreated?.(g);
      } catch (e2) { fail(e2.message); }
    });
  });
  return m;
}
