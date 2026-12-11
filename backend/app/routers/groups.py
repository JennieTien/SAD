"""討論室揪團 API。身分一律來自登入權杖；所有規則由 group_services 在後端判斷。"""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .. import group_services as gs
from ..db import get_db
from ..deps import get_current_user, require_admin

router = APIRouter(prefix="/api", tags=["discussion groups"])


def _sweep(conn):
    gs.run_group_sweep(conn)


# ---------------------------------------------------------------- 討論室

@router.get("/discussion/meta")
def discussion_meta(user=Depends(get_current_user), conn=Depends(get_db)):
    return gs.meta(conn)


@router.get("/discussion/rooms")
def discussion_rooms(user=Depends(get_current_user), conn=Depends(get_db),
                     library_id: int | None = None, date: str | None = None,
                     start: str | None = None, end: str | None = None,
                     min_capacity: int | None = Query(None, ge=1, le=30)):
    _sweep(conn)
    return gs.list_rooms(conn, user, library_id=library_id, date_str=date, start=start, end=end,
                         min_capacity=min_capacity)


@router.get("/discussion/recommend")
def discussion_recommend(library_id: int, date: str, start: str, end: str,
                         max_members: int = Query(ge=2, le=30),
                         min_members: int | None = Query(None, ge=2, le=30),
                         user=Depends(get_current_user), conn=Depends(get_db)):
    _sweep(conn)
    return gs.recommend_room(conn, library_id=library_id, date_str=date, start=start, end=end,
                             max_members=max_members, min_members=min_members)


# ---------------------------------------------------------------- 揪團

class GroupIn(BaseModel):
    group_name: str = Field(max_length=200)
    library_id: int
    room_id: int | None = None          # 不指定 = 由系統推薦
    activity_date: str
    start_time: str
    end_time: str
    min_members: int
    max_members: int
    description: str = Field("", max_length=2000)
    recruitment_deadline: str           # ISO 8601；沒有時區時視為台灣時間


@router.get("/groups")
def list_groups(user=Depends(get_current_user), conn=Depends(get_db),
                library_id: int | None = None, date: str | None = None,
                q: str | None = Query(None, max_length=60)):
    _sweep(conn)
    return gs.lobby(conn, user, library_id=library_id, date_str=date, q=q)


@router.post("/groups", status_code=201)
def create_group(body: GroupIn, user=Depends(get_current_user), conn=Depends(get_db)):
    return gs.create_group(conn, user, body.model_dump())


@router.get("/groups/mine")
def mine(user=Depends(get_current_user), conn=Depends(get_db)):
    _sweep(conn)
    return gs.my_groups(conn, user)


@router.get("/groups/{group_id}")
def group_detail(group_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    _sweep(conn)
    return gs.get_group(conn, user, group_id)


@router.post("/groups/{group_id}/join")
def join(group_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return gs.join_group(conn, user, group_id)


@router.post("/groups/{group_id}/leave")
def leave(group_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return gs.leave_group(conn, user, group_id)


@router.post("/groups/{group_id}/cancel")
def cancel(group_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return gs.cancel_group(conn, user, group_id)


# ---------------------------------------------------------------- 群組聊天室

class MessageIn(BaseModel):
    content: str = Field(max_length=4000)


@router.get("/groups/{group_id}/messages")
def messages(group_id: int, after_id: int = Query(0, ge=0), user=Depends(get_current_user), conn=Depends(get_db)):
    return gs.list_messages(conn, user, group_id, after_id=after_id)


@router.post("/groups/{group_id}/messages", status_code=201)
def send(group_id: int, body: MessageIn, user=Depends(get_current_user), conn=Depends(get_db)):
    return gs.send_message(conn, user, group_id, body.content)


# ---------------------------------------------------------------- 館員：場地預約確認

class BookingReviewIn(BaseModel):
    action: str = Field(pattern="^(confirm|reject)$")
    external_ref: str | None = Field(None, max_length=60)
    note: str | None = Field(None, max_length=300)


@router.get("/discussion/bookings")
def bookings(status: str | None = Query(None, pattern="^(pending|confirmed|failed|cancelled)$"),
             admin=Depends(require_admin), conn=Depends(get_db)):
    return gs.list_bookings(conn, status=status)


@router.post("/discussion/bookings/{booking_id}/review")
def review(booking_id: int, body: BookingReviewIn, admin=Depends(require_admin), conn=Depends(get_db)):
    return gs.review_booking(conn, admin, booking_id, body.action, external_ref=body.external_ref, note=body.note)
