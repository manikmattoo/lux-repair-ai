import base64
import io
import tempfile
from pathlib import Path
import streamlit as st
from PIL import Image
import db


def normalize_trade(raw_trade: str | None) -> str:
    """Map AI triage category strings to canonical DB trades."""
    if not raw_trade:
        return "Handyman"
    val = raw_trade.strip().lower()
    if any(k in val for k in ("plumb", "sanit", "water", "pipe", "leak", "chauffage", "boiler")):
        return "Plumbing"
    if any(k in val for k in ("electr", "wire", "breaker", "socket", "power", "light", "rcd")):
        return "Electrical"
    return "Handyman"


def extract_thumbnail_b64(uploaded_file) -> str | None:
    """Extract and compress a single JPEG frame (<=640px) from an uploaded image or video."""
    if uploaded_file is None:
        return None

    file_bytes = uploaded_file.getvalue()
    mime = getattr(uploaded_file, "type", "") or ""
    pil_img = None

    try:
        if mime.startswith("image/"):
            pil_img = Image.open(io.BytesIO(file_bytes)).convert("RGB")
        elif mime.startswith("video/"):
            import cv2  # Optional: falls back cleanly if opencv-python-headless is not installed

            suffix = Path(uploaded_file.name).suffix or ".mp4"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(file_bytes)
                tmp_path = tmp.name

            cap = cv2.VideoCapture(tmp_path)
            success, frame = cap.read()
            cap.release()
            Path(tmp_path).unlink(missing_ok=True)

            if success and frame is not None:
                rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                pil_img = Image.fromarray(rgb_frame)
    except Exception:
        return None

    if pil_img is None:
        return None

    pil_img.thumbnail((640, 640))
    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=75, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def render_booking_flow(triage: dict, thumbnail_b64: str | None = None) -> None:
    """Render artisan matching, slot selection, and SQLite booking persistence."""
    db.init_db()

    trade = normalize_trade(triage.get("trade") or triage.get("category"))
    urgency = triage.get("urgency", "Within 48h")
    summary = triage.get("problem_summary") or triage.get("summary") or "Household repair request"
    diagnosis = triage.get("ai_diagnosis") or triage.get("diagnosis") or summary
    parts = triage.get("recommended_parts") or triage.get("parts") or ""
    if isinstance(parts, list):
        parts = ", ".join(str(p) for p in parts)

    st.divider()
    st.subheader("Book a Verified Luxembourg Technician")

    artisans = db.get_artisans_by_trade(trade)
    if not artisans:
        artisans = db.get_artisans_by_trade("All")

    artisan_options = {
        f"{a['company_name']} ({a['name']}) — €{a['hourly_rate_eur']:.0f}/hr · ★ {a['rating']} · {a['zone']}": a
        for a in artisans
    }

    with st.form("client_booking_form", clear_on_submit=False):
        selected_label = st.selectbox(
            f"Matched {trade} Specialists (Permit Verified)",
            options=list(artisan_options.keys()),
        )

        col1, col2 = st.columns(2)
        with col1:
            postal_code = st.text_input("Postal Code", value="L-1471", placeholder="e.g. L-8070")
            client_name = st.text_input("Your Name", placeholder="e.g. Marc Klein")
        with col2:
            commune = st.text_input("Commune / District", value="Luxembourg-Ville", placeholder="e.g. Bertrange")
            client_phone = st.text_input("Phone / WhatsApp", placeholder="+352 621 ...")

        preferred_slot = st.selectbox(
            "Preferred Arrival Window",
            options=[
                "Today — Emergency Window (within 3 hrs)",
                "Tomorrow — Morning (08:30 - 11:30)",
                "Tomorrow — Afternoon (13:30 - 17:00)",
                "This Week — Flexible Slot",
            ],
        )

        submitted = st.form_submit_button("Confirm Work-Order Request", type="primary", use_container_width=True)

    if submitted:
        if not client_name.strip() or not client_phone.strip() or not postal_code.strip():
            st.error("Please enter your name, phone number, and Luxembourg postal code to submit.")
            return

        chosen_artisan = artisan_options[selected_label]
        order_id = db.create_work_order(
            client_name=client_name.strip(),
            client_phone=client_phone.strip(),
            postal_code=postal_code.strip().upper(),
            commune=commune.strip() or "Luxembourg",
            trade=trade,
            urgency=urgency,
            preferred_slot=preferred_slot,
            problem_summary=summary,
            ai_diagnosis=diagnosis,
            recommended_parts=parts,
            thumbnail_b64=thumbnail_b64,
            assigned_artisan_id=chosen_artisan["id"],
        )
        st.session_state["last_booking_id"] = order_id
        st.session_state["last_booking_artisan"] = chosen_artisan

    if "last_booking_id" in st.session_state:
        order_id = st.session_state["last_booking_id"]
        art = st.session_state.get("last_booking_artisan", {})
        st.success(f"Work Order **{order_id}** created and dispatched to **{art.get('company_name', 'Technician')}**.")
        with st.container(border=True):
            st.markdown(f"**Reference ID:** `{order_id}`  |  **Status:** `New (Awaiting Artisan Quote)`")
            st.markdown(f"**Assigned Artisan:** {art.get('name')} ({art.get('company_name')}) · {art.get('phone')}")
            st.markdown(f"**Base Rate:** €{art.get('hourly_rate_eur', 85):.0f}/hr + materials (final *devis* sent before work begins)")


def render_order_status_tracker() -> None:
    """Allow homeowners to look up live work-order status and artisan quotes."""
    db.init_db()
    with st.expander("Track Existing Work Order", expanded=False):
        default_id = st.session_state.get("last_booking_id", "WO-2026-102")
        lookup_id = st.text_input("Work-Order Reference ID", value=default_id).strip().upper()
        if lookup_id:
            matches = [o for o in db.get_work_orders() if o["id"].upper() == lookup_id]
            if not matches:
                st.warning(f"No work order found for `{lookup_id}`.")
            else:
                order = matches[0]
                st.markdown(
                    f"**Status:** `{order['status']}` · **Trade:** {order['trade']} · "
                    f"**Artisan:** {order.get('artisan_company') or 'Unassigned'}"
                )
                if order.get("quote_total_eur"):
                    st.info(
                        f"**Artisan Quote (Devis):** €{order['quote_net_eur']:.2f} net + "
                        f"{order['vat_rate']}% LU VAT = **€{order['quote_total_eur']:.2f} TTC**\n\n"
                        f"*Note:* {order.get('artisan_notes') or '—'}"
                    )
