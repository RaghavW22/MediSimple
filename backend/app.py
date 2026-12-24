# backend/app.py
# MediSimple — Flask API
# Accepts PDF uploads, runs pdfplumber text extraction + multi-strategy regex NER,
# and returns structured metric data to the dashboard.

from flask import Flask, request, jsonify, send_from_directory, send_file
from flask import session
from itsdangerous import URLSafeTimedSerializer, BadSignature
from requests import RequestException
import secrets
import hmac
from werkzeug.exceptions import RequestEntityTooLarge
import io
import os
import json
import sys
from datetime import datetime
from fpdf import FPDF
from ner_extractor import extract_metrics_from_pdf

# ── Resolve absolute paths ──────────────────────────────────────────────────────────
BASE_DIR      = os.path.dirname(os.path.abspath(__file__))   # …/backend
PROJECT_DIR   = os.path.dirname(BASE_DIR)                   # …/project root
FRONTEND_DIR  = os.path.join(PROJECT_DIR, 'frontend')        # …/frontend
DATABASE_DIR  = os.path.join(PROJECT_DIR, 'database')        # …/database
os.makedirs(DATABASE_DIR, exist_ok=True)
if BASE_DIR not in sys.path:
    sys.path.append(BASE_DIR)
from Chatbot import get_therapist_response_simple
from medgemma_analyzer import ScanError, analyze_medical_scan
import db

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path='')
# Existing Render services can derive a stable, app-specific secret until
# a separate SECRET_KEY is provisioned. Never use the API key as a cookie.
key = os.getenv("SUPABASE_KEY") or secrets.token_hex(32)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or hmac.digest(key.encode(), b"MediSimple sessions v1", "sha256"),
    SESSION_COOKIE_SECURE=bool(os.getenv("RENDER")),
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=20 * 1024 * 1024,
)
reports = URLSafeTimedSerializer(app.secret_key, salt="report-share")
db.init_db()


@app.before_request
def enforce_owner():
    user_id = (request.view_args or {}).get("user_id")
    if user_id is not None and user_id != session.get("user_id"):
        return jsonify(success=False, message="Please sign in again."), 401


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith(("/api/", "/upload")):
        response.headers["Cache-Control"] = "private, no-store"
    return response


@app.errorhandler(RequestException)
def database_unavailable(_error):
    return jsonify(success=False, message="Database unavailable. Please try again later."), 503


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(success=True)


def profile_row_to_json(row):
    if not row:
        return {
            "dateOfBirth": "",
            "heightCm": None,
            "weightKg": None,
            "medicalIssues": "",
            "allergies": "",
            "medications": "",
            "bloodGroup": "",
            "emergencyContact": "",
            "lifestyleNotes": "",
            "updatedAt": None
        }
    return {
        "dateOfBirth": row["date_of_birth"] or "",
        "heightCm": row["height_cm"],
        "weightKg": row["weight_kg"],
        "medicalIssues": row["medical_issues"] or "",
        "allergies": row["allergies"] or "",
        "medications": row["medications"] or "",
        "bloodGroup": row["blood_group"] or "",
        "emergencyContact": row["emergency_contact"] or "",
        "lifestyleNotes": row["lifestyle_notes"] or "",
        "updatedAt": row["updated_at"]
    }

@app.errorhandler(RequestEntityTooLarge)
def handle_file_too_large(_e):
    return jsonify({
        "success": False,
        "error": "File too large. Maximum allowed size is 20MB."
    }), 413
# ── Fallback demo data ──────────────────────────────────────────────────────
DUMMY_ANALYSIS = {
    "patientName": "MediSimple User",
    "reportDate":  "April 2025",
    "healthScore": 72,
    "aiExplanation": (
        "Your latest lab results show a generally healthy profile with a few areas to watch. "
        "Your ALT is slightly elevated, indicating mild liver stress. Blood sugar is in the pre-diabetic "
        "range and blood pressure is borderline high. Kidney function and hematocrit are both normal. "
        "With minor lifestyle adjustments — reduced sugar intake, limited alcohol, and regular exercise "
        "— you can expect meaningful improvements within 3 months."
    ),
    "metrics": [
        {"id": "sugar",      "name": "Blood Sugar",    "value": 118,    "unit": "mg/dL",  "status": "borderline", "range": "70–99 (fasting)", "trend": "up",     "icon": "🍬", "description": "Fasting blood glucose is slightly above normal (pre-diabetic range)."},
        {"id": "bp",         "name": "Blood Pressure", "value": "128/82","unit": "mmHg",   "status": "borderline", "range": "< 120/80 normal", "trend": "up",     "icon": "❤️", "description": "Blood pressure is in the elevated range. Reducing sodium intake is recommended."},
        {"id": "hct",        "name": "HCT",            "value": 44,     "unit": "%",      "status": "normal",     "range": "37–52%",          "trend": "stable", "icon": "🩸", "description": "Hematocrit is within normal limits — healthy oxygen-carrying capacity."},
        {"id": "alt",        "name": "ALT",            "value": 68,     "unit": "U/L",    "status": "high",       "range": "7–56 U/L",        "trend": "up",     "icon": "🫀", "description": "ALT is elevated. Avoid alcohol and discuss medications with your doctor."},
        {"id": "creatinine", "name": "Creatinine",     "value": 1.1,    "unit": "mg/dL",  "status": "normal",     "range": "0.6–1.2 mg/dL",  "trend": "stable", "icon": "🫘", "description": "Creatinine is within normal range — healthy kidney filtration function."},
        {"id": "bun",        "name": "BUN",            "value": 22,     "unit": "mg/dL",  "status": "normal",     "range": "7–25 mg/dL",      "trend": "down",   "icon": "💧", "description": "BUN is normal — adequate protein metabolism and kidney function."}
    ]
}
# ──────────────────────────────────────────────────────────────────────────────
# STATIC FILE SERVING
# Flask's static_folder=ROOT_DIR means it will serve /css/style.css, /js/app.js
# etc. directly from the medisimple root directory.
# ──────────────────────────────────────────────────────────────────────────────
@app.route('/')
def serve_index():
    return send_from_directory(FRONTEND_DIR, 'index.html')

@app.route('/dashboard')
def serve_dashboard():
    return send_from_directory(FRONTEND_DIR, 'dashboard.html')

@app.route('/dashboard.html')
def serve_dashboard_html():
    return send_from_directory(FRONTEND_DIR, 'dashboard.html')

@app.route('/login')
def serve_login():
    return send_from_directory(FRONTEND_DIR, 'login.html')

@app.route('/login.html')
def serve_login_html():
    return send_from_directory(FRONTEND_DIR, 'login.html')

@app.route('/signup')
def serve_signup():
    return send_from_directory(FRONTEND_DIR, 'signup.html')

@app.route('/signup.html')
def serve_signup_html():
    return send_from_directory(FRONTEND_DIR, 'signup.html')


# ──────────────────────────────────────────────────────────────────────────────
# POST /upload
# ──────────────────────────────────────────────────────────────────────────────
@app.route('/upload', methods=['POST'])
def upload():
    file = request.files.get('file')
    user_id = request.form.get('user_id')

    if not file or not file.filename.lower().endswith('.pdf'):
        return jsonify({
            "success": False,
            "error":   "Please upload a valid PDF file."
        }), 400

    if user_id and user_id != str(session.get("user_id", "")):
        return jsonify(success=False, message="Please sign in again."), 401

    try:
        result = extract_metrics_from_pdf(file.stream)
        if result.get("error") or not result.get("foundCount"):
            return jsonify(success=False, error="No supported lab results found. Upload a text-based lab PDF."), 422

        analysis = {
            "patientName":      result["patientName"],
            "reportDate":       result["reportDate"],
            "healthScore":      result["healthScore"],
            "aiExplanation":    result["aiExplanation"],
            "metrics":          result["metrics"],
            "foundCount":       result["foundCount"],
            "raw_text_preview": result.get("raw_text_preview", "")
        }

        found = result["foundCount"]
        if user_id:
            db.add_history(session["user_id"], result["reportDate"], result["healthScore"],
                           result["aiExplanation"], json.dumps(result["metrics"]))
        return jsonify(success=True, mode="live", data=analysis, message=f"{found}/6 metrics extracted from PDF.")
    except (RequestEntityTooLarge, RequestException):
        raise
    except Exception:
        return jsonify(success=False, error="Upload processing failed."), 500


# ──────────────────────────────────────────────────────────────────────────────
# POST /upload-demo   (Try Demo button on landing page)
# ──────────────────────────────────────────────────────────────────────────────
@app.route('/upload-demo', methods=['POST'])
def upload_demo():
    return jsonify({
        "success": True,
        "mode":    "demo",
        "data":    DUMMY_ANALYSIS
    })


# ──────────────────────────────────────────────────────────────────────────────
# GET /health
# ──────────────────────────────────────────────────────────────────────────────
@app.route('/health', methods=['GET'])
def health():
    return jsonify({"status": "ok", "service": "MediSimple API"})


# ──────────────────────────────────────────────────────────────────────────────
# API: Auth and History
# ──────────────────────────────────────────────────────────────────────────────
@app.route('/api/signup', methods=['POST'])
def api_signup():
    data = request.json or {}
    first_name = (data.get('firstName') or '').strip()
    last_name = (data.get('lastName') or '').strip()
    email = (data.get('email') or '').strip().lower()
    address = (data.get('address') or '').strip()
    password = data.get('password')

    if '@' not in email or len(email) > 254 or not isinstance(password, str) or not 8 <= len(password) <= 256:
        return jsonify({"success": False, "message": "Enter an email and a password of 8 to 256 characters"}), 400

    try:
        user_id = db.create_user(first_name, last_name, email, password, address)
        return jsonify({"success": True, "user": {"id": user_id, "name": f"{first_name} {last_name}", "email": email, "address": address}})
    except db.DuplicateEmailError:
        return jsonify({"success": False, "message": "Email already exists"}), 400


@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.json or {}
    email = (data.get('email') or '').strip().lower()
    password = data.get('password')

    if not email or len(email) > 254 or not isinstance(password, str) or len(password) > 256:
        return jsonify(success=False, message="Invalid email or password"), 400
    user = db.authenticate_user(email, password)
    if user:
        session.clear()
        session["user_id"] = user["id"]
        return jsonify({"success": True, "user": {
            "id": user['id'],
            "name": f"{user['first_name']} {user['last_name']}",
            "email": user['email'],
            "address": user['address']
        }})
    return jsonify({"success": False, "message": "Invalid email or password"}), 401

@app.route('/api/profile/<int:user_id>', methods=['GET'])
def get_user_profile(user_id):
    user = db.get_user_by_id(user_id)
    if not user:
        return jsonify({"success": False, "message": "User not found"}), 404

    row = db.get_profile(user_id)
    return jsonify({"success": True, "profile": profile_row_to_json(row)})

@app.route('/api/profile/<int:user_id>', methods=['PUT'])
def upsert_user_profile(user_id):
    data = request.json or {}
    date_of_birth = (data.get('dateOfBirth') or '').strip()
    height_cm = data.get('heightCm')
    weight_kg = data.get('weightKg')
    medical_issues = (data.get('medicalIssues') or '').strip()
    allergies = (data.get('allergies') or '').strip()
    medications = (data.get('medications') or '').strip()
    blood_group = (data.get('bloodGroup') or '').strip()
    emergency_contact = (data.get('emergencyContact') or '').strip()
    lifestyle_notes = (data.get('lifestyleNotes') or '').strip()

    def to_float_or_none(value):
        if value in (None, ''):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    height_cm = to_float_or_none(height_cm)
    weight_kg = to_float_or_none(weight_kg)

    user = db.get_user_by_id(user_id)
    if not user:
        return jsonify({"success": False, "message": "User not found"}), 404

    updated_at = datetime.utcnow().isoformat() + "Z"
    saved_row = db.upsert_profile(user_id, {
        "date_of_birth": date_of_birth,
        "height_cm": height_cm,
        "weight_kg": weight_kg,
        "medical_issues": medical_issues,
        "allergies": allergies,
        "medications": medications,
        "blood_group": blood_group,
        "emergency_contact": emergency_contact,
        "lifestyle_notes": lifestyle_notes,
        "updated_at": updated_at,
    })
    return jsonify({"success": True, "profile": profile_row_to_json(saved_row)})

@app.route('/api/history/<int:user_id>', methods=['GET'])
def get_user_history(user_id):
    rows = db.get_history(user_id, descending=False)
    history = []
    for r in rows:
        history.append({
            "id": r['id'],
            "reportDate": r['report_date'],
            "healthScore": r['health_score'],
            "aiExplanation": r['ai_explanation'],
            "metrics": json.loads(r['metrics_json'])
        })
    return jsonify({"success": True, "history": history})



def _pdf_safe(value):
    """Normalize text to Latin-1 for standard PDF core fonts."""
    text = str(value or "")
    for src, dst in (("\u2014", "-"), ("\u2013", "-"), ("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2022", "*")):
        text = text.replace(src, dst)
    return text.encode("latin-1", errors="ignore").decode("latin-1")


class MediSimplePDF(FPDF):
    def footer(self):
        self.set_y(-14)
        self.set_draw_color(226, 232, 240)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(2)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(100, 116, 139)
        self.cell(self.epw * 0.7, 5, "MediSimple AI Medical Report  |  Confidential Patient Record", align="L")
        self.cell(self.epw * 0.3, 5, f"Page {self.page_no()} of {{nb}}", align="R")


def _status_color(status):
    s = str(status or "").strip().lower()
    if s == "normal":
        return (22, 163, 74)
    if s == "borderline":
        return (217, 119, 6)
    if s in ("high", "low"):
        return (220, 38, 38)
    return (71, 85, 105)


def _score_color(score):
    try:
        val = int(score)
    except (TypeError, ValueError):
        return (71, 85, 105)
    if val >= 80:
        return (22, 163, 74)
    if val >= 60:
        return (217, 119, 6)
    return (220, 38, 38)


def _build_medical_report_pdf(user_row, profile_row, history_rows):
    pdf = MediSimplePDF()
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    page_w = pdf.epw

    # ── Top Branded Banner ──
    banner_y = pdf.get_y()
    pdf.set_fill_color(15, 23, 42)  # #0F172A
    pdf.rect(0, 0, pdf.w, 34, style="F")
    pdf.set_fill_color(14, 165, 233)  # #0EA5E9 accent stripe
    pdf.rect(0, 34, pdf.w, 2, style="F")

    pdf.set_y(8)
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 20)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(page_w * 0.65, 9, "MediSimple")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(148, 163, 184)
    pdf.cell(page_w * 0.35, 9, f"Generated: {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}", align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(56, 189, 248)
    pdf.cell(page_w, 6, "DIGITAL HEALTH PASS  |  COMPLETE MEDICAL REPORT", new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(max(42, banner_y + 32))
    pdf.set_text_color(15, 23, 42)

    # ── Patient Profile Card ──
    full_name = f"{user_row['first_name'] or ''} {user_row['last_name'] or ''}".strip() or "MediSimple User"
    dob = (profile_row["date_of_birth"] or "N/A") if profile_row else "N/A"
    blood = (profile_row["blood_group"] or "N/A") if profile_row else "N/A"
    height = f"{profile_row['height_cm']} cm" if (profile_row and profile_row["height_cm"] is not None) else "N/A"
    weight = f"{profile_row['weight_kg']} kg" if (profile_row and profile_row["weight_kg"] is not None) else "N/A"
    emergency = (profile_row["emergency_contact"] or "N/A") if profile_row else "N/A"
    issues = (profile_row["medical_issues"] or "None reported") if profile_row else "None reported"
    allergies = (profile_row["allergies"] or "None reported") if profile_row else "None reported"
    meds = (profile_row["medications"] or "None reported") if profile_row else "None reported"
    lifestyle = (profile_row["lifestyle_notes"] or "N/A") if profile_row else "N/A"

    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(30, 41, 59)
    pdf.cell(page_w, 7, "PATIENT PROFILE", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)

    card_start_y = pdf.get_y()
    pdf.set_fill_color(248, 250, 252)
    pdf.set_draw_color(226, 232, 240)
    pairs = [
        ("Patient Name", full_name, "Email", user_row["email"] or "N/A"),
        ("Date of Birth", dob, "Blood Group", blood),
        ("Height / Weight", f"{height} / {weight}", "Emergency Contact", emergency),
    ]
    for l1, v1, l2, v2 in pairs:
        pdf.set_x(pdf.l_margin + 3)
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(100, 116, 139)
        pdf.cell(30, 6, _pdf_safe(f"{l1}:"), fill=True)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(page_w * 0.5 - 33, 6, _pdf_safe(v1)[:34], fill=True)

        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(100, 116, 139)
        pdf.cell(34, 6, _pdf_safe(f"{l2}:"), fill=True)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(page_w * 0.5 - 34, 6, _pdf_safe(v2)[:34], fill=True, new_x="LMARGIN", new_y="NEXT")

    full_rows = [
        ("Address", user_row["address"] or "N/A"),
        ("Medical Conditions", issues),
        ("Allergies", allergies),
        ("Current Medications", meds),
        ("Lifestyle Notes", lifestyle),
    ]
    for label, val in full_rows:
        pdf.set_x(pdf.l_margin + 3)
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(100, 116, 139)
        pdf.cell(36, 6, _pdf_safe(f"{label}:"), fill=True)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(15, 23, 42)
        pdf.multi_cell(page_w - 39, 6, _pdf_safe(val), fill=True, new_x="LMARGIN", new_y="NEXT")

    card_end_y = pdf.get_y()
    pdf.set_fill_color(37, 99, 235)
    pdf.rect(pdf.l_margin, card_start_y, 2, card_end_y - card_start_y, style="F")
    pdf.ln(6)

    # ── Reports ──
    reports = []
    for r in history_rows:
        reports.append({
            "reportDate": r["report_date"],
            "healthScore": r["health_score"],
            "aiExplanation": r["ai_explanation"],
            "metrics": json.loads(r["metrics_json"] or "[]"),
        })
    if not reports and user_row.get("id") is None:
        reports.append({
            "reportDate": DUMMY_ANALYSIS["reportDate"],
            "healthScore": DUMMY_ANALYSIS["healthScore"],
            "aiExplanation": DUMMY_ANALYSIS["aiExplanation"],
            "metrics": DUMMY_ANALYSIS["metrics"],
        })

    if not reports:
        pdf.cell(page_w, 9, "No saved lab reports.")

    for idx, rep in enumerate(reports, start=1):
        if pdf.get_y() > 235:
            pdf.add_page()

        pdf.set_x(pdf.l_margin)
        pdf.set_fill_color(239, 246, 255)
        pdf.set_font("Helvetica", "B", 11.5)
        pdf.set_text_color(15, 23, 42)
        rep_title = _pdf_safe(f"  Report #{idx}  -  {rep.get('reportDate', 'N/A')}")
        pdf.cell(page_w * 0.72, 9, rep_title, fill=True)

        score = rep.get("healthScore", "N/A")
        sr, sg, sb = _score_color(score)
        pdf.set_fill_color(sr, sg, sb)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(page_w * 0.28, 9, _pdf_safe(f"Health Score: {score}/100"), fill=True, align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

        if rep.get("aiExplanation"):
            sum_y = pdf.get_y()
            pdf.set_x(pdf.l_margin + 3)
            pdf.set_fill_color(248, 250, 252)
            pdf.set_font("Helvetica", "B", 9.5)
            pdf.set_text_color(37, 99, 235)
            pdf.cell(page_w - 3, 6, "AI Clinical Summary", fill=True, new_x="LMARGIN", new_y="NEXT")
            pdf.set_x(pdf.l_margin + 3)
            pdf.set_font("Helvetica", "", 9.5)
            pdf.set_text_color(51, 65, 85)
            pdf.multi_cell(page_w - 3, 5.5, _pdf_safe(rep["aiExplanation"]), fill=True, new_x="LMARGIN", new_y="NEXT")
            sum_end_y = pdf.get_y()
            pdf.set_fill_color(14, 165, 233)
            pdf.rect(pdf.l_margin, sum_y, 1.8, sum_end_y - sum_y, style="F")
            pdf.ln(3)

        col_w = [page_w * 0.28, page_w * 0.20, page_w * 0.32, page_w * 0.20]
        pdf.set_x(pdf.l_margin)
        pdf.set_fill_color(30, 41, 59)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(col_w[0], 8, "  Metric", fill=True)
        pdf.cell(col_w[1], 8, "Value", fill=True)
        pdf.cell(col_w[2], 8, "Reference Range", fill=True)
        pdf.cell(col_w[3], 8, "Status", fill=True, align="C", new_x="LMARGIN", new_y="NEXT")

        pdf.set_draw_color(226, 232, 240)
        for m_idx, m in enumerate(rep.get("metrics", [])):
            pdf.set_x(pdf.l_margin)
            if m_idx % 2 == 0:
                pdf.set_fill_color(255, 255, 255)
            else:
                pdf.set_fill_color(248, 250, 252)

            val_str = f"{m.get('value', 'N/A')} {m.get('unit', '')}".strip()
            status_raw = str(m.get("status", "")).upper()

            pdf.set_font("Helvetica", "B", 9)
            pdf.set_text_color(15, 23, 42)
            pdf.cell(col_w[0], 7, _pdf_safe(f"  {m.get('name', '')}")[:28], border="B", fill=True)

            pdf.set_font("Helvetica", "", 9)
            pdf.cell(col_w[1], 7, _pdf_safe(val_str)[:20], border="B", fill=True)
            pdf.set_text_color(100, 116, 139)
            pdf.cell(col_w[2], 7, _pdf_safe(m.get("range", ""))[:32], border="B", fill=True)

            r_c, g_c, b_c = _status_color(status_raw)
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.set_text_color(r_c, g_c, b_c)
            pdf.cell(col_w[3], 7, _pdf_safe(status_raw)[:14], border="B", fill=True, align="C", new_x="LMARGIN", new_y="NEXT")

        pdf.ln(7)

    return io.BytesIO(bytes(pdf.output()))


@app.get("/api/report/<int:user_id>/share")
def share_report(user_id):
    return jsonify(token=reports.dumps(user_id))


@app.route("/api/report/<user_ref>/pdf", methods=["GET", "POST"])
def download_medical_report_pdf(user_ref):
    if user_ref == "demo":
        user_id = "demo"
        user_row = {"first_name": "MediSimple", "last_name": "Demo",
                    "email": "demo@medisimple.ai", "address": "N/A"}
        profile_row, history_rows = None, []
    else:
        try:
            user_id = int(user_ref)
            if session.get("user_id") != user_id:
                if reports.loads(request.form.get("token", ""), max_age=300) != user_id:
                    raise BadSignature("Wrong user")
        except (ValueError, BadSignature):
            return jsonify(success=False, message="Please sign in or request a new QR code."), 401
        user_row = db.get_user_by_id(user_id)
        if not user_row:
            return jsonify(success=False, message="User not found"), 404
        profile_row = db.get_profile(user_id)
        history_rows = db.get_history(user_id, descending=True)

    pdf_buffer = _build_medical_report_pdf(user_row, profile_row, history_rows)
    return send_file(
        pdf_buffer,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f"MediSimple_Medical_Report_{user_id}.pdf"
    )


@app.route('/api/analyze-scan', methods=['POST'])
def api_analyze_scan():
    if 'scan' not in request.files:
        return jsonify({"success": False, "message": "No image file uploaded under 'scan'."}), 400

    file = request.files['scan']
    if not file or not file.filename:
        return jsonify({"success": False, "message": "Empty file selected."}), 400

    modality_hint = request.form.get('modality', 'Auto-Detect')
    try:
        image_bytes = file.read()
        if not image_bytes:
            return jsonify({"success": False, "message": "Uploaded file is empty."}), 400
        result = analyze_medical_scan(image_bytes, modality_hint=modality_hint)
        return jsonify({"success": True, "analysis": result})
    except ScanError as exc:
        return jsonify(success=False, code=exc.code, message=str(exc)), exc.status
    except Exception as exc:
        app.logger.error("Scan processing failure: %s", type(exc).__name__)
        return jsonify(success=False, code="internal", message="Scan processing failed on the server. Please contact support."), 500


def _scan_for_chat(report):
    """Keep only the displayed report text, excluding pixels, metadata and scores."""
    def fields(item, names):
        if not isinstance(item, dict):
            raise ValueError
        return {key: item[key].strip() for key in names if isinstance(item.get(key), str)}

    summary = fields(report, ("modality", "bodyPart", "overallStatus", "headline", "simpleExplanation"))
    findings = report.get("findings", [])
    steps = report.get("nextSteps", [])
    if (not summary.get("simpleExplanation") or not isinstance(findings, list)
            or not isinstance(steps, list) or not all(isinstance(step, str) for step in steps)):
        raise ValueError
    summary["findings"] = [fields(item, ("region", "status", "explanation")) for item in findings]
    summary["nextSteps"] = steps
    return summary


@app.route('/api/chat', methods=['POST'])
def api_chat():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("question"), str) or not data["question"].strip():
        return jsonify(success=False, message="Question is required"), 400
    question = data["question"].strip()
    metrics = data.get("context") or []
    if not isinstance(metrics, list):
        return jsonify(success=False, message="Invalid lab results."), 400
    context = {}
    labs = [{key: m[key] for key in ("name", "value", "unit", "status") if key in m}
            for m in metrics if isinstance(m, dict) and m.get("name") and m.get("value") not in (None, "N/A")]
    if labs:
        context["labResults"] = labs
    if data.get("scanReport") is not None:
        try:
            context["aiScanReport"] = _scan_for_chat(data["scanReport"])
        except ValueError:
            return jsonify(success=False, message="Invalid scan report. Please analyze the image again."), 400
    context_str = json.dumps(context, ensure_ascii=False)
    if len(context_str) > 24000:
        return jsonify(success=False, message="Report too long for chat."), 413

    try:
        response = get_therapist_response_simple(
            user_input=question, medical_context=context_str, meal_plan=data.get("mode") == "meal_plan"
        )
        return jsonify({"success": True, "answer": response})
    except Exception:
        return jsonify(success=False, message="Chat unavailable. Please try again later."), 502


if __name__ == '__main__':
    print(f"[app] Serving static files from: {FRONTEND_DIR}")
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")))
