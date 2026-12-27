"""UI language selection. Kept identical in independently installed packages."""
import ctypes
import json
import locale
import os
import time

CODES = "en es fr de pt it pl tr id ja zh ko ru ar th hi cs el".split()
NAMES = {'english': 'en', 'spanish': 'es', 'french': 'fr', 'german': 'de', 'portuguese': 'pt', 'italian': 'it', 'polish': 'pl', 'turkish': 'tr', 'indonesian': 'id', 'japanese': 'ja', 'chinese': 'zh', 'korean': 'ko', 'russian': 'ru', 'arabic': 'ar', 'thai': 'th', 'hindi': 'hi', 'czech': 'cs', 'greek': 'el'}


def windows_language():
    try:
        lang = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        return locale.windows_locale.get(lang, locale.windows_locale.get((lang & 1023) | 1024, "en"))
    except (AttributeError, OSError):
        return "en"


def choose(menu, reply, windows=windows_language, subtitle=None):
    """Auto (no menu language) follows what the player reads: the subtitle language when one is set (Japanese voices with English
    subtitles keep an English menu, player report 33), then the fixed reply language, then Windows, then English."""
    for value in (menu, subtitle, reply):
        if value is None:
            continue
        code = str(value).strip().lower()
        code = NAMES.get(code, code)
        if code in CODES:
            return code
    code = windows().lower().replace("-", "_").split("_")[0]
    return code if code in CODES else "en"


def _read(data, name, key):
    try:
        with open(os.path.join(data, name), encoding="utf-8-sig") as stream:
            return json.load(stream).get(key)
    except (OSError, ValueError, AttributeError):
        return None


_cache = None


def invalidate():
    global _cache
    _cache = None


def language(data=None):
    global _cache
    data = data or os.environ.get("AOT3_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", ""), "AOT3Mods")
    now = time.monotonic()
    cached = _cache
    if cached and cached[0] == data and now < cached[1]:
        return cached[2]
    code = choose(_read(data, "aot3-menu.json", "menu_language"), _read(data, "config.json", "reply_language"),
                  subtitle=_read(data, "config.json", "subtitle_language"))
    _cache = data, now + 0.5, code
    return code


def localized(doc, code):
    """Only replace presentation fields. Never translate stored values or actions."""
    if isinstance(doc, list):
        return [localized(item, code) for item in doc]
    if not isinstance(doc, dict):
        return doc
    out = {k: localized(v, code) for k, v in doc.items() if not isinstance(k, str) or not k.endswith("_i18n")}
    for key in ("title", "description", "label", "help", "text", "confirm", "placeholder", "error", "unit"):
        translations = doc.get(key + "_i18n")
        if code != "en" and isinstance(doc.get(key), str) and isinstance(translations, dict):
            value = translations.get(code)
            if isinstance(value, str) and value.strip():
                out[key] = value
    return out
