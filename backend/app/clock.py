"""系統時鐘。所有時間判斷都由後端使用此模組計算。

測試時可以呼叫 advance() 模擬時間流逝（例如暫離 61 分鐘），
不需要真的等待。
"""
from datetime import datetime, timedelta, timezone

_offset = timedelta(0)


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0) + _offset


def advance(**kwargs) -> None:
    global _offset
    _offset += timedelta(**kwargs)


def reset() -> None:
    global _offset
    _offset = timedelta(0)


def iso(dt: datetime) -> str:
    """固定格式的 UTC ISO 字串，可直接以字串比較大小。"""
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse(value: str | None) -> datetime | None:
    if value is None:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
