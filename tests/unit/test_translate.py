import os
import sys
import types
from pathlib import Path
from typing import Callable

import pytest

import rclip.translate as translate_module


@pytest.fixture(autouse=True)
def reset_translate_state(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setattr(translate_module, "_translate_libs_available", None)
  monkeypatch.setattr(translate_module, "_installed_source_languages", set())
  monkeypatch.setattr(translate_module, "_warned_missing_extra", False)


def _install_fake_argostranslate_package(monkeypatch: pytest.MonkeyPatch, **attrs: object) -> None:
  """Injects a fake argostranslate.package submodule; `import argostranslate.package` also imports
  the parent package first, so the parent needs the submodule attached, not just sys.modules."""
  fake_package_module = types.ModuleType("argostranslate.package")
  for name, value in attrs.items():
    setattr(fake_package_module, name, value)
  fake_argostranslate = types.ModuleType("argostranslate")
  setattr(fake_argostranslate, "package", fake_package_module)
  monkeypatch.setitem(sys.modules, "argostranslate", fake_argostranslate)
  monkeypatch.setitem(sys.modules, "argostranslate.package", fake_package_module)


def _install_fake_argostranslate_translate(
  monkeypatch: pytest.MonkeyPatch, translate_fn: Callable[[str, str, str], str]
) -> None:
  fake_translate_module = types.ModuleType("argostranslate.translate")
  setattr(fake_translate_module, "translate", translate_fn)
  fake_argostranslate = types.ModuleType("argostranslate")
  setattr(fake_argostranslate, "translate", fake_translate_module)
  monkeypatch.setitem(sys.modules, "argostranslate", fake_argostranslate)
  monkeypatch.setitem(sys.modules, "argostranslate.translate", fake_translate_module)


def test_as_sentence_capitalizes_and_adds_period():
  assert translate_module._as_sentence("чёрный кот ночью") == "Чёрный кот ночью."


def test_as_sentence_does_not_double_punctuate():
  assert translate_module._as_sentence("чёрный кот ночью?") == "Чёрный кот ночью?"
  assert translate_module._as_sentence("чёрный кот ночью!") == "Чёрный кот ночью!"
  assert translate_module._as_sentence("чёрный кот ночью.") == "Чёрный кот ночью."


def test_as_sentence_empty_string_stays_empty():
  assert translate_module._as_sentence("   ") == ""


def test_looks_non_english_detects_cyrillic():
  assert translate_module.looks_non_english("кошка на диване") is True


def test_looks_non_english_false_for_ascii():
  assert translate_module.looks_non_english("cat on the couch") is False


def test_looks_non_english_false_for_empty_string():
  assert translate_module.looks_non_english("   ") is False


def test_is_ascii_true_for_english():
  assert translate_module._is_ascii("cat on the couch") is True


def test_is_ascii_false_for_cyrillic():
  assert translate_module._is_ascii("кошка на диване") is False


def test_detect_language_returns_en_for_ascii_without_calling_langdetect(monkeypatch: pytest.MonkeyPatch):
  # regression test: langdetect misfires on short plain-English input (e.g. classifying "cat" as
  # Italian), which used to trigger a pointless language-package download for an English query.
  monkeypatch.setattr(translate_module, "is_available", lambda: True)

  def fail_if_called(_text: str) -> str:
    raise AssertionError("langdetect.detect should not be called for pure-ASCII text")

  fake_langdetect = types.ModuleType("langdetect")
  setattr(fake_langdetect, "detect", fail_if_called)
  monkeypatch.setitem(sys.modules, "langdetect", fake_langdetect)

  assert translate_module.detect_language("cat") == "en"


def test_get_system_language_reads_lang_env_var(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.delenv("LANGUAGE", raising=False)
  monkeypatch.delenv("LC_ALL", raising=False)
  monkeypatch.delenv("LC_MESSAGES", raising=False)
  monkeypatch.setenv("LANG", "ru_RU.UTF-8")

  assert translate_module._get_system_language() == "ru"


def test_get_system_language_prefers_language_env_var(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setenv("LANGUAGE", "fr:en")
  monkeypatch.setenv("LANG", "ru_RU.UTF-8")

  assert translate_module._get_system_language() == "fr"


def test_get_system_language_falls_back_to_getdefaultlocale(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.delenv("LANGUAGE", raising=False)
  monkeypatch.delenv("LC_ALL", raising=False)
  monkeypatch.delenv("LC_MESSAGES", raising=False)
  monkeypatch.delenv("LANG", raising=False)

  import locale

  monkeypatch.setattr(locale, "getdefaultlocale", lambda: ("ja_JP", "UTF-8"))

  assert translate_module._get_system_language() == "ja"


def test_get_system_language_none_when_undetermined(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.delenv("LANGUAGE", raising=False)
  monkeypatch.delenv("LC_ALL", raising=False)
  monkeypatch.delenv("LC_MESSAGES", raising=False)
  monkeypatch.delenv("LANG", raising=False)

  import locale

  monkeypatch.setattr(locale, "getdefaultlocale", lambda: (None, None))

  assert translate_module._get_system_language() is None


def test_detect_language_uses_system_language_for_non_ascii_text(monkeypatch: pytest.MonkeyPatch):
  # regression test: per-word langdetect misfires on Cyrillic (e.g. "кошка" -> "mk"), so the
  # user's OS/locale language is trusted first instead.
  monkeypatch.setattr(translate_module, "_get_system_language", lambda: "ru")

  def fail_if_called(_text: str) -> str:
    raise AssertionError("langdetect.detect should not be called when the system language is known")

  fake_langdetect = types.ModuleType("langdetect")
  setattr(fake_langdetect, "detect", fail_if_called)
  monkeypatch.setitem(sys.modules, "langdetect", fake_langdetect)

  assert translate_module.detect_language("кошка") == "ru"


def test_detect_language_ignores_system_language_for_non_cyrillic_text(monkeypatch: pytest.MonkeyPatch):
  # regression test: a Cyrillic-locale system (e.g. ru_RU) must not force-assign "ru" to queries
  # in an unrelated script (e.g. Japanese/Korean) -- that used to mistranslate them as if they
  # were Russian using the (already-installed) ru package instead of detecting the real language.
  monkeypatch.setattr(translate_module, "_get_system_language", lambda: "ru")
  monkeypatch.setattr(translate_module, "is_available", lambda: True)

  fake_langdetect = types.ModuleType("langdetect")
  setattr(fake_langdetect, "detect", lambda _text: "ko")
  monkeypatch.setitem(sys.modules, "langdetect", fake_langdetect)

  assert translate_module.detect_language("鳥") == "ko"


def test_is_mostly_cyrillic_true_for_russian_text():
  assert translate_module._is_mostly_cyrillic("кошка на диване") is True


def test_is_mostly_cyrillic_false_for_japanese_text():
  assert translate_module._is_mostly_cyrillic("鳥") is False


def test_is_mostly_cyrillic_false_for_empty_or_no_letters():
  assert translate_module._is_mostly_cyrillic("") is False
  assert translate_module._is_mostly_cyrillic("123!?") is False


def test_detect_language_falls_back_to_langdetect_when_system_language_is_english(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setattr(translate_module, "_get_system_language", lambda: "en")
  monkeypatch.setattr(translate_module, "is_available", lambda: True)

  fake_langdetect = types.ModuleType("langdetect")
  setattr(fake_langdetect, "detect", lambda _text: "de")
  monkeypatch.setitem(sys.modules, "langdetect", fake_langdetect)

  assert translate_module.detect_language("café") == "de"


def test_is_available_false_when_libs_not_installed(monkeypatch: pytest.MonkeyPatch):
  # setting a module to None in sys.modules forces the next "import name" to raise
  # ImportError, simulating the optional [translate] extra not being installed, even
  # though it's actually installed in this dev environment (for type-checking/tests).
  monkeypatch.setitem(sys.modules, "argostranslate", None)
  monkeypatch.setitem(sys.modules, "argostranslate.package", None)
  monkeypatch.setitem(sys.modules, "argostranslate.translate", None)
  monkeypatch.setitem(sys.modules, "langdetect", None)

  assert translate_module.is_available() is False


def test_translate_to_english_noop_when_libs_missing_and_looks_english(
  monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
  monkeypatch.setattr(translate_module, "is_available", lambda: False)

  result = translate_module.translate_to_english("cat on the couch")

  assert result == "cat on the couch"
  assert capsys.readouterr().err == ""


def test_translate_to_english_warns_once_when_libs_missing_and_looks_non_english(
  monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
  monkeypatch.setattr(translate_module, "is_available", lambda: False)

  first = translate_module.translate_to_english("кошка на диване")
  second = translate_module.translate_to_english("кошка на диване")

  assert first == "кошка на диване"
  assert second == "кошка на диване"
  stderr = capsys.readouterr().err
  assert stderr.count("pip install rclip[translate]") == 1


def test_translate_to_english_returns_unchanged_for_detected_english(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setattr(translate_module, "is_available", lambda: True)
  monkeypatch.setattr(translate_module, "detect_language", lambda _text: "en")

  result = translate_module.translate_to_english("a cat on the couch")

  assert result == "a cat on the couch"


def test_translate_to_english_returns_unchanged_when_language_undetectable(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setattr(translate_module, "is_available", lambda: True)
  monkeypatch.setattr(translate_module, "detect_language", lambda _text: None)

  result = translate_module.translate_to_english("???")

  assert result == "???"


def test_translate_to_english_translates_detected_non_english(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setattr(translate_module, "is_available", lambda: True)
  monkeypatch.setattr(translate_module, "detect_language", lambda _text: "ru")
  monkeypatch.setattr(translate_module, "_ensure_package_installed", lambda _src_lang: True)

  calls: list[tuple[str, str, str]] = []

  def fake_translate(text: str, from_code: str, to_code: str) -> str:
    calls.append((text, from_code, to_code))
    return "cat on the couch"

  _install_fake_argostranslate_translate(monkeypatch, fake_translate)

  result = translate_module.translate_to_english("кошка на диване")

  assert result == "cat on the couch"
  # the query is turned into a full sentence before translation (see _as_sentence)
  assert calls == [("Кошка на диване.", "ru", "en")]


def test_translate_to_english_falls_back_when_package_unavailable(
  monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
  monkeypatch.setattr(translate_module, "is_available", lambda: True)
  monkeypatch.setattr(translate_module, "detect_language", lambda _text: "ru")
  monkeypatch.setattr(translate_module, "_ensure_package_installed", lambda _src_lang: False)

  result = translate_module.translate_to_english("кошка на диване")

  assert result == "кошка на диване"
  assert "could not get a translation package" in capsys.readouterr().err


def test_translate_to_english_falls_back_on_translation_error(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setattr(translate_module, "is_available", lambda: True)
  monkeypatch.setattr(translate_module, "detect_language", lambda _text: "ru")
  monkeypatch.setattr(translate_module, "_ensure_package_installed", lambda _src_lang: True)

  def raising_translate(_text: str, _from_code: str, _to_code: str) -> str:
    raise RuntimeError("boom")

  _install_fake_argostranslate_translate(monkeypatch, raising_translate)

  result = translate_module.translate_to_english("кошка на диване")

  assert result == "кошка на диване"


def test_ensure_package_installed_skips_download_when_already_installed(monkeypatch: pytest.MonkeyPatch):
  fake_package = types.SimpleNamespace(from_code="ru", to_code="en")
  update_calls: list[None] = []
  _install_fake_argostranslate_package(
    monkeypatch,
    get_installed_packages=lambda: [fake_package],
    update_package_index=lambda: update_calls.append(None),
  )

  assert translate_module._ensure_package_installed("ru") is True
  assert update_calls == []
  assert "ru" in translate_module._installed_source_languages


def test_ensure_package_installed_downloads_missing_package(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
  fake_package = types.SimpleNamespace(from_code="ru", to_code="en", links=["https://example.com/ru_en.argosmodel"])
  install_calls: list[str] = []
  download_calls: list[tuple[str, str]] = []

  fake_downloaded_path = str(tmp_path / "fake.argosmodel")
  with open(fake_downloaded_path, "wb") as f:
    f.write(b"fake")

  _install_fake_argostranslate_package(
    monkeypatch,
    get_installed_packages=lambda: [],
    update_package_index=lambda: None,
    get_available_packages=lambda: [fake_package],
    install_from_path=lambda path: install_calls.append(path),
  )
  monkeypatch.setattr(
    translate_module,
    "_download_argos_package",
    lambda url, src_lang: download_calls.append((url, src_lang)) or fake_downloaded_path,
  )

  assert translate_module._ensure_package_installed("ru") is True
  assert download_calls == [("https://example.com/ru_en.argosmodel", "ru")]
  assert install_calls == [fake_downloaded_path]
  assert "ru" in translate_module._installed_source_languages
  assert not os.path.exists(fake_downloaded_path)  # temp download file is cleaned up after install


def test_ensure_package_installed_returns_false_when_no_matching_package(monkeypatch: pytest.MonkeyPatch):
  _install_fake_argostranslate_package(
    monkeypatch,
    get_installed_packages=lambda: [],
    update_package_index=lambda: None,
    get_available_packages=lambda: [],
  )

  assert translate_module._ensure_package_installed("xx") is False
  assert "xx" not in translate_module._installed_source_languages
