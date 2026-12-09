"""
Tests for demos/3_9_01_bedrock_harness_chat.py: the Override Temperature / Override Max Tokens
checkboxes in the sidebar. The page runs in streamlit.testing.v1.AppTest with boto3.client patched
to a fake client (no harnesses), so there are no AWS calls.

Run from the project root:  python -m unittest discover -s tests -v
(Skipped on the older Python 3.8 / Streamlit 1.40 install, which can't run this page.)
"""
import inspect
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import streamlit as st

PAGE = str(Path(__file__).resolve().parent.parent / "demos" / "3_9_01_bedrock_harness_chat.py")

try:
    from streamlit.testing.v1 import AppTest
    # The page uses horizontal containers (newer Streamlit)
    PAGE_RUNNABLE = "horizontal" in inspect.signature(st.container).parameters
    SKIP_REASON = "Streamlit too old for this page"
except Exception as err:
    PAGE_RUNNABLE, SKIP_REASON = False, f"page dependencies not importable: {err}"


@unittest.skipUnless(PAGE_RUNNABLE, SKIP_REASON)
class HarnessChatOverrideTest(unittest.TestCase):

    def setUp(self):
        client = MagicMock()
        client.list_harnesses.return_value = {"harnesses": []}
        st.cache_resource.clear()
        st.cache_data.clear()
        patcher = patch("boto3.client", return_value=client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = AppTest.from_file(PAGE, default_timeout=60).run()
        self.assertFalse(self.app.exception)

    def toggle(self, key, on):
        checkbox = self.app.checkbox(key=key)
        (checkbox.check() if on else checkbox.uncheck()).run()
        self.assertFalse(self.app.exception, [e.value for e in self.app.exception])

    def test_default_model_supports_temperature(self):
        # The default (Sonnet 4.6) is the one model with a temperature override
        self.assertEqual(self.app.selectbox(key="harness_model_selectbox").value, "global.anthropic.claude-sonnet-4-6")
        self.assertTrue(self.app.checkbox(key="harness_override_temperature"))

    def test_override_off_sends_no_values(self):
        self.assertNotIn("harness_temperature", self.app.session_state)
        self.assertNotIn("harness_max_tokens", self.app.session_state)

    def test_override_temperature_shows_slider_with_default(self):
        self.toggle("harness_override_temperature", True)
        self.assertEqual(self.app.slider(key="harness_temperature").value, 0.1)

    def test_override_max_tokens_shows_input_with_default(self):
        self.toggle("harness_override_max_tokens", True)
        self.assertEqual(self.app.number_input(key="harness_max_tokens").value, 4096)

    def test_override_can_be_turned_off_and_on_again(self):
        # Regression: turning an override off stored None under the widget key, and turning it
        # back on crashed with "float() argument must be ... not 'NoneType'"
        for key, widget_key in (("harness_override_temperature", "harness_temperature"),
                                ("harness_override_max_tokens", "harness_max_tokens")):
            with self.subTest(key=key):
                self.toggle(key, True)
                self.toggle(key, False)
                self.assertNotIn(widget_key, self.app.session_state)
                self.toggle(key, True)
                self.assertIn(widget_key, self.app.session_state)

    def test_model_without_temperature_hides_override(self):
        self.app.selectbox(key="harness_model_selectbox").set_value("global.anthropic.claude-sonnet-5-5").run()
        self.assertFalse(self.app.exception)
        self.assertEqual(len([c for c in self.app.checkbox if c.key == "harness_override_temperature"]), 0)
        self.assertNotIn("harness_temperature", self.app.session_state)


if __name__ == "__main__":
    unittest.main()
