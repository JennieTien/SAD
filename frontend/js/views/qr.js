// QR Code 入座：掃描座位上的 QR Code 後開啟 #/seat/qr/<token>，確認座位後入座。
// 入座成功後留在此頁，顯示「入座成功」與我的座位卡片（暫離／返回座位／離座），
// 之後暫離倒數、被檢舉等狀態變化都會透過 app:refresh 即時更新。
import { get } from '../api.js';
import { esc, statusBadge, seatStatus } from '../ui.js';
import { sitDown } from '../actions.js';
import { mySeatCard, bindMySeatCard } from '../components.js';

export async function mount(el, { state, params, reloadMe }) {
  const token = params[0];
  document.title = '掃描入座｜政大圖書館座位共享系統';
  let justSat = false;   // 本頁剛完成入座：顯示成功畫面

  async function load() {
    let info;
    try {
      info = await get(`/seats/qr/${encodeURIComponent(token)}`);
    } catch (e) {
      if (e.status === 401) throw e;
      el.innerHTML = `<div class="card narrow center"><h1>QR Code 無效</h1><p class="muted">${esc(e.message)}</p>
        <div class="btn-row"><a class="btn btn-primary" href="#/scan">重新掃描</a><a class="btn btn-ghost" href="#/">回首頁</a></div></div>`;
      return;
    }
    const seat = info.seat;
    const me = state.me;
    const label = `${info.library_name} ${seat.seat_no} 號座位`;

    // 已是自己的座位：顯示入座成功／我的座位，並直接提供暫離、返回座位、離座
    if (seat.is_mine && me.current_seat?.seat_id === seat.seat_id) {
      el.innerHTML = `
        <div class="narrow qr-done">
          <div class="card qr-card qr-success" role="status">
            <div class="qr-check" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="40" height="40"><path fill="currentColor" d="M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z"/></svg>
            </div>
            <p class="eyebrow">QR Code 掃描入座</p>
            <h1 data-autofocus tabindex="-1">${justSat ? '入座成功' : '這是你目前的座位'}</h1>
            <p>${esc(info.library_name)}・<strong>${esc(seat.seat_no)}</strong> 號座位</p>
            <p class="muted small">暫時離開請按「暫離」，座位會保留 ${me.rules.away_limit_minutes} 分鐘；結束使用請按「離座」釋出座位。</p>
          </div>
          <div id="mySeat">${mySeatCard(me)}</div>
          <div class="btn-row center"><a class="btn btn-ghost" href="#/">回首頁</a></div>
        </div>`;
      bindMySeatCard(el, me);
      return;
    }

    const isAdmin = me.user.role === 'admin';
    let action = '';
    if (seat.is_mine) action = `<p class="note">這是你目前使用的座位。</p><a class="btn btn-primary btn-block" href="#/libraries/${info.library_id}">查看座位</a>`;
    else if (isAdmin) action = '<p class="note">館員帳號無法入座。</p>';
    else if (seat.status !== 'available') action = `<p class="note">此座位目前${statusBadge(seatStatus(seat))}，無法入座。</p><a class="btn btn-ghost btn-block" href="#/libraries/${info.library_id}">查看其他空位</a>`;
    else {
      action = `<button class="btn btn-primary btn-block btn-lg" id="qrSit">確認入座</button>`;
      if (me.current_seat) action += `<p class="muted small">你目前使用 ${esc(me.current_seat.library_name)} ${esc(me.current_seat.seat_no)} 號座位，確認後會詢問是否換座。</p>`;
    }
    el.innerHTML = `
      <div class="card narrow qr-card">
        <p class="eyebrow">QR Code 掃描入座</p>
        <h1>${esc(info.library_name)}</h1>
        <div class="qr-seat"><span class="seat-no-big">${esc(seat.seat_no)}</span><span>號座位</span></div>
        <p>${statusBadge(seatStatus(seat))} <span class="muted small">${esc(seat.zone || '')}</span></p>
        <p class="muted small">請確認座位編號與圖書館名稱與現場一致。</p>
        ${action}
      </div>`;
    el.querySelector('#qrSit')?.addEventListener('click', async () => {
      const res = await sitDown({ qrToken: token, label });
      if (!res) return;
      justSat = true;
      await reloadMe().catch(() => null);
      await load();
    });
  }

  await load();
  return { refresh: load };
}
