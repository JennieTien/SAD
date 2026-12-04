// 圖書館座位頁：館別切換、座位統計、座位配置圖、座位詳細資訊與操作。
import { get } from '../api.js';
import { esc, STATUS, statusBadge, countdown, elapsed, fmtTime, openModal, crowdMeter, crowdLevel } from '../ui.js';
import { sitDown, goAway, returnSeat, leaveSeat, reportSeat } from '../actions.js';

export async function mount(el, { state, params }) {
  let libs = (await get('/libraries')).libraries;
  let libId = params[0] ? Number(params[0]) : (state.lastLibraryId || libs[0].library_id);
  if (!libs.some((l) => l.library_id === libId)) libId = libs[0].library_id;
  if (!params[0]) history.replaceState(null, '', `#/libraries/${libId}`);
  state.lastLibraryId = libId;

  let data = null;
  let filter = 'all';
  let modal = null;
  let openSeatId = null;

  async function load() {
    const [seatsRes, libsRes] = await Promise.all([get(`/libraries/${libId}/seats`), get('/libraries')]);
    data = seatsRes;
    libs = libsRes.libraries;
    draw();
    if (modal && openSeatId) {
      const seat = data.seats.find((s) => s.seat_id === openSeatId);
      if (seat) fillModal(seat);
    }
  }

  function draw() {
    const lib = data.library;
    const me = state.me;
    document.title = `${lib.name}｜政大圖書館座位共享系統`;
    const cur = me.current_seat;
    let banner = '';
    if (cur && cur.library_id === libId) {
      banner = `<div class="banner banner-${cur.status === 'flagged' ? 'critical' : 'info'}">
        你目前在本館 <strong>${esc(cur.seat_no)} 號座位</strong>（${STATUS[cur.status].label}）
        <button class="btn btn-sm btn-ghost" data-open-seat="${cur.seat_id}">查看我的座位</button></div>`;
    } else if (cur) {
      banner = `<div class="banner banner-info">你目前使用 <strong>${esc(cur.library_name)} ${esc(cur.seat_no)} 號座位</strong>（${STATUS[cur.status].label}）。
        在本館入座會先詢問是否釋出原座位。<a class="btn btn-sm btn-ghost" href="#/libraries/${cur.library_id}">前往${esc(cur.library_name)}</a></div>`;
    }
    const zones = groupZones(data.seats);
    const overdueCount = data.seats.filter((s) => s.can_report).length;

    el.innerHTML = `
      <nav class="lib-tabs" aria-label="切換圖書館">
        ${libs.map((l) => `<a class="lib-tab${l.library_id === libId ? ' active' : ''}" href="#/libraries/${l.library_id}" ${l.library_id === libId ? 'aria-current="page"' : ''}>
          ${esc(l.name.replace('圖書館', ''))}<small>${l.available} 空位・人流 ${crowdLevel(l.crowd_rate).pct}%</small></a>`).join('')}
      </nav>

      <section class="page-head compact">
        <div>
          <h1>${esc(lib.name)}</h1>
          <p class="muted small">座位圖為示範排列，非館內實際平面配置。</p>
        </div>
        ${crowdMeter(lib.crowd_rate)}
      </section>

      <div class="stat-row">
        ${statTile('空位', lib.available, 'available')}
        ${statTile('使用中', lib.occupied, 'occupied')}
        ${statTile('暫離中', lib.away, 'away', lib.away_overdue ? `其中 ${lib.away_overdue} 位已超時` : '')}
        ${statTile('待回座', lib.flagged, 'flagged')}
        <div class="stat-tile"><span class="stat-label">座位總數</span><span class="stat-value num">${lib.total_seats}</span>
          <span class="stat-sub">使用率 ${Math.round(lib.utilization * 100)}%</span></div>
      </div>

      ${banner}

      <section class="card seatmap-card">
        <div class="seatmap-toolbar">
          <div class="legend" aria-label="狀態圖例">
            <span><i class="dot st-bg-available"></i>空位</span>
            <span><i class="dot st-bg-occupied"></i>使用中</span>
            <span><i class="dot st-bg-away"></i>暫離中</span>
            <span><i class="dot st-bg-flagged"></i>待回座</span>
            <span><i class="dot dot-mine"></i>我的座位</span>
          </div>
          <div class="chips" role="group" aria-label="篩選">
            ${chip('all', '全部')}${chip('available', `只看空位`)}${chip('reportable', `可檢舉（${overdueCount}）`)}
          </div>
        </div>
        <div class="seatmap-scroll">
          ${zones.map((z) => zoneGrid(z, lib.layout_cols, filter)).join('')}
        </div>
        <p class="muted small center">點選座位查看詳細資訊與可執行的操作</p>
      </section>`;

    el.querySelectorAll('[data-seat]').forEach((b) => b.addEventListener('click', () => openSeat(Number(b.dataset.seat))));
    el.querySelectorAll('[data-open-seat]').forEach((b) => b.addEventListener('click', () => openSeat(Number(b.dataset.openSeat))));
    el.querySelectorAll('[data-filter]').forEach((b) => b.addEventListener('click', () => { filter = b.dataset.filter; draw(); }));
  }

  function chip(key, label) {
    return `<button type="button" class="chip${filter === key ? ' active' : ''}" data-filter="${key}" aria-pressed="${filter === key}">${label}</button>`;
  }

  function openSeat(seatId) {
    const seat = data.seats.find((s) => s.seat_id === seatId);
    if (!seat) return;
    openSeatId = seatId;
    modal = openModal({ title: '', onClose: () => { modal = null; openSeatId = null; } });
    modal.el.querySelector('.modal').classList.add('sheet');
    fillModal(seat);
  }

  function fillModal(seat) {
    const lib = data.library;
    const me = state.me;
    const isAdmin = me.user.role === 'admin';
    const label = `${lib.name} ${seat.seat_no} 號座位`;
    const rules = data.rules;
    modal.setTitle(label);
    const rows = [];
    rows.push(`<div><dt>狀態</dt><dd>${statusBadge(seat.status)}${seat.is_mine ? ' <span class="pill tone-info">你的座位</span>' : ''}</dd></div>`);
    rows.push(`<div><dt>區域</dt><dd>${esc(seat.zone || '—')}</dd></div>`);
    if (seat.status !== 'available') rows.push(`<div><dt>入座時間</dt><dd>${fmtTime(seat.started_at)}</dd></div>`);
    if (seat.status === 'away' || seat.status === 'flagged') {
      rows.push(`<div><dt>暫離開始</dt><dd>${fmtTime(seat.away_since)}</dd></div>`);
      rows.push(`<div><dt>已暫離</dt><dd>${elapsed(seat.away_elapsed_seconds)}</dd></div>`);
    }
    if (seat.status === 'away' && !seat.is_overdue) {
      rows.push(`<div><dt>暫離剩餘</dt><dd>${countdown(seat.away_remaining_seconds, { refresh: true })}</dd></div>`);
    }
    if (seat.status === 'away' || seat.status === 'flagged') {
      rows.push(`<div><dt>檢舉人數</dt><dd><strong>${seat.report_count}</strong> / ${seat.report_threshold} 人</dd></div>`);
    }
    if (seat.status === 'flagged') {
      rows.push(`<div><dt>回座期限剩餘</dt><dd>${countdown(seat.deadline_remaining_seconds, { refresh: true, cls: 'text-critical' })}</dd></div>`);
    }

    let note = '';
    const buttons = [];
    if (seat.status === 'available') {
      if (isAdmin) note = '館員帳號無法入座。';
      else {
        buttons.push(`<button class="btn btn-primary" data-act="sit">確認入座</button>`);
        if (me.current_seat) note = `你目前使用 ${me.current_seat.library_name} ${me.current_seat.seat_no} 號座位，入座此座位前會先詢問是否釋出原座位。`;
      }
    } else if (seat.is_mine) {
      if (seat.status === 'occupied') buttons.push(`<button class="btn btn-warn" data-act="away">暫離</button>`);
      else buttons.push(`<button class="btn btn-primary" data-act="return">返回座位</button>`);
      buttons.push(`<button class="btn btn-ghost-danger" data-act="leave">離座</button>`);
      if (seat.status === 'flagged') note = `你的座位已收到 ${seat.report_count} 位同學檢舉，請在期限內按「返回座位」，否則座位將被釋出並記違規一次。`;
      else if (seat.status === 'away' && seat.is_overdue) note = '暫離已超過時間，其他同學現在可以檢舉你的座位。';
    } else if (seat.status === 'occupied') {
      note = '此座位有同學正在使用。';
    } else if (seat.status === 'away') {
      if (seat.is_overdue) {
        note = `<strong class="text-critical">已超過暫離時間</strong>。目前 ${seat.report_count} 人檢舉，需要 ${seat.report_threshold} 位不同同學檢舉才會進入待回座。`;
        if (seat.i_reported) note += '<br>你已經檢舉過這個座位。';
        if (seat.can_report) buttons.push(`<button class="btn btn-danger" data-act="report">檢舉超時暫離</button>`);
      } else {
        note = `使用者暫離中，暫離超過 ${rules.away_limit_minutes} 分鐘後才可以檢舉。`;
      }
    } else if (seat.status === 'flagged') {
      note = '此座位已達檢舉門檻，正在等待使用者回座；期限到仍未回座將由系統自動釋出。';
      if (seat.i_reported) note += '<br>你是檢舉人之一。';
    }
    if (isAdmin && seat.status !== 'available') note += `<br><a href="#/admin/seats">前往館員後台管理此座位</a>`;
    if (seat.qr_token && seat.status === 'available' && !isAdmin) {
      note += `<p class="small muted qr-hint">示範：<a href="#/seat/qr/${esc(seat.qr_token)}">模擬掃描此座位的 QR Code</a></p>`;
    }

    modal.setBody(`<dl class="kv kv-modal">${rows.join('')}</dl>${note ? `<div class="note">${note}</div>` : ''}`);
    modal.setFooter(`<button type="button" class="btn btn-ghost" data-close>關閉</button>${buttons.join('')}`);
    modal.foot.querySelectorAll('[data-act]').forEach((b) => b.addEventListener('click', async () => {
      const act = b.dataset.act;
      if (act === 'sit') { const res = await sitDown({ seatId: seat.seat_id, label }); if (res) modal?.close(); }
      if (act === 'away') goAway(seat.session_id, rules);
      if (act === 'return') returnSeat(seat.session_id);
      if (act === 'leave') { await leaveSeat(seat.session_id, label); }
      if (act === 'report') reportSeat(seat.session_id, label, seat.report_threshold);
    }));
  }

  await load();
  return {
    refresh: load,
    destroy() { modal?.close(); },
  };
}

function statTile(label, value, status, sub = '') {
  return `<div class="stat-tile"><span class="stat-label"><i class="dot st-bg-${status}"></i>${label}</span>
    <span class="stat-value num">${value}</span>${sub ? `<span class="stat-sub">${sub}</span>` : '<span class="stat-sub">&nbsp;</span>'}</div>`;
}

function groupZones(seats) {
  const map = new Map();
  for (const s of seats) {
    const key = s.zone || '座位區';
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(s);
  }
  return [...map.entries()].map(([name, list]) => ({ name, seats: list }));
}

// 每兩欄之間留走道，讓座位圖更接近閱覽桌的排列
function zoneGrid(zone, cols, filter) {
  const tracks = [];
  for (let c = 1; c <= cols; c++) {
    tracks.push('minmax(40px, 68px)');
    if (c % 2 === 0 && c < cols) tracks.push('10px');
  }
  const colIndex = (c) => c + Math.floor((c - 1) / 2);
  const minRow = Math.min(...zone.seats.map((s) => s.pos_row));
  return `
    <div class="zone">
      <h3 class="zone-title">${esc(zone.name)}</h3>
      <div class="seat-grid" style="grid-template-columns:${tracks.join(' ')}">
        ${zone.seats.map((s) => seatButton(s, s.pos_row - minRow + 1, colIndex(s.pos_col), filter)).join('')}
      </div>
    </div>`;
}

function seatButton(s, row, col, filter) {
  const meta = STATUS[s.status];
  const short = s.status === 'away' && s.is_overdue ? '超時' : meta.label.replace('使用中', '使用').replace('暫離中', '暫離');
  const dim = (filter === 'available' && s.status !== 'available') || (filter === 'reportable' && !s.can_report);
  const aria = `${s.seat_no} 號座位，${meta.label}${s.is_overdue ? '，已超過暫離時間' : ''}${s.report_count ? `，${s.report_count} 人檢舉` : ''}${s.is_mine ? '，你的座位' : ''}`;
  return `<button type="button" class="seat st-${meta.cls}${s.is_mine ? ' mine' : ''}${s.is_overdue ? ' overdue' : ''}${dim ? ' dim' : ''}"
      style="grid-row:${row};grid-column:${col}" data-seat="${s.seat_id}" aria-label="${esc(aria)}">
      <span class="seat-no">${esc(s.seat_no)}</span>
      <span class="seat-st">${short}</span>
      ${s.is_mine ? '<span class="seat-me" aria-hidden="true">我</span>' : ''}
      ${s.report_count ? `<span class="seat-flag" aria-hidden="true">${s.report_count}</span>` : ''}
    </button>`;
}
