import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
import streamlit as st
from artisan_view import render_artisan_dashboard

DB_PATH = Path(__file__).parent / "lux_repair.db"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


@st.cache_resource
def init_db() -> bool:
    """Create SQLite tables and seed demo Luxembourg data on container startup."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS artisans (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                company_name TEXT NOT NULL,
                trade TEXT NOT NULL,
                zone TEXT NOT NULL,
                permit_verified INTEGER DEFAULT 1,
                rating REAL DEFAULT 4.9,
                hourly_rate_eur REAL NOT NULL,
                phone TEXT
            );

            CREATE TABLE IF NOT EXISTS work_orders (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                client_name TEXT NOT NULL,
                client_phone TEXT NOT NULL,
                postal_code TEXT NOT NULL,
                commune TEXT NOT NULL,
                trade TEXT NOT NULL,
                urgency TEXT NOT NULL,
                preferred_slot TEXT NOT NULL,
                problem_summary TEXT NOT NULL,
                ai_diagnosis TEXT NOT NULL,
                recommended_parts TEXT,
                thumbnail_b64 TEXT,
                assigned_artisan_id TEXT,
                status TEXT NOT NULL DEFAULT 'New',
                quote_net_eur REAL,
                vat_rate INTEGER DEFAULT 17,
                quote_total_eur REAL,
                artisan_notes TEXT,
                FOREIGN KEY (assigned_artisan_id) REFERENCES artisans(id)
            );
            """
        )

        existing = conn.execute("SELECT COUNT(*) FROM artisans").fetchone()[0]
        if existing == 0:
            _seed_demo_data(conn)

    return True


def _seed_demo_data(conn: sqlite3.Connection) -> None:
    artisans = [
        (
            "ART-01",
            "Marc Schmit",
            "Schmit Sanitaire & Chauffage Sàrl",
            "Plumbing",
            "Luxembourg-Ville / Kirchberg / Beggen",
            1,
            4.9,
            85.0,
            "+352 621 410 220",
        ),
        (
            "ART-02",
            "Diogo Ferreira",
            "ElectroLux Dépannage Sàrl-S",
            "Electrical",
            "Bertrange / Strassen / Mamer",
            1,
            4.8,
            90.0,
            "+352 691 582 114",
        ),
        (
            "ART-03",
            "Jean-Luc Weber",
            "Weber Multi-Services & Rénovation",
            "Handyman",
            "Luxembourg-Ville / Walferdange / Hesperange",
            1,
            4.9,
            65.0,
            "+352 661 309 845",
        ),
        (
            "ART-04",
            "Kévin Muller",
            "Sanitaire Sud Express Sàrl",
            "Plumbing",
            "Esch-sur-Alzette / Belval / Differdange",
            1,
            4.7,
            80.0,
            "+352 621 774 902",
        ),
    ]

    conn.executemany(
        """
        INSERT INTO artisans (
            id, name, company_name, trade, zone, permit_verified, rating, hourly_rate_eur, phone
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        artisans,
    )

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    demo_orders = [
        (
            "WO-2026-101",
            now,
            "Claire Hoffmann",
            "+352 621 883 101",
            "L-8070",
            "Bertrange",
            "Plumbing",
            "Emergency",
            "Today, 14:00 - 16:00",
            "Active drip under kitchen sink U-bend trap when dishwasher drains.",
            "Likely worn 40mm PVC compression gasket or cracked siphon collar under sink basin.",
            "40mm siphon seal kit, PTFE tape, replacement PVC P-trap",
            None,
            "ART-01",
            "New",
            None,
            17,
            None,
            None,
        ),
        (
            "WO-2026-102",
            now,
            "Thomas Wagner",
            "+352 691 204 519",
            "L-1471",
            "Luxembourg-Gare",
            "Electrical",
            "Within 48h",
            "Tomorrow, 09:00 - 11:00",
            "30mA RCD breaker trips immediately when oven heating element turns on.",
            "Ground fault on kitchen oven circuit or shorted lower heating element.",
            "30mA Type-A RCBO diagnostic check, 2.5mm² terminal blocks",
            None,
            "ART-02",
            "Quoted",
            160.0,
            17,
            187.2,
            "Diagnostic + heating element replacement included.",
        ),
        (
            "WO-2026-103",
            now,
            "Sophie Kieffer",
            "+352 661 912 330",
            "L-4360",
            "Esch-sur-Alzette",
            "Handyman",
            "Flexible",
            "Saturday, 10:00 - 12:00",
            "Mount 65-inch TV bracket onto concrete living room wall and conceal cables.",
            "Reinforced concrete wall requires heavy-duty expansion anchors and masonry drill bits.",
            "M8 Fischer concrete wall plugs, 10mm SDS masonry bit, surface cable channel",
            None,
            "ART-03",
            "Scheduled",
            130.0,
            3,
            133.9,
            "Confirmed 3% LU renovation VAT declaration signed by homeowner.",
        ),
    ]

    conn.executemany(
        """
        INSERT INTO work_orders (
            id, created_at, client_name, client_phone, postal_code, commune,
            trade, urgency, preferred_slot, problem_summary, ai_diagnosis,
            recommended_parts, thumbnail_b64, assigned_artisan_id, status,
            quote_net_eur, vat_rate, quote_total_eur, artisan_notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        demo_orders,
    )


def get_artisans_by_trade(trade: str | None = None) -> list[dict]:
    init_db()
    with get_connection() as conn:
        if trade and trade != "All":
            rows = conn.execute(
                "SELECT * FROM artisans WHERE trade = ? ORDER BY rating DESC", (trade,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM artisans ORDER BY trade, rating DESC").fetchall()
    return [dict(r) for r in rows]


def create_work_order(
    client_name: str,
    client_phone: str,
    postal_code: str,
    commune: str,
    trade: str,
    urgency: str,
    preferred_slot: str,
    problem_summary: str,
    ai_diagnosis: str,
    recommended_parts: str = "",
    thumbnail_b64: str | None = None,
    assigned_artisan_id: str | None = None,
) -> str:
    init_db()
    order_id = f"WO-{datetime.now().strftime('%y%m')}-{uuid.uuid4().hex[:4].upper()}"
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO work_orders (
                id, created_at, client_name, client_phone, postal_code, commune,
                trade, urgency, preferred_slot, problem_summary, ai_diagnosis,
                recommended_parts, thumbnail_b64, assigned_artisan_id, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'New')
            """,
            (
                order_id,
                created_at,
                client_name,
                client_phone,
                postal_code,
                commune,
                trade,
                urgency,
                preferred_slot,
                problem_summary,
                ai_diagnosis,
                recommended_parts,
                thumbnail_b64,
                assigned_artisan_id,
            ),
        )
    return order_id


def get_work_orders(trade: str = "All", status: str = "All") -> list[dict]:
    init_db()
    query = """
        SELECT w.*, a.name AS artisan_name, a.company_name AS artisan_company
        FROM work_orders w
        LEFT JOIN artisans a ON w.assigned_artisan_id = a.id
        WHERE 1=1
    """
    params: list = []
    if trade != "All":
        query += " AND w.trade = ?"
        params.append(trade)
    if status != "All":
        query += " AND w.status = ?"
        params.append(status)

    query += " ORDER BY w.created_at DESC, w.id DESC"

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def update_work_order_quote(
    order_id: str,
    status: str,
    quote_net_eur: float | None = None,
    vat_rate: int = 17,
    artisan_notes: str = "",
) -> None:
    init_db()
    quote_total = (
        round(quote_net_eur * (1 + vat_rate / 100), 2)
        if quote_net_eur is not None and quote_net_eur > 0
        else None
    )
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE work_orders
            SET status = ?,
                quote_net_eur = ?,
                vat_rate = ?,
                quote_total_eur = ?,
                artisan_notes = ?
            WHERE id = ?
            """,
            (status, quote_net_eur, vat_rate, quote_total, artisan_notes, order_id),
        )
app_mode = st.radio(
    "Select View",
    ["🏠 Homeowner Triage", "🔧 Artisan Work-Order View"],
    horizontal=True,
    label_visibility="collapsed",
)
st.divider()

if app_mode == "🔧 Artisan Work-Order View":
    render_artisan_dashboard()
else:
    # Indent all of your existing Homeowner Triage UI (title, uploader, analysis, booking, tracker) 4 spaces here
    st.title("LuxFix AI — Video Repair Triage")
    # ... rest of your existing homeowner code ...