-- Run this once in your Supabase Project -> SQL Editor

CREATE TABLE IF NOT EXISTS users (
  id BIGSERIAL PRIMARY KEY,
  first_name TEXT,
  last_name TEXT,
  email TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  address TEXT,
  face_descriptor TEXT
);

CREATE TABLE IF NOT EXISTS medical_history (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
  report_date TEXT,
  health_score INTEGER,
  ai_explanation TEXT,
  metrics_json TEXT
);

CREATE TABLE IF NOT EXISTS user_profiles (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT UNIQUE REFERENCES users(id) ON DELETE CASCADE,
  date_of_birth TEXT,
  height_cm DOUBLE PRECISION,
  weight_kg DOUBLE PRECISION,
  medical_issues TEXT,
  allergies TEXT,
  medications TEXT,
  blood_group TEXT,
  emergency_contact TEXT,
  lifestyle_notes TEXT,
  updated_at TEXT
);

ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.medical_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_profiles ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.users, public.medical_history, public.user_profiles FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.users, public.medical_history, public.user_profiles TO service_role;
GRANT USAGE ON SEQUENCE public.users_id_seq, public.medical_history_id_seq, public.user_profiles_id_seq TO service_role;
