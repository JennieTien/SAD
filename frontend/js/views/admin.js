// 館員管理後台：座位管理、檢舉管理、統計報表、館員操作紀錄。
import { get, post } from '../api.js';
import {
  esc, statusBadge, countdown, elapsed, fmtDateTime, fmtTime, reportBadge, REPORT_STATUS, ACTION_LABELS,
  END_REASON, openModal, confirmDialog, toast, errorToast, emptyState, withBusy,
} from '../ui.js';

const TABS = [['seats', '座位管理'], ['reports', '檢舉管理'], ['stats', '統計報表'], ['logs', '館員操作紀錄']];

export async function mount(el, { state, params, navigate }) {
  const tab = TABS.some(([k]) => k === params[0]) ? params[0] : 'seats';
  document.title = `${TABS.find(([k]) => k === tab)[1]}｜館員管理後台`;
  const ui = { libId: state.adminLibId || null, seatFilter: 'inuse', reportStatus: '', reportLib: '' };
  let detailModal = null;
  let detailId = null;

  async function load() {
    let body = '';
    if (tab === 'seats') body = await seatsTab();
    if (tab === 'reports') body = await reportsTab();
    if (tab === 'stats') body = await statsTab();
    if (tab === 'logs') body = await logsTab();
    el.innerHTML = `
      <section class="page-head admin-head">
        <div><p class="eyebrow">Admin Dashboard</p><h1>館員管理後台</h1></div>
        ${state.me.rules.demo_mode ? '<button class="btn btn-sm btn-ghost" id="reseed" title="清空並重建示範資料">重建示範資料</button>' : ''}
      </section>
      <nav class="tabs" aria-label="後台分頁">
        ${TABS.map(([k, label]) => `<a class="tab${k === tab ? ' active' : ''}" href="#/admin/${k}" ${k === tab ? 'aria-current="page"' : ''}>${label}</a>`).join('')}
      </nav>
      <section class="tab-body">${body}</section>`;
    bind();
    if (detailModal && detailId) fillDetail(detailId);
  }

  // ------------------------------------------------------------ 座位管理
  async function seatsTab() {
    const all = await get('/admin/seats');
    if (!ui.libId) ui.libId = all.libraries[0].library_id;
    const lib = all.libraries.find((l) => l.library_id === ui.libId) || all.libraries[0];
    const filters = {
      inuse: (s) => s.status !== 'available', all: () => true,
      away: (s) => s.status === 'away', overdue: (s) => s.is_overdue && s.status === 'away', flagged: (s) => s.status === 'flagged',
    };
    const seats = lib.seats.filter(filters[ui.seatFilter]);
    const chip = (k, label) => `<button class="chip${ui.seatFilter === k ? ' active' : ''}" data-seatfilter="${k}" aria-pressed="${ui.seatFilter === k}">${label}</button>`;
    return `
      <div class="lib-tabs" role="tablist">
        ${all.libraries.map((l) => `<button class="lib-tab${l.library_id === lib.library_id ? ' active' : ''}" data-lib="${l.library_id}">
          ${esc(l.name.replace('圖書館', ''))}<small>${l.flagged ? `${l.flagged} 待回座` : `${l.available} 空位`}</small></button>`).join('')}
      </div>
      <div class="stat-row">
        ${tile('空位', lib.available, 'available')}${tile('使用中', lib.occupied, 'occupied')}
        ${tile('暫離中', lib.away, 'away', `超時 ${lib.away_overdue}`)}${tile('待回座', lib.flagged, 'flagged')}
        <div class="stat-tile"><span class="stat-label">使用率</span><span class="stat-value num">${Math.round(lib.utilization * 100)}%</span><span class="stat-sub">共 ${lib.total_seats} 席・人流量 ${Math.round(lib.crowd_rate * 100)}%</span></div>
      </div>
      <div class="card">
        <div class="section-head">
          <h2 class="card-title">${esc(lib.name)}座位</h2>
          <div class="chips">${chip('inuse', '使用中的座位')}${chip('overdue', '暫離超時')}${chip('flagged', '待回座')}${chip('all', '全部座位')}</div>
        </div>
        ${seats.length ? `<div class="table-wrap"><table class="table table-seats">
          <thead><tr><th>座位</th><th>狀態</th><th>目前使用者</th><th>入座</th><th>暫離時間</th><th>回座倒數</th><th>檢舉</th><th class="right">操作</th></tr></thead>
          <tbody>${seats.map((s) => seatRow(s, all.demo_mode)).join('')}</tbody>
        </table></div>` : emptyState('沒有符合條件的座位')}
      </div>`;
  }

  function seatRow(s, demo) {
    const away = s.status === 'away' || s.status === 'flagged'
      ? `${elapsed(s.away_elapsed_seconds)}${s.is_overdue ? ' <span class="pill tone-critical">超時</span>' : ''}` : '—';
    const deadline = s.status === 'flagged' ? countdown(s.deadline_remaining_seconds, { refresh: true, cls: 'text-critical' }) : '—';
    const ops = [];
    if (s.status !== 'available') ops.push(`<button class="btn btn-sm btn-ghost-danger" data-release="${s.seat_id}" data-label="${esc(s.seat_no)} 號（${esc(s.user?.name || '')}）">釋出</button>`);
    if (demo && s.status === 'away' && !s.is_overdue) ops.push(`<button class="btn btn-sm btn-ghost" data-ff="${s.session_id}" data-min="31" title="示範工具：將暫離時間往前推 31 分鐘">快轉 31 分</button>`);
    if (demo && s.status === 'flagged') ops.push(`<button class="btn btn-sm btn-ghost" data-ff="${s.session_id}" data-min="16" title="示範工具：將回座期限往前推 16 分鐘">快轉 16 分</button>`);
    ops.push(`<button class="btn btn-sm btn-ghost" data-qr="${esc(s.qr_token)}" data-label="${esc(s.seat_no)}">QR</button>`);
    return `<tr>
      <td><strong>${esc(s.seat_no)}</strong> 號<div class="small muted">${esc(s.zone || '')}</div></td>
      <td>${statusBadge(s.status)}</td>
      <td>${s.user ? `${esc(s.user.name)}<div class="small muted">${esc(s.user.student_no)}</div>` : '—'}</td>
      <td>${s.started_at ? fmtTime(s.started_at) : '—'}</td>
      <td>${away}</td>
      <td>${deadline}</td>
      <td>${s.status === 'away' || s.status === 'flagged' ? `${s.report_count} / ${s.report_threshold}` : '—'}</td>
      <td class="right nowrap">${ops.join(' ')}</td>
    </tr>`;
  }

  // ------------------------------------------------------------ 檢舉管理
  async function reportsTab() {
    const qs = new URLSearchParams();
    if (ui.reportStatus) qs.set('status', ui.reportStatus);
    if (ui.reportLib) qs.set('library_id', ui.reportLib);
    const [{ items, report_threshold }, { libraries }] = await Promise.all([
      get(`/admin/reports?${qs}`), get('/libraries')]);
    return `
      <div class="card">
        <div class="section-head">
          <h2 class="card-title">檢舉紀錄 <span class="muted small">（${items.length} 筆）</span></h2>
          <div class="filters">
            <label class="inline-field">狀態
              <select id="fStatus"><option value="">全部</option>
                ${Object.entries(REPORT_STATUS).map(([k, v]) => `<option value="${k}" ${ui.reportStatus === k ? 'selected' : ''}>${v.label}</option>`).join('')}
              </select></label>
            <label class="inline-field">圖書館
              <select id="fLib"><option value="">全部</option>
                ${libraries.map((l) => `<option value="${l.library_id}" ${String(ui.reportLib) === String(l.library_id) ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}
              </select></label>
          </div>
        </div>
        ${items.length ? `<div class="table-wrap"><table class="table">
          <thead><tr><th>編號</th><th>檢舉時間</th><th>圖書館／座位</th><th>被檢舉者</th><th>檢舉者</th><th>狀態</th><th>門檻</th><th>覆核</th><th class="right">操作</th></tr></thead>
          <tbody>${items.map((r) => `<tr>
            <td>#${r.report_id}</td><td>${fmtDateTime(r.created_at)}</td>
            <td>${esc(r.library_name)}<div class="small muted">${esc(r.seat_no)} 號</div></td>
            <td>${esc(r.owner_name)}<div class="small muted">${esc(r.owner_student_no)}</div></td>
            <td>${esc(r.reporter_name)}<div class="small muted">${esc(r.reporter_student_no)}</div></td>
            <td>${reportBadge(r.status)}</td>
            <td>${r.threshold_reached ? `<span class="pill tone-serious">已達 ${report_threshold}</span>` : `<span class="muted small">${r.active_report_count}/${report_threshold}</span>`}</td>
            <td>${r.review_action ? `<span class="small">${r.review_action === 'revoke' ? '已撤銷' : '已確認'}・${esc(r.reviewer_name || '')}</span>` : '<span class="muted small">未覆核</span>'}</td>
            <td class="right"><button class="btn btn-sm btn-ghost" data-detail="${r.report_id}">詳細</button></td>
          </tr>`).join('')}</tbody></table></div>` : emptyState('沒有符合條件的檢舉')}
      </div>`;
  }

  function openDetail(id) {
    detailId = id;
    detailModal = openModal({ title: `檢舉 #${id}`, wide: true, body: '<div class="loading-block"><span class="spinner"></span>載入中…</div>',
      onClose: () => { detailModal = null; detailId = null; } });
    fillDetail(id);
  }

  async function fillDetail(id) {
    let d;
    try { d = await get(`/admin/reports/${id}`); } catch (e) { errorToast(e); detailModal?.close(); return; }
    if (!detailModal) return;
    const r = d.report, s = d.session;
    const canAct = r.status !== 'revoked';
    detailModal.setBody(`
      <div class="grid-2">
        <div>
          <h3 class="sub-title">檢舉資訊</h3>
          <dl class="kv">
            <div><dt>檢舉編號</dt><dd>#${r.report_id}</dd></div>
            <div><dt>圖書館／座位</dt><dd>${esc(r.library_name)} ${esc(r.seat_no)} 號</dd></div>
            <div><dt>檢舉者</dt><dd>${esc(r.reporter_name)}（${esc(r.reporter_student_no)}）</dd></div>
            <div><dt>檢舉時間</dt><dd>${fmtDateTime(r.created_at)}</dd></div>
            <div><dt>狀態</dt><dd>${reportBadge(r.status)}</dd></div>
            ${r.review_action ? `<div><dt>覆核</dt><dd>${r.review_action === 'revoke' ? '撤銷' : '確認'}・${esc(r.reviewer_name || '')}・${fmtDateTime(r.reviewed_at)}${r.review_note ? `<br><span class="small">${esc(r.review_note)}</span>` : ''}</dd></div>` : ''}
          </dl>
        </div>
        <div>
          <h3 class="sub-title">被檢舉的座位紀錄</h3>
          <dl class="kv">
            <div><dt>使用者</dt><dd>${esc(r.owner_name)}（${esc(r.owner_student_no)}）</dd></div>
            <div><dt>目前狀態</dt><dd>${s.status === 'ended' ? `<span class="pill tone-neutral">已結束・${END_REASON[s.end_reason] || ''}</span>` : statusBadge(s.status)}</dd></div>
            <div><dt>入座時間</dt><dd>${fmtDateTime(s.started_at)}</dd></div>
            ${s.away_since ? `<div><dt>暫離開始</dt><dd>${fmtDateTime(s.away_since)}</dd></div>` : ''}
            ${s.status === 'flagged' ? `<div><dt>回座倒數</dt><dd>${countdown(s.deadline_remaining_seconds, { cls: 'text-critical' })}</dd></div>` : ''}
            <div><dt>有效檢舉</dt><dd>${s.report_count} / ${s.report_threshold}</dd></div>
            ${d.violation ? `<div><dt>違規</dt><dd>${d.violation.revoked_at ? '<span class="pill tone-neutral">已撤銷</span>' : '<span class="pill tone-critical">已記違規</span>'}</dd></div>` : ''}
          </dl>
        </div>
      </div>
      <h3 class="sub-title">同一座位紀錄的所有檢舉</h3>
      <ul class="mini-list">${d.session_reports.map((x) => `<li${x.report_id === r.report_id ? ' class="current"' : ''}>
        #${x.report_id}・${esc(x.reporter_name)}・${fmtDateTime(x.created_at)} ${reportBadge(x.status)}
        ${x.report_id !== r.report_id ? `<button class="link-btn" data-goto="${x.report_id}">查看</button>` : ''}</li>`).join('')}</ul>
      <h3 class="sub-title">處理歷程</h3>
      <ol class="timeline compact">${d.logs.map((l) => `<li class="tl-item"><span class="tl-dot tone-neutral"></span><div class="tl-body">
        <div class="tl-top"><strong>${esc(ACTION_LABELS[l.action] || l.action)}</strong><time>${fmtDateTime(l.created_at)}</time></div>
        <div class="small muted">${l.actor_name ? esc(l.actor_name) : '系統'}${l.detail ? '・' + esc(l.detail) : ''}</div></div></li>`).join('')}</ol>
      ${canAct ? `<label class="field"><span>覆核備註（選填）</span><textarea id="reviewNote" rows="2" maxlength="500" placeholder="例如：現場確認座位有人使用，屬誤檢舉"></textarea></label>` : ''}
    `);
    detailModal.setFooter(`<button class="btn btn-ghost" data-close>關閉</button>
      ${canAct && !r.review_action ? '<button class="btn btn-primary" data-review="confirm">確認檢舉</button>' : ''}
      ${canAct ? '<button class="btn btn-danger" data-review="revoke">撤銷誤檢舉</button>' : ''}`);
    detailModal.body.querySelectorAll('[data-goto]').forEach((b) => b.addEventListener('click', () => {
      detailId = Number(b.dataset.goto); detailModal.setTitle(`檢舉 #${detailId}`); fillDetail(detailId);
    }));
    detailModal.foot.querySelectorAll('[data-review]').forEach((b) => b.addEventListener('click', async () => {
      const action = b.dataset.review;
      const note = detailModal.body.querySelector('#reviewNote')?.value || '';
      if (action === 'revoke') {
        const ok = await confirmDialog({ title: '撤銷誤檢舉', danger: true, confirmLabel: '確認撤銷',
          message: '撤銷後此檢舉不再計入人數；若座位因此低於門檻，將由待回座恢復為暫離中，且不會記違規。紀錄會保留。' });
        if (!ok) return;
      }
      await withBusy(b, async () => {
        try {
          const res = await post(`/admin/reports/${r.report_id}/review`, { action, note });
          toast(action === 'confirm' ? '已確認檢舉'
            : `已撤銷檢舉${res.unflagged ? '，座位恢復為暫離中' : ''}${res.violation_revoked ? '，並撤銷違規紀錄' : ''}`, 'success', 5000);
          window.dispatchEvent(new CustomEvent('app:refresh'));
        } catch (e) { errorToast(e); }
      });
    }));
  }

  // ------------------------------------------------------------ 統計報表
  async function statsTab() {
    const d = await get('/admin/statistics');
    const t = d.totals;
    const kpi = (label, value, sub = '') => `<div class="stat-tile"><span class="stat-label">${label}</span><span class="stat-value num">${value}</span><span class="stat-sub">${sub || '&nbsp;'}</span></div>`;
    const maxDaily = Math.max(1, ...d.daily_sits.map((x) => x.total));
    const niceMax = niceCeil(maxDaily);
    const libNames = Object.fromEntries(d.libraries.map((l) => [l.library_id, l.name]));
    return `
      <div class="stat-row stat-row-4">
        ${kpi('座位總數', t.seats, `目前空位 ${t.available}`)}
        ${kpi('目前使用率', Math.round((t.in_use / t.seats) * 100) + '%', `使用中 ${t.in_use} 席`)}
        ${kpi('今日入座次數', t.today_sits)}
        ${kpi('暫離超時次數', t.away_overdue)}
        ${kpi('檢舉總數', t.reports_total, `處理中 ${t.reports_open}`)}
        ${kpi('成立檢舉數', t.reports_established, '達雙人門檻且未撤銷')}
        ${kpi('誤檢舉撤銷數', t.reports_revoked)}
        ${kpi('違規總次數', t.violations_total, `系統自動釋出 ${t.auto_releases}・撤銷 ${t.violations_revoked}`)}
      </div>
      <div class="grid-2">
        <section class="card viz-root">
          <h2 class="card-title">各館目前座位使用率</h2>
          <p class="muted small">使用中＋暫離＋待回座 ÷ 座位總數</p>
          <div class="hbar-chart" role="list">
            ${d.libraries.map((l) => {
              const pct = Math.round(l.utilization * 100);
              return `<div class="hbar-row" role="listitem" tabindex="0" data-tip="${esc(`${l.name}｜使用率 ${pct}%｜空位 ${l.available}／${l.total_seats}｜使用中 ${l.occupied}・暫離 ${l.away}・待回座 ${l.flagged}`)}">
                <span class="hbar-label">${esc(l.name.replace('圖書館', ''))}</span>
                <span class="hbar-track"><span class="hbar-bar" style="width:${pct}%"></span></span>
                <span class="hbar-value num">${pct}%</span></div>`;
            }).join('')}
          </div>
        </section>
        <section class="card viz-root">
          <h2 class="card-title">近 ${d.daily_sits.length} 日入座次數（五館合計）</h2>
          <p class="muted small">滑鼠移到長條上可查看各館分布</p>
          <div class="col-chart" style="--rows:4">
            <div class="col-grid" aria-hidden="true">${[1, 0.75, 0.5, 0.25, 0].map((f) => `<span><em>${Math.round(niceMax * f)}</em></span>`).join('')}</div>
            <div class="col-bars">
              ${d.daily_sits.map((x) => {
                const tip = `${x.date}｜合計 ${x.total} 次｜` + Object.entries(x.by_library).map(([id, n]) => `${libNames[id].replace('圖書館', '')} ${n}`).join('・');
                return `<div class="col" tabindex="0" data-tip="${esc(tip)}">
                  <span class="col-bar" style="height:${(x.total / niceMax) * 100}%"></span>
                  <span class="col-label">${x.date.slice(5).replace('-', '/')}</span></div>`;
              }).join('')}
            </div>
          </div>
        </section>
      </div>
      <section class="card">
        <h2 class="card-title">各館比較</h2>
        <div class="table-wrap"><table class="table">
          <thead><tr><th>圖書館</th><th class="right">座位</th><th class="right">空位</th><th class="right">使用率</th><th class="right">暫離超時</th><th class="right">檢舉</th><th class="right">違規</th></tr></thead>
          <tbody>${d.libraries.map((l) => `<tr><td>${esc(l.name)}</td><td class="right num">${l.total_seats}</td><td class="right num">${l.available}</td>
            <td class="right num">${Math.round(l.utilization * 100)}%</td><td class="right num">${l.overdue}</td><td class="right num">${l.reports}</td><td class="right num">${l.violations}</td></tr>`).join('')}
          </tbody></table></div>
        <p class="muted small">歷史統計包含 seed 產生的示範資料。</p>
      </section>
      <div class="chart-tip" id="chartTip" role="tooltip" hidden></div>`;
  }

  // ------------------------------------------------------------ 館員操作紀錄
  async function logsTab() {
    const { items } = await get('/admin/logs');
    return `<div class="card"><h2 class="card-title">館員操作紀錄</h2>
      ${items.length ? `<div class="table-wrap"><table class="table">
        <thead><tr><th>時間</th><th>館員</th><th>操作</th><th>座位</th><th>對象</th><th>說明</th></tr></thead>
        <tbody>${items.map((l) => `<tr><td>${fmtDateTime(l.created_at)}</td><td>${esc(l.actor_name || '')}</td>
          <td>${esc(ACTION_LABELS[l.action] || l.action)}</td><td>${l.library_name ? `${esc(l.library_name)} ${esc(l.seat_no)} 號` : '—'}</td>
          <td>${esc(l.owner_name || '—')}</td><td>${esc(l.detail || '')}</td></tr>`).join('')}</tbody></table></div>`
        : emptyState('目前沒有館員操作紀錄')}</div>`;
  }

  // ------------------------------------------------------------ 事件綁定
  function bind() {
    el.querySelectorAll('[data-lib]').forEach((b) => b.addEventListener('click', () => { ui.libId = Number(b.dataset.lib); state.adminLibId = ui.libId; load(); }));
    el.querySelectorAll('[data-seatfilter]').forEach((b) => b.addEventListener('click', () => { ui.seatFilter = b.dataset.seatfilter; load(); }));
    el.querySelector('#fStatus')?.addEventListener('change', (e) => { ui.reportStatus = e.target.value; load(); });
    el.querySelector('#fLib')?.addEventListener('change', (e) => { ui.reportLib = e.target.value; load(); });
    el.querySelectorAll('[data-detail]').forEach((b) => b.addEventListener('click', () => openDetail(Number(b.dataset.detail))));

    el.querySelectorAll('[data-release]').forEach((b) => b.addEventListener('click', async () => {
      const values = await confirmDialog({
        title: '手動釋出座位', danger: true, confirmLabel: '確認釋出',
        message: `確定要釋出 ${b.dataset.label} 嗎？此操作會結束該使用者的座位紀錄，並留下館員操作紀錄。`,
        extraHtml: `<label class="field"><span>釋出原因</span><input name="reason" maxlength="200" placeholder="例如：現場確認無人使用，僅有物品佔位" data-autofocus></label>
          <label class="check"><input type="checkbox" name="record_violation"> 同時記違規一次</label>`,
      });
      if (!values) return;
      try {
        await post(`/admin/seats/${b.dataset.release}/release`, { reason: values.reason, record_violation: values.record_violation });
        toast('座位已釋出', 'success');
      } catch (e) { errorToast(e); }
      window.dispatchEvent(new CustomEvent('app:refresh'));
    }));

    el.querySelectorAll('[data-ff]').forEach((b) => b.addEventListener('click', () => withBusy(b, async () => {
      try {
        const res = await post(`/dev/sessions/${b.dataset.ff}/fast-forward`, { minutes: Number(b.dataset.min) });
        toast(`示範快轉 ${res.shifted_minutes} 分鐘${res.auto_released ? '，座位已自動釋出' : ''}`, 'info');
      } catch (e) { errorToast(e); }
      window.dispatchEvent(new CustomEvent('app:refresh'));
    })));

    el.querySelectorAll('[data-qr]').forEach((b) => b.addEventListener('click', () => showQr(b.dataset.qr, b.dataset.label)));

    el.querySelector('#reseed')?.addEventListener('click', async () => {
      const ok = await confirmDialog({ title: '重建示範資料', danger: true, confirmLabel: '清空並重建',
        message: '這會清空所有座位、檢舉、違規與登入狀態，並重新建立示範資料。所有人都需要重新登入。' });
      if (!ok) return;
      try { await post('/dev/reseed'); } catch (e) { if (e.status !== 401) errorToast(e); }
      location.hash = '#/login';
      location.reload();
    });

    // 圖表 hover / focus 提示
    const tip = el.querySelector('#chartTip');
    if (tip) {
      const show = (target) => {
        tip.textContent = target.dataset.tip.replaceAll('｜', '\n');
        tip.hidden = false;
        const r = target.getBoundingClientRect();
        const tw = tip.offsetWidth;
        tip.style.left = `${Math.min(window.innerWidth - tw - 8, Math.max(8, r.left + r.width / 2 - tw / 2))}px`;
        const above = r.top - tip.offsetHeight - 8;
        tip.style.top = `${above > 8 ? above : r.bottom + 8}px`;
      };
      el.querySelectorAll('[data-tip]').forEach((t) => {
        t.addEventListener('mouseenter', () => show(t));
        t.addEventListener('focus', () => show(t));
        t.addEventListener('mouseleave', () => { tip.hidden = true; });
        t.addEventListener('blur', () => { tip.hidden = true; });
      });
    }
  }

  await load();
  return { refresh: load, destroy() { detailModal?.close(); } };
}

function tile(label, value, status, sub = '') {
  return `<div class="stat-tile"><span class="stat-label"><i class="dot st-bg-${status}"></i>${label}</span><span class="stat-value num">${value}</span><span class="stat-sub">${sub || '&nbsp;'}</span></div>`;
}

// 取一個可被 4 等分成整數刻度的上限（4 條格線）
function niceCeil(n) {
  const raw = n / 4;
  const pow = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * pow >= raw) return Math.ceil(m * pow) * 4;
  return 40 * pow;
}

let qrLibPromise = null;
function loadQrLib() {
  if (window.qrcode) return Promise.resolve(window.qrcode);
  qrLibPromise ||= new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'https://cdnjs.cloudflare.com/ajax/libs/qrcode-generator/1.4.4/qrcode.min.js';
    s.onload = () => resolve(window.qrcode);
    s.onerror = () => { qrLibPromise = null; reject(new Error('QR 函式庫載入失敗')); };
    document.head.appendChild(s);
  });
  return qrLibPromise;
}

async function showQr(token, seatNo) {
  const url = `${location.origin}/#/seat/qr/${token}`;
  const m = openModal({ title: `${seatNo} 號座位 QR Code`, body: '<div class="loading-block"><span class="spinner"></span></div>',
    footer: '<button class="btn btn-ghost" data-close>關閉</button>' });
  let img = '';
  try {
    const qrcode = await loadQrLib();
    const qr = qrcode(0, 'M');
    qr.addData(url);
    qr.make();
    img = `<div class="qr-img">${qr.createSvgTag(5, 8)}</div>`;
  } catch {
    img = '<p class="muted small">無法載入 QR 產生器（需要網路），請直接使用下方連結測試。</p>';
  }
  m.setBody(`${img}<p class="small">掃描後開啟：</p><p class="mono small break"><a href="#/seat/qr/${esc(token)}" data-close>${esc(url)}</a></p>`);
}
