from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from .db import engine


class ProfileInput(BaseModel):
    nickname: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    bio: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""


class MessageInput(BaseModel):
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ReadChatInput(BaseModel):
    through_id: int = Field(gt=0, le=9_223_372_036_854_775_807)


def get_profile(user_id):
    with engine.connect() as connection:
        return require_profile(connection, user_id)


def require_profile(connection, user_id):
    profile = connection.execute(text("""
        SELECT u.user_id, COALESCE(p.nickname, u.real_name) AS nickname,
               COALESCE(p.bio, '') AS bio, p.avatar IS NOT NULL AS has_avatar
        FROM sys_user u LEFT JOIN user_profile p USING (user_id)
        WHERE u.user_id = :user_id AND u.role_code = 'user'
    """), {"user_id": user_id}).mappings().one_or_none()
    if profile is None:
        raise HTTPException(404, "没有找到这个用户。")
    return dict(profile)


def save_profile(user_id, details, avatar, replace_avatar):
    with engine.begin() as connection:
        found = connection.execute(text("""
            INSERT INTO user_profile (user_id, nickname, bio, avatar)
            SELECT user_id, :nickname, :bio, :avatar FROM sys_user
            WHERE user_id = :user_id AND role_code = 'user'
            ON CONFLICT (user_id) DO UPDATE
            SET nickname = excluded.nickname, bio = excluded.bio,
                avatar = CASE WHEN :replace_avatar THEN excluded.avatar ELSE user_profile.avatar END
            RETURNING user_id
        """), {"user_id": user_id, **details.model_dump(), "avatar": avatar,
                "replace_avatar": replace_avatar}).scalar_one_or_none()
    if found is None:
        raise HTTPException(404, "没有找到这个用户。")


def get_avatar(user_id):
    with engine.connect() as connection:
        avatar = connection.execute(text("""
            SELECT p.avatar FROM user_profile p JOIN sys_user u USING (user_id)
            WHERE p.user_id = :user_id AND u.role_code = 'user'
        """), {"user_id": user_id}).scalar_one_or_none()
    if avatar is None:
        raise HTTPException(404, "这个用户还没有上传头像。")
    return avatar


def _pair(user_id, peer_id):
    return {"low": min(user_id, peer_id), "high": max(user_id, peer_id)}


def friend_state(user_id, peer_id):
    if user_id == peer_id:
        return "self"
    with engine.connect() as connection:
        relation = connection.execute(text("""
            SELECT requested_by, accepted_at FROM friendship
            WHERE user_low = :low AND user_high = :high
        """), _pair(user_id, peer_id)).mappings().one_or_none()
    if relation is None:
        return "none"
    if relation["accepted_at"] is not None:
        return "friend"
    return "outgoing" if relation["requested_by"] == user_id else "incoming"


def request_friend(user_id, peer_id):
    if user_id == peer_id:
        raise HTTPException(422, "不能添加自己为好友。")
    with engine.begin() as connection:
        require_profile(connection, peer_id)
        connection.execute(text("""
            INSERT INTO friendship (user_low, user_high, requested_by)
            VALUES (:low, :high, :user_id) ON CONFLICT DO NOTHING
        """), {**_pair(user_id, peer_id), "user_id": user_id})


def respond_to_friend(user_id, peer_id, accept):
    with engine.begin() as connection:
        params = {**_pair(user_id, peer_id), "peer_id": peer_id}
        relation = connection.execute(text("""
            SELECT requested_by, accepted_at FROM friendship
            WHERE user_low = :low AND user_high = :high FOR UPDATE
        """), params).mappings().one_or_none()
        if relation is None or relation["requested_by"] != peer_id:
            raise HTTPException(404, "没有找到这条好友申请。")
        if relation["accepted_at"] is not None:
            if accept:
                return
            raise HTTPException(409, "该好友申请已接受。")
        if accept:
            connection.execute(text("""
                UPDATE friendship SET accepted_at = now()
                WHERE user_low = :low AND user_high = :high
            """), params)
        else:
            connection.execute(text("""
                DELETE FROM friendship WHERE user_low = :low AND user_high = :high
            """), params)


def chat_contacts(user_id):
    with engine.connect() as connection:
        rows = connection.execute(text("""
            WITH contacts AS (
                SELECT CASE WHEN user_low = :id THEN user_high ELSE user_low END AS peer_id,
                       accepted_at, requested_by
                FROM friendship WHERE :id IN (user_low, user_high)
            ), conversations AS (
                SELECT recipient_id AS peer_id, message_id, body, sent_at, sender_id
                FROM chat_message WHERE sender_id = :id
                UNION ALL
                SELECT sender_id AS peer_id, message_id, body, sent_at, sender_id
                FROM chat_message WHERE recipient_id = :id
            ), recent AS (
                SELECT DISTINCT ON (peer_id) peer_id, body, sent_at, sender_id
                FROM conversations ORDER BY peer_id, message_id DESC
            ), unread AS (
                SELECT sender_id, count(*) AS count
                FROM chat_message WHERE recipient_id = :id AND read_at IS NULL
                GROUP BY sender_id
            )
            SELECT u.user_id, COALESCE(p.nickname, u.real_name) AS nickname,
                   p.avatar IS NOT NULL AS has_avatar, c.accepted_at IS NOT NULL AS is_friend,
                   c.accepted_at IS NULL AND c.requested_by = u.user_id AS incoming,
                   left(r.body, 80) AS last_body, r.sender_id = :id AS last_sent_by_me,
                   r.sent_at AS last_sent_at, COALESCE(unread.count, 0) AS unread_count
            FROM contacts c FULL JOIN recent r USING (peer_id)
            JOIN sys_user u ON u.user_id = COALESCE(c.peer_id, r.peer_id)
            LEFT JOIN user_profile p USING (user_id)
            LEFT JOIN unread ON unread.sender_id = u.user_id
            WHERE u.role_code = 'user'
            ORDER BY r.sent_at DESC NULLS LAST, nickname, u.user_id
        """), {"id": user_id})
        return [dict(row) for row in rows.mappings()]


def chat_messages(user_id, peer_id, before=None, after=None):
    if user_id == peer_id:
        raise HTTPException(422, "请选择其他用户。")
    with engine.connect() as connection:
        require_profile(connection, peer_id)
        rows = connection.execute(text("""
            SELECT message_id, sender_id = :id AS mine, body, sent_at
            FROM chat_message
            WHERE ((sender_id = :id AND recipient_id = :peer) OR (sender_id = :peer AND recipient_id = :id))
              AND (CAST(:before AS bigint) IS NULL OR message_id < :before)
              AND (CAST(:after AS bigint) IS NULL OR message_id > :after)
            ORDER BY
              CASE WHEN CAST(:after AS bigint) IS NOT NULL THEN message_id END ASC,
              message_id DESC
            LIMIT 51
        """), {"id": user_id, "peer": peer_id, "before": before, "after": after}).mappings().all()
    messages = rows[:50]
    if after is None:
        messages = reversed(messages)
    return {"messages": [dict(row) for row in messages], "more": len(rows) > 50}


def mark_chat_read(user_id, peer_id, through_id):
    with engine.begin() as connection:
        connection.execute(text("""
            UPDATE chat_message SET read_at = now()
            WHERE recipient_id = :id AND sender_id = :peer AND message_id <= :through AND read_at IS NULL
        """), {"id": user_id, "peer": peer_id, "through": through_id})


def send_message(user_id, peer_id, message):
    if user_id == peer_id:
        raise HTTPException(422, "不能给自己发送消息。")
    with engine.begin() as connection:
        require_profile(connection, peer_id)
        low, high = sorted((user_id, peer_id))
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:pair, 0))"),
                           {"pair": f"chat:{low}:{high}"})
        connection.execute(text("""
            INSERT INTO chat_message (sender_id, recipient_id, body)
            VALUES (:user_id, :peer_id, :body)
        """), {"user_id": user_id, "peer_id": peer_id, "body": message.body})
