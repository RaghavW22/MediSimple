"""Run python -m unittest from the repository root. Never load live credentials."""
import io
import json
import requests
from PIL import Image
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fpdf import FPDF
import dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))


class DeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        env = patch.dict(os.environ, SUPABASE_URL="", SUPABASE_KEY="", RENDER="")
        env.start()
        cls.addClassCleanup(env.stop)
        with patch.object(dotenv, "load_dotenv"):
            import db
            db.DB_FILE = str(Path(tmp.name) / "test.db")
            from app import app
        app.testing = True
        cls.app, cls.db = app, db

    @patch.dict(os.environ, GROQ_API_KEY="primary", GEMINI_API_KEY="backup")
    @patch("Chatbot.requests.post")
    def test_groq_chat(self, post):
        post.return_value.json.return_value = {
            "choices": [{"message": {"content": "Synthetic report answer"}}]
        }
        result = self.app.test_client().post("/api/chat", json={
            "question": "Explain my report", "scanReport": {"simpleExplanation": "Test pattern"}
        })
        self.assertEqual(result.json["answer"], "Synthetic report answer")
        post.assert_called_once()
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer primary"})
        self.assertIn("Test pattern", kwargs["json"]["messages"][1]["content"])
        self.assertIn("at most 50 words", kwargs["json"]["messages"][0]["content"])
        self.assertEqual(kwargs["json"]["max_tokens"], 256)
        self.app.test_client().post("/api/chat", json={"question": "Plan", "mode": "meal_plan"})
        plan = post.call_args.kwargs["json"]
        self.assertIn("seven-day", plan["messages"][0]["content"])
        self.assertEqual(plan["max_tokens"], 600)

    @patch.dict(os.environ, GROQ_API_KEY="primary", GEMINI_API_KEY="backup", GEMINI_CHAT_MODEL="chat")
    @patch("Chatbot.requests.post")
    def test_gemini_chat_fallback(self, post):
        primary = requests.Response()
        primary.status_code = 429
        backup = requests.Response()
        backup.status_code = 200
        backup._content = json.dumps({"candidates": [{"finishReason": "STOP", "content": {
            "parts": [{"thought": True, "text": "hidden"}, {"text": "Fallback answer"}]
        }}]}).encode()
        for failure in [primary, requests.Timeout(), requests.ConnectionError()]:
            post.reset_mock()
            post.side_effect = [failure, backup]
            response = self.app.test_client().post("/api/chat", json={
                "question": "Explain", "scanReport": {"simpleExplanation": "Test pattern"}
            })
            self.assertEqual(response.json["answer"], "Fallback answer")
            first, second = post.call_args_list
            self.assertIn("/models/chat:generateContent", second.args[0])
            self.assertEqual(second.kwargs["headers"], {"x-goog-api-key": "backup"})
            self.assertEqual(second.kwargs["json"]["generationConfig"]["maxOutputTokens"], 768)
            messages = first.kwargs["json"]["messages"]
            self.assertEqual(messages[1]["content"], second.kwargs["json"]["contents"][0]["parts"][0]["text"])
            self.assertEqual(messages[0]["content"], second.kwargs["json"]["systemInstruction"]["parts"][0]["text"])

    @patch.dict(os.environ, GROQ_API_KEY="primary", GEMINI_API_KEY="backup")
    @patch("Chatbot.requests.post")
    def test_no_fallback_on_refusal(self, post):
        post.return_value.json.return_value = {"choices": [{"finish_reason": "content_filter"}]}
        result = self.app.test_client().post("/api/chat", json={"question": "Test"})
        self.assertEqual(result.status_code, 502)
        post.assert_called_once()

    @patch("app.get_therapist_response_simple", return_value="Explanation")
    def test_scan_chat(self, chat):
        client = self.app.test_client()
        report = {
            "modality": "Chest X-Ray", "simpleExplanation": "Synthetic test",
            "findings": [{"region": "Chest", "explanation": "Example", "score": 92}],
            "nextSteps": ["Ask your clinician"], "image": "PRIVATE", "imageStats": {"width": 42}
        }
        payload = {"question": "Explain my scan", "scanReport": report,
                   "context": [{"name": "ALT", "value": 23}, {"name": "BUN", "value": "N/A"}]}
        self.assertEqual(client.post("/api/chat", json=payload).status_code, 200)
        context = json.loads(chat.call_args.kwargs["medical_context"])
        self.assertEqual(context["labResults"], [{"name": "ALT", "value": 23}])
        scan = context["aiScanReport"]
        self.assertEqual(scan["findings"], [{"region": "Chest", "explanation": "Example"}])
        self.assertEqual(scan["nextSteps"], report["nextSteps"])
        self.assertNotIn("image", scan)
        self.assertNotIn("imageStats", scan)
        del payload["scanReport"]
        client.post("/api/chat", json=payload)
        self.assertNotIn("aiScanReport", json.loads(chat.call_args.kwargs["medical_context"]))
        payload["scanReport"] = {"simpleExplanation": "test", "findings": [None]}
        self.assertEqual(client.post("/api/chat", json=payload).status_code, 400)
        self.assertEqual(chat.call_count, 2)

    def test_assets(self):
        client = self.app.test_client()
        for path in ["/", "/login", "/signup", "/dashboard", "/report.html",
                     "/js/dashboard.js", "/js/app.js", "/js/qr-generator.js",
                     "/js/radiology-analyzer.js", "/health"]:
            with client.get(path) as response:
                self.assertEqual(response.status_code, 200, path)
                self.assertNotIn(b"onrender.com", response.data)
        self.assertEqual(client.get("/.env").status_code, 404)
        self.assertEqual(client.get("/api/report/demo/pdf").mimetype, "application/pdf")

    def test_account(self):
        c = self.app.test_client()
        credentials = dict(email="test@example.invalid", password="test password")
        signup = c.post("/api/signup", json=credentials)
        uid = signup.json["user"]["id"]
        self.assertNotEqual(self.db.get_user_by_id(uid)["password"], credentials["password"])
        self.assertEqual(c.post("/api/signup", json=credentials).status_code, 400)
        self.assertEqual(c.post("/api/login", json=dict(credentials, password="bad")).status_code, 401)
        self.assertEqual(c.post("/api/login", json=credentials).status_code, 200)
        profile = f"/api/profile/{uid}"
        self.assertEqual(c.put(profile, json={"heightCm": 170}).status_code, 200)
        self.assertEqual(c.get(profile).json["profile"]["heightCm"], 170)
        self.assertEqual(c.get(f"/api/profile/{uid+1}").status_code, 401)
        pdf = FPDF()
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.cell(text="Laboratory results - fasting blood sugar 90 mg/dL")
        upload = c.post("/upload", data={"file": (io.BytesIO(bytes(pdf.output())), "lab.pdf"), "user_id": str(uid)})
        self.assertEqual(upload.status_code, 200, upload.json)
        self.assertEqual(len(c.get(f"/api/history/{uid}").json["history"]), 1)
        report = f"/api/report/{uid}"
        self.assertTrue(c.get(report+"/pdf").data.startswith(b"%PDF"))
        token = c.get(report+"/share").json["token"]
        c.post("/api/logout")
        for path in [profile, f"/api/history/{uid}", report+"/pdf", report+"/share"]:
            self.assertEqual(c.get(path).status_code, 401)
        self.assertEqual(c.post(report+"/pdf", data={"token": token}).status_code, 200)
        self.assertEqual(c.post(report+"/pdf", data={"token": "bad"}).status_code, 401)
        self.assertEqual(c.post("/upload", data={"file": (io.BytesIO(b"bad"), "bad.pdf")}).status_code, 422)

    @staticmethod
    def scan_response(status):
        result = {"overallStatus": "attention", "headline": "Test", "simpleExplanation": "Test image"}
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps({
            "candidates": [{"content": {"parts": [{"text": json.dumps(result)}]}}]
        }).encode()
        return response

    def upload_scan(self):
        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, "PNG")
        image.seek(0)
        return self.app.test_client().post("/api/analyze-scan", data={"scan": (image, "test.png")})

    @patch.dict(os.environ, GEMINI_API_KEY="test", GEMINI_MODEL="primary", GEMINI_BACKUP_MODEL="backup",
                MEDGEMMA_ENDPOINT_URL="https://old.trycloudflare.com/v1/chat/completions")
    @patch("medgemma_analyzer.time.sleep")
    @patch("medgemma_analyzer.requests.post")
    def test_scan_failover(self, post, sleep):
        post.side_effect = [self.scan_response(code) for code in (503, 503, 200)]
        response = self.upload_scan()
        self.assertEqual(response.status_code, 200)
        self.assertIn("backup", response.json["analysis"]["modelEngine"])
        self.assertEqual(post.call_count, 3)
        sleep.assert_called_once()
        for call, model in zip(post.call_args_list, ("primary", "primary", "backup")):
            self.assertIn("/models/" + model + ":generateContent", call.args[0])
            self.assertNotIn("key=", call.args[0])

    @patch.dict(os.environ, GEMINI_API_KEY="test", GEMINI_MODEL="primary", GEMINI_BACKUP_MODEL="backup",
                MEDGEMMA_ENDPOINT_URL="")
    @patch("medgemma_analyzer.time.sleep")
    @patch("medgemma_analyzer.requests.post")
    def test_scan_errors(self, post, sleep):
        invalid = self.app.test_client().post("/api/analyze-scan", data={"scan": (io.BytesIO(b"bad"), "scan.jpg")})
        self.assertEqual(invalid.json["code"], "invalid_image")
        post.assert_not_called()
        post.return_value = self.scan_response(429)
        post.return_value.headers["Retry-After"] = "60"
        response = self.upload_scan()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json["code"], "rate_limit")
        sleep.assert_not_called()
        self.assertEqual(post.call_count, 2)
        post.return_value = self.scan_response(503)
        response = self.upload_scan()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["code"], "unavailable")
        self.assertEqual(sleep.call_count, 2)
