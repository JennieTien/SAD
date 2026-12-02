// 座位相關操作（入座、暫離、回座、離座、檢舉）。所有判斷最終由後端決定，
// 前端只負責確認視窗與錯誤訊息呈現。
import { post } from './api.js';
import { confirmDialog, toast, errorToast } from './ui.js';

const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));

export async function sitDown({ seatId, qrToken, label }) {
  const body = qrToken ? { qr_token: qrToken } : { seat_id: seatId };
  const ok = await confirmDialog({ title: '確認入座', message: `確認要使用 ${label} 嗎？`, confirmLabel: '確認入座' });
  if (!ok) return null;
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

export async function goAway(sessionId, rules = { away_limit_minutes: 30 }) {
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
    toast(res.was_flagged ? '已於期限內回座，檢舉已解除，不會記違規' : '歡迎回座', 'success');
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

export async function reportSeat(sessionId, label, threshold = 2) {
  const ok = await confirmDialog({
    title: '檢舉超時暫離',
    message: `確定要檢舉 ${label} 嗎？需要 ${threshold} 位不同同學檢舉，座位才會進入待回座狀態。請確認座位上確實無人使用。`,
    confirmLabel: '送出檢舉', danger: true,
  });
  if (!ok) return;
  try {
    const res = await post('/reports', { session_id: sessionId });
    toast(res.flagged
      ? `已達 ${res.report_count} 人檢舉，系統已通知使用者於 15 分鐘內回座`
      : `檢舉成功，目前 ${res.report_count} / ${res.report_threshold} 人檢舉`, 'success', 5000);
  } catch (e) { errorToast(e); }
  refresh();
}
