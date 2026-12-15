// 圖書館座位頁：館別切換、座位統計、座位配置圖、座位詳細資訊與操作。
// 有實際平面圖的館（frontend/floorplans/<code>.json）預設以平面圖顯示，座位疊在平面圖的椅子上；
// 平面圖有分區（sections）時，先顯示「選擇區域」，選好再看該區的平面圖（網址 ?section=A）。
// 多樓層的館（plan.floors，例如中正）先選樓層（?floor=2F）再選區域；分區 id 帶樓層（?section=2F-A）。
// 沒有平面圖或資料對不上時使用方格座位圖。
import { get } from '../api.js';
import { esc, STATUS, statusBadge, seatStatus, countdown, elapsed, fmtTime, openModal, crowdMeter, crowdLevel } from '../ui.js';
import { goAway, returnSeat, leaveSeat, reportSeat } from '../actions.js';
import { rememberWantedSeat } from './scan.js';
import {
  releasedBanner, bindReleasedBanner, revokedBanner, dismissRevoked,
  reportResultBanners, bindReportResultBanners, reportResultText,
} from '../components.js';

export async function mount(el, { state, params, navigate }) {
  let libs = (await get('/libraries')).libraries;
  let libId = params[0] ? Number(params[0]) : (state.lastLibraryId || libs[0].library_id);
  if (!libs.some((l) => l.library_id === libId)) libId = libs[0].library_id;
  if (!params[0]) history.replaceState(null, '', `#/libraries/${libId}`);
  state.lastLibraryId = libId;

  let data = null;
  // 首頁「一鍵前往空位」會帶 ?filter=available
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  let filter = ['all', 'available', 'reportable'].includes(q.get('filter')) ? q.get('filter') : 'all';
  let sectionId = (q.get('section') || '').toUpperCase() || null;
  let floorId = (q.get('floor') || '').toUpperCase() || null;
  let modal = null;
  let openSeatId = null;
  let searchText = '';
  let searchMsg = '';
  let plan = null;          // 目前館別的平面圖資料（false = 沒有平面圖）
  let planIssue = '';       // 平面圖與資料庫座位對不上時的說明
  let zoom = null;          // 平面圖縮放比例；null = 尚未依畫面寬度決定
  let centerOnMine = true;  // 第一次顯示平面圖時捲到自己的座位

  async function load() {
    const [seatsRes, libsRes] = await Promise.all([get(`/libraries/${libId}/seats`), get('/libraries')]);
    data = seatsRes;
    libs = libsRes.libraries;
    if (plan === null) {
      plan = (await loadFloorplan(data.library.code)) || false;
      planIssue = plan ? checkPlan(plan, data.seats) : '';
    }
    draw();
    if (modal && openSeatId) {
      const seat = data.seats.find((s) => s.seat_id === openSeatId);
      if (seat) fillModal(seat);
    }
  }

  // 即時更新會整頁重畫；記住目前焦點所在的元件，重畫後放回去，鍵盤使用者才不會被丟回頁首
  function focusKey() {
    const a = document.activeElement;
    if (!a || !el.contains(a)) return null;
    if (a.id) return { sel: `#${a.id}`, caret: a.selectionStart ?? null };
    if (a.dataset.filter) return { sel: `[data-filter="${a.dataset.filter}"]` };
    if (a.dataset.seat) return { sel: `[data-seat="${a.dataset.seat}"]` };
    if (a.dataset.zoom) return { sel: `[data-zoom="${a.dataset.zoom}"]` };
    if (a.dataset.section) return { sel: `.section-card[data-section="${a.dataset.section}"]` };
    if (a.dataset.floor) return { sel: `[data-floor="${a.dataset.floor}"]` };
    return null;
  }

  // ---------------------------------------------------------------- 分區
  const sections = () => (plan && !planIssue && plan.sections) || [];
  const curSection = () => sections().find((s) => s.id === sectionId) || null;
  const isPicking = () => sections().length > 0 && !curSection();
  // 樓層：選了分區就是該區的樓層；否則用網址的 ?floor=、自己座位所在樓層，最後是第一層
  const floors = () => (sections().length && plan.floors) || [];
  function curFloor() {
    const fl = floors();
    if (!fl.length) return null;
    const sec = curSection();
    if (sec) return fl.find((f) => f.id === sec.floor) || fl[0];
    const cur = state.me.current_seat;
    const mine = cur?.library_id === libId ? floorOfNo(data.seats.find((s) => s.seat_id === cur.seat_id)?.seat_no) : null;
    return fl.find((f) => f.id === floorId) || fl.find((f) => f.id === mine) || fl[0];
  }
  function floorOfNo(no) {
    const id = sectionOfNo(no);
    return sections().find((s) => s.id === id)?.floor || null;
  }
  function sectionOfNo(no) {
    if (!plan?.sections) return null;
    if (!plan._secOf) {
      const zoneSec = new Map(plan.sections.flatMap((s) => s.zones.map((z) => [z, s.id])));
      plan._secOf = new Map(plan.seats.map((s) => [s.no, zoneSec.get(s.zone)]));
    }
    return plan._secOf.get(no) || null;
  }
  const seatsShown = () => (curSection() ? data.seats.filter((s) => sectionOfNo(s.seat_no) === sectionId) : data.seats);
  const secById = (id) => sections().find((s) => s.id === id) || { id };
  // 目前要畫的平面圖：分區圖或整館圖（兩者欄位相同，planView 都能畫）
  function viewPlan() {
    const sec = curSection();
    return sec ? { title: `${plan.title} ${secTitle(sec)}`, width: sec.width, height: sec.height, marker: sec.marker, seats: sec.seats, schematic: sec.schematic } : plan;
  }
  // 選擇區域的總覽圖：多樓層時是目前樓層的示意圖與該層座位
  function pickerPlan() {
    const fl = curFloor();
    if (!fl) return plan;
    return { title: `${plan.title} ${fl.name}`, width: fl.width, height: fl.height, schematic: fl.schematic,
      seats: plan.seats.filter((s) => s.floor === fl.id) };
  }
  function pageHash() {
    const qs = new URLSearchParams();
    if (sectionId) qs.set('section', sectionId);
    else if (floorId && floors().length) qs.set('floor', floorId);
    if (filter !== 'all') qs.set('filter', filter);
    const str = qs.toString();
    return `#/libraries/${libId}${str ? '?' + str : ''}`;
  }
  // 切換分區不重新載入頁面；用 pushState 讓瀏覽器「上一頁」可以回到選擇區域
  function goSection(id, { scroll = true } = {}) {
    if (!id && sectionId) floorId = curSection()?.floor || floorId;   // 回到「選擇區域」時停在原本的樓層
    sectionId = id;
    zoom = null;
    centerOnMine = true;
    history.pushState(null, '', pageHash());
    draw();
    if (scroll) el.querySelector('.seatmap-card')?.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }

  // 有平面圖的館只用平面圖（沒有平面圖或資料對不上時才用方格圖）
  const usePlan = () => !!plan && !planIssue && !isPicking();

  function draw() {
    const fk = focusKey();
    // 即時更新整頁重畫時保留平面圖的捲動位置
    const oldScroll = el.querySelector('#planScroll');
    const keepScroll = oldScroll ? [oldScroll.scrollLeft, oldScroll.scrollTop] : null;
    const lib = data.library;
    const me = state.me;
    document.title = `${lib.name}｜政大圖書館座位共享系統`;
    const cur = me.current_seat;
    let banner = '';
    if (cur && cur.library_id === libId) {
      banner = `<div class="banner banner-${cur.report_count ? 'critical' : 'info'}">
        你目前在本館 <strong>${esc(cur.seat_no)} 號座位</strong>（${STATUS[seatStatus(cur)].label}${cur.report_count ? '・已被檢舉' : ''}）
        <button class="btn btn-sm btn-ghost" data-open-seat="${cur.seat_id}">查看我的座位</button></div>`;
      banner += revokedBanner(cur);
    } else if (cur) {
      banner = `<div class="banner banner-info">你目前使用 <strong>${esc(cur.library_name)} ${esc(cur.seat_no)} 號座位</strong>（${STATUS[seatStatus(cur)].label}）。
        在本館入座會先詢問是否釋出原座位。<a class="btn btn-sm btn-ghost" href="#/libraries/${cur.library_id}">前往${esc(cur.library_name)}</a></div>`;
    }
    if (!cur) banner += releasedBanner(me);     // 被檢舉者：座位已被館員釋出
    banner += reportResultBanners(me, libId);   // 檢舉人：本館你檢舉過的座位已處理
    const secs = sections();
    const sec = curSection();
    const picking = isPicking();
    const shown = seatsShown();
    const zones = groupZones(shown);
    const overdueCount = shown.filter((s) => s.can_report).length;
    const mySeatNo = cur?.library_id === libId ? data.seats.find((s) => s.seat_id === cur.seat_id)?.seat_no : null;
    const mineHere = !!mySeatNo && (!sec || sectionOfNo(mySeatNo) === sec.id);

    el.innerHTML = `
      <nav class="lib-tabs" aria-label="切換圖書館">
        ${libs.map((l) => `<a class="lib-tab${l.library_id === libId ? ' active' : ''}" href="#/libraries/${l.library_id}" ${l.library_id === libId ? 'aria-current="page"' : ''}>
          ${esc(l.name.replace('圖書館', ''))}<small>${l.available} 空位・人流 ${crowdLevel(l.crowd_rate).pct}%</small></a>`).join('')}
      </nav>

      <section class="page-head compact">
        <div>
          <h1>${esc(lib.name)}</h1>
          <p class="muted small">${plan && !planIssue
    ? `座位圖依「${esc(plan.title)}平面配置圖」繪製，共 ${plan.seats.length} 個座位${floors().length > 1
      ? `，分為 ${floors().map((f) => f.name).join('、')} ${floors().length} 層樓、${secs.length} 區`
      : floors().length ? `，位於 ${floors()[0].name}，分為 ${secs.map((s) => s.label || s.id).join('、')} ${secs.length} 區`
      : secs.length ? `，分為 ${secs.map((s) => s.id).join('、')} ${secs.length} 區` : ''}。`
    : '座位圖為示範排列，非館內實際平面配置。'}</p>
        </div>
        ${crowdMeter(lib.crowd_rate)}
      </section>

      <div class="stat-row">
        ${statTile('空位', lib.available, 'available')}
        ${statTile('使用中', lib.occupied, 'occupied')}
        ${statTile('暫離中', lib.away - lib.away_overdue, 'away', `${data.rules.away_limit_minutes} 分鐘內`)}
        ${statTile('可檢舉', lib.away_overdue, 'reportable', lib.reported ? `${lib.reported} 位已通報館員` : `暫離超過 ${data.rules.away_limit_minutes} 分鐘`)}
        <div class="stat-tile"><span class="stat-label">座位總數</span><span class="stat-value num">${lib.total_seats}</span>
          <span class="stat-sub">使用率 ${Math.round(lib.utilization * 100)}%</span></div>
      </div>

      ${banner}

      <section class="card seatmap-card">
        ${picking ? `<div class="section-head">
          <h2>選擇區域</h2>
          <p class="muted small">先選${floors().length > 1 ? '樓層與' : '要去的'}區域，再查看該區的座位平面圖${mySeatNo ? `；你的座位在 <strong>${esc(secTitle(secById(sectionOfNo(mySeatNo))))}</strong>` : ''}</p>
        </div>
        ${floors().length > 1 ? floorTabs(floors(), curFloor(), data.seats, floorOfNo) : ''}` : ''}
        ${secs.length && !picking ? sectionNav(secs.filter((s) => s.floor === sec.floor), sec, data.seats, sectionOfNo) : ''}
        ${picking ? '' : `<div class="seatmap-toolbar">
          <div class="legend" aria-label="狀態圖例">
            <span><i class="dot st-bg-available"></i>空位</span>
            <span><i class="dot st-bg-occupied"></i>使用中</span>
            <span><i class="dot st-bg-away"></i>暫離中</span>
            <span><i class="dot st-bg-reportable"></i>可檢舉</span>
            <span><i class="dot dot-mine"></i>我的座位</span>
          </div>
          <div class="chips" role="group" aria-label="篩選座位">
            ${chip('all', '全部')}${chip('available', `只看空位`)}${chip('reportable', `可檢舉（${overdueCount}）`)}
          </div>
        </div>`}
        <form class="seat-search" id="seatSearchForm" role="search" aria-label="搜尋座位">
          <label class="sr-only" for="seatSearch">輸入座位編號</label>
          <input id="seatSearch" name="q" inputmode="numeric" autocomplete="off" enterkeyhint="search"
            placeholder="輸入座位編號，例如 12" value="${esc(searchText)}" aria-describedby="seatSearchMsg">
          <button class="btn btn-ghost" type="submit">找座位</button>
        </form>
        <p class="seat-search-msg" id="seatSearchMsg" role="status" aria-live="polite">${esc(searchMsg)}</p>
        ${planIssue ? `<p class="note small">${esc(planIssue)}</p>` : ''}
        ${plan && !planIssue && !picking ? `
        <div class="plan-bar">
          ${usePlan() ? `<div class="zoom-ctl" role="group" aria-label="縮放平面圖">
            <button type="button" class="icon-btn" data-zoom="out" aria-label="縮小">−</button>
            <span class="zoom-label num" id="zoomLabel"></span>
            <button type="button" class="icon-btn" data-zoom="in" aria-label="放大">＋</button>
            <button type="button" class="btn btn-sm btn-ghost" data-zoom="fit">全圖</button>
            ${mineHere ? '<button type="button" class="btn btn-sm btn-ghost" data-zoom="mine">我的座位</button>' : ''}
          </div>` : ''}
        </div>` : ''}
        ${picking ? sectionPicker(pickerPlan(), secs.filter((s) => !curFloor() || s.floor === curFloor().id), data.seats, sectionOfNo, mySeatNo, libId)
    : usePlan() ? planView(viewPlan(), shown, filter, markerSizes(plan)) : `<div class="seatmap-scroll">
          ${zones.map((z) => zoneGrid(z, lib.layout_cols, filter)).join('')}
        </div>`}
        <p class="muted small center">${picking
    ? '點選區域卡片或總覽圖上的區域，進入該區的座位平面圖'
    : usePlan()
      ? '點選平面圖上的座位查看詳細資訊；用「＋／−」縮放，拖曳或捲動查看'
      : '點選座位查看詳細資訊與可執行的操作'}</p>
      </section>`;

    el.querySelectorAll('[data-seat]').forEach((b) => b.addEventListener('click', () => openSeat(Number(b.dataset.seat))));
    el.querySelectorAll('[data-open-seat]').forEach((b) => b.addEventListener('click', () => openSeat(Number(b.dataset.openSeat))));
    bindReportResultBanners(el);
    bindReleasedBanner(el);
    el.querySelectorAll('[data-dismiss-revoked]').forEach((b) => b.addEventListener('click', () => {
      const box = b.closest('[data-revoked]');
      dismissRevoked(Number(box.dataset.revoked));
      box.remove();
    }));
    el.querySelectorAll('[data-filter]').forEach((b) => b.addEventListener('click', () => {
      filter = b.dataset.filter;
      // 網址同步篩選條件，重新整理或分享連結時保持一致
      history.replaceState(null, '', pageHash());
      draw();
    }));
    el.querySelectorAll('[data-floor]').forEach((b) => b.addEventListener('click', () => {
      floorId = b.dataset.floor;
      history.replaceState(null, '', pageHash());
      draw();
    }));
    el.querySelectorAll('[data-section]').forEach((b) => b.addEventListener('click', (e) => {
      e.preventDefault();
      goSection(b.dataset.section || null);
    }));
    const input = el.querySelector('#seatSearch');
    input.addEventListener('input', () => { searchText = input.value; });
    el.querySelector('#seatSearchForm').addEventListener('submit', (e) => { e.preventDefault(); searchSeat(input.value); });
    el.querySelectorAll('[data-zoom]').forEach((b) => b.addEventListener('click', () => {
      const z = b.dataset.zoom;
      if (z === 'in') applyZoom(nextZoom(zoom, +1));
      if (z === 'out') applyZoom(nextZoom(zoom, -1));
      if (z === 'fit') applyZoom(fitZoom());
      if (z === 'mine') { applyZoom(Math.max(zoom, 1)); scrollToSeat(cur.seat_id); }
    }));

    if (usePlan()) {
      const sc = el.querySelector('#planScroll');
      enableDragPan(sc);
      enablePinchZoom(sc);
      if (zoom === null) {
        applyZoom(defaultZoom(sc.clientWidth), { keepCenter: false });
        if (centerOnMine && mineHere) scrollToSeat(cur.seat_id, 'auto');
      } else {
        applyZoom(zoom, { keepCenter: false });
        if (keepScroll) [sc.scrollLeft, sc.scrollTop] = keepScroll;
      }
      centerOnMine = false;
    }

    if (fk && !modal) {
      const target = el.querySelector(fk.sel);
      target?.focus({ preventScroll: true });
      if (target && fk.caret != null && target.setSelectionRange) target.setSelectionRange(fk.caret, fk.caret);
    }
  }

  function searchSeat(raw) {
    searchText = raw;
    const no = normalizeSeatNo(raw);
    const say = (text, tone = '') => {
      searchMsg = text;
      const msgEl = el.querySelector('#seatSearchMsg');   // 切換分區會重畫，每次重新取得
      msgEl.textContent = text; msgEl.className = `seat-search-msg ${tone ? 'tone-text-' + tone : ''}`; };
    if (!no) { say('請輸入座位編號', 'critical'); el.querySelector('#seatSearch').focus(); return; }
    const seat = data.seats.find((s) => normalizeSeatNo(s.seat_no) === no);
    if (!seat) {
      const nums = data.seats.map((s) => Number(s.seat_no)).filter(Number.isFinite);
      const range = nums.length ? `（本館座位編號 ${Math.min(...nums)}～${Math.max(...nums)}）` : '';
      say(`${data.library.name}沒有「${raw.trim()}」號座位${range}`, 'critical');
      el.querySelector('#seatSearch').focus();
      return;
    }
    const secId = sectionOfNo(seat.seat_no);
    if (sections().length && secId && secId !== sectionId) goSection(secId, { scroll: false });   // 座位在別區：先切到該區
    say(`已找到 ${seat.seat_no} 號座位（${secId ? secTitle(secById(secId)) + '・' : ''}${STATUS[seatStatus(seat)].label}${seat.zone ? '・' + seat.zone : ''}）`);
    if (usePlan() && zoom < 1) applyZoom(1);
    const btn = el.querySelector(`[data-seat="${seat.seat_id}"]`);
    if (btn) {
      btn.scrollIntoView({ block: 'center', inline: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      btn.classList.add('found');
      setTimeout(() => el.querySelector(`[data-seat="${seat.seat_id}"]`)?.classList.remove('found'), 2400);
      btn.focus({ preventScroll: true });
    }
    openSeat(seat.seat_id);
  }

  // ---------------------------------------------------------------- 平面圖縮放
  function fitZoom() {
    const sc = el.querySelector('#planScroll');
    return Math.min(ZOOMS[ZOOMS.length - 1], Math.max(ZOOMS[0], (sc.clientWidth - 4) / viewPlan().width));
  }
  // 放得下時放大到符合寬度（最多 200%）；整館圖在桌機上縮小到符合寬度；
  // 手機至少 100%（標記約 20px，手指好點），超出的部分用捲動查看
  function defaultZoom(width) {
    // 分區圖：用「最寬的那一區」決定比例，四區的座位標記在畫面上一樣大
    const widest = curSection() ? Math.max(...sections().map((s) => s.width)) : viewPlan().width;
    const fit = (width - 4) / widest;
    if (fit >= 1) return Math.min(fit, AUTO_ZOOM_MAX);
    return width >= 700 && fit >= 0.5 ? fit : 1;
  }
  function applyZoom(z, { keepCenter = true } = {}) {
    const sc = el.querySelector('#planScroll');
    const box = sc?.querySelector('.plan');
    if (!box) return;
    const old = zoom || z;
    const cx = (sc.scrollLeft + sc.clientWidth / 2) / old;
    const cy = (sc.scrollTop + sc.clientHeight / 2) / old;
    zoom = z;
    const vp = viewPlan();
    box.style.width = `${vp.width * z}px`;
    box.style.height = `${vp.height * z}px`;
    box.style.setProperty('--z', z);
    box.classList.toggle('show-no', z >= 0.95);   // 縮小時只看顏色，放大才顯示編號
    if (keepCenter) {
      sc.scrollLeft = cx * z - sc.clientWidth / 2;
      sc.scrollTop = cy * z - sc.clientHeight / 2;
    }
    const label = el.querySelector('#zoomLabel');
    if (label) label.textContent = `${Math.round(z * 100)}%`;
    el.querySelector('[data-zoom="in"]')?.toggleAttribute('disabled', z >= ZOOMS[ZOOMS.length - 1] - 0.001);
    el.querySelector('[data-zoom="out"]')?.toggleAttribute('disabled', z <= ZOOMS[0] + 0.001);
  }
  // 以畫面上某一點（相對 sc 左上角）為中心縮放：那一點下方的平面圖位置保持不動
  function zoomAt(z, x, y) {
    const sc = el.querySelector('#planScroll');
    if (!sc || zoom === null) return;
    z = Math.min(ZOOMS[ZOOMS.length - 1], Math.max(ZOOMS[0], z));
    const px = (sc.scrollLeft + x) / zoom;
    const py = (sc.scrollTop + y) / zoom;
    applyZoom(z, { keepCenter: false });
    sc.scrollLeft = px * z - x;
    sc.scrollTop = py * z - y;
  }
  // 手機兩指捏合縮放（同時可平移）＋ 觸控板捏合／Ctrl+滾輪。每次重畫都是新元素，事件不會累積。
  function enablePinchZoom(sc) {
    let pinch = null;      // { dist, z, px, py }：開始時兩指距離、比例、兩指中點下的平面圖座標
    let pending = null;
    let raf = 0;
    const mid = (t) => {
      const r = sc.getBoundingClientRect();
      return { x: (t[0].clientX + t[1].clientX) / 2 - r.left, y: (t[0].clientY + t[1].clientY) / 2 - r.top };
    };
    const dist = (t) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY) || 1;
    const flush = () => {
      raf = 0;
      if (!pending || !pinch) return;
      const { x, y, d } = pending;
      const z = Math.min(ZOOMS[ZOOMS.length - 1], Math.max(ZOOMS[0], pinch.z * d / pinch.dist));
      applyZoom(z, { keepCenter: false });
      sc.scrollLeft = pinch.px * z - x;   // 讓一開始捏住的那一點跟著手指走
      sc.scrollTop = pinch.py * z - y;
    };
    sc.addEventListener('touchstart', (e) => {
      if (e.touches.length !== 2 || zoom === null) return;
      const m = mid(e.touches);
      pinch = { dist: dist(e.touches), z: zoom, px: (sc.scrollLeft + m.x) / zoom, py: (sc.scrollTop + m.y) / zoom };
      e.preventDefault();
    }, { passive: false });
    sc.addEventListener('touchmove', (e) => {
      if (!pinch || e.touches.length !== 2) return;
      e.preventDefault();
      pending = { ...mid(e.touches), d: dist(e.touches) };
      if (!raf) raf = requestAnimationFrame(flush);
    }, { passive: false });
    const end = (e) => { if (e.touches.length < 2) { pinch = null; pending = null; } };
    sc.addEventListener('touchend', end);
    sc.addEventListener('touchcancel', end);
    // 觸控板捏合在瀏覽器裡會變成 ctrlKey 的 wheel 事件
    sc.addEventListener('wheel', (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      const r = sc.getBoundingClientRect();
      zoomAt(zoom * Math.exp(-e.deltaY * 0.01), e.clientX - r.left, e.clientY - r.top);
    }, { passive: false });
  }
  function scrollToSeat(seatId, behavior = 'smooth') {
    const sc = el.querySelector('#planScroll');
    const btn = el.querySelector(`[data-seat="${seatId}"]`);
    if (!sc || !btn) return;
    const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    sc.scrollTo({
      left: btn.offsetLeft + btn.offsetWidth / 2 - sc.clientWidth / 2,
      top: btn.offsetTop + btn.offsetHeight / 2 - sc.clientHeight / 2,
      behavior: reduce ? 'auto' : behavior,
    });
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
    rows.push(`<div><dt>狀態</dt><dd>${statusBadge(seatStatus(seat))}${seat.is_mine ? ' <span class="pill tone-info">你的座位</span>' : ''}</dd></div>`);
    rows.push(`<div><dt>區域</dt><dd>${esc(seat.zone || '—')}</dd></div>`);
    if (seat.status !== 'available') rows.push(`<div><dt>入座時間</dt><dd>${fmtTime(seat.started_at)}</dd></div>`);
    if (seat.status === 'away') {
      rows.push(`<div><dt>暫離開始</dt><dd>${fmtTime(seat.away_since)}</dd></div>`);
      rows.push(`<div><dt>已暫離</dt><dd>${elapsed(seat.away_elapsed_seconds)}</dd></div>`);
    }
    if (seat.status === 'away' && !seat.is_overdue) {
      rows.push(`<div><dt>暫離剩餘</dt><dd>${countdown(seat.away_remaining_seconds, { refresh: true })}</dd></div>`);
    }
    if (seat.status === 'away' && seat.is_overdue) {
      rows.push(`<div><dt>檢舉</dt><dd>${seat.report_count ? '<strong class="text-critical">已通報館員，等待處理</strong>' : '尚無人檢舉'}</dd></div>`);
    }

    let note = '';
    const buttons = [];
    if (seat.status === 'available') {
      if (isAdmin) note = '館員帳號無法入座。';
      else {
        buttons.push(`<button class="btn btn-primary" data-act="sit">掃描 QR Code 入座</button>`);
        note = '入座必須掃描座位桌上的 QR Code。系統會以掃描到的座位為準。';
        if (me.current_seat) note += `<br>你目前使用 ${me.current_seat.library_name} ${me.current_seat.seat_no} 號座位，入座前會先詢問是否釋出原座位。`;
      }
    } else if (seat.is_mine) {
      if (seat.status === 'occupied') buttons.push(`<button class="btn btn-warn" data-act="away">暫離</button>`);
      else buttons.push(`<button class="btn btn-primary" data-act="return">返回座位</button>`);
      buttons.push(`<button class="btn btn-ghost-danger" data-act="leave">離座</button>`);
      if (seat.report_count) note = '你的座位已被同學檢舉，館員將前往處理。請儘快按「返回座位」，館員收走物品並確認後座位會被釋出並記違規一次。';
      else if (me.current_seat?.seat_id === seat.seat_id && me.current_seat.report_revoked) {
        note = '<strong class="text-good">檢舉不成立</strong>：館員已確認你在座位上，檢舉已撤銷，座位保留給你、維持使用中，不記違規。';
      }
      else if (seat.status === 'away' && seat.is_overdue) note = '暫離已超過時間，其他同學現在可以檢舉你的座位。';
    } else if (seat.status === 'occupied') {
      note = '此座位有同學正在使用。';
    } else if (seat.status === 'away') {
      if (seat.is_overdue) {
        if (seat.report_count) {
          note = seat.i_reported
            ? '你已經檢舉過這個座位，館員將前往收走物品，確認後座位就會釋出。'
            : '已有同學檢舉此座位，館員將前往處理，確認後座位就會釋出。';
        } else {
          note = `<strong class="text-critical">已超過暫離時間</strong>。檢舉後會通知館內工作人員到場，收走物品並確認後才會釋出座位。`;
          if (seat.i_reported) note += '<br>你已經檢舉過這個座位。';
        }
        if (seat.can_report) buttons.push(`<button class="btn btn-danger" data-act="report">檢舉超時暫離</button>`);
      } else {
        note = `使用者暫離中，暫離超過 ${rules.away_limit_minutes} 分鐘後才可以檢舉。`;
      }
    }
    // 被檢舉者：這是你原本使用、已被館員釋出的座位
    if (!me.current_seat && me.seat_released?.seat_id === seat.seat_id) {
      note = '<strong class="text-critical">你的座位已被釋出</strong>：暫離超時並被檢舉，館員已收走物品並釋出此座位，違規次數 +1。物品請洽圖書館櫃台。'
        + (note ? `<br>${note}` : '');
    }
    // 檢舉人：此座位上你最近的檢舉已處理（釋出後座位已是空位；不成立時座位仍由原使用者使用）
    const handled = (me.report_results || []).find((r) => r.seat_id === seat.seat_id);
    if (handled && (handled.result === 'released' ? seat.status === 'available' : seat.i_reported)) {
      note = `<strong class="text-good">你的檢舉已處理${handled.result === 'released' ? '・座位已釋出' : '・檢舉不成立'}</strong>：${reportResultText(handled)}`
        + (note ? `<br>${note}` : '');
    }
    if (isAdmin && seat.status !== 'available') note +=`<br><a href="#/admin/seats">前往館員後台管理此座位</a>`;

    modal.setBody(`<dl class="kv kv-modal">${rows.join('')}</dl>${note ? `<div class="note">${note}</div>` : ''}`);
    modal.setFooter(`<button type="button" class="btn btn-ghost" data-close>關閉</button>${buttons.join('')}`);
    modal.foot.querySelectorAll('[data-act]').forEach((b) => b.addEventListener('click', async () => {
      const act = b.dataset.act;
      if (act === 'sit') {
        // 不能直接入座：記下想坐的座位，開啟掃描畫面強制掃描 QR Code
        rememberWantedSeat({ seat_id: seat.seat_id, seat_no: seat.seat_no, library_id: libId, library_name: lib.name });
        modal?.close();
        navigate(`#/scan/${seat.seat_id}`);
      }
      if (act === 'away') goAway(seat.session_id, rules);
      if (act === 'return') returnSeat(seat.session_id);
      if (act === 'leave') { await leaveSeat(seat.session_id, label); }
      if (act === 'report') reportSeat(seat.session_id, label);
    }));
  }

  await load();
  // 首頁「你的檢舉已處理・座位已釋出」的「前往入座」會帶 ?seat=座位編號：直接定位並打開該座位
  if (q.get('seat')) searchSeat(q.get('seat'));
  return {
    refresh: load,
    destroy() { modal?.close(); },
  };
}

// ---------------------------------------------------------------- 平面圖
const ZOOMS = [0.3, 0.45, 0.6, 0.8, 1, 1.25, 1.6, 2, 2.5, 3];
const AUTO_ZOOM_MAX = 2;   // 一開始自動符合寬度最多放到 200%；「全圖」、按鈕、手勢可到 300%
// 座位標記大小（原圖像素）：盡量大方便點選，但不能和相鄰座位重疊。
// 多數座位間距 22px → 20px；少數靠很近的（最近 16px）自動縮小，保留 2px 間隙。
const MARKER_MAX = 20;
const MARKER_MIN = 14;
const planCache = new Map();
const sizeCache = new WeakMap();

function markerSizes(p) {
  if (!sizeCache.has(p)) {
    const sizes = new Map(p.seats.map((a) => {
      let nn = Infinity;
      for (const b of p.seats) if (b !== a) nn = Math.min(nn, Math.max(Math.abs(a.x - b.x), Math.abs(a.y - b.y)));
      return [a.no, Math.max(MARKER_MIN, Math.min(MARKER_MAX, nn - 2))];
    }));
    sizeCache.set(p, sizes);
  }
  return sizeCache.get(p);
}

export function loadFloorplan(code) {
  if (!code) return Promise.resolve(null);
  if (!planCache.has(code)) {
    planCache.set(code, fetch(`/floorplans/${encodeURIComponent(code)}.json`)
      .then((r) => (r.ok ? r.json() : null)).catch(() => null));
  }
  return planCache.get(code);
}

// 平面圖與資料庫座位必須一一對應；對不上（通常是還沒重建示範資料）時改用方格圖並提示
function checkPlan(p, seats) {
  const planNos = new Set(p.seats.map((s) => s.no));
  const missing = seats.filter((s) => !planNos.has(s.seat_no)).length;
  if (missing || seats.length !== p.seats.length) {
    return `平面圖有 ${p.seats.length} 個座位，但目前資料庫有 ${seats.length} 個，暫時以方格圖顯示。`
      + '請在 backend 執行「python -m app.seed --reset」重建示範資料。';
  }
  return '';
}

function nextZoom(z, dir) {
  if (dir > 0) return ZOOMS.find((v) => v > z + 0.001) ?? ZOOMS[ZOOMS.length - 1];
  return [...ZOOMS].reverse().find((v) => v < z - 0.001) ?? ZOOMS[0];
}

// 分區圖重新排版過，所有標記一樣大（p.marker）；整館圖則依與鄰座的距離決定大小（sizes）
function planView(p, seats, filter, sizes = markerSizes(p)) {
  const pos = new Map(p.seats.map((s) => [s.no, s]));
  const pct = (v, total) => `${((v / total) * 100).toFixed(3)}%`;
  const markers = seats.map((s) => {
    const c = pos.get(s.seat_no);
    const m = p.marker || sizes.get(s.seat_no);
    const style = `left:${pct(c.x - m / 2, p.width)};top:${pct(c.y - m / 2, p.height)};`
      + `width:${pct(m, p.width)};height:${pct(m, p.height)}`;
    return seatMarker(s, style, filter);
  }).join('');
  const base = p.schematic
    ? schematicSvg(p)
    : `<img src="${esc(p.image)}" alt="${esc(p.title)}平面配置圖" width="${p.width}" height="${p.height}" draggable="false">`;
  return `
    <div class="plan-scroll" id="planScroll">
      <div class="plan${p.schematic ? ' is-schematic' : ''}" style="width:${p.width}px;height:${p.height}px">
        ${base}
        ${markers}
      </div>
    </div>`;
}

// 簡易示意圖：只畫外牆、房間、書架（相鄰的已合併成一塊）與桌子，全部用淡色，讓彩色的座位標記最醒目。
// 座標同原圖像素，所以座位位置不變。顏色由 CSS 的 .sv-* 類別決定，深色模式自動切換。
function schematicSvg(p) {
  const sc = p.schematic;
  const pts = (list) => list.map(([x, y]) => `${x},${y}`).join(' ');
  const rect = (r, cls, rx = 3) => `<rect class="${cls}" x="${r.x}" y="${r.y}" width="${r.w}" height="${r.h}" rx="${rx}"/>`;
  const text = (x, y, t, { size = 17, cls = 'sv-label', vertical = false } = {}) => (vertical
    ? `<text class="${cls}" x="${x}" y="${y}" font-size="${size}" writing-mode="vertical-rl" text-anchor="middle" dominant-baseline="central">${esc(t)}</text>`
    : `<text class="${cls}" x="${x}" y="${y}" font-size="${size}" text-anchor="middle" dominant-baseline="central">${esc(t)}</text>`);

  const areas = (sc.areas || []).map((a) => rect(a, `sv-area sv-area-${a.kind}`, 6)).join('');
  const rooms = (sc.rooms || []).map((r) => {
    const cls = `sv-room sv-room-${r.kind}`;
    const shape = r.path ? `<polygon class="${cls}" points="${pts(r.path)}"/>` : rect(r, cls, 4);
    const size = r.kind === 'seminar' ? 22 : 18;
    const [cx, cy] = r.label_at || [r.x + r.w / 2, r.y + r.h / 2];
    return shape + text(cx, cy, r.label, { size, cls: `sv-room-label sv-room-label-${r.kind}` });
  }).join('');
  const shelves = (sc.shelves || []).map((s) => rect(s, 'sv-shelf', 3)).join('');
  const tables = (sc.tables || []).map((t) => (t.round
    ? `<ellipse class="sv-table" cx="${t.x + t.w / 2}" cy="${t.y + t.h / 2}" rx="${t.w / 2}" ry="${t.h / 2}"/>`
    : rect(t, 'sv-table', 3))).join('');
  const labels = (sc.labels || []).map((l) => text(l.x, l.y, l.text, { size: l.size || 18, cls: `sv-label${l.kind ? ' sv-label-' + l.kind : ''}`, vertical: l.vertical })).join('');
  const voids = (sc.voids || []).map((v) => `<polygon class="sv-void" points="${pts(v)}"/>`).join('');   // 館內挖空（天井）

  // 分區圖沒有外牆輪廓，改用 floors（各切塊的範圍）當地板：先畫所有切塊的粗框線，再把地板蓋上去，
  // 相鄰切塊之間的接縫就被蓋掉，只留下整體外框（例如 L 形）
  const floor = sc.outline
    ? `<polygon class="sv-floor" points="${pts(sc.outline)}"/>`
    : (sc.floors || []).map((f) => rect(f, 'sv-block-line', 0)).join('')
      + (sc.floors || []).map((f) => rect(f, 'sv-floor', 0)).join('');
  const outline = sc.outline ? `<polygon class="sv-outline" points="${pts(sc.outline)}"/>` : '';
  return `<svg class="schematic" viewBox="0 0 ${p.width} ${p.height}" role="img" aria-label="${esc(p.title)}座位示意圖">
    ${floor}
    ${areas}${rooms}${shelves}${tables}${voids}
    ${outline}
    ${labels}
  </svg>`;
}

// ---------------------------------------------------------------- 分區
// 分區名稱：多樓層的館帶樓層（「2F A 區」），否則「A 區」
function secTitle(sec) {
  return sec.floor ? `${sec.floor} ${sec.label} 區` : `${sec.id} 區`;
}
const secBadge = (sec) => sec.label || sec.id;

function sectionCounts(sec, seats, sectionOfNo) {
  const list = seats.filter((s) => sectionOfNo(s.seat_no) === sec.id);
  return { total: list.length, available: list.filter((s) => s.status === 'available').length };
}

// 選擇區域：總覽圖（可點選區域）＋區域卡片
function sectionPicker(p, secs, seats, sectionOfNo, mySeatNo, libId) {
  const mySec = mySeatNo ? sectionOfNo(mySeatNo) : null;
  const seatOf = new Map(seats.map((s) => [s.seat_no, s]));
  const seatCls = (s) => (!s ? 'occupied' : STATUS[seatStatus(s)]?.cls || 'occupied');
  // 總覽圖上的座位只是小圓點（不能點），讓人看出哪一區比較空（多樓層時 p.seats 只有目前樓層）
  const dots = p.seats.map((s) => `<circle class="ov-seat ov-${seatCls(seatOf.get(s.no))}" cx="${s.x}" cy="${s.y}" r="7"/>`).join('');
  const regions = secs.map((sec) => {
    const c = sectionCounts(sec, seats, sectionOfNo);
    const big = sec.regions.reduce((a, r) => ((r[2] - r[0]) * (r[3] - r[1]) > (a[2] - a[0]) * (a[3] - a[1]) ? r : a));
    const [cx, cy] = sec.tag || [(big[0] + big[2]) / 2, (big[1] + big[3]) / 2];
    return `<a class="ov-region sec-${sec.color}" href="#/libraries/${libId}?section=${sec.id}" data-section="${sec.id}"
        aria-label="${esc(secTitle(sec))} ${esc(sec.name)}，空位 ${c.available} ／ ${c.total}">
      ${(sec.outlines || []).map((poly) => `<polygon points="${poly.map(([x, y]) => `${x},${y}`).join(' ')}"/>`).join('')}
      <g class="ov-tag" transform="translate(${cx} ${cy})">
        <circle r="44"/><text dominant-baseline="central" text-anchor="middle">${esc(secBadge(sec))}</text>
      </g>
    </a>`;
  }).join('');
  const cards = secs.map((sec) => {
    const c = sectionCounts(sec, seats, sectionOfNo);
    const pctAvail = c.total ? Math.round((c.available / c.total) * 100) : 0;
    return `<a class="section-card sec-${sec.color}" href="#/libraries/${libId}?section=${sec.id}" data-section="${sec.id}">
      <span class="sec-badge" aria-hidden="true">${esc(secBadge(sec))}</span>
      <span class="sec-body">
        <strong>${esc(secTitle(sec))}・${esc(sec.name)}</strong>
        <span class="small muted">${esc(sec.desc)}</span>
        <span class="sec-meter" aria-hidden="true"><i style="width:${pctAvail}%"></i></span>
        <span class="small"><b class="num">${c.available}</b> 空位 ／ ${c.total} 席${mySec === sec.id ? ' <span class="pill tone-info">你的座位在這區</span>' : ''}</span>
      </span>
    </a>`;
  }).join('');
  return `
    <div class="section-picker">
      <div class="section-cards">${cards}</div>
      <div class="overview">
        <div class="overview-map plan is-schematic" style="aspect-ratio:${p.width} / ${p.height}">
          ${schematicSvg(p)}
          <svg class="overview-layer" viewBox="0 0 ${p.width} ${p.height}" aria-label="${esc(p.title)}分區總覽">${dots}${regions}</svg>
        </div>
      </div>
    </div>`;
}

// 樓層切換（多樓層的館在「選擇區域」上方）
function floorTabs(fls, cur, seats, floorOfNo) {
  return `<div class="floor-tabs" role="group" aria-label="選擇樓層">
    ${fls.map((f) => {
    const list = seats.filter((s) => floorOfNo(s.seat_no) === f.id);
    const avail = list.filter((s) => s.status === 'available').length;
    const on = f.id === cur.id;
    return `<button type="button" class="floor-tab${on ? ' active' : ''}" data-floor="${esc(f.id)}" aria-pressed="${on}">
        <strong>${esc(f.name)}</strong><small>${avail} 空位 ／ ${list.length} 席</small></button>`;
  }).join('')}
  </div>
  ${cur.desc ? `<p class="floor-desc muted small">${esc(cur.name)}：${esc(cur.desc)}</p>` : ''}`;
}

// 分區圖上方的區域切換列
function sectionNav(secs, sec, seats, sectionOfNo) {
  return `<nav class="section-nav" aria-label="切換區域">
    <button type="button" class="btn btn-sm btn-ghost" data-section="">← 所有區域</button>
    <div class="section-tabs">
      ${secs.map((s) => {
    const c = sectionCounts(s, seats, sectionOfNo);
    const on = s.id === sec.id;
    return `<button type="button" class="section-tab sec-${s.color}${on ? ' active' : ''}" data-section="${s.id}" ${on ? 'aria-current="true"' : ''}>
          <span class="sec-badge" aria-hidden="true">${esc(secBadge(s))}</span>${esc(s.name)}<small>${c.available} 空位</small></button>`;
  }).join('')}
    </div>
  </nav>`;
}

function seatMarker(s, style, filter) {
  const meta = STATUS[seatStatus(s)];
  const dim = (filter === 'available' && s.status !== 'available') || (filter === 'reportable' && !s.can_report);
  const aria = `${s.seat_no} 號座位，${s.zone ? s.zone + '，' : ''}${meta.label}${s.is_overdue ? '，已超過暫離時間' : ''}`
    + `${s.report_count ? '，已通報館員' : ''}${s.is_mine ? '，你的座位' : ''}`;
  return `<button type="button" class="pseat st-${meta.cls}${s.is_mine ? ' mine' : ''}${s.report_count ? ' reported' : ''}${dim ? ' dim' : ''}"
    style="${style}" data-seat="${s.seat_id}" aria-label="${esc(aria)}" title="${esc(aria)}"><span aria-hidden="true">${esc(s.seat_no)}</span></button>`;
}

// 滑鼠拖曳平移（觸控裝置本來就能用手指捲動）。每次重畫都是新的元素，事件掛在元素本身，不會累積。
function enableDragPan(sc) {
  let start = null;
  let moved = false;
  sc.addEventListener('pointerdown', (e) => {
    if (e.pointerType !== 'mouse' || e.button !== 0) return;
    start = { x: e.clientX, y: e.clientY, l: sc.scrollLeft, t: sc.scrollTop, id: e.pointerId };
    moved = false;
  });
  sc.addEventListener('pointermove', (e) => {
    if (!start) return;
    const dx = e.clientX - start.x, dy = e.clientY - start.y;
    if (!moved && Math.hypot(dx, dy) < 5) return;
    if (!moved) { moved = true; sc.setPointerCapture?.(start.id); sc.classList.add('dragging'); }
    sc.scrollLeft = start.l - dx;
    sc.scrollTop = start.t - dy;
  });
  const end = () => { start = null; sc.classList.remove('dragging'); };
  sc.addEventListener('pointerup', end);
  sc.addEventListener('pointercancel', end);
  // 拖曳結束時不要觸發座位的點擊
  sc.addEventListener('click', (e) => { if (moved) { e.stopPropagation(); e.preventDefault(); moved = false; } }, true);
}


function statTile(label, value, status, sub = '') {
  return `<div class="stat-tile"><span class="stat-label"><i class="dot st-bg-${status}"></i>${label}</span>
    <span class="stat-value num">${value}</span>${sub ? `<span class="stat-sub">${sub}</span>` : '<span class="stat-sub">&nbsp;</span>'}</div>`;
}

// 座位編號正規化：去空白與「號」字、全形數字轉半形、去掉前導 0，英文不分大小寫（「０１２號」→「12」）
export function normalizeSeatNo(v) {
  const s = String(v ?? '').trim()
    .replace(/[０-９Ａ-Ｚａ-ｚ]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xFEE0))
    .replace(/\s+/g, '').replace(/號$/, '').replace(/^#/, '').toUpperCase();
  return s.replace(/^0+(?=\d)/, '');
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
      <h2 class="zone-title">${esc(zone.name)}</h2>
      <div class="seat-grid" style="grid-template-columns:${tracks.join(' ')}">
        ${zone.seats.map((s) => seatButton(s, s.pos_row - minRow + 1, colIndex(s.pos_col), filter)).join('')}
      </div>
    </div>`;
}

function seatButton(s, row, col, filter) {
  const meta = STATUS[seatStatus(s)];
  const short = meta.label.replace('使用中', '使用').replace('暫離中', '暫離');
  const dim = (filter === 'available' && s.status !== 'available') || (filter === 'reportable' && !s.can_report);
  const aria = `${s.seat_no} 號座位，${meta.label}${s.is_overdue ? '，已超過暫離時間' : ''}${s.report_count ? '，已通報館員' : ''}${s.is_mine ? '，你的座位' : ''}`;
  return `<button type="button" class="seat st-${meta.cls}${s.is_mine ? ' mine' : ''}${dim ? ' dim' : ''}"
      style="grid-row:${row};grid-column:${col}" data-seat="${s.seat_id}" aria-label="${esc(aria)}">
      <span class="seat-no">${esc(s.seat_no)}</span>
      <span class="seat-st">${short}</span>
      ${s.is_mine ? '<span class="seat-me" aria-hidden="true">我</span>' : ''}
      ${s.report_count ? '<span class="seat-flag" aria-hidden="true" title="已通報館員">!</span>' : ''}
    </button>`;
}
