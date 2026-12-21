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

-- Seed demo user
INSERT INTO users (first_name, last_name, email, password, address)
VALUES ('Dr. Demo', 'User', 'demo@medisimple.ai', 'demo1234', '123 Sample St, Wellness City')
ON CONFLICT (email) DO NOTHING;
