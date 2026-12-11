// 掃描 QR Code 入座：用手機相機掃描座位上的 QR Code，解出 token 後導向 #/seat/qr/<token>。
//
// 三種方式，依瀏覽器能力自動選擇：
//   1. 即時相機：getUserMedia 取得後鏡頭影像，每 250ms 解碼一次。
//      解碼器優先用瀏覽器內建的 BarcodeDetector（Android Chrome），
//      沒有時改用 jsQR（frontend/vendor/jsQR.js，iPhone Safari 等）。
//      注意：瀏覽器只允許 HTTPS 或 localhost 開啟相機。
//   2. 拍照辨識：<input type=file capture> 叫出相機拍一張再解碼，http 也能用。
//   3. 手動輸入：貼上網址或輸入座位代碼。
import { toast, esc } from '../ui.js';

const SCAN_INTERVAL_MS = 250;
const TOKEN_RE = /^[\w-]{6,64}$/;
const WANT_KEY = 'seat.wantedSeat';     // 在平面圖選的座位（#/scan/<seat_id>）
const SCAN_KEY = 'seat.lastScan';       // 剛用本頁掃到的 QR Code：入座頁據此直接入座
const SCAN_FRESH_MS = 2 * 60 * 1000;

// 平面圖點選座位後呼叫：記下想坐的座位，再導向 #/scan/<seat_id> 強制掃描
export function rememberWantedSeat(seat) {
  sessionStorage.setItem(WANT_KEY, JSON.stringify(seat));
}

function wantedSeat(seatId) {
  try {
    const w = JSON.parse(sessionStorage.getItem(WANT_KEY) || 'null');
    return w && String(w.seat_id) === String(seatId) ? w : null;
  } catch { return null; }
}

// 入座頁（qr.js）呼叫：若這個 token 是剛在本系統掃描到的，回傳 { want }（want = 平面圖選的座位或 null），並清除紀錄
export function takeFreshScan(token) {
  let s = null;
  try { s = JSON.parse(sessionStorage.getItem(SCAN_KEY) || 'null'); } catch { /* 忽略 */ }
  if (!s || s.token !== token || Date.now() - s.at > SCAN_FRESH_MS) return null;
  sessionStorage.removeItem(SCAN_KEY);
  sessionStorage.removeItem(WANT_KEY);
  return { want: s.want || null };
}

// 從掃描結果取出座位 token。接受完整網址（任何主機）或單純的 token。
export function parseSeatToken(text) {
  const s = String(text || '').trim();
  const m = s.match(/#\/seat\/qr\/([\w-]+)/);
  if (m) return m[1];
  if (TOKEN_RE.test(s)) return s;
  return null;
}

let jsQrPromise = null;
function loadJsQr() {
  if (window.jsQR) return Promise.resolve(window.jsQR);
  jsQrPromise ||= new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = '/vendor/jsQR.js';
    s.onload = () => resolve(window.jsQR);
    s.onerror = () => { jsQrPromise = null; reject(new Error('QR Code 解碼程式載入失敗')); };
    document.head.appendChild(s);
  });
  return jsQrPromise;
}

async function makeDetector() {
  if ('BarcodeDetector' in window) {
    try {
      const formats = await window.BarcodeDetector.getSupportedFormats?.();
      if (!formats || formats.includes('qr_code')) {
        const bd = new window.BarcodeDetector({ formats: ['qr_code'] });
        return { name: 'BarcodeDetector', detect: async (src) => (await bd.detect(src))[0]?.rawValue || null };
      }
    } catch { /* 改用 jsQR */ }
  }
  const jsQR = await loadJsQr();
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  return {
    name: 'jsQR',
    detect: async (src) => {
      const w = src.videoWidth || src.naturalWidth || src.width;
      const h = src.videoHeight || src.naturalHeight || src.height;
      if (!w || !h) return null;
      // 大圖先縮小，手機照片動輒 4000px，直接解碼會很慢
      const scale = Math.min(1, 1000 / Math.max(w, h));
      canvas.width = Math.round(w * scale);
      canvas.height = Math.round(h * scale);
      ctx.drawImage(src, 0, 0, canvas.width, canvas.height);
      const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
      return jsQR(img.data, img.width, img.height, { inversionAttempts: 'attemptBoth' })?.data || null;
    },
  };
}

export async function mount(el, { state, navigate, params }) {
  const want = params?.[0] ? wantedSeat(params[0]) : null;
  document.title = '掃描入座｜政大圖書館座位共享系統';
  const cameraOk = !!navigator.mediaDevices?.getUserMedia && window.isSecureContext;
  let stream = null;
  let timer = null;
  let detector = null;
  let destroyed = false;

  el.innerHTML = `
    <div class="card narrow scan-card">
      <p class="eyebrow">QR Code 掃描入座</p>
      <h1>掃描座位上的 QR Code</h1>
      ${want ? `<div class="scan-want" role="note">你選擇的座位：<strong>${esc(want.library_name)} ${esc(want.seat_no)} 號</strong><br>
        <span class="small">請到該座位掃描桌上的 QR Code 完成入座。若掃描到其他座位，系統會以<strong>掃描到的座位</strong>為準。</span></div>` : ''}
      <p class="muted small">對準桌上的座位 QR Code，辨識成功後會自動完成入座。</p>
      ${state.me.user.role === 'admin' ? '<p class="note">館員帳號無法入座，但可以用此頁確認 QR Code 是否能正確辨識。</p>' : ''}

      <div class="scan-view" id="scanView" hidden>
        <video id="scanVideo" playsinline muted aria-label="相機預覽"></video>
        <div class="scan-frame" aria-hidden="true"></div>
      </div>
      <p class="scan-status" id="scanStatus" role="status" aria-live="polite"></p>

      <div class="btn-col">
        ${cameraOk
    ? '<button type="button" class="btn btn-primary btn-lg btn-block" id="camBtn">開啟相機掃描</button>'
    : `<div class="note" id="camUnsupported"><strong>此瀏覽器目前無法直接開啟相機。</strong>
        ${window.isSecureContext ? '你的瀏覽器不支援相機存取，' : '瀏覽器只允許在 HTTPS 網址開啟相機，'}請改用下方「拍照辨識」，
        或直接用手機內建相機 App 掃描 QR Code（會自動開啟網址）。</div>`}
        <label class="btn btn-ghost btn-block file-btn">
          <input type="file" accept="image/*" capture="environment" id="photoInput">
          拍照／選擇照片辨識
        </label>
      </div>

      <details class="manual">
        <summary>無法掃描？手動輸入</summary>
        <form id="manualForm" class="form">
          <label class="field"><span>QR Code 網址或座位代碼</span>
            <input name="code" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="例如 …/#/seat/qr/zh1a2b3c4d5e6f">
          </label>
          <button class="btn btn-ghost btn-block" type="submit">前往</button>
        </form>
      </details>
    </div>`;

  const statusEl = el.querySelector('#scanStatus');
  const view = el.querySelector('#scanView');
  const video = el.querySelector('#scanVideo');
  const camBtn = el.querySelector('#camBtn');
  const setStatus = (text, tone = '') => { statusEl.textContent = text; statusEl.className = `scan-status ${tone ? 'tone-' + tone : ''}`; };

  function handleResult(text) {
    const token = parseSeatToken(text);
    if (!token) {
      setStatus('這不是本系統的座位 QR Code，請確認掃描的是桌上的座位貼紙。', 'critical');
      return false;
    }
    stopCamera();
    setStatus('辨識成功，正在入座…', 'good');
    sessionStorage.setItem(SCAN_KEY, JSON.stringify({ token, want, at: Date.now() }));
    navigate(`#/seat/qr/${token}`);
    return true;
  }

  function stopCamera() {
    clearTimeout(timer);
    timer = null;
    stream?.getTracks().forEach((t) => t.stop());
    stream = null;
    view.hidden = true;
    if (camBtn) { camBtn.textContent = '開啟相機掃描'; camBtn.dataset.on = ''; }
  }

  async function startCamera() {
    setStatus('正在開啟相機…');
    try {
      detector ||= await makeDetector();
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false,
      });
    } catch (e) {
      stream = null;
      const msg = e?.name === 'NotAllowedError' ? '你拒絕了相機權限。請到瀏覽器設定允許相機，或改用「拍照辨識」。'
        : e?.name === 'NotFoundError' ? '找不到可用的相機，請改用「拍照辨識」或手動輸入。'
          : e?.name === 'NotReadableError' ? '相機正被其他 App 使用，請關閉後再試。'
            : `無法開啟相機：${e?.message || e}`;
      setStatus(msg, 'critical');
      return;
    }
    if (destroyed) { stopCamera(); return; }
    video.srcObject = stream;
    view.hidden = false;
    await video.play().catch(() => null);
    camBtn.textContent = '關閉相機';
    camBtn.dataset.on = '1';
    setStatus('請將 QR Code 放進框內');
    const tick = async () => {
      if (!stream) return;
      try {
        if (video.readyState >= 2) {
          const text = await detector.detect(video);
          if (text && handleResult(text)) return;
        }
      } catch { /* 單張畫面解碼失敗，繼續下一張 */ }
      timer = setTimeout(tick, SCAN_INTERVAL_MS);
    };
    tick();
  }

  camBtn?.addEventListener('click', () => (camBtn.dataset.on ? (stopCamera(), setStatus('')) : startCamera()));
  if (want && camBtn) startCamera();   // 從平面圖選座位進來：直接開啟相機掃描

  el.querySelector('#photoInput').addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    stopCamera();
    setStatus('辨識中…');
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      detector ||= await makeDetector();
      const text = await detector.detect(img);
      if (!text) setStatus('照片中找不到 QR Code。請靠近一點、對準、避免反光後再拍一次。', 'critical');
      else handleResult(text);
    } catch (err) {
      setStatus(`無法辨識這張照片：${err?.message || err}`, 'critical');
    } finally {
      URL.revokeObjectURL(url);
    }
  });

  el.querySelector('#manualForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const code = new FormData(e.target).get('code');
    if (!String(code || '').trim()) { toast('請輸入網址或座位代碼', 'warn'); return; }
    handleResult(code);
  });

  // 切到背景時關掉相機（省電，也避免 iOS 相機指示燈一直亮著）
  const onVisibility = () => { if (document.visibilityState === 'hidden' && stream) { stopCamera(); setStatus('相機已暫停，請再按一次「開啟相機掃描」'); } };
  document.addEventListener('visibilitychange', onVisibility);

  return {
    destroy() {
      destroyed = true;
      stopCamera();
      document.removeEventListener('visibilitychange', onVisibility);
    },
  };
}
