import base64
import streamlit as st
import db

STATUS_OPTIONS = ["New", "Quoted", "Scheduled", "Completed", "Declined"]


def render_artisan_dashboard() -> None:
    """Mobile-friendly work-order management and LU VAT quoting view for technicians."""
    db.init_db()

    st.title("LuxFix Pro — Artisan Work Orders")
    st.caption("Review AI-triaged job requests, inspect problem frames, and send 3% or 17% LU VAT quotes.")

    all_orders = db.get_work_orders()

    # Top KPI strip (2x2 grid for mobile screens)
    new_count = sum(1 for o in all_orders if o["status"] == "New")
    quoted_count = sum(1 for o in all_orders if o["status"] == "Quoted")
    scheduled_count = sum(1 for o in all_orders if o["status"] == "Scheduled")
    pipeline_eur = sum(
        float(o["quote_total_eur"] or 0.0)
        for o in all_orders
        if o["status"] in ("Quoted", "Scheduled", "Completed")
    )

    r1c1, r1c2 = st.columns(2)
    r1c1.metric("New Requests", new_count)
    r1c2.metric("Quoted (Devis Sent)", quoted_count)

    r2c1, r2c2 = st.columns(2)
    r2c1.metric("Scheduled Jobs", scheduled_count)
    r2c2.metric("Pipeline (TTC)", f"€{pipeline_eur:,.0f}")

    # Filter bar
    f1, f2 = st.columns(2)
    with f1:
        trade_filter = st.selectbox("Filter by Trade", ["All", "Plumbing", "Electrical", "Handyman"])
    with f2:
        status_filter = st.selectbox("Filter by Status", ["All"] + STATUS_OPTIONS)

    orders = db.get_work_orders(trade=trade_filter, status=status_filter)

    if not orders:
        st.info("No work orders match the selected filters.")
        return

    for order in orders:
        with st.container(border=True):
            # Header row
            h1, h2 = st.columns([3, 1])
            with h1:
                st.markdown(f"### `{order['id']}` · {order['trade']} ({order['commune']} {order['postal_code']})")
            with h2:
                st.markdown(f"**Status:** `{order['status']}`")

            st.markdown(
                f"**Slot:** {order['preferred_slot']}  |  **Urgency:** `{order['urgency']}`  |  "
                f"**Dispatched to:** {order.get('artisan_company') or 'Open Pool'}"
            )
            st.markdown(f"**Client:** {order['client_name']} · `{order['client_phone']}`")

            # Problem summary + thumbnail frame
            if order.get("thumbnail_b64"):
                img_col, desc_col = st.columns([1, 2])
                with img_col:
                    st.image(
                        base64.b64decode(order["thumbnail_b64"]),
                        caption="Captured video frame",
                        use_container_width=True,
                    )
                with desc_col:
                    st.write(order["problem_summary"])
                    if order.get("recommended_parts"):
                        st.markdown(f"**Van Parts Checklist:** {order['recommended_parts']}")
            else:
                st.write(order["problem_summary"])
                if order.get("recommended_parts"):
                    st.markdown(f"**Van Parts Checklist:** {order['recommended_parts']}")

            with st.expander("Technical Diagnosis & FR/DE Brief"):
                st.text(order["ai_diagnosis"])

            if order.get("quote_total_eur"):
                st.success(
                    f"Active Quote: **€{order['quote_net_eur']:.2f} HTVA** + "
                    f"**{order['vat_rate']}% LU VAT** = **€{order['quote_total_eur']:.2f} TTC**"
                )

            # Artisan Quote & Status Action Form
            with st.form(key=f"artisan_action_{order['id']}"):
                c1, c2, c3 = st.columns([1.2, 1.3, 1.2])
                net_eur = c1.number_input(
                    "Net Quote (€ HTVA)",
                    min_value=0.0,
                    max_value=10000.0,
                    step=10.0,
                    value=float(order["quote_net_eur"] or 0.0),
                )
                vat_choice = c2.selectbox(
                    "Luxembourg VAT",
                    options=[17, 3],
                    index=1 if order.get("vat_rate") == 3 else 0,
                    format_func=lambda v: "17% Standard VAT" if v == 17 else "3% Renovation VAT (≥10y)",
                )
                current_idx = STATUS_OPTIONS.index(order["status"]) if order["status"] in STATUS_OPTIONS else 0
                next_status = c3.selectbox("Work-Order Status", options=STATUS_OPTIONS, index=current_idx)

                notes = st.text_input(
                    "Artisan Note / Devis Details",
                    value=order.get("artisan_notes") or "",
                    placeholder="e.g. Includes call-out, replacement seal kit, and 1h labor.",
                )

                if st.form_submit_button("Update Work Order & Send Quote", type="primary", use_container_width=True):
                    db.update_work_order_quote(
                        order_id=order["id"],
                        status=next_status,
                        quote_net_eur=net_eur if net_eur > 0 else None,
                        vat_rate=vat_choice,
                        artisan_notes=notes.strip(),
                    )
                    st.rerun()