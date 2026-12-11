// 登入：政大信箱（@g.nccu.edu.tw）驗證碼。示範模式另有測試帳號一鍵登入。
import { get, post } from '../api.js';
import { esc, avatar, withBusy, errorToast, toast } from '../ui.js';
import { takeNextHash } from '../app.js';

export async function mount(el, { reloadMe, navigate }) {
  document.title = '登入｜政大圖書館座位共享系統';
  let demo = { enabled: false, accounts: [] };
  let methods = { email_domain: 'g.nccu.edu.tw', code_ttl_minutes: 10 };
  try { [demo, methods] = await Promise.all([get('/auth/demo-accounts'), get('/auth/methods')]); } catch { /* 忽略 */ }
  const domain = methods.email_domain;

  el.innerHTML = `
    <section class="login-wrap">
      <div class="login-hero">
        <h1>政大圖書館<br>座位共享與反佔位系統</h1>
        <p>即時查看五間圖書館空位、登記入座、暫離計時，並透過檢舉與館員處理機制減少長時間佔位。</p>
        <ul class="hero-points">
          <li><span class="dot st-bg-available"></span>即時掌握各館空位</li>
          <li><span class="dot st-bg-away"></span>暫離 1 小時內座位保留</li>
          <li><span class="dot st-bg-reportable"></span>超時可檢舉，館員到場處理</li>
        </ul>
      </div>
      <div class="card login-card">
        <h2>登入</h2>
        <p class="muted small">使用政大 Google 帳號信箱（@${esc(domain)}）接收驗證碼登入，不需要密碼。第一次登入會自動建立帳號。</p>

        <form id="emailForm" class="form" novalidate>
          <label class="field"><span>政大信箱</span>
            <span class="email-input">
              <input name="email" id="emailInput" autocomplete="username" inputmode="email" required
                     placeholder="學號" aria-describedby="emailHint" data-autofocus>
              <span class="email-suffix" aria-hidden="true">@${esc(domain)}</span>
            </span>
          </label>
          <p class="small muted" id="emailHint">輸入學號即可，也可以輸入完整信箱。</p>
          <p class="form-error" id="emailError" role="alert" hidden></p>
          <button class="btn btn-primary btn-block" type="submit">寄送驗證碼</button>
        </form>

        <form id="codeForm" class="form" novalidate hidden>
          <p class="sent-to">驗證碼已寄到 <strong id="sentTo"></strong>，${methods.code_ttl_minutes} 分鐘內有效。</p>
          <div class="dev-code" id="devCode" hidden></div>
          <label class="field"><span>6 位數驗證碼</span>
            <input name="code" id="codeInput" class="code-input" inputmode="numeric" autocomplete="one-time-code"
                   maxlength="6" pattern="\\d{6}" required placeholder="••••••">
          </label>
          <label class="field" id="nameField" hidden><span>姓名（第一次登入，建立帳號用）</span>
            <input name="name" id="nameInput" maxlength="30" autocomplete="name" placeholder="例如：王小明">
          </label>
          <p class="form-error" id="codeError" role="alert" hidden></p>
          <button class="btn btn-primary btn-block" type="submit">驗證並登入</button>
          <div class="code-actions">
            <button type="button" class="link-btn" id="resendBtn" disabled>重新寄送</button>
            <button type="button" class="link-btn" id="changeEmail">更換信箱</button>
          </div>
        </form>

        ${demo.enabled ? `
          <div class="demo-box">
            <h3>測試帳號快速登入</h3>
            <p class="muted small">示範模式專用。可隨時登出切換帳號，用來測試雙人檢舉、揪團成團等多人情境。</p>
            <div class="demo-accounts">
              ${demo.accounts.map((a) => `
                <button type="button" class="demo-account" data-no="${esc(a.student_no)}">
                  ${avatar(a.name)}
                  <span><strong>${esc(a.name)}</strong><small>${esc(a.student_no)}・${a.role === 'admin' ? '館員' : '學生'}</small></span>
                </button>`).join('')}
            </div>
          </div>` : ''}
        <p class="small muted staff-entry">圖書館管理員請由 <a href="/staff/">管理員端</a> 登入處理檢舉案件。</p>
      </div>
    </section>`;

  const after = async (user) => {
    await reloadMe();
    toast(`歡迎，${user.name}`, 'success');
    const next = takeNextHash();
    navigate(next && next !== '#/login' ? next : (user.role === 'admin' ? '#/admin' : '#/'));
  };

  const emailForm = el.querySelector('#emailForm');
  const codeForm = el.querySelector('#codeForm');
  const emailErr = el.querySelector('#emailError');
  const codeErr = el.querySelector('#codeError');
  const codeInput = el.querySelector('#codeInput');
  const resendBtn = el.querySelector('#resendBtn');
  let email = '';
  let isNew = false;
  let cooldownTimer = null;

  const showErr = (box, msg) => { box.textContent = msg; box.hidden = !msg; };

  function normalize(raw) {
    const v = raw.trim().toLowerCase();
    return v.includes('@') ? v : (v ? `${v}@${domain}` : '');
  }

  function startCooldown(seconds) {
    clearInterval(cooldownTimer);
    let left = seconds;
    const tick = () => {
      if (!resendBtn.isConnected) { clearInterval(cooldownTimer); return; }
      resendBtn.disabled = left > 0;
      resendBtn.textContent = left > 0 ? `重新寄送（${left} 秒）` : '重新寄送';
      left -= 1;
      if (left < 0) clearInterval(cooldownTimer);
    };
    tick();
    cooldownTimer = setInterval(tick, 1000);
  }

  async function sendCode(btn, errBox) {
    return withBusy(btn, async () => {
      try {
        const res = await post('/auth/email/request-code', { email });
        email = res.email;
        isNew = res.is_new_user;
        el.querySelector('#sentTo').textContent = email;
        el.querySelector('#nameField').hidden = !isNew;
        const dev = el.querySelector('#devCode');
        dev.hidden = !res.dev_code;
        if (res.dev_code) {
          dev.innerHTML = `<strong>開發模式</strong>：尚未設定寄信伺服器，信件沒有實際寄出。<br>本次驗證碼：<span class="mono">${esc(res.dev_code)}</span>`;
        }
        emailForm.hidden = true;
        codeForm.hidden = false;
        showErr(errBox, '');
        codeInput.value = '';
        (isNew ? el.querySelector('#nameInput') : codeInput).focus();
        startCooldown(res.resend_after);
        if (errBox === codeErr) toast('已重新寄送驗證碼', 'success');
      } catch (err) {
        showErr(errBox, err.message);
        if (err.extra?.retry_after) startCooldown(err.extra.retry_after);
      }
    });
  }

  emailForm.addEventListener('submit', (e) => {
    e.preventDefault();
    email = normalize(el.querySelector('#emailInput').value);
    if (!email) { showErr(emailErr, '請輸入學號或政大信箱'); return; }
    if (!email.endsWith(`@${domain}`)) { showErr(emailErr, `請使用政大 Google 帳號信箱（@${domain}）`); return; }
    sendCode(emailForm.querySelector('button[type=submit]'), emailErr);
  });

  codeInput.addEventListener('input', () => {
    codeInput.value = codeInput.value.replace(/\D/g, '').slice(0, 6);
  });

  codeForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const code = codeInput.value.trim();
    const name = el.querySelector('#nameInput').value.trim();
    if (!/^\d{6}$/.test(code)) { showErr(codeErr, '請輸入 6 位數驗證碼'); return; }
    if (isNew && !name) { showErr(codeErr, '第一次登入請填寫姓名'); return; }
    withBusy(codeForm.querySelector('button[type=submit]'), async () => {
      try {
        const res = await post('/auth/email/verify', { email, code, ...(isNew ? { name } : {}) });
        clearInterval(cooldownTimer);
        await after(res.user);
      } catch (err) {
        showErr(codeErr, err.message);
        if (['TOO_MANY_ATTEMPTS', 'CODE_EXPIRED', 'CODE_NOT_FOUND'].includes(err.code)) {
          resendBtn.disabled = false;
          resendBtn.textContent = '重新寄送';
        }
        codeInput.select();
      }
    });
  });

  resendBtn.addEventListener('click', () => sendCode(resendBtn, codeErr));
  el.querySelector('#changeEmail').addEventListener('click', () => {
    clearInterval(cooldownTimer);
    codeForm.hidden = true;
    emailForm.hidden = false;
    showErr(codeErr, '');
    el.querySelector('#emailInput').focus();
  });

  el.querySelectorAll('.demo-account').forEach((btn) => btn.addEventListener('click', () => withBusy(btn, async () => {
    try {
      const res = await post('/auth/demo-login', { student_no: btn.dataset.no });
      await after(res.user);
    } catch (e) { errorToast(e); }
  })));
}
