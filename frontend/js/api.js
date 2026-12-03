// 所有後端呼叫的唯一入口。身分驗證使用 HttpOnly cookie，前端不保存權杖。

export class ApiError extends Error {
  constructor(status, code, message, extra = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.extra = extra;
  }
}

// 後端錯誤一律附中文 message；這裡是後端沒有提供訊息時（例如伺服器當機、代理伺服器錯誤頁）的備用中文說明。
export const STATUS_MESSAGES = {
  400: '請求格式錯誤，請重新操作一次',
  401: '尚未登入或登入已過期，請重新登入',
  403: '你沒有權限執行這個操作',
  404: '找不到資料，可能已被刪除或連結有誤',
  409: '資料狀態已經改變，請重新整理後再試一次',
  422: '輸入的資料不符合規則',
  429: '操作太頻繁，請稍後再試',
  500: '伺服器發生錯誤，請稍後再試',
  502: '伺服器暫時無法連線，請稍後再試',
  503: '伺服器暫時無法提供服務，請稍後再試',
};
export function statusMessage(status) {
  return STATUS_MESSAGES[status] || (status >= 500 ? STATUS_MESSAGES[500] : '發生未預期的錯誤');
}

export async function api(path, { method = 'GET', body } = {}) {
  let res;
  try {
    res = await fetch('/api' + path, {
      method,
      credentials: 'same-origin',
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : {},
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (e) {
    throw new ApiError(0, 'NETWORK_ERROR', '無法連線到伺服器，請確認網路或後端是否啟動');
  }
  let data = null;
  try { data = await res.json(); } catch { /* 非 JSON 回應 */ }
  if (!res.ok) {
    const err = (data && data.error) || {};
    const e = new ApiError(res.status, err.code || `HTTP_${res.status}`, err.message || statusMessage(res.status), err);
    if (res.status === 401 && !path.startsWith('/auth/')) {
      window.dispatchEvent(new CustomEvent('app:unauthorized'));
    }
    throw e;
  }
  return data;
}

export const get = (p) => api(p);
export const post = (p, body = {}) => api(p, { method: 'POST', body });
