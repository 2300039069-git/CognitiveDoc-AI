import os
import re
import io
import time
import base64
import logging
import requests
from pathlib import Path
from typing import Dict, Any, Tuple
import pypdf
import docx
from app.core.config import (
    IMAGE_EXTENSIONS,
    GEMINI_API_KEY, GEMINI_MODEL,
    GROQ_API_KEY, GROQ_MODEL, GROQ_BASE_URL,
    OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_BASE_URL
)

logger = logging.getLogger(__name__)


def clean_extracted_text(text: str) -> str:
    """Normalize whitespace and remove unprintable characters."""
    if not text:
        return ""
    # Normalize multiple newlines and spaces
    text = re.sub(r'\r\n|\r', '\n', text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def extract_from_pdf(file_path: Path) -> Tuple[str, int]:
    """Extract text and page count from PDF using high-speed C++ PyMuPDF (fitz)."""
    text_parts = []
    page_count = 0
    try:
        import fitz
        doc = fitz.open(str(file_path))
        page_count = len(doc)
        for i in range(page_count):
            page_text = doc[i].get_text("text") or ""
            if page_text.strip():
                text_parts.append(f"--- Page {i+1} ---\n{page_text}")
        doc.close()
    except Exception:
        try:
            reader = pypdf.PdfReader(str(file_path))
            page_count = len(reader.pages)
            for i, page in enumerate(reader.pages):
                page_text = page.extract_text() or ""
                if page_text.strip():
                    text_parts.append(f"--- Page {i+1} ---\n" + page_text)
        except Exception as e:
            text_parts.append(f"Error extracting PDF: {str(e)}")
            page_count = max(page_count, 1)

    full_text = clean_extracted_text("\n\n".join(text_parts))
    return full_text, max(page_count, 1)


def extract_from_docx(file_path: Path) -> Tuple[str, int]:
    """Extract text from DOCX file."""
    text_parts = []
    try:
        doc = docx.Document(str(file_path))
        for para in doc.paragraphs:
            if para.text.strip():
                text_parts.append(para.text.strip())
        for table in doc.tables:
            for row in table.rows:
                row_cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if row_cells:
                    text_parts.append(" | ".join(row_cells))
    except Exception as e:
        text_parts.append(f"Error extracting DOCX: {str(e)}")

    full_text = clean_extracted_text("\n\n".join(text_parts))
    # Approximate page count (~400 words per page)
    word_count = len(full_text.split())
    page_count = max(1, (word_count + 399) // 400)
    return full_text, page_count


def extract_from_txt(file_path: Path) -> Tuple[str, int]:
    """Extract text from TXT or Markdown file."""
    text = ""
    for enc in ['utf-8', 'latin-1', 'cp1252']:
        try:
            with open(file_path, 'r', encoding=enc) as f:
                text = f.read()
                break
        except Exception:
            continue
    full_text = clean_extracted_text(text)
    word_count = len(full_text.split())
    page_count = max(1, (word_count + 399) // 400)
    return full_text, page_count


def _encode_image_for_vision(file_path: Path) -> Tuple[str, str, int, int]:
    """Normalize and resize image to a clean JPEG base64 payload for multimodal Vision OCR."""
    from PIL import Image, ImageOps

    with Image.open(file_path) as img:
        img = ImageOps.exif_transpose(img)
        width, height = img.size
        max_dim = 1600
        if max(width, height) > max_dim:
            ratio = max_dim / float(max(width, height))
            img = img.resize((int(width * ratio), int(height * ratio)), Image.Resampling.LANCZOS)

        if img.mode not in ("RGB", "L"):
            background = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                background.paste(rgba, mask=rgba.split()[3])
                img = background
            else:
                img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return b64, "image/jpeg", width, height


def extract_from_image(file_path: Path, original_filename: str) -> Tuple[str, int]:
    """Extract verbatim text (OCR) and structured visual context from an uploaded image."""
    vision_prompt = (
        "Analyze this image thoroughly for document intelligence and summarization:\n"
        "1. Transcribe ALL visible text verbatim in the exact language(s) shown in the image (preserve headings, bullet lists, tables, numbers, dates, and labels).\n"
        "2. If the image also contains charts, diagrams, UI screens, receipts, invoices, or visual scenes, summarize the key visual elements, metrics, and structure clearly."
    )

    try:
        b64_data, mime_type, orig_w, orig_h = _encode_image_for_vision(file_path)
    except Exception as e:
        logger.error(f"Failed to read image {original_filename}: {e}")
        return f"Image file '{original_filename}' could not be decoded ({e}).", 1

    # Tier 1: Google Gemini Vision
    if GEMINI_API_KEY:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{
                    "role": "user",
                    "parts": [
                        {"text": vision_prompt},
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]
                }],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 1800}
            }
            res = requests.post(url, json=payload, timeout=25)
            if res.status_code == 200:
                text = res.json()["candidates"][0]["content"]["parts"][0]["text"]
                if text and text.strip():
                    return clean_extracted_text(text), 1
        except Exception as e:
            logger.warning(f"Gemini Vision OCR failed: {e}")

    # Tier 2: Groq Multimodal Vision (qwen/qwen3.8-27b)
    if GROQ_API_KEY:
        groq_models = []
        for m in [GROQ_MODEL, "qwen/qwen3.8-27b"]:
            if m and m not in groq_models:
                groq_models.append(m)

        for model in groq_models:
            for attempt in range(2):
                try:
                    url = f"{GROQ_BASE_URL.rstrip('/')}/chat/completions"
                    headers = {
                        "Authorization": f"Bearer {GROQ_API_KEY}",
                        "Content-Type": "application/json"
                    }
                    payload = {
                        "model": model,
                        "messages": [{
                            "role": "user",
                            "content": [
                                {"type": "text", "text": vision_prompt},
                                {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_data}"}}
                            ]
                        }],
                        "temperature": 0.1,
                        "max_tokens": 1800
                    }
                    res = requests.post(url, headers=headers, json=payload, timeout=30)
                    if res.status_code == 200:
                        content = res.json()["choices"][0]["message"]["content"]
                        if content and content.strip():
                            return clean_extracted_text(content), 1
                    elif res.status_code == 429 and attempt == 0:
                        time.sleep(1.5)
                        continue
                    else:
                        logger.warning(f"Groq Vision ({model}) returned {res.status_code}: {res.text[:150]}")
                        break
                except Exception as e:
                    logger.warning(f"Groq Vision ({model}) exception: {e}")
                    break

    # Tier 3: OpenRouter Vision
    if OPENROUTER_API_KEY:
        try:
            url = f"{OPENROUTER_BASE_URL.rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                "Content-Type": "application/json"
            }
            payload = {
                "model": OPENROUTER_MODEL,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": vision_prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_data}"}}
                    ]
                }],
                "temperature": 0.1,
                "max_tokens": 1800
            }
            res = requests.post(url, headers=headers, json=payload, timeout=30)
            if res.status_code == 200:
                content = res.json()["choices"][0]["message"]["content"]
                if content and content.strip():
                    return clean_extracted_text(content), 1
        except Exception as e:
            logger.warning(f"OpenRouter Vision failed: {e}")

    return (
        f"Uploaded image '{original_filename}' ({orig_w}x{orig_h}px). "
        "Vision OCR could not extract text because no multimodal vision provider responded.",
        1,
    )


def extract_text_and_metadata(file_path: Path, original_filename: str) -> Dict[str, Any]:
    """Main entrypoint for document and image extraction."""
    ext = Path(original_filename).suffix.lower()
    file_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0

    if ext == ".pdf":
        text, pages = extract_from_pdf(file_path)
        file_type = "pdf"
    elif ext in [".docx", ".doc"]:
        text, pages = extract_from_docx(file_path)
        file_type = "docx"
    elif ext in IMAGE_EXTENSIONS:
        text, pages = extract_from_image(file_path, original_filename)
        file_type = ext.replace(".", "")
    elif ext in [".txt", ".md", ".csv", ".log", ".json"]:
        text, pages = extract_from_txt(file_path)
        file_type = ext.replace(".", "")
    else:
        text, pages = extract_from_txt(file_path)
        file_type = "txt"

    words = [w for w in text.split() if w]
    word_count = len(words)
    char_count = len(text)
    estimated_read_time = round(word_count / 200, 1)  # 200 wpm average reading speed

    return {
        "text": text,
        "file_type": file_type,
        "file_size": file_size,
        "page_count": pages,
        "word_count": word_count,
        "char_count": char_count,
        "read_time_minutes": estimated_read_time
    }
