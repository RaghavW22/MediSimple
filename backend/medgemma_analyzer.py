import base64
import logging
import random
import time
from functools import partial
from urllib.parse import urlparse
import io
import json
import os
import re
import requests
from PIL import Image, ImageStat
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)


def _prepare_image(image_bytes):
    """Open uploaded image with Pillow, compute pixel stats, and return resized JPEG base64 + stats."""
    img = Image.open(io.BytesIO(image_bytes))
    orig_w, orig_h = img.size
    if orig_w * orig_h > 16000000:
        raise ScanError("image_size", "Image exceeds 16 megapixels. Export a smaller copy.", 413)
    if img.format not in ("JPEG", "PNG", "WEBP"):
        raise ScanError("image_format", "Unsupported format. Export the scan as PNG, JPEG or WebP.", 415)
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
        "You are a compassionate medical imaging AI assistant that helps patients understand "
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


def _call_medgemma_endpoint(medgemma_url, hf_token, model, system_prompt, user_prompt, b64_img, timeout):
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
    resp = requests.post(medgemma_url, headers=headers, json=payload, timeout=timeout, allow_redirects=False)
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def _call_gemini_vision(api_key, model, system_prompt, user_prompt, b64_img, timeout):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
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
            "maxOutputTokens": 3072,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(url, headers={"x-goog-api-key": api_key}, json=payload,
                         timeout=timeout, allow_redirects=False)
    resp.raise_for_status()
    data = resp.json()
    if data.get("promptFeedback", {}).get("blockReason"):
        raise ScanError("blocked", "The AI could not process this request. No analysis is available.", 422)
    candidate = data["candidates"][0]
    if candidate.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "IMAGE_SAFETY"):
        raise ScanError("blocked", "The AI could not process this request. No analysis is available.", 422)
    return "".join(part["text"] for part in candidate["content"]["parts"] if not part.get("thought"))


class ScanError(Exception):
    def __init__(self, code, message, status=503):
        super().__init__(message)
        self.code = code
        self.status = status


def _validated_result(text):
    result = _extract_json_block(text)
    if not isinstance(result, dict) or result.get("overallStatus") not in ("normal", "attention", "urgent"):
        raise ValueError("Invalid scan result")
    for key in ("headline", "simpleExplanation"):
        if not isinstance(result.get(key), str) or not result[key].strip():
            raise ValueError("Missing explanation")
    for key, item_type in (("findings", dict), ("regions", dict), ("nextSteps", str)):
        items = result.setdefault(key, [])
        if not isinstance(items, list) or not all(isinstance(i, item_type) for i in items):
            raise ValueError("Malformed scan details")
    return result


def _providers():
    endpoint = os.getenv("MEDGEMMA_ENDPOINT_URL", "").strip()
    # Never send production images to temporary quick tunnels.
    host = urlparse(endpoint).hostname or ""
    if endpoint and host.endswith(".trycloudflare.com"):
        log.warning("Skipping temporary MedGemma tunnel")
    elif endpoint and endpoint.startswith("https://") and host:
        model = os.getenv("MEDGEMMA_MODEL") or "google/medgemma-4b-it"
        yield "MedGemma", model, partial(_call_medgemma_endpoint, endpoint, os.getenv("HF_TOKEN"), model)

    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key:
        primary = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
        backup = os.getenv("GEMINI_BACKUP_MODEL", "gemini-3.1-flash-lite").strip()
        for model in dict.fromkeys([primary, backup]):
            if model:
                yield "Gemini Vision", model, partial(_call_gemini_vision, key, model)


def _access_reason(response):
    """Classify access failures without logging the response body or request."""
    try:
        error = response.json()["error"]
        message = error.get("message", "").lower()
        details = error.get("details") or []
    except (ValueError, KeyError, TypeError, AttributeError):
        return "non_api_response"
    for term, category in (
        ("leaked", "key_reported_leaked"), ("suspended", "suspended"),
        ("billing", "billing"), ("location", "location"), ("country", "location"),
        ("region", "location"), ("ip address", "ip_restricted"),
        ("referrer", "referrer_restricted"), ("disabled", "disabled"),
        ("invalid api key", "invalid_key"), ("expired", "expired"),
        ("permission", "permission_denied"), ("blocked", "blocked"),
    ):
        if term in message:
            return category
    known = {"API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_IP_ADDRESS_BLOCKED",
             "API_KEY_HTTP_REFERRER_BLOCKED", "API_KEY_SERVICE_BLOCKED",
             "SERVICE_DISABLED", "CONSUMER_INVALID", "BILLING_DISABLED"}
    for detail in details:
        if isinstance(detail, dict) and str(detail.get("reason")) in known:
            return detail["reason"]
    return "unknown"


def analyze_medical_scan(image_bytes, modality_hint="Auto-Detect"):
    try:
        b64_img, stats = _prepare_image(image_bytes)
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        raise ScanError("invalid_image", "Cannot read this image. Export it as PNG, JPEG or WebP and try again.", 422) from None

    prompts = _build_prompts(modality_hint)
    last = "configuration"
    deadline = time.monotonic() + 75
    for provider, model, call in _providers():
        for attempt in range(2):
            remaining = deadline - time.monotonic()
            if remaining < 3:
                raise ScanError("timeout", "The scan service timed out. Please try again later.", 504)
            delay = 1 + random.random()
            try:
                content = call(*prompts, b64_img, timeout=(3, min(20, remaining - 2)))
                result = _validated_result(content)
                result.update(modelEngine=f"Google {provider} ({model})", imageStats=stats)
                return result
            except requests.HTTPError as exc:
                status = exc.response.status_code
                if status in (400, 401, 403) and provider == "Gemini Vision":
                    log.warning("Scan access failure: %s", _access_reason(exc.response))
                last = status
                retry = status in (408, 429, 500, 502, 503, 504)
                wait = exc.response.headers.get("Retry-After")
                if wait:
                    if wait.isdecimal() and len(wait) < 4:
                        delay = max(delay, int(wait))
                    else:
                        retry = False
            except requests.RequestException as exc:
                last = "timeout" if isinstance(exc, requests.Timeout) else "connection"
                retry = isinstance(exc, requests.ConnectionError)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                last, retry = "invalid_response", False

            log.warning("Scan provider=%s model=%s attempt=%d failure=%s", provider, model, attempt + 1, last)
            if attempt or not retry or delay > 4 or deadline - time.monotonic() < 25:
                break
            time.sleep(delay)

    if last == 429:
        raise ScanError("rate_limit", "The scan service has reached its request limit. Please try again later.", 429)
    if last in ("configuration", 401, 403, 404):
        raise ScanError("configuration", "The scan service needs administrator attention. Please contact support.")
    if last in ("timeout", 408, 504):
        raise ScanError("timeout", "The scan service timed out. Please try again later.", 504)
    if last == "invalid_response":
        raise ScanError("invalid_response", "The AI returned an incomplete result. Please retry the analysis.", 502)
    raise ScanError("unavailable", "The scan service is temporarily unavailable. Please try again in a few minutes.")
