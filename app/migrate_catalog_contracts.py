"""Allow a demo lease to refer to a catalog listing."""

from .db import engine


def migrate_catalog_contracts():
    with engine.begin() as connection:
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(413012033)")
        connection.exec_driver_sql("""
            ALTER TABLE lease_contract ALTER COLUMN house_id DROP NOT NULL;
            ALTER TABLE lease_contract ADD COLUMN IF NOT EXISTS catalog_ref varchar(40);
            ALTER TABLE lease_contract ADD COLUMN IF NOT EXISTS catalog_title text;
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'lease_contract'::regclass
                      AND conname = 'lease_contract_target_check'
                ) THEN
                    ALTER TABLE lease_contract ADD CONSTRAINT lease_contract_target_check CHECK (
                        (house_id IS NOT NULL AND catalog_ref IS NULL AND catalog_title IS NULL)
                        OR (house_id IS NULL AND catalog_ref IS NOT NULL AND catalog_title IS NOT NULL)
                    );
                END IF;
            END $$;
            CREATE UNIQUE INDEX IF NOT EXISTS uq_catalog_current_contract
                ON lease_contract (catalog_ref) WHERE catalog_ref IS NOT NULL AND status IN (1, 2);
        """)


if __name__ == "__main__":
    migrate_catalog_contracts()
    print("采集房源演示合同迁移完成。")
