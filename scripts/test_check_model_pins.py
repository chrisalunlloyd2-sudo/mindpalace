#!/usr/bin/env python3
"""Unit tests for scripts/check_model_pins.py pure helpers (MP-042).

Covers the pin/installed matching logic (`_model_installed`) and the
ModelConfig.java parser without touching `ollama list` or the network.
Run with:  PYTHONPATH=. python scripts/test_check_model_pins.py
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_model_pins import FIELD_RE, _model_installed, parse_model_config_java


class ModelInstalledTests(unittest.TestCase):
    def test_exact_match(self):
        installed = {"llama3.2:1b", "phi3:mini"}
        self.assertTrue(_model_installed("llama3.2:1b", installed))

    def test_missing_model(self):
        self.assertFalse(_model_installed("mistral:7b", {"llama3.2:1b"}))

    def test_implicit_latest_tag_on_pin_side(self):
        # Pin without a tag matches an installed <name>:latest.
        self.assertTrue(_model_installed("phi", {"phi:latest", "llama3.2:1b"}))

    def test_implicit_latest_tag_on_installed_side(self):
        # Pin WITH :latest matches an installed bare <name>.
        self.assertTrue(_model_installed("phi:latest", {"phi", "llama3.2:1b"}))

    def test_wrong_tag_never_matches_implicitly(self):
        installed = {"llama3.2:1b"}
        self.assertFalse(_model_installed("llama3.2:3b", installed))
        self.assertFalse(_model_installed("phi:instruct", {"phi:latest"}))


class ParseModelConfigJavaTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        java_dir = self.repo / "src/main/java/com/mindpalace/agent"
        java_dir.mkdir(parents=True)
        (java_dir / "ModelConfig.java").write_text(
            'public class Fake {\n'
            '    public static final String TOOL_MODEL = "llama3.2:1b";\n'
            '    public static final String CRITIC_MODEL = "qwen2.5:0.5b";\n'
            '    // public static final String COMMENTED_OUT = "x";\n'
            '    public static final String EMPTY_MODEL = "";\n'
            '}\n',
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_parses_public_string_constants(self):
        values, err = parse_model_config_java(self.repo)
        self.assertIsNone(err)
        self.assertEqual("llama3.2:1b", values["TOOL_MODEL"])
        self.assertEqual("qwen2.5:0.5b", values["CRITIC_MODEL"])
        # FIELD_RE needs 1+ chars inside the quotes, so a blank pin ("") is
        # NOT captured — it surfaces downstream as "no longer defines
        # EMPTY_MODEL" (a missing key), which is how a blank pin gets flagged.
        self.assertNotIn("EMPTY_MODEL", values)

    def test_missing_file_is_an_error_not_none(self):
        values, err = parse_model_config_java(self.repo / "elsewhere")
        self.assertIsNone(values)
        self.assertIn("not found", err)

    def test_field_regex_ignores_declarations_without_string_value(self):
        m = FIELD_RE.search('public static final int N = 3;')
        self.assertIsNone(m)


class MutationBoundaryTests(unittest.TestCase):
    """Survivors L71/L76/L91/L93: ollama_list subprocess flags + error modes;
    _model_installed implicit-tag edges."""

    def test_ollama_list_runs_as_text_captured(self):
        import scripts.check_model_pins as cmp

        seen = {}

        class R:
            returncode = 0
            stdout = "NAME  ID\nqwen2.5:0.5b  abc\n"
            stderr = ""

        def fake_run(args, **kw):
            seen["args"] = args
            seen.update(kw)
            return R()

        orig = cmp.subprocess.run
        cmp.subprocess.run = fake_run
        try:
            names = cmp.ollama_list()
        finally:
            cmp.subprocess.run = orig
        self.assertEqual(["ollama", "list"], seen["args"])
        self.assertTrue(seen["capture_output"])
        self.assertTrue(seen["text"])
        self.assertEqual({"qwen2.5:0.5b"}, names)

    def test_ollama_list_nonzero_returncode_raises_check_failed(self):
        import scripts.check_model_pins as cmp

        class R:
            returncode = 3
            stdout = ""
            stderr = "boom"

        orig = cmp.subprocess.run
        cmp.subprocess.run = lambda args, **kw: R()
        try:
            self.assertRaises(cmp.OllamaCheckFailed, cmp.ollama_list)
        finally:
            cmp.subprocess.run = orig

    def test_model_installed_implicit_tag_edges(self):
        mi = _model_installed
        self.assertFalse(mi("qwen:7b", {"qwen:7b:latest"}))   # explicit pin tag never grows :latest
        self.assertFalse(mi("foo:latest", {"bar:latest"}))    # :latest pin needs its base installed
        self.assertTrue(mi("foo:latest", {"foo"}))            # implicit base match
        self.assertFalse(mi("foo", {"bar"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
