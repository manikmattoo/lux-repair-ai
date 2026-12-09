import json
import os
import tempfile
import time
from pathlib import Path
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

import db
from artisan_view import render_artisan_dashboard
from booking_flow import (
    extract_thumbnail_b64,
    normalize_trade,
    render_order_status_tracker,
)

# 1. Page config & database startup (must be first Streamlit call)
st.set_page_config(page_title="LuxFix AI — Home Repair Triage", layout="centered")
st.markdown(
    """
    <style>
    .stButton > button, .stFormSubmitButton > button {
        min-height: 44px;
        font-weight: 600;
    }
    div[data-testid="stExpander"] pre {
        white-space: pre-wrap;
        word-break: break-word;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
db.init_db()

# 2. Load API key (local .env first, Streamlit Cloud Secrets fallback) and prompt files
load_dotenv()
api_key = os.getenv("GEMINI_API_KEY")
if not api_key:
    try:
        api_key = st.secrets["GEMINI_API_KEY"]
    except Exception:
        api_key = None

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


# 4. Top-Level Role Switcher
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
    # 5. Homeowner Video Triage & Booking Interface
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

   # 6. Run Gemini analysis and save result + thumbnail in session_state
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