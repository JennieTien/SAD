// 可重複使用的畫面元件：我的座位卡片。
import { esc, statusBadge, countdown, elapsed, fmtTime } from './ui.js';
import { goAway, returnSeat, leaveSeat } from './actions.js';

export function mySeatCard(me, { compact = false } = {}) {
  const cur = me.current_seat;
  const rules = me.rules;
  if (me.user.role === 'admin') {
    return `<div class="card myseat"><h2 class="card-title">管理員帳號</h2>
      <p class="muted">館員帳號不能入座。可至管理後台查看所有座位與檢舉。</p>
      <a class="btn btn-primary" href="#/admin">前往館員後台</a></div>`;
  }
  if (!cur) {
    return `<div class="card myseat">
      <h2 class="card-title">我的座位</h2>
      <p class="myseat-empty">目前沒有使用中的座位</p>
      <p class="muted small">選擇一間圖書館並點選綠色空位即可入座；也可以掃描座位上的 QR Code。</p>
      <a class="btn btn-ghost btn-block" href="#/scan">掃描 QR Code 入座</a>
    </div>`;
  }
  const label = `${cur.library_name} ${cur.seat_no} 號座位`;
  let timer = '';
  let alert = '';
  if (cur.status === 'away') {
    timer = cur.is_overdue
      ? `<div class="timer timer-over"><span>已暫離</span>${elapsed(cur.away_elapsed_seconds)}<small>已超過暫離時間，其他同學可以檢舉</small></div>`
      : `<div class="timer timer-away"><span>暫離中，剩餘</span>${countdown(cur.away_remaining_seconds, { refresh: true })}
           <small>開始於 ${fmtTime(cur.away_since)}・已暫離 ${elapsed(cur.away_elapsed_seconds, { cls: 'inline' })}</small></div>`;
    if (cur.report_count > 0) {
      alert = `<p class="inline-alert tone-warn">已有 ${cur.report_count} 人檢舉（門檻 ${cur.report_threshold} 人）</p>`;
    }
  } else if (cur.status === 'flagged') {
    alert = `<div class="banner banner-critical" role="alert"><strong>你的座位已經收到 ${cur.report_count} 位同學檢舉</strong>
      請於 ${rules.return_deadline_minutes} 分鐘內返回座位，否則系統將自動釋出座位並記違規一次。</div>`;
    timer = `<div class="timer timer-flagged"><span>回座期限剩餘</span>${countdown(cur.deadline_remaining_seconds, { refresh: true })}
      <small>暫離開始 ${fmtTime(cur.away_since)}</small></div>`;
  }
  const buttons = [];
  if (cur.status === 'occupied') buttons.push(`<button class="btn btn-warn" data-act="away">暫離</button>`);
  if (cur.status === 'away' || cur.status === 'flagged') buttons.push(`<button class="btn btn-primary" data-act="return">返回座位</button>`);
  buttons.push(`<button class="btn btn-ghost-danger" data-act="leave">離座</button>`);
  if (!compact) buttons.push(`<a class="btn btn-ghost" href="#/libraries/${cur.library_id}">查看座位圖</a>`);

  return `<div class="card myseat myseat-${cur.status}">
    <div class="myseat-head">
      <h2 class="card-title">我的座位</h2>${statusBadge(cur.status)}
    </div>
    ${alert}
    <dl class="kv">
      <div><dt>圖書館</dt><dd>${esc(cur.library_name)}</dd></div>
      <div><dt>座位</dt><dd><strong class="seat-no-big">${esc(cur.seat_no)}</strong> 號</dd></div>
      <div><dt>入座時間</dt><dd>${fmtTime(cur.started_at)}</dd></div>
    </dl>
    ${timer}
    <div class="btn-row" data-session="${cur.session_id}" data-label="${esc(label)}">${buttons.join('')}</div>
  </div>`;
}

export function bindMySeatCard(root, me) {
  const row = root.querySelector('.myseat .btn-row[data-session]');
  if (!row) return;
  const sid = Number(row.dataset.session);
  row.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.dataset.act;
    if (act === 'away') goAway(sid, me.rules);
    if (act === 'return') returnSeat(sid);
    if (act === 'leave') leaveSeat(sid, row.dataset.label);
  });
}
