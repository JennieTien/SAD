// 所有後端呼叫的唯一入口。身分驗證使用 HttpOnly cookie，前端不保存權杖。

export class ApiError extends Error {
  constructor(status, code, message, extra = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.extra = extra;
  }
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
    const e = new ApiError(res.status, err.code || `HTTP_${res.status}`, err.message || '發生未預期的錯誤', err);
    if (res.status === 401 && !path.startsWith('/auth/')) {
      window.dispatchEvent(new CustomEvent('app:unauthorized'));
    }
    throw e;
  }
  return data;
}

export const get = (p) => api(p);
export const post = (p, body = {}) => api(p, { method: 'POST', body });
