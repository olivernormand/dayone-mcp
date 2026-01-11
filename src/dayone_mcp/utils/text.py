"""Text extraction utilities for Day One rich text content."""

import json
import re
from typing import Optional


def extract_text_content(rich_text_json: Optional[str], markdown_text: Optional[str]) -> str:
    """Extract readable text content from Day One's rich text JSON or markdown.

    Day One stores entry content in two fields:
    1. ZMARKDOWNTEXT - Plain markdown (preferred, cleaner)
    2. ZRICHTEXTJSON - Rich text as JSON (fallback)

    Args:
        rich_text_json: Rich text JSON string from ZRICHTEXTJSON column
        markdown_text: Markdown text from ZMARKDOWNTEXT column

    Returns:
        Extracted text content as a string
    """
    # Prefer markdown text - it's cleaner
    if markdown_text and markdown_text.strip():
        return markdown_text.strip()

    if not rich_text_json:
        return ""

    # Try to parse rich text JSON
    try:
        rich_data = json.loads(rich_text_json)

        if isinstance(rich_data, str):
            return rich_data.strip()

        if isinstance(rich_data, dict):
            # Direct text field
            if "text" in rich_data:
                return str(rich_data["text"]).strip()

            # attributedString format
            if "attributedString" in rich_data:
                attr_string = rich_data["attributedString"]
                if isinstance(attr_string, dict) and "string" in attr_string:
                    return str(attr_string["string"]).strip()

            # Quill delta format (ops array)
            if "ops" in rich_data:
                return _extract_from_ops(rich_data["ops"])

            # Nested delta format
            if "delta" in rich_data and isinstance(rich_data["delta"], dict):
                if "ops" in rich_data["delta"]:
                    return _extract_from_ops(rich_data["delta"]["ops"])

            # contents array format
            if "contents" in rich_data and isinstance(rich_data["contents"], list):
                text_parts = []
                for item in rich_data["contents"]:
                    if isinstance(item, dict) and "text" in item:
                        text_parts.append(str(item["text"]))
                    elif isinstance(item, str):
                        text_parts.append(item)
                return "".join(text_parts).strip()

            # NSString format (macOS native)
            if "NSString" in rich_data:
                return str(rich_data["NSString"]).strip()

            # Fallback: extract strings recursively
            extracted = _extract_strings_recursive(rich_data)
            if extracted:
                return extracted

    except (json.JSONDecodeError, KeyError, TypeError):
        # If JSON parsing fails, try to extract readable text from raw string
        return _extract_from_raw(rich_text_json)

    return ""


def _extract_from_ops(ops: list) -> str:
    """Extract text from Quill-style ops array."""
    text_parts = []
    for op in ops:
        if isinstance(op, dict) and "insert" in op:
            insert_value = op["insert"]
            if isinstance(insert_value, str):
                text_parts.append(insert_value)
            elif isinstance(insert_value, dict) and "text" in insert_value:
                text_parts.append(str(insert_value["text"]))
    return "".join(text_parts).strip()


def _extract_strings_recursive(obj, max_depth: int = 3) -> str:
    """Recursively extract string values from a nested structure."""
    if max_depth <= 0:
        return ""

    strings = []

    if isinstance(obj, str) and len(obj.strip()) > 0:
        strings.append(obj.strip())
    elif isinstance(obj, dict):
        for value in obj.values():
            result = _extract_strings_recursive(value, max_depth - 1)
            if result:
                strings.append(result)
    elif isinstance(obj, list):
        for item in obj:
            result = _extract_strings_recursive(item, max_depth - 1)
            if result:
                strings.append(result)

    if not strings:
        return ""

    # Return longest meaningful string
    meaningful = [s for s in strings if len(s) > 10]
    if meaningful:
        return max(meaningful, key=len)
    return strings[0] if strings else ""


def _extract_from_raw(raw: str) -> str:
    """Extract readable text from raw string when JSON parsing fails."""
    if not raw or not raw.strip():
        return ""

    # Remove JSON artifacts
    cleaned = re.sub(r'[{}\[\]"]', " ", raw)
    cleaned = re.sub(r"\\n", "\n", cleaned)
    cleaned = re.sub(r"\\t", "\t", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)

    # Try to find sentences
    sentences = re.findall(r"[A-Z][^.!?]*[.!?]", cleaned)
    if sentences:
        return " ".join(sentences[:3]).strip()

    # Fallback to meaningful words
    words = cleaned.split()
    meaningful_words = [w for w in words if len(w) > 2 and w.isalpha()]
    if len(meaningful_words) >= 5:
        return " ".join(meaningful_words[:20]).strip()

    return ""
