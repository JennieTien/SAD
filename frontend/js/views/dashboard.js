import { get } from '../api.js';
import { esc, todayLong, crowdMeter } from '../ui.js';
import { mySeatCard, bindMySeatCard } from '../components.js';

export async function mount(el, { state }) {
  document.title = '首頁｜政大圖書館座位共享系統';

  async function load() {
    const libs = await get('/libraries');
    draw(state.me, libs.libraries);
  }

  function draw(me, libraries) {
    const totalAvail = libraries.reduce((s, l) => s + l.available, 0);
    const best = [...libraries].sort((a, b) => b.available / b.total_seats - a.available / a.total_seats)[0];
    const r = me.rules;
    el.innerHTML = `
      <section class="page-head">
        <div>
          <p class="eyebrow">${esc(todayLong())}</p>
          <h1>歡迎回來，${esc(me.user.name)}</h1>
          <p class="muted">目前五館共有 <strong class="num">${totalAvail}</strong> 個空位${best ? `，<strong>${esc(best.name)}</strong> 空位比例最高` : ''}。</p>
        </div>
      </section>

      <div class="dash-grid">
        <div class="dash-side">
          <div id="mySeat">${mySeatCard(me)}</div>
          <div class="card rules">
            <h2 class="card-title">使用規則</h2>
            <ol class="rule-list">
              <li><strong>一人一席</strong>：同一時間只能使用一個座位，換座時原座位會自動釋出。</li>
              <li><strong>暫離中</strong>：暫時離開請按「暫離」，${r.away_limit_minutes} 分鐘內座位保留給你。</li>
              <li><strong>可檢舉</strong>：暫離超過 ${r.away_limit_minutes} 分鐘，其他同學可以按「檢舉」（不能檢舉自己）。</li>
              <li><strong>館員處理</strong>：檢舉後系統通知館內工作人員到場收走物品，館員確認後才釋出座位，並記違規一次。</li>
              <li><strong>及時回座</strong>：館員確認前返回座位，檢舉自動解除，不記違規。</li>
            </ol>
          </div>
        </div>
        <section class="dash-main" aria-labelledby="libsTitle">
          <div class="section-head">
            <h2 id="libsTitle">各館座位總覽</h2>
            <div class="legend" aria-label="狀態圖例">
              <span><i class="dot st-bg-available"></i>空位</span><span><i class="dot st-bg-occupied"></i>使用中</span>
              <span><i class="dot st-bg-away"></i>暫離中</span><span><i class="dot st-bg-reportable"></i>可檢舉</span>
            </div>
          </div>
          <div class="lib-cards">
            ${libraries.map((l) => libCard(l, me)).join('')}
          </div>
        </section>
      </div>`;
    bindMySeatCard(el, me);
  }

  await load();
  return { refresh: load };
}

function libCard(l, me) {
  const pct = Math.round(l.utilization * 100);
  const mine = me.current_seat && me.current_seat.library_id === l.library_id;
  const seg = (n, cls) => (n ? `<span class="seg st-bg-${cls}" style="flex:${n}" title=""></span>` : '');
  const level = l.available === 0 ? '已滿' : l.available / l.total_seats < 0.15 ? '空位少' : '有空位';
  return `
    <article class="card lib-card">
      <header class="lib-card-head">
        <h3>${esc(l.name)}</h3>
        ${mine ? '<span class="pill tone-info">我在這裡</span>' : ''}
      </header>
      <div class="lib-avail">
        <span class="big num">${l.available}</span><span class="muted">/ ${l.total_seats} 空位</span>
        <span class="pill tone-${l.available === 0 ? 'critical' : l.available / l.total_seats < 0.15 ? 'warn' : 'good'}">${level}</span>
      </div>
      ${crowdMeter(l.crowd_rate)}
      <div class="stackbar" role="img" aria-label="空位 ${l.available}、使用中 ${l.occupied}、暫離中 ${l.away - l.away_overdue}、可檢舉 ${l.away_overdue}">
        ${seg(l.available, 'available')}${seg(l.occupied, 'occupied')}${seg(l.away - l.away_overdue, 'away')}${seg(l.away_overdue, 'reportable')}
      </div>
      <dl class="lib-stats">
        <div><dt>使用中</dt><dd class="num">${l.occupied}</dd></div>
        <div><dt>暫離中</dt><dd class="num">${l.away - l.away_overdue}</dd></div>
        <div><dt>可檢舉</dt><dd class="num">${l.away_overdue}</dd></div>
        <div><dt>使用率</dt><dd class="num">${pct}%</dd></div>
      </dl>
      <a class="btn btn-primary btn-block" href="#/libraries/${l.library_id}">進入${esc(l.name)}</a>
    </article>`;
}
