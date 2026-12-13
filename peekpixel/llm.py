"""Gemini API client for contextual English explanations and non-intrusive Screen Context Quizzes.

`httpx` is imported lazily so idle background RAM stays minimal until the first API call.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from peekpixel.config import AISettings
from peekpixel.database import ExampleSentence, VocabEntry

if TYPE_CHECKING:
    import httpx

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

AVAILABLE_MODELS: list[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
    "gemini-3.1-flash-lite",
    "gemini-3.1-pro-preview",
    "gemini-pro-latest",
]


@dataclass
class ExplanationResult:
    phrase: str
    base_form: str = ""
    translation: str = ""
    part_of_speech: str = ""
    transcription: str = ""
    cefr_level: str = "B1"
    context_explanation: str = ""
    nuances: str = ""
    examples: list[ExampleSentence] = field(default_factory=list)
    context_sentence: str = ""
    source_app: str = ""

    def to_vocab_entry(self) -> VocabEntry:
        return VocabEntry(
            phrase=self.phrase,
            base_form=self.base_form,
            translation=self.translation,
            part_of_speech=self.part_of_speech,
            transcription=self.transcription,
            cefr_level=self.cefr_level,
            context_sentence=self.context_sentence,
            explanation=self.context_explanation,
            nuances=self.nuances,
            examples=list(self.examples),
            source_app=self.source_app,
        )


@dataclass
class ScreenQuiz:
    """Short PeekO-style quiz generated during a pause from the open window's context."""

    question: str
    phrase: str
    translation: str
    correct_option: str
    options: list[str] = field(default_factory=list)
    explanation: str = ""
    cefr_level: str = "B1"
    source_app: str = ""
    context_title: str = ""

    def to_vocab_entry(self) -> VocabEntry:
        return VocabEntry(
            phrase=self.phrase,
            translation=self.translation,
            cefr_level=self.cefr_level,
            context_sentence=self.context_title,
            explanation=self.explanation,
            source_app=self.source_app,
        )


class GeminiError(RuntimeError):
    """User-friendly Gemini API error."""


def build_system_prompt(settings: AISettings) -> str:
    base_prompt = (
        "You are PeekPixel, a friendly, concise, high-precision English learning companion "
        "living on the user's desktop.\n"
        f"- Target learner English level (CEFR): {settings.english_level}.\n"
        f"- Explanation & translation language: {settings.native_language}.\n"
        f"- IMPORTANT: Write 'translation', 'context_explanation', 'nuances', and 'examples[].ru' STRICTLY in {settings.native_language}!\n"
        "- Explain the selected English word, phrasal verb, idiom, or sentence specifically "
        "in the context provided. Adapt vocabulary and depth strictly to the learner's level.\n"
        "- Always respond with a valid JSON object matching this exact schema (no markdown fences):\n"
        "{\n"
        '  "phrase": "the exact key English word/phrase analyzed",\n'
        '  "base_form": "dictionary / infinitive form if different, else empty string",\n'
        f'  "translation": "natural contextual translation in {settings.native_language} (short & clear)",\n'
        '  "part_of_speech": "noun / verb / phrasal verb / idiom / expression / adj / etc.",\n'
        '  "transcription": "IPA pronunciation like /ˈpɪk.səl/",\n'
        '  "cefr_level": "A1|A2|B1|B2|C1|C2",\n'
        f'  "context_explanation": "2-3 concise sentences IN {settings.native_language} explaining what it means in this context",\n'
        f'  "nuances": "1-2 sentences IN {settings.native_language} on register (slang/formal), idiom literal vs figurative meaning, or common pitfalls",\n'
        '  "examples": [\n'
        f'    {{"en": "Natural English example sentence 1", "ru": "Translation 1 in {settings.native_language}"}},\n'
        f'    {{"en": "Natural English example sentence 2", "ru": "Translation 2 in {settings.native_language}"}}\n'
        "  ]\n"
        "}\n"
        "- Keep explanations crisp, warm, and immediately readable in a small desktop speech bubble."
    )
    extra = settings.custom_prompt.strip()
    if extra:
        base_prompt += f"\n\nAdditional user instructions:\n{extra}"
    return base_prompt


def build_user_prompt(
    phrase: str,
    context_sentence: str = "",
    window_title: str = "",
    follow_up: str = "",
) -> str:
    parts = [f'Target text to explain: "{phrase.strip()}"']
    if context_sentence and context_sentence.strip() != phrase.strip():
        parts.append(f'Surrounding context: "{context_sentence.strip()}"')
    if window_title.strip():
        parts.append(f"Source context (app/page title): {window_title.strip()}")
    if follow_up.strip():
        parts.append(f"User follow-up question: {follow_up.strip()}")
    return "\n".join(parts)


def build_screen_quiz_system_prompt(settings: AISettings) -> str:
    return (
        "You are PeekPixel, a subtle, non-intrusive English learning companion.\n"
        f"- Learner CEFR level: {settings.english_level}.\n"
        f"- Learner native language: {settings.native_language}.\n"
        "- Based on what the user currently has open (app/window title and optional text snippet), "
        "create ONE short, super-practical multiple-choice question to teach a useful English word, "
        "term, collocation, or phrase directly relevant to their current task.\n"
        f"- Example style (in {settings.native_language}): "
        "«Как по-английски «сводная таблица»?» with options [\"pivot table\", \"summary sheet\", \"cross grid\"].\n"
        "- Rules:\n"
        "  1. Keep 'question' under 75 characters, friendly and natural.\n"
        "  2. Provide 3 short, plausible options (1 exact correct answer + 2 realistic distractors).\n"
        "  3. Avoid words from the 'Already known/asked' list.\n"
        f"  4. Write 'question', 'translation', and 'explanation' STRICTLY in {settings.native_language}.\n"
        "- Respond ONLY with a valid JSON object matching this exact schema:\n"
        "{\n"
        f'  "question": "Short question in {settings.native_language}",\n'
        '  "phrase": "The English word/phrase being taught",\n'
        f'  "translation": "Concise translation in {settings.native_language}",\n'
        '  "correct_option": "Exact text of the right option (must be inside options)",\n'
        '  "options": ["option 1", "option 2", "option 3"],\n'
        f'  "explanation": "1 concise sentence in {settings.native_language} explaining why",\n'
        '  "cefr_level": "A1|A2|B1|B2|C1|C2"\n'
        "}"
    )


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_start = cleaned.find("{")
        brace_end = cleaned.rfind("}")
        if brace_start != -1 and brace_end > brace_start:
            cleaned = cleaned[brace_start : brace_end + 1]
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def parse_explanation_json(
    raw_text: str,
    *,
    original_phrase: str,
    context_sentence: str = "",
    source_app: str = "",
    default_level: str = "B1",
) -> ExplanationResult:
    """Parse structured JSON response from Gemini with resilient fallback."""
    data = _extract_json_object(raw_text)
    if data is None:
        return ExplanationResult(
            phrase=original_phrase.strip(),
            translation="",
            cefr_level=default_level,
            context_explanation=raw_text.strip()[:900],
            context_sentence=context_sentence.strip(),
            source_app=source_app,
        )

    raw_examples = data.get("examples") or []
    examples: list[ExampleSentence] = []
    if isinstance(raw_examples, list):
        for item in raw_examples[:3]:
            if isinstance(item, dict) and item.get("en"):
                ru_val = item.get("ru") or item.get("translation") or ""
                examples.append(
                    ExampleSentence(en=str(item["en"]).strip(), ru=str(ru_val).strip())
                )
            elif isinstance(item, str) and item.strip():
                examples.append(ExampleSentence(en=item.strip(), ru=""))

    cefr = str(data.get("cefr_level") or default_level).strip().upper()
    if cefr not in {"A1", "A2", "B1", "B2", "C1", "C2"}:
        cefr = default_level

    return ExplanationResult(
        phrase=str(data.get("phrase") or original_phrase).strip(),
        base_form=str(data.get("base_form") or "").strip(),
        translation=str(data.get("translation") or "").strip(),
        part_of_speech=str(data.get("part_of_speech") or "").strip(),
        transcription=str(data.get("transcription") or "").strip(),
        cefr_level=cefr,
        context_explanation=str(data.get("context_explanation") or "").strip(),
        nuances=str(data.get("nuances") or "").strip(),
        examples=examples,
        context_sentence=context_sentence.strip(),
        source_app=source_app,
    )


def parse_screen_quiz_json(
    raw_text: str,
    *,
    source_app: str = "",
    context_title: str = "",
    default_level: str = "B1",
) -> ScreenQuiz | None:
    """Parse Gemini response into a validated ScreenQuiz."""
    data = _extract_json_object(raw_text)
    if not data:
        return None
    question = str(data.get("question") or "").strip()
    phrase = str(data.get("phrase") or "").strip()
    translation = str(data.get("translation") or "").strip()
    correct = str(data.get("correct_option") or phrase).strip()
    raw_opts = data.get("options") or []
    options = [str(o).strip() for o in raw_opts if str(o).strip()][:4]
    if correct and correct not in options:
        options = [correct] + options[:2]
    if not question or not phrase or len(options) < 2:
        return None

    cefr = str(data.get("cefr_level") or default_level).strip().upper()
    if cefr not in {"A1", "A2", "B1", "B2", "C1", "C2"}:
        cefr = default_level

    return ScreenQuiz(
        question=question,
        phrase=phrase,
        translation=translation,
        correct_option=correct,
        options=options,
        explanation=str(data.get("explanation") or "").strip(),
        cefr_level=cefr,
        source_app=source_app,
        context_title=context_title,
    )


def normalize_proxy_url(raw: str) -> str | None:
    """Normalize user-entered HTTP/HTTPS/SOCKS5 proxy string."""
    val = (raw or "").strip()
    if not val:
        return None
    if "://" not in val:
        val = f"http://{val}"
    return val


def format_gemini_http_error(resp: "httpx.Response", model: str) -> str:
    """Turn raw Gemini / Google frontend HTTP errors into clear user-friendly messages."""
    content_type = (resp.headers.get("content-type") or "").lower()
    body_text = resp.text or ""
    is_html = (
        "text/html" in content_type
        or "<html" in body_text[:300].lower()
        or "<!doctype" in body_text[:120].lower()
    )

    if resp.status_code == 403 and is_html:
        return (
            "Доступ к Gemini API заблокирован для вашего региона (403). "
            "Включите системный VPN или укажите HTTP/SOCKS5 прокси в Настройках → ИИ и обучение."
        )

    detail = ""
    if not is_html:
        try:
            detail = str(resp.json().get("error", {}).get("message", "")).strip()
        except Exception:
            detail = body_text[:200].strip()
    else:
        detail = f"HTTP {resp.status_code} (HTML-ответ от сервера)"

    if resp.status_code in (400, 401, 403):
        if "location is not supported" in detail.lower():
            return (
                "Регион не поддерживается Gemini API. "
                "Включите системный VPN или укажите прокси в Настройках → ИИ и обучение."
            )
        return f"Ошибка авторизации/ключа Gemini ({resp.status_code}): {detail}"
    if resp.status_code == 404:
        return (
            f"Модель «{model}» недоступна (404): {detail}\n"
            "Выберите «gemini-3.5-flash-lite» или «gemini-flash-lite-latest» в Настройках."
        )
    if resp.status_code == 429:
        return "Превышен лимит запросов (429). Попробуйте через несколько секунд."
    return f"Gemini API вернул ошибку {resp.status_code}: {detail}"


class GeminiClient:
    """Synchronous HTTP client for Gemini GenerateContent API (called from Qt worker threads)."""

    def __init__(self, settings: AISettings) -> None:
        self.settings = settings

    def update_settings(self, settings: AISettings) -> None:
        self.settings = settings

    def _build_http_client(self, timeout: float) -> "httpx.Client":
        import httpx

        proxy = normalize_proxy_url(self.settings.proxy_url)
        if proxy:
            return httpx.Client(proxy=proxy, timeout=timeout, trust_env=False)
        return httpx.Client(timeout=timeout)

    def _post_generate(self, payload: dict[str, Any], timeout: float) -> str:
        import httpx

        api_key = self.settings.api_key.strip()
        if not api_key:
            raise GeminiError(
                "Не указан Gemini API ключ. Откройте Настройки → ИИ и обучение "
                "и вставьте ваш API-ключ из Google AI Studio."
            )

        model = (self.settings.model or "gemini-3.5-flash-lite").strip()
        url = f"{GEMINI_API_BASE}/{model}:generateContent"

        try:
            with self._build_http_client(timeout) as client:
                resp = client.post(
                    url,
                    params={"key": api_key},
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
        except httpx.ProxyError as exc:
            raise GeminiError(
                f"Ошибка подключения через прокси: проверьте адрес, порт и логин/пароль. ({exc})"
            ) from exc
        except httpx.TimeoutException as exc:
            raise GeminiError(
                f"Превышено время ожидания ответа Gemini ({int(timeout)}с)."
            ) from exc
        except httpx.HTTPError as exc:
            raise GeminiError(f"Ошибка сети при подключении к Gemini API: {exc}") from exc

        if resp.status_code != 200:
            raise GeminiError(format_gemini_http_error(resp, model))

        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise GeminiError("Gemini не вернул ответ (пустой список кандидатов).")

        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and not p.get("thought")
        ).strip()
        if not text:
            raise GeminiError("Gemini вернул пустой текст ответа.")
        return text

    def explain(
        self,
        phrase: str,
        *,
        context_sentence: str = "",
        window_title: str = "",
        source_app: str = "",
        follow_up: str = "",
    ) -> ExplanationResult:
        payload = {
            "system_instruction": {
                "parts": [{"text": build_system_prompt(self.settings)}]
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": build_user_prompt(
                                phrase,
                                context_sentence=context_sentence,
                                window_title=window_title,
                                follow_up=follow_up,
                            )
                        }
                    ],
                }
            ],
            "generationConfig": {
                "temperature": float(self.settings.temperature),
                "responseMimeType": "application/json",
            },
        }
        text = self._post_generate(payload, timeout=float(self.settings.timeout_seconds))
        return parse_explanation_json(
            text,
            original_phrase=phrase,
            context_sentence=context_sentence,
            source_app=source_app,
            default_level=self.settings.english_level,
        )

    def generate_screen_quiz(
        self,
        *,
        window_title: str,
        process_name: str = "",
        context_snippet: str = "",
        avoid_phrases: list[str] | None = None,
    ) -> ScreenQuiz | None:
        """Generate a short non-intrusive quiz question from the user's open window context."""
        user_lines = [
            f"Open application: {process_name or 'Desktop app'}",
            f"Window title: {window_title}",
        ]
        if context_snippet.strip():
            user_lines.append(f"Visible text excerpt:\n{context_snippet.strip()[:600]}")
        if avoid_phrases:
            user_lines.append("Already known/asked (do NOT repeat): " + ", ".join(avoid_phrases[:20]))

        payload = {
            "system_instruction": {
                "parts": [{"text": build_screen_quiz_system_prompt(self.settings)}]
            },
            "contents": [{"role": "user", "parts": [{"text": "\n".join(user_lines)}]}],
            "generationConfig": {
                "temperature": 0.55,
                "responseMimeType": "application/json",
            },
        }
        text = self._post_generate(payload, timeout=float(self.settings.timeout_seconds))
        return parse_screen_quiz_json(
            text,
            source_app=process_name,
            context_title=window_title,
            default_level=self.settings.english_level,
        )

    def list_available_models(self) -> list[str]:
        """Fetch live text-capable Gemini models available for the configured API key."""
        api_key = self.settings.api_key.strip()
        if not api_key:
            return list(AVAILABLE_MODELS)
        try:
            with self._build_http_client(12.0) as client:
                resp = client.get(GEMINI_API_BASE, params={"key": api_key})
            if resp.status_code != 200:
                return list(AVAILABLE_MODELS)
            names: list[str] = []
            for item in resp.json().get("models", []):
                methods = item.get("supportedGenerationMethods") or []
                if "generateContent" not in methods:
                    continue
                raw_name = str(item.get("name", ""))
                short = raw_name.removeprefix("models/")
                low = short.lower()
                if not low.startswith("gemini"):
                    continue
                if any(
                    skip in low
                    for skip in (
                        "tts",
                        "image",
                        "transcribe",
                        "robotics",
                        "computer-use",
                        "nano-banana",
                    )
                ):
                    continue
                names.append(short)
            preferred = [m for m in AVAILABLE_MODELS if m in names]
            rest = [m for m in names if m not in preferred]
            return preferred + rest if (preferred or rest) else list(AVAILABLE_MODELS)
        except Exception:
            return list(AVAILABLE_MODELS)

    def test_connection(self) -> tuple[bool, str]:
        """Verify API key, optional proxy, and selected model with a minimal ping request."""
        import httpx

        api_key = self.settings.api_key.strip()
        if not api_key:
            return False, "Введите Gemini API ключ."
        model = (self.settings.model or "gemini-3.5-flash-lite").strip()
        url = f"{GEMINI_API_BASE}/{model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}],
            "generationConfig": {"maxOutputTokens": 128},
        }
        try:
            with self._build_http_client(20.0) as client:
                resp = client.post(url, params={"key": api_key}, json=payload)
            if resp.status_code == 200:
                via = " (через прокси)" if normalize_proxy_url(self.settings.proxy_url) else ""
                return True, f"Подключение успешно ({model}){via}!"
            return False, format_gemini_http_error(resp, model)
        except httpx.ProxyError as exc:
            return False, f"Ошибка прокси: проверьте адрес, порт и логин/пароль ({exc})"
        except ValueError as exc:
            return False, f"Некорректный адрес прокси: {exc}"
        except Exception as exc:
            return False, f"Сбой соединения: {exc}"
