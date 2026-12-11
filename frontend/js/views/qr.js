// QR Code 入座：掃描座位上的 QR Code 後開啟 #/seat/qr/<token>，確認座位後入座。
import { get } from '../api.js';
import { esc, statusBadge, seatStatus } from '../ui.js';
import { sitDown } from '../actions.js';

export async function mount(el, { state, params, navigate }) {
  const token = params[0];
  document.title = '掃描入座｜政大圖書館座位共享系統';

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
    const label = `${info.library_name} ${seat.seat_no} 號座位`;
    const isAdmin = state.me.user.role === 'admin';
    let action = '';
    if (seat.is_mine) action = `<p class="note">這是你目前使用的座位。</p><a class="btn btn-primary btn-block" href="#/libraries/${info.library_id}">查看座位</a>`;
    else if (isAdmin) action = '<p class="note">館員帳號無法入座。</p>';
    else if (seat.status !== 'available') action = `<p class="note">此座位目前${statusBadge(seatStatus(seat))}，無法入座。</p><a class="btn btn-ghost btn-block" href="#/libraries/${info.library_id}">查看其他空位</a>`;
    else {
      action = `<button class="btn btn-primary btn-block btn-lg" id="qrSit">確認入座</button>`;
      if (state.me.current_seat) action += `<p class="muted small">你目前使用 ${esc(state.me.current_seat.library_name)} ${esc(state.me.current_seat.seat_no)} 號座位，確認後會詢問是否換座。</p>`;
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
      if (res) navigate(`#/libraries/${res.library_id}`);
    });
  }

  await load();
  return { refresh: load };
}
