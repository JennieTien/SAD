import { get, post } from '../api.js';
import { esc, avatar, withBusy, errorToast, toast } from '../ui.js';
import { takeNextHash } from '../app.js';

export async function mount(el, { reloadMe, navigate }) {
  document.title = '登入｜政大圖書館座位共享系統';
  let demo = { enabled: false, accounts: [] };
  try { demo = await get('/auth/demo-accounts'); } catch { /* 忽略 */ }

  el.innerHTML = `
    <section class="login-wrap">
      <div class="login-hero">
        <h1>政大圖書館<br>座位共享與反佔位系統</h1>
        <p>即時查看五間圖書館空位、登記入座、暫離計時，並透過雙人檢舉機制減少長時間佔位。</p>
        <ul class="hero-points">
          <li><span class="dot st-bg-available"></span>即時掌握各館空位</li>
          <li><span class="dot st-bg-away"></span>暫離 30 分鐘內座位保留</li>
          <li><span class="dot st-bg-flagged"></span>兩人檢舉後 15 分鐘回座期限</li>
        </ul>
      </div>
      <div class="card login-card">
        <h2>登入</h2>
        <p class="muted small">原型階段使用模擬登入；正式版將串接政大校務單一登入（SSO）。</p>
        <form id="loginForm" class="form" novalidate>
          <label class="field"><span>學號</span>
            <input name="student_no" autocomplete="username" inputmode="text" required placeholder="例如 113000001" data-autofocus>
          </label>
          <label class="field"><span>密碼</span>
            <input name="password" type="password" autocomplete="current-password" required placeholder="測試帳號密碼：nccu1234">
          </label>
          <p class="form-error" id="loginError" role="alert" hidden></p>
          <button class="btn btn-primary btn-block" type="submit">登入</button>
        </form>
        <button type="button" class="btn btn-ghost btn-block" id="ssoBtn">使用政大 SSO 登入（尚未開放）</button>
        ${demo.enabled ? `
          <div class="demo-box">
            <h3>測試帳號快速登入</h3>
            <p class="muted small">可隨時登出切換帳號，用來測試雙人檢舉、禁止自我檢舉、一人一席等情境。</p>
            <div class="demo-accounts">
              ${demo.accounts.map((a) => `
                <button type="button" class="demo-account" data-no="${esc(a.student_no)}">
                  ${avatar(a.name)}
                  <span><strong>${esc(a.name)}</strong><small>${esc(a.student_no)}・${a.role === 'admin' ? '館員' : '學生'}</small></span>
                </button>`).join('')}
            </div>
          </div>` : ''}
      </div>
    </section>`;

  const after = async (user) => {
    await reloadMe();
    toast(`歡迎，${user.name}`, 'success');
    const next = takeNextHash();
    navigate(next && next !== '#/login' ? next : (user.role === 'admin' ? '#/admin' : '#/'));
  };

  const form = el.querySelector('#loginForm');
  const errBox = el.querySelector('#loginError');
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const student_no = String(fd.get('student_no') || '').trim();
    const password = String(fd.get('password') || '');
    if (!student_no || !password) {
      errBox.textContent = '請輸入學號與密碼';
      errBox.hidden = false;
      return;
    }
    withBusy(form.querySelector('button[type=submit]'), async () => {
      try {
        const res = await post('/auth/login', { student_no, password });
        await after(res.user);
      } catch (err) {
        errBox.textContent = err.message;
        errBox.hidden = false;
      }
    });
  });

  el.querySelector('#ssoBtn').addEventListener('click', async () => {
    try { await get('/auth/sso/nccu'); } catch (e) { toast(e.message, 'info'); }
  });

  el.querySelectorAll('.demo-account').forEach((btn) => btn.addEventListener('click', () => withBusy(btn, async () => {
    try {
      const res = await post('/auth/demo-login', { student_no: btn.dataset.no });
      await after(res.user);
    } catch (e) { errorToast(e); }
  })));
}
