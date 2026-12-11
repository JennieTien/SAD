// 座位相關操作（入座、暫離、回座、離座、檢舉）。所有判斷最終由後端決定，
// 前端只負責確認視窗與錯誤訊息呈現。
import { post } from './api.js';
import { confirmDialog, toast, errorToast } from './ui.js';

const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));

// 入座一律以掃描到的座位 QR Code 為準（後端不接受只給座位編號）。
// ask=false：使用者剛用相機掃描，掃描本身就是確認，不再跳確認視窗（換座仍會詢問）。
export async function sitDown({ qrToken, label, ask = true }) {
  const body = { qr_token: qrToken };
  if (ask) {
    const ok = await confirmDialog({ title: '確認入座', message: `確認要使用 ${label} 嗎？`, confirmLabel: '確認入座' });
    if (!ok) return null;
  }
  try {
    const res = await post('/sessions', body);
    toast(`已入座：${res.library_name} ${res.seat_no} 號座位`, 'success');
    refresh();
    return res;
  } catch (e) {
    if (e.code === 'SWITCH_REQUIRED') {
      const again = await confirmDialog({
        title: '你已經有座位了', message: e.message,
        confirmLabel: '釋出原座位並換座', danger: true,
      });
      if (!again) return null;
      try {
        const res = await post('/sessions', { ...body, confirm_switch: true });
        toast(`已釋出 ${res.switched_from.library_name} ${res.switched_from.seat_no} 號，改為使用 ${res.library_name} ${res.seat_no} 號`, 'success', 5000);
        refresh();
        return res;
      } catch (e2) { errorToast(e2); refresh(); return null; }
    }
    errorToast(e);
    refresh();
    return null;
  }
}

export async function goAway(sessionId, rules = { away_limit_minutes: 60 }) {
  const ok = await confirmDialog({
    title: '暫離座位',
    message: `暫離期間座位仍保留給你。暫離上限為 ${rules.away_limit_minutes} 分鐘，超過後其他同學可以提出檢舉。`,
    confirmLabel: '開始暫離',
  });
  if (!ok) return;
  try { await post(`/sessions/${sessionId}/away`); toast('已開始暫離計時', 'success'); }
  catch (e) { errorToast(e); }
  refresh();
}

export async function returnSeat(sessionId) {
  try {
    const res = await post(`/sessions/${sessionId}/return`);
    toast(res.reports_cleared ? '歡迎回座，館員處理前已回座，檢舉已解除，不會記違規' : '歡迎回座', 'success');
  } catch (e) { errorToast(e); }
  refresh();
}

export async function leaveSeat(sessionId, label = '目前的座位') {
  const ok = await confirmDialog({
    title: '離座', message: `確定要離開 ${label} 嗎？離座後座位將立即釋出給其他同學。`,
    confirmLabel: '確認離座', danger: true,
  });
  if (!ok) return;
  try { await post(`/sessions/${sessionId}/leave`); toast('已離座，座位已釋出', 'success'); }
  catch (e) { errorToast(e); }
  refresh();
}

export async function reportSeat(sessionId, label) {
  const ok = await confirmDialog({
    title: '檢舉超時暫離',
    message: `確定要檢舉 ${label} 嗎？送出後會通知館內工作人員到場，收走物品並確認後才會釋出座位。請確認座位上確實無人使用。`,
    confirmLabel: '送出檢舉', danger: true,
    extraHtml: `<label class="field">補充說明（選填，例如桌上留有哪些物品）
      <textarea name="note" rows="2" maxlength="200" placeholder="例如：桌上有筆電和水壺，座位上沒有人"></textarea></label>`,
  });
  if (!ok) return;
  try {
    const note = (ok.note || '').trim();
    await post('/reports', { session_id: sessionId, ...(note ? { note } : {}) });
    toast('檢舉成功，已通知館員到場處理；館員確認後座位就會釋出', 'success', 5000);
  } catch (e) { errorToast(e); }
  refresh();
}
