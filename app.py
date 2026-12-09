import json
import os
import tempfile
import time
from pathlib import Path
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from artisan_view import render_artisan_dashboard

import db
from booking_flow import (
    extract_thumbnail_b64,
    normalize_trade,
    render_order_status_tracker,
)

# 1. Page config & database startup (must be first Streamlit call)
st.set_page_config(page_title="LuxFix AI — Home Repair Triage", layout="centered")
db.init_db()

# 2. Load API key (Streamlit Cloud Secrets first, local .env fallback) and prompt files
load_dotenv()
api_key = st.secrets.get("GEMINI_API_KEY") if "GEMINI_API_KEY" in st.secrets else os.getenv("GEMINI_API_KEY")
client = genai.Client(api_key=api_key)

BASE_DIR = Path(__file__).parent
SYSTEM_PROMPT = (BASE_DIR / "prompts" / "video_triage_system.txt").read_text(encoding="utf-8")
TRIAGE_SCHEMA = json.loads((BASE_DIR / "schemas" / "video_triage_schema.json").read_text(encoding="utf-8"))

# 3. Luxembourg artisan directory
MOCK_ARTISANS = [
    {"id": "ART-01", "name": "LuxPlomb S.à r.l.", "trade": "plumber_heating", "communes": ["Luxembourg", "Bertrange", "Strassen"], "hourly_rate": 68, "callout": 45, "vat_registered_lu": True, "languages": ["FR", "EN", "LU"], "next_slot": "Tomorrow, 09:00"},
    {"id": "ART-04", "name": "Sanitaire Muller", "trade": "plumber_heating", "communes": ["Luxembourg", "Hesperange", "Walferdange"], "hourly_rate": 62, "callout": 40, "vat_registered_lu": True, "languages": ["DE", "LU", "FR"], "next_slot": "Today, 16:30"},
    {"id": "ART-02", "name": "ElectroRapid LU", "trade": "electrician", "communes": ["Luxembourg", "Bertrange", "Mamer"], "hourly_rate": 75, "callout": 50, "vat_registered_lu": True, "languages": ["FR", "EN", "PT"], "next_slot": "Tomorrow, 11:00"},
    {"id": "ART-03", "name": "BricoFix Luxembourg", "trade": "general_handyman", "communes": ["Luxembourg", "Bertrange", "Strassen"], "hourly_rate": 45, "callout": 25, "vat_registered_lu": True, "languages": ["EN", "FR"], "next_slot": "Today, 14:00"},
]

FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
]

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

def analyze_video(file_path: str, user_notes: str = "") -> dict:
    uploaded = client.files.upload(file=file_path)

    while uploaded.state.name == "PROCESSING":
        time.sleep(2)
        uploaded = client.files.get(name=uploaded.name)

    prompt_text = "Analyze this home repair video and return the structured triage assessment."
    if user_notes.strip():
        prompt_text += f"\n\nResident's written explanation of the problem:\n{user_notes.strip()}"

    last_error = None
    for model_name in FALLBACK_MODELS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[uploaded, prompt_text],
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=TRIAGE_SCHEMA,
                    temperature=0.1,
                ),
            )
            return json.loads(response.text)
        except errors.APIError as e:
            last_error = e
            if e.code in (429, 503):
                time.sleep(1)
                continue
            raise

    raise last_error


def calculate_estimate(min_mins: int, max_mins: int, hourly_rate: float, callout: float, is_emergency: bool, eligible_3pct_vat: bool):
    multiplier = 1.5 if is_emergency else 1.0
    vat_rate = 0.03 if eligible_3pct_vat else 0.17

    low_net = callout + (min_mins / 60.0) * hourly_rate * multiplier
    high_net = callout + (max_mins / 60.0) * hourly_rate * multiplier

    return round(low_net * (1 + vat_rate), 2), round(high_net * (1 + vat_rate), 2), int(vat_rate * 100)


# 4. Website User Interface
st.title("LuxFix AI — Video Repair Triage")
st.caption("Upload a short video explaining the issue to get an instant diagnosis, Luxembourg price estimate, and available local pros.")

col1, col2 = st.columns(2)
with col1:
    commune = st.selectbox("Your Commune", ["Luxembourg", "Bertrange", "Strassen", "Hesperange", "Mamer", "Walferdange"])
with col2:
    eligible_3pct = st.checkbox("Primary residence ≥ 10 years old (3% VAT)", value=False)

video_file = st.file_uploader("Upload repair video (.mp4 or .mov)", type=["mp4", "mov"])
user_notes = st.text_area(
    "Describe the problem (optional — helpful if your video has no audio)",
    placeholder="Example: Water drips from the white pipe under the kitchen sink whenever the washing machine drains.",
    height=100,
)

# 5. Run Gemini analysis and save result + thumbnail in session_state
if video_file and st.button("Analyze Problem", type="primary"):
    with st.spinner("Analyzing video, notes, and Luxembourg trade rules..."):
        thumb_b64 = extract_thumbnail_b64(video_file)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            tmp.write(video_file.getvalue())
            temp_path = tmp.name

        result = analyze_video(temp_path, user_notes)
        os.remove(temp_path)

    st.session_state["triage_result"] = result
    st.session_state["triage_thumb"] = thumb_b64
    st.session_state.pop("selected_offer", None)
    st.session_state.pop("last_booking_id", None)

# 6. Render Triage Output & Booking Flow OUTSIDE the Analyze button block
if "triage_result" in st.session_state:
    result = st.session_state["triage_result"]

    if result["safety_hazard"]["is_immediate_danger"]:
        st.error(f"IMMEDIATE DANGER: {result['safety_hazard']['immediate_action_advice']}")

    conf = result["confidence_and_clarification"]
    if conf["needs_user_clarification"]:
        st.warning(f"More clarity needed (Confidence: {conf['confidence_score']:.0%}): {conf['clarification_question_en']}")
    else:
        diag = result["diagnosis"]
        labor = result["labor_estimate"]
        summaries = result["localized_summaries"]

        st.subheader("1. AI Diagnosis")
        st.write(summaries["resident_summary_en"])
        st.markdown(
            f"**Required Trade:** `{diag['trade_category']}` | **Urgency:** `{diag['urgency']}` | "
            f"**Est. Labor:** {labor['estimated_duration_minutes_min']}–{labor['estimated_duration_minutes_max']} mins"
        )

        if diag["likely_parts_needed"]:
            st.markdown("**Parts the pro should bring:** " + ", ".join(diag["likely_parts_needed"]))

        with st.expander("View Generated French & German Artisan Work Orders"):
            st.markdown(f"**FR:** {summaries['artisan_brief_fr']}")
            st.markdown(f"**DE:** {summaries['artisan_brief_de']}")

        st.subheader("2. Matched Local Artisans & Estimated Total")
        matches = [a for a in MOCK_ARTISANS if a["trade"] == diag["trade_category"] and commune in a["communes"]]

        if not matches:
            st.info("No artisans configured for this trade/commune yet.")
        else:
            is_emergency = diag["urgency"] == "emergency_same_day"
            for pro in matches:
                low_ttc, high_ttc, vat_pct = calculate_estimate(
                    labor["estimated_duration_minutes_min"],
                    labor["estimated_duration_minutes_max"],
                    pro["hourly_rate"],
                    pro["callout"],
                    is_emergency,
                    eligible_3pct and pro["vat_registered_lu"],
                )
                with st.container(border=True):
                    st.markdown(f"### {pro['name']}")
                    st.write(f"Languages: {', '.join(pro['languages'])} | Rate: €{pro['hourly_rate']}/h + €{pro['callout']} call-out")
                    st.markdown(f"**Estimated Total (incl. {vat_pct}% VAT): €{low_ttc} – €{high_ttc}**")
                    if st.button(f"Book {pro['next_slot']}", key=f"book_{pro['name']}"):
                        st.session_state["selected_offer"] = {
                            "artisan_id": pro["id"],
                            "artisan_name": pro["name"],
                            "slot": pro["next_slot"],
                            "estimate": f"€{low_ttc} – €{high_ttc} (incl. {vat_pct}% VAT)",
                        }
                        st.session_state.pop("last_booking_id", None)

        # 7. Contact & Postal Code Confirmation Form when an artisan slot is clicked
        if "selected_offer" in st.session_state:
            offer = st.session_state["selected_offer"]
            st.divider()
            st.info(
                f"Completing booking with **{offer['artisan_name']}** for **{offer['slot']}** "
                f"— Estimated Total: **{offer['estimate']}**"
            )

            with st.form("confirm_artisan_booking"):
                c1, c2, c3 = st.columns(3)
                client_name = c1.text_input("Your Name", placeholder="e.g. Marc Klein")
                client_phone = c2.text_input("Phone / WhatsApp", placeholder="+352 621 ...")
                postal_code = c3.text_input("Postal Code", value="L-8070")

                if st.form_submit_button("Confirm & Send Work Order", type="primary", use_container_width=True):
                    if not client_name.strip() or not client_phone.strip() or not postal_code.strip():
                        st.error("Please fill in your name, phone number, and Luxembourg postal code.")
                    else:
                        order_id = db.create_work_order(
                            client_name=client_name.strip(),
                            client_phone=client_phone.strip(),
                            postal_code=postal_code.strip().upper(),
                            commune=commune,
                            trade=normalize_trade(diag["trade_category"]),
                            urgency=diag["urgency"],
                            preferred_slot=offer["slot"],
                            problem_summary=summaries["resident_summary_en"],
                            ai_diagnosis=f"[FR Brief] {summaries['artisan_brief_fr']}\n[DE Brief] {summaries['artisan_brief_de']}",
                            recommended_parts=", ".join(diag["likely_parts_needed"]),
                            thumbnail_b64=st.session_state.get("triage_thumb"),
                            assigned_artisan_id=offer["artisan_id"],
                        )
                        st.session_state["last_booking_id"] = order_id
                        st.session_state["last_booking_pro"] = offer["artisan_name"]

        if "last_booking_id" in st.session_state:
            st.success(
                f"Work Order **{st.session_state['last_booking_id']}** dispatched to "
                f"**{st.session_state['last_booking_pro']}**! Track live status below."
            )

# 8. Live Work-Order Status Lookup
render_order_status_tracker()