"""Additive catalog migration, independent of the existing manual preview workflow."""
from sqlalchemy import text

from app.services.finance import DDL as FINANCE_DDL
DDL = (
    """CREATE TABLE IF NOT EXISTS catalog_auto_state (
        id INTEGER PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 0,
        policy TEXT, summary TEXT, source_at TIMESTAMP, next_fetch TIMESTAMP, next_plan TIMESTAMP,
        last_error TEXT, fetch_id TEXT, lease_until TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """INSERT INTO catalog_auto_state(id) VALUES(1) ON CONFLICT(id) DO NOTHING""",
    """CREATE TABLE IF NOT EXISTS catalog_auto_controls (
        id INTEGER PRIMARY KEY, sync_enabled INTEGER NOT NULL, publish_new INTEGER NOT NULL
    )""",
    """INSERT INTO catalog_auto_controls(id,sync_enabled,publish_new)
        SELECT id,enabled,enabled FROM catalog_auto_state WHERE id=1 ON CONFLICT(id) DO NOTHING""",
    """CREATE TABLE IF NOT EXISTS catalog_auto_approvals (
        sku TEXT PRIMARY KEY, actor TEXT NOT NULL, approved_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS catalog_auto_offers (
        position INTEGER PRIMARY KEY, decision_key TEXT NOT NULL, status TEXT NOT NULL,
        search_text TEXT NOT NULL, detail TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_auto_status ON catalog_auto_offers(status,position)",
    "CREATE INDEX IF NOT EXISTS ix_auto_key ON catalog_auto_offers(decision_key)",
    """CREATE TABLE IF NOT EXISTS catalog_auto_decisions (
        decision_key TEXT PRIMARY KEY, action TEXT NOT NULL, approved_price BIGINT NOT NULL DEFAULT 0,
        actor TEXT NOT NULL, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS catalog_auto_listings (
        sku TEXT PRIMARY KEY REFERENCES products(sku), source_sku TEXT NOT NULL,
        seller TEXT NOT NULL, cost INTEGER NOT NULL, price BIGINT NOT NULL, valid_until TIMESTAMP NOT NULL,
        active INTEGER NOT NULL, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS catalog_order_routes (
        order_id TEXT PRIMARY KEY REFERENCES topup(id), sku TEXT NOT NULL,
        source_sku TEXT NOT NULL, seller TEXT NOT NULL, max_cost INTEGER NOT NULL,
        locked_at TIMESTAMP, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    "CREATE INDEX IF NOT EXISTS ix_auto_routed ON catalog_order_routes(locked_at)",
)


async def install_auto_schema(engine):
    from app.services.rewards import DDL as REWARDS_DDL
    async with engine.begin() as conn:
        for statement in DDL + FINANCE_DDL + REWARDS_DDL:
            await conn.execute(text(statement))
