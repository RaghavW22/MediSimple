import base64
import io
import json
import os
import re
import requests
from PIL import Image, ImageStat
from dotenv import load_dotenv

load_dotenv()


def _prepare_image(image_bytes):
    """Open uploaded image with Pillow, compute pixel stats, and return resized JPEG base64 + stats."""
    img = Image.open(io.BytesIO(image_bytes))
    orig_w, orig_h = img.size
    if orig_w * orig_h > 16000000:
        raise ValueError("Image too large")
    orig_mode = img.mode

    rgb = img.convert("RGB")
    gray = img.convert("L")

    stat = ImageStat.Stat(gray)
    mean_brightness = round(stat.mean[0], 1)
    std_contrast = round(stat.stddev[0], 1)

    hist = gray.histogram()
    total_px = max(sum(hist), 1)
    low_density = round(sum(hist[:85]) / total_px * 100, 1)
    mid_density = round(sum(hist[85:170]) / total_px * 100, 1)
    high_density = round(sum(hist[170:]) / total_px * 100, 1)

    max_dim = 1024
    if max(rgb.size) > max_dim:
        rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=88)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    stats = {
        "width": orig_w,
        "height": orig_h,
        "mode": orig_mode,
        "meanBrightness": mean_brightness,
        "contrastStd": std_contrast,
        "densityDistribution": {
            "airOrLow": low_density,
            "softTissue": mid_density,
            "boneOrDense": high_density,
        },
    }
    return b64, stats


def _extract_json_block(text):
    """Extract JSON object from model output, handling markdown fences."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace_start = cleaned.find("{")
        brace_end = cleaned.rfind("}")
        if brace_start != -1 and brace_end != -1 and brace_end > brace_start:
            cleaned = cleaned[brace_start:brace_end + 1]
    return json.loads(cleaned)


def _build_prompts(modality_hint):
    system_prompt = (
        "You are MedGemma, a compassionate medical imaging AI assistant that helps patients understand "
        "X-Ray and CT scan images in clear, simple, reassuring language. "
        "You are NOT diagnosing or replacing a doctor; you explain visible structures, note if anything "
        "looks unusual or needs a radiologist's review, and output ONLY valid JSON matching the requested schema."
    )
    user_prompt = (
        f"Analyze this medical scan image (User modality hint: {modality_hint}).\n"
        "Return ONLY a valid JSON object with this exact structure:\n"
        "{\n"
        '  "modality": "Chest X-Ray" or "CT Scan" or "Bone X-Ray" or "Medical Image",\n'
        '  "bodyPart": "e.g. Chest / Lungs, Brain, Knee, Spine",\n'
        '  "overallStatus": "normal" or "attention" or "urgent",\n'
        '  "confidence": 85,\n'
        '  "headline": "Short 5-8 word summary",\n'
        '  "simpleExplanation": "2-4 sentences explaining what is visible in simple everyday words, and whether any issue appears present.",\n'
        '  "findings": [\n'
        '    {"region": "Region Name", "status": "normal" or "attention" or "urgent", "score": 90, "explanation": "Simple 1-sentence explanation"}\n'
        "  ],\n"
        '  "regions": [\n'
        '    {"label": "Short Region Label", "x": 20, "y": 25, "w": 28, "h": 35, "severity": "normal" or "attention" or "urgent"}\n'
        "  ],\n"
        '  "nextSteps": ["Practical step 1", "Practical step 2", "Practical step 3"]\n'
        "}\n"
        "Rules:\n"
        "- Coordinates x, y, w, h in 'regions' must be percentages (0 to 90) within the image.\n"
        "- Include 3 to 4 findings and 2 to 4 regions.\n"
        "- If the image does not look like a medical X-Ray or CT scan, still return valid JSON with overallStatus 'attention' and politely explain that it doesn't appear to be a standard medical scan."
    )
    return system_prompt, user_prompt


def _call_medgemma_endpoint(medgemma_url, hf_token, model, system_prompt, user_prompt, b64_img):
    headers = {"Content-Type": "application/json"}
    if hf_token:
        headers["Authorization"] = f"Bearer {hf_token}"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                ],
            },
        ],
        "max_tokens": 900,
        "temperature": 0.3,
    }
    resp = requests.post(medgemma_url, headers=headers, json=payload, timeout=60)
    if resp.status_code != 200:
        raise Exception(f"MedGemma Endpoint Error {resp.status_code}: {resp.text}")
    raw_content = (resp.json()["choices"][0]["message"].get("content") or "").strip()
    if not raw_content:
        raise Exception("MedGemma endpoint returned an empty response.")
    return raw_content


def _call_gemini_vision(api_key, model, system_prompt, user_prompt, b64_img):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [
            {
                "parts": [
                    {"text": user_prompt},
                    {"inlineData": {"mimeType": "image/jpeg", "data": b64_img}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.3,
            "maxOutputTokens": 900,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(url, json=payload, timeout=45)
    if resp.status_code != 200:
        raise Exception(f"Gemini Vision API Error {resp.status_code}: {resp.text}")

    data = resp.json()
    try:
        raw_content = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError) as e:
        raise Exception(f"Unexpected Gemini response format: {data}") from e
    if not raw_content:
        raise Exception("Gemini Vision returned an empty response.")
    return raw_content


def analyze_medical_scan(image_bytes, modality_hint="Auto-Detect"):
    """
    Analyze an X-Ray or CT scan image using Google MedGemma (when MEDGEMMA_ENDPOINT_URL
    is online), with automatic fallback to Google Gemini Vision (GEMINI_API_KEY).
    """
    b64_img, image_stats = _prepare_image(image_bytes)
    system_prompt, user_prompt = _build_prompts(modality_hint)

    medgemma_url = os.environ.get("MEDGEMMA_ENDPOINT_URL", "").strip()
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    medgemma_model = os.environ.get("MEDGEMMA_MODEL", "google/medgemma-4b-it")

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

    raw_content = None
    engine_label = None
    medgemma_err = None

    if medgemma_url:
        try:
            raw_content = _call_medgemma_endpoint(
                medgemma_url, hf_token, medgemma_model, system_prompt, user_prompt, b64_img
            )
            engine_label = f"Google MedGemma ({medgemma_model})"
        except Exception as exc:
            medgemma_err = exc
            print(f"[medgemma_analyzer] MedGemma endpoint unavailable, falling back to Gemini...")

    if raw_content is None:
        if not gemini_key:
            detail = f" MedGemma error: {medgemma_err}." if medgemma_err else ""
            raise Exception(f"GEMINI_API_KEY is not configured for fallback.{detail}")
        raw_content = _call_gemini_vision(gemini_key, gemini_model, system_prompt, user_prompt, b64_img)
        engine_label = f"Google Gemini Vision ({gemini_model})"

    parsed = _extract_json_block(raw_content)
    parsed["modelEngine"] = engine_label
    parsed["imageStats"] = image_stats
    return parsed
