"""Persist which incoming chat messages have been viewed."""

from .db import engine


def migrate_chat_receipts():
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            ALTER TABLE chat_message ADD COLUMN IF NOT EXISTS read_at timestamp with time zone;
            CREATE INDEX IF NOT EXISTS idx_chat_unread
                ON chat_message(recipient_id, sender_id, message_id) WHERE read_at IS NULL;
        """)


if __name__ == "__main__":
    migrate_chat_receipts()
