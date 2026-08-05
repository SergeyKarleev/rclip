import os
import re
import sys
from pathlib import Path
from typing import Optional, Set

# fraction of non-ASCII characters above which a query is treated as "probably not English",
# used only as a fallback when argostranslate/langdetect aren't installed to detect properly.
NON_ENGLISH_ASCII_THRESHOLD = 0.3

# ISO 639 codes of languages written in Cyrillic script, for which the system-locale shortcut in
# detect_language() below is trusted -- but only once the query text is confirmed Cyrillic too, so
# a Russian-locale system doesn't mistranslate e.g. Japanese/Korean queries as if they were Russian.
_CYRILLIC_LOCALE_LANGUAGES = {"ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn"}
_CYRILLIC_RE = re.compile("[Ѐ-ӿ]")


def _is_mostly_cyrillic(text: str) -> bool:
  letters = [char for char in text if char.isalpha()]
  if not letters:
    return False
  cyrillic = sum(1 for char in letters if _CYRILLIC_RE.match(char))
  return cyrillic / len(letters) > 0.5


_translate_libs_available: Optional[bool] = None
_installed_source_languages: Set[str] = set()
_warned_missing_extra = False


def is_available() -> bool:
  global _translate_libs_available
  if _translate_libs_available is None:
    try:
      import argostranslate.package  # noqa: F401
      import argostranslate.translate  # noqa: F401
      import langdetect  # noqa: F401

      _translate_libs_available = True
    except ImportError:
      _translate_libs_available = False
  return _translate_libs_available


def looks_non_english(text: str) -> bool:
  """Dependency-free heuristic used only when argostranslate/langdetect aren't installed, so we
  can still warn the user that a query looks non-English instead of silently searching with it."""
  stripped = text.strip()
  if not stripped:
    return False
  non_ascii = sum(1 for char in stripped if ord(char) > 127)
  return non_ascii / len(stripped) > NON_ENGLISH_ASCII_THRESHOLD


def _is_ascii(text: str) -> bool:
  return all(ord(char) < 128 for char in text)


def _get_system_language() -> Optional[str]:
  """Best-effort OS/user locale language code (e.g. "ru" from "ru_RU.UTF-8")."""
  import locale

  raw = None
  for env_var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
    raw = os.environ.get(env_var)
    if raw:
      break
  if not raw:
    try:
      raw = locale.getdefaultlocale()[0]
    except Exception:
      raw = None
  if not raw:
    return None
  # locale strings look like "ru_RU.UTF-8" or "ru:en"; take the first language subtag
  return raw.split(":")[0].split(".")[0].split("_")[0].lower() or None


def detect_language(text: str) -> Optional[str]:
  # pure-ASCII text can't be non-English script, so assume English without a network round-trip.
  if _is_ascii(text):
    return "en"

  # langdetect is unreliable per-word on Cyrillic script (e.g. "кошка" -> "mk" at ~100%
  # confidence), so for Cyrillic text the user's own OS/locale language is trusted instead -- a
  # much stronger signal for "what language does this person type in" than guessing from a short
  # piece of text. This only kicks in when the text is actually Cyrillic, so e.g. a Japanese or
  # Korean query on a Russian-locale system still goes through real detection below instead of
  # being misdetected as Russian.
  system_lang = _get_system_language()
  if system_lang in _CYRILLIC_LOCALE_LANGUAGES and _is_mostly_cyrillic(text):
    return system_lang

  if not is_available():
    return None
  from langdetect import detect

  try:
    return detect(text)
  except Exception:
    return None


def _download_argos_package(url: str, src_lang: str) -> Path:
  """Downloads an .argosmodel package with a visible progress bar (argostranslate's own
  Package.download()/install_package_for_language_pair() fetch the whole file silently)."""
  import tempfile

  import requests
  from tqdm import tqdm

  response = requests.get(url, stream=True, timeout=60)
  response.raise_for_status()
  total_bytes = int(response.headers.get("Content-Length", 0))

  with tempfile.NamedTemporaryFile(suffix=".argosmodel", delete=False) as tmp_file:
    tmp_path = Path(tmp_file.name)
    with tqdm(
      total=total_bytes or None,
      unit="B",
      unit_scale=True,
      desc=f'Downloading translation package for "{src_lang}"',
    ) as progress_bar:
      for chunk in response.iter_content(chunk_size=1024 * 256):
        tmp_file.write(chunk)
        progress_bar.update(len(chunk))

  return tmp_path


def _ensure_package_installed(src_lang: str) -> bool:
  if src_lang in _installed_source_languages:
    return True

  import argostranslate.package

  already_installed = any(
    package.from_code == src_lang and package.to_code == "en"
    for package in argostranslate.package.get_installed_packages()
  )
  if already_installed:
    _installed_source_languages.add(src_lang)
    return True

  try:
    argostranslate.package.update_package_index()
    available_package = next(
      (
        candidate
        for candidate in argostranslate.package.get_available_packages()
        if candidate.from_code == src_lang and candidate.to_code == "en"
      ),
      None,
    )
    if available_package is None or not available_package.links:
      return False

    tmp_path = _download_argos_package(available_package.links[0], src_lang)
    try:
      argostranslate.package.install_from_path(tmp_path)
    finally:
      os.remove(tmp_path)
    _installed_source_languages.add(src_lang)
    return True
  except Exception:
    return False


def _warn_missing_extra() -> None:
  global _warned_missing_extra
  if _warned_missing_extra:
    return
  _warned_missing_extra = True
  print(
    "rclip: this query doesn't look like English; search may be inaccurate.\n"
    '       run "pip install rclip[translate]" to auto-translate non-English queries.',
    file=sys.stderr,
  )


def _as_sentence(text: str) -> str:
  """argos-translate's small NMT models are trained on punctuated sentences and badly mangle bare
  noun phrases (e.g. "чёрный кот ночью" -> "blackcat", dropping "at night" entirely) -- exactly the
  kind of short phrase rclip queries usually are. Capitalizing and terminating the phrase like a
  full sentence (e.g. "Чёрный кот ночью.") makes these translate completely and correctly."""
  stripped = text.strip()
  if not stripped:
    return stripped
  sentence = stripped[0].upper() + stripped[1:]
  if sentence[-1] not in ".!?":
    sentence += "."
  return sentence


def translate_to_english(text: str) -> str:
  """Translates a text query to English so it can be fed into rclip's English-only CLIP model.
  Returns the original text unchanged on English input, undetectable language, missing optional
  dependencies, or any translation failure (e.g. no internet to fetch a language package)."""
  if not is_available():
    if looks_non_english(text):
      _warn_missing_extra()
    return text

  src_lang = detect_language(text)
  if src_lang is None or src_lang == "en":
    return text

  if not _ensure_package_installed(src_lang):
    print(
      f'rclip: could not get a translation package for "{src_lang}"; searching with the original text.',
      file=sys.stderr,
    )
    return text

  import argostranslate.translate

  try:
    return argostranslate.translate.translate(_as_sentence(text), src_lang, "en")
  except Exception:
    return text
