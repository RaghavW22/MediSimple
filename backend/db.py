import os
import sqlite3
import requests
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)
DATABASE_DIR = os.path.join(PROJECT_DIR, "database")
os.makedirs(DATABASE_DIR, exist_ok=True)
DB_FILE = os.path.join(DATABASE_DIR, "medisimple.db")


class DuplicateEmailError(Exception):
    pass


def _supabase_cfg():
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_KEY", "").strip()
    if url and key:
        return url, key
    return None, None


def is_supabase_enabled():
    url, key = _supabase_cfg()
    return bool(url and key)


def _sb_headers(key, prefer=None):
    h = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        h["Prefer"] = prefer
    return h


def _get_sqlite():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    url, key = _supabase_cfg()
    if url and key:
        try:
            r = requests.get(
                f"{url}/rest/v1/users",
                headers=_sb_headers(key),
                params={"email": "eq.demo@medisimple.ai", "select": "id"},
                timeout=10,
            )
            if r.status_code == 200 and not r.json():
                requests.post(
                    f"{url}/rest/v1/users",
                    headers=_sb_headers(key, "return=representation"),
                    json={
                        "first_name": "Dr. Demo",
                        "last_name": "User",
                        "email": "demo@medisimple.ai",
                        "password": "demo1234",
                        "address": "123 Sample St, Wellness City",
                    },
                    timeout=10,
                )
            return
        except Exception as exc:
            print(f"[db] Supabase init check failed (tables may need SQL setup): {exc}")
            return

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        first_name TEXT,
        last_name TEXT,
        email TEXT UNIQUE,
        password TEXT,
        address TEXT,
        face_descriptor TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS medical_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        report_date TEXT,
        health_score INTEGER,
        ai_explanation TEXT,
        metrics_json TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS user_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE,
        date_of_birth TEXT,
        height_cm REAL,
        weight_kg REAL,
        medical_issues TEXT,
        allergies TEXT,
        medications TEXT,
        blood_group TEXT,
        emergency_contact TEXT,
        lifestyle_notes TEXT,
        updated_at TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    c.execute("SELECT id FROM users WHERE email='demo@medisimple.ai'")
    if not c.fetchone():
        c.execute(
            "INSERT INTO users (first_name, last_name, email, password, address) VALUES (?, ?, ?, ?, ?)",
            ("Dr. Demo", "User", "demo@medisimple.ai", "demo1234", "123 Sample St, Wellness City"),
        )
    conn.commit()
    conn.close()


def create_user(first_name, last_name, email, password, address, face_descriptor=None):
    url, key = _supabase_cfg()
    if url and key:
        r = requests.post(
            f"{url}/rest/v1/users",
            headers=_sb_headers(key, "return=representation"),
            json={
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "password": password,
                "address": address,
                "face_descriptor": face_descriptor,
            },
            timeout=10,
        )
        if r.status_code == 409 or "duplicate key" in r.text.lower():
            raise DuplicateEmailError("Email already exists")
        if r.status_code not in (200, 201):
            raise Exception(f"Supabase signup error {r.status_code}: {r.text}")
        return r.json()[0]["id"]

    conn = _get_sqlite()
    c = conn.cursor()
    try:
        c.execute(
            "INSERT INTO users (first_name, last_name, email, password, address, face_descriptor) VALUES (?, ?, ?, ?, ?, ?)",
            (first_name, last_name, email, password, address, face_descriptor),
        )
        conn.commit()
        return c.lastrowid
    except sqlite3.IntegrityError:
        raise DuplicateEmailError("Email already exists")
    finally:
        conn.close()


def get_user_by_face(face_descriptor):
    url, key = _supabase_cfg()
    if url and key:
        r = requests.get(
            f"{url}/rest/v1/users",
            headers=_sb_headers(key),
            params={"face_descriptor": f"eq.{face_descriptor}", "select": "*", "limit": "1"},
            timeout=10,
        )
        if r.status_code == 200 and r.json():
            return r.json()[0]
        return None

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE face_descriptor = ?", (face_descriptor,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def authenticate_user(email, password):
    url, key = _supabase_cfg()
    if url and key:
        r = requests.get(
            f"{url}/rest/v1/users",
            headers=_sb_headers(key),
            params={"email": f"eq.{email}", "password": f"eq.{password}", "select": "*", "limit": "1"},
            timeout=10,
        )
        if r.status_code == 200 and r.json():
            return r.json()[0]
        return None

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE email = ? AND password = ?", (email, password))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def get_user_by_id(user_id):
    url, key = _supabase_cfg()
    if url and key:
        r = requests.get(
            f"{url}/rest/v1/users",
            headers=_sb_headers(key),
            params={"id": f"eq.{user_id}", "select": "*", "limit": "1"},
            timeout=10,
        )
        if r.status_code == 200 and r.json():
            return r.json()[0]
        return None

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def get_demo_user():
    url, key = _supabase_cfg()
    if url and key:
        r = requests.get(
            f"{url}/rest/v1/users",
            headers=_sb_headers(key),
            params={"email": "eq.demo@medisimple.ai", "select": "*", "limit": "1"},
            timeout=10,
        )
        if r.status_code == 200 and r.json():
            return r.json()[0]
        r2 = requests.get(
            f"{url}/rest/v1/users",
            headers=_sb_headers(key),
            params={"select": "*", "order": "id.asc", "limit": "1"},
            timeout=10,
        )
        if r2.status_code == 200 and r2.json():
            return r2.json()[0]
        return None

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE email = 'demo@medisimple.ai'")
    row = c.fetchone()
    if not row:
        c.execute("SELECT * FROM users ORDER BY id ASC LIMIT 1")
        row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def get_profile(user_id):
    url, key = _supabase_cfg()
    if url and key:
        r = requests.get(
            f"{url}/rest/v1/user_profiles",
            headers=_sb_headers(key),
            params={"user_id": f"eq.{user_id}", "select": "*", "limit": "1"},
            timeout=10,
        )
        if r.status_code == 200 and r.json():
            return r.json()[0]
        return None

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def upsert_profile(user_id, profile_data):
    url, key = _supabase_cfg()
    if url and key:
        existing = get_profile(user_id)
        if existing:
            r = requests.patch(
                f"{url}/rest/v1/user_profiles",
                headers=_sb_headers(key, "return=representation"),
                params={"user_id": f"eq.{user_id}"},
                json=profile_data,
                timeout=10,
            )
            if r.status_code not in (200, 204):
                raise Exception(f"Supabase profile update error {r.status_code}: {r.text}")
            return r.json()[0] if r.json() else get_profile(user_id)

        payload = {"user_id": user_id, **profile_data}
        r = requests.post(
            f"{url}/rest/v1/user_profiles",
            headers=_sb_headers(key, "return=representation"),
            json=payload,
            timeout=10,
        )
        if r.status_code not in (200, 201):
            raise Exception(f"Supabase profile insert error {r.status_code}: {r.text}")
        return r.json()[0]

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute("SELECT id FROM user_profiles WHERE user_id = ?", (user_id,))
    existing = c.fetchone()
    if existing:
        c.execute(
            """UPDATE user_profiles
               SET date_of_birth = ?, height_cm = ?, weight_kg = ?, medical_issues = ?, allergies = ?,
                   medications = ?, blood_group = ?, emergency_contact = ?, lifestyle_notes = ?, updated_at = ?
               WHERE user_id = ?""",
            (
                profile_data["date_of_birth"],
                profile_data["height_cm"],
                profile_data["weight_kg"],
                profile_data["medical_issues"],
                profile_data["allergies"],
                profile_data["medications"],
                profile_data["blood_group"],
                profile_data["emergency_contact"],
                profile_data["lifestyle_notes"],
                profile_data["updated_at"],
                user_id,
            ),
        )
    else:
        c.execute(
            """INSERT INTO user_profiles (
                   user_id, date_of_birth, height_cm, weight_kg, medical_issues, allergies,
                   medications, blood_group, emergency_contact, lifestyle_notes, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id,
                profile_data["date_of_birth"],
                profile_data["height_cm"],
                profile_data["weight_kg"],
                profile_data["medical_issues"],
                profile_data["allergies"],
                profile_data["medications"],
                profile_data["blood_group"],
                profile_data["emergency_contact"],
                profile_data["lifestyle_notes"],
                profile_data["updated_at"],
            ),
        )
    conn.commit()
    c.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,))
    saved = c.fetchone()
    conn.close()
    return dict(saved) if saved else None


def get_history(user_id, descending=False):
    url, key = _supabase_cfg()
    if url and key:
        order = "id.desc" if descending else "id.asc"
        r = requests.get(
            f"{url}/rest/v1/medical_history",
            headers=_sb_headers(key),
            params={"user_id": f"eq.{user_id}", "select": "*", "order": order},
            timeout=10,
        )
        if r.status_code == 200:
            return r.json()
        return []

    conn = _get_sqlite()
    c = conn.cursor()
    order = "DESC" if descending else "ASC"
    c.execute(f"SELECT * FROM medical_history WHERE user_id = ? ORDER BY id {order}", (user_id,))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_history(user_id, report_date, health_score, ai_explanation, metrics_json):
    url, key = _supabase_cfg()
    if url and key:
        r = requests.post(
            f"{url}/rest/v1/medical_history",
            headers=_sb_headers(key, "return=representation"),
            json={
                "user_id": user_id,
                "report_date": report_date,
                "health_score": health_score,
                "ai_explanation": ai_explanation,
                "metrics_json": metrics_json,
            },
            timeout=10,
        )
        if r.status_code not in (200, 201):
            raise Exception(f"Supabase history insert error {r.status_code}: {r.text}")
        return

    conn = _get_sqlite()
    c = conn.cursor()
    c.execute(
        "INSERT INTO medical_history (user_id, report_date, health_score, ai_explanation, metrics_json) VALUES (?, ?, ?, ?, ?)",
        (user_id, report_date, health_score, ai_explanation, metrics_json),
    )
    conn.commit()
    conn.close()
