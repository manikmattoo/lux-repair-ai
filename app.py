import json
import os
import tempfile
import time
from pathlib import Path
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

# 1. Load API key and prompt files
load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

SYSTEM_PROMPT = Path("prompts/video_triage_system.txt").read_text(encoding="utf-8")
TRIAGE_SCHEMA = json.loads(Path("schemas/video_triage_schema.json").read_text(encoding="utf-8"))

# 2. Mock Luxembourg artisan database
MOCK_ARTISANS = [
    {"name": "LuxPlomb S.à r.l.", "trade": "plumber_heating", "communes": ["Luxembourg", "Bertrange", "Strassen"], "hourly_rate": 68, "callout": 45, "vat_registered_lu": True, "languages": ["FR", "EN", "LU"], "next_slot": "Tomorrow, 09:00"},
    {"name": "Sanitaire Muller", "trade": "plumber_heating", "communes": ["Luxembourg", "Hesperange", "Walferdange"], "hourly_rate": 62, "callout": 40, "vat_registered_lu": True, "languages": ["DE", "LU", "FR"], "next_slot": "Today, 16:30"},
    {"name": "ElectroRapid LU", "trade": "electrician", "communes": ["Luxembourg", "Bertrange", "Mamer"], "hourly_rate": 75, "callout": 50, "vat_registered_lu": True, "languages": ["FR", "EN", "PT"], "next_slot": "Tomorrow, 11:00"},
    {"name": "BricoFix Luxembourg", "trade": "general_handyman", "communes": ["Luxembourg", "Bertrange", "Strassen"], "hourly_rate": 45, "callout": 25, "vat_registered_lu": True, "languages": ["EN", "FR"], "next_slot": "Today, 14:00"},
]

FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
]

def analyze_video(file_path: str, user_notes: str = "") -> dict:
    uploaded = client.files.upload(file=file_path)

    # Wait until Google finishes processing the uploaded video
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

# 3. Website User Interface
st.set_page_config(page_title="LuxFix AI — Home Repair Triage", layout="centered")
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

if video_file and st.button("Analyze Problem", type="primary"):
    with st.spinner("Analyzing video, notes, and Luxembourg trade rules..."):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            tmp.write(video_file.read())
            temp_path = tmp.name

        result = analyze_video(temp_path, user_notes)
        os.remove(temp_path)

    # Safety warning banner
    if result["safety_hazard"]["is_immediate_danger"]:
        st.error(f"IMMEDIATE DANGER: {result['safety_hazard']['immediate_action_advice']}")

    # Low-confidence check
    conf = result["confidence_and_clarification"]
    if conf["needs_user_clarification"]:
        st.warning(f"More clarity needed (Confidence: {conf['confidence_score']:.0%}): {conf['clarification_question_en']}")
    else:
        diag = result["diagnosis"]
        labor = result["labor_estimate"]
        summaries = result["localized_summaries"]

        st.subheader("1. AI Diagnosis")
        st.write(summaries["resident_summary_en"])
        st.markdown(f"**Required Trade:** `{diag['trade_category']}` | **Urgency:** `{diag['urgency']}` | **Est. Labor:** {labor['estimated_duration_minutes_min']}–{labor['estimated_duration_minutes_max']} mins")

        if diag["likely_parts_needed"]:
            st.markdown("**Parts the pro should bring:** " + ", ".join(diag["likely_parts_needed"]))

        with st.expander("View Generated French & German Artisan Work Orders"):
            st.markdown(f"**FR:** {summaries['artisan_brief_fr']}")
            st.markdown(f"**DE:** {summaries['artisan_brief_de']}")

        st.subheader("2. Matched Local Artisans & Estimated Total")
        matches = [a for a in MOCK_ARTISANS if a["trade"] == diag["trade_category"] and commune in a["communes"]]

        if not matches:
            st.info("No mock artisans configured for this trade/commune yet.")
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
                    if st.button(f"Book {pro['next_slot']}", key=pro["name"]):
                        st.success(f"Mock booking confirmed with {pro['name']} for {pro['next_slot']}!")