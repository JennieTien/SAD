// 可重複使用的畫面元件：我的座位卡片。
import { esc, statusBadge, seatStatus, countdown, elapsed, fmtTime } from './ui.js';
import { goAway, returnSeat, leaveSeat } from './actions.js';

// 被檢舉者：「檢舉不成立」橫幅（首頁頂端、座位卡片共用）
export function revokedBanner(cur) {
  if (!revokedNotice(cur)) return '';
  return `<div class="banner banner-good" role="status" data-revoked="${cur.report_revoked.report_id}">
      <strong>檢舉不成立</strong>館員已確認你在 ${esc(cur.library_name)} ${esc(cur.seat_no)} 號座位上，檢舉已撤銷，座位保留給你、維持使用中，不記違規。
      <button type="button" class="btn btn-sm btn-ghost" data-dismiss-revoked>知道了</button></div>`;
}

// showNotices：是否在卡片內顯示「檢舉不成立／座位已釋出」（首頁已在頁首顯示時傳 false，避免重複）
export function mySeatCard(me, { compact = false, showNotices = true } = {}) {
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
      ${showNotices ? releasedBanner(me) : ''}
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
      ? `<div class="timer timer-over"><span>已暫離</span>${elapsed(cur.away_elapsed_seconds)}<small>已超過 ${rules.away_limit_minutes} 分鐘，其他同學可以檢舉</small></div>`
      : `<div class="timer timer-away"><span>暫離中，剩餘</span>${countdown(cur.away_remaining_seconds, { refresh: true })}
           <small>開始於 ${fmtTime(cur.away_since)}・已暫離 ${elapsed(cur.away_elapsed_seconds, { cls: 'inline' })}</small></div>`;
    if (cur.report_count > 0) {
      alert = `<div class="banner banner-critical" role="alert"><strong>你的座位已被同學檢舉</strong>
        館員將前往處理，請儘快返回座位。館員收走物品並確認後，座位會被釋出並記違規一次。</div>`;
    }
  }
  if (!alert && showNotices) alert = revokedBanner(cur);
  const buttons = [];
  if (cur.status === 'occupied') buttons.push(`<button class="btn btn-warn" data-act="away">暫離</button>`);
  if (cur.status === 'away') buttons.push(`<button class="btn btn-primary" data-act="return">返回座位</button>`);
  buttons.push(`<button class="btn btn-ghost-danger" data-act="leave">離座</button>`);
  if (!compact) buttons.push(`<a class="btn btn-ghost" href="#/libraries/${cur.library_id}">查看座位圖</a>`);

  return `<div class="card myseat myseat-${seatStatus(cur)}">
    <div class="myseat-head">
      <h2 class="card-title">我的座位</h2>${statusBadge(seatStatus(cur))}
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

// 「檢舉不成立」提示：按「知道了」後同一筆檢舉不再顯示（記在本機）
const REVOKED_KEY = 'seenRevokedReports';
function seenRevoked() {
  try { return JSON.parse(localStorage.getItem(REVOKED_KEY) || '[]'); } catch { return []; }
}
export function revokedNotice(cur) {
  const r = cur?.report_revoked;
  return !!r && !seenRevoked().includes(r.report_id);
}
export function dismissRevoked(reportId) {
  const ids = seenRevoked().filter((x) => x !== reportId).concat(reportId).slice(-50);
  try { localStorage.setItem(REVOKED_KEY, JSON.stringify(ids)); } catch { /* 無法儲存時只隱藏本次 */ }
}

// 被檢舉者：「座位已釋出」橫幅（檢舉成立、館員收走物品並釋出座位；按「知道了」後不再顯示）
const RELEASED_KEY = 'seenSeatReleases';
export function releasedBanner(me) {
  const r = me?.seat_released;
  if (!r) return '';
  let seen = [];
  try { seen = JSON.parse(localStorage.getItem(RELEASED_KEY) || '[]'); } catch { /* 忽略 */ }
  if (seen.includes(r.session_id)) return '';
  return `<div class="banner banner-critical" role="alert" data-released="${r.session_id}">
      <strong>你的座位已被釋出</strong>你在 ${esc(r.library_name)} ${esc(r.seat_no)} 號座位暫離超時並被檢舉，
      館員已收走物品並釋出座位，違規次數 +1。物品請洽圖書館櫃台。
      <a class="btn btn-sm btn-ghost" href="#/profile/violations">查看違規紀錄</a>
      <button type="button" class="btn btn-sm btn-ghost" data-dismiss-released>知道了</button></div>`;
}
export function bindReleasedBanner(root) {
  root.querySelectorAll('[data-dismiss-released]').forEach((b) => b.addEventListener('click', () => {
    const box = b.closest('[data-released]');
    let seen = [];
    try { seen = JSON.parse(localStorage.getItem(RELEASED_KEY) || '[]'); } catch { /* 忽略 */ }
    seen = seen.filter((x) => x !== Number(box.dataset.released)).concat(Number(box.dataset.released)).slice(-50);
    try { localStorage.setItem(RELEASED_KEY, JSON.stringify(seen)); } catch { /* 只隱藏本次 */ }
    box.remove();
  }));
}

// 檢舉人：「你的檢舉已處理」提示（按「知道了」後不再顯示）
const RESULT_KEY = 'seenReportResults';
function seenResults() {
  try { return JSON.parse(localStorage.getItem(RESULT_KEY) || '[]'); } catch { return []; }
}
export function unseenReportResults(me) {
  const seen = seenResults();
  return (me?.report_results || []).filter((r) => !seen.includes(r.report_id));
}
export function dismissReportResult(reportId) {
  const ids = seenResults().filter((x) => x !== reportId).concat(reportId).slice(-50);
  try { localStorage.setItem(RESULT_KEY, JSON.stringify(ids)); } catch { /* 無法儲存時只隱藏本次 */ }
}
export function reportResultText(r) {
  return r.result === 'released'
    ? '館員已收走物品並釋出座位，現在可以入座。'
    : '館員到現場確認被檢舉者已回座，檢舉不成立，座位保留給原使用者、維持使用中。';
}
export function reportResultBanners(me, libraryId = null) {
  return unseenReportResults(me)
    .filter((r) => libraryId == null || r.library_id === libraryId)
    .map((r) => `<div class="banner banner-${r.result === 'released' ? 'good' : 'info'}" role="status" data-report-result="${r.report_id}">
      <strong>你的檢舉已處理${r.result === 'released' ? '・座位已釋出' : '・檢舉不成立'}</strong>
      ${esc(r.library_name)} ${esc(r.seat_no)} 號座位：${reportResultText(r)}
      ${r.result === 'released' && libraryId == null
        ? `<a class="btn btn-sm btn-primary" href="#/libraries/${r.library_id}?seat=${encodeURIComponent(r.seat_no)}">前往入座</a>` : ''}
      <button type="button" class="btn btn-sm btn-ghost" data-dismiss-result>知道了</button></div>`).join('');
}
export function bindReportResultBanners(root) {
  root.querySelectorAll('[data-dismiss-result]').forEach((b) => b.addEventListener('click', () => {
    const box = b.closest('[data-report-result]');
    dismissReportResult(Number(box.dataset.reportResult));
    box.remove();
  }));
}

export function bindMySeatCard(root, me) {
  bindReleasedBanner(root);
  root.querySelectorAll('[data-dismiss-revoked]').forEach((b) => b.addEventListener('click', () => {
    const banner = b.closest('[data-revoked]');
    dismissRevoked(Number(banner.dataset.revoked));
    banner.remove();
  }));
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
