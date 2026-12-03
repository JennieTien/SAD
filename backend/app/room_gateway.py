"""討論室預約系統介接層（Adapter）。

目前尚未串接政大討論室預約系統，使用 MockRoomGateway：
- 成團後只在本系統建立一筆「待確認」（pending）的預約申請，絕不假裝已完成學校正式預約。
- 由館員在「討論室揪團 → 場地預約確認」人工確認或標示失敗。

未來串接時，新增一個實作相同介面的類別（例如 NccuRoomGateway），在 request_booking()
呼叫學校 API：
- 先查詢該時段是否仍可預約（避免同一時段重複預約）；
- 預約成功回傳 {"status": "confirmed", "external_ref": "<學校預約編號>"}；
- 已被他人預約回傳 {"status": "failed", "note": "..."}。
group_services 會依回傳結果更新 room_booking 並通知所有成員，其他程式不需修改。
"""
from __future__ import annotations

from . import config


class MockRoomGateway:
    name = "mock"
    is_live = False   # False = 不是即時真實資料

    def request_booking(self, booking: dict) -> dict:
        return {
            "status": "pending",
            "external_ref": None,
            "note": "尚未串接政大討論室預約系統：請發起人至學校系統完成預約，並由館員確認後才算預約成功。",
        }


def get_gateway():
    if config.ROOM_DATA_SOURCE == "mock":
        return MockRoomGateway()
    raise RuntimeError(f"尚未實作的討論室資料來源：{config.ROOM_DATA_SOURCE}")
