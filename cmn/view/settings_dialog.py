"""
Chat settings in a right-side drawer: st.dialog(position="right") (Streamlit 1.68+).

Holds the model, temperature / top P / top K (only those the model accepts), max tokens and system
message. Used by 15_1_1_settings_panel_chat and 8_1_6_image_query.

    SETTINGS = ChatSettingsDialog(key="my_page", models=..., default_model_id=..., default_system_msg=...)
    settings = SETTINGS.settings()             # dict: model, temperature, top_p, top_k, max_tokens, system_msg
    if st.button(":material/tune:"):
        SETTINGS.open(extra=draw_more)        # extra(): optional page-specific sections in the drawer

Dialog state: the dialog only renders while open, and Streamlit drops the state of widgets that
aren't rendered, so the settings live in a plain session-state dict. Opening the dialog copies that
dict into the widget keys; every dialog rerun copies the widget values back. Closing it (Done, X,
Esc, click outside) reruns the whole page so it picks up the changes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Sequence

import streamlit as st

from cmn.bedrock.converse import InferenceSettings
from cmn.bedrock_models import FOUNDATION_MODELS, FoundationModel


@dataclass(frozen=True)
class ChatSettingsDialog:
    key: str                          # session-state prefix, unique per page
    models: Sequence[FoundationModel]
    default_model_id: str
    default_system_msg: str

    @property
    def _settings_key(self):
        return f"{self.key}_settings"

    def _widget_key(self, name):
        return f"{self.key}_w_{name}"

    def defaults(self) -> dict:
        fm = FOUNDATION_MODELS.find(self.default_model_id)
        return {
            "model": fm,
            "temperature": 0.1,
            "top_p": 1.0,
            "top_k": 250,
            "max_tokens": fm.inference_parameters.max_tokens.default_value,
            "system_msg": self.default_system_msg,
        }

    def settings(self) -> dict:
        """The saved settings, initialised to the defaults on first use"""
        if self._settings_key not in st.session_state:
            st.session_state[self._settings_key] = self.defaults()
        return st.session_state[self._settings_key]

    def inference_settings(self) -> InferenceSettings:
        """For build_converse_request(); it drops values the model doesn't accept"""
        s = self.settings()
        return InferenceSettings(max_tokens=s["max_tokens"], temperature=s["temperature"], top_p=s["top_p"], top_k=s["top_k"])

    def summary(self) -> list[str]:
        """Short labels for a status bar: model, temperature (if supported), max tokens"""
        s = self.settings()
        fm: FoundationModel = s["model"]
        parts = [f":material/smart_toy: **{fm.display_name}**"]
        if fm.inference_parameters.temperature.is_supported:
            parts.append(f"Temperature {s['temperature']:.1f}")
        parts.append(f"Max tokens {s['max_tokens']:,}")
        return parts

    def open(self, extra: Optional[Callable[[], None]] = None):
        """Copy the saved settings into the dialog's widget keys, then open it"""
        for name, value in self.settings().items():
            st.session_state[self._widget_key(name)] = value
        _settings_dialog(self, extra)


@st.dialog("Settings", width="medium", position="right", icon=":material/tune:", on_dismiss="rerun")
def _settings_dialog(dialog: ChatSettingsDialog, extra: Optional[Callable[[], None]]):
    w = dialog._widget_key

    st.markdown(":blue[**Model**]")
    fm: FoundationModel = st.selectbox("Model", options=dialog.models, format_func=lambda model: model.display_name,
                                       key=w("model"), label_visibility="collapsed")
    features = [label for feature, label in (("vision", "Images"), ("document_chat", "Documents"))
                if fm.is_feature_supported(feature)]
    st.caption(f"{fm.provider} · `{fm.model_id}`" + (f" · attachments: {', '.join(features)}" if features else ""))

    st.markdown(":blue[**Inference**]")
    params = fm.inference_parameters
    # Switching models can leave max tokens outside the new model's range
    max_tokens = params.max_tokens
    st.session_state[w("max_tokens")] = min(max(st.session_state[w("max_tokens")], max_tokens.min_value), max_tokens.max_value)

    if params.temperature.is_supported:
        st.slider("Temperature", min_value=0.0, max_value=1.0, step=0.1, key=w("temperature"))
    if params.top_p.is_supported:
        st.slider("Top P", min_value=0.0, max_value=1.0, step=0.1, key=w("top_p"))
    if params.top_k.is_supported:
        st.slider("Top K", min_value=0, max_value=500, step=1, key=w("top_k"))
    if not (params.temperature.is_supported or params.top_p.is_supported or params.top_k.is_supported):
        st.caption(":orange[This model takes no sampling parameters]")
    st.slider("Max Tokens", min_value=max_tokens.min_value, max_value=max_tokens.max_value, step=1, key=w("max_tokens"))

    st.markdown(":blue[**System Message**]")
    st.text_area("System Message", key=w("system_msg"), height=180, label_visibility="collapsed")

    # Save on every dialog rerun, so closing it any way keeps the changes. A slider hidden for
    # this model may have lost its key; keep the saved value then.
    saved = dialog.settings()
    st.session_state[dialog._settings_key] = {name: st.session_state.get(w(name), saved[name]) for name in saved}

    if extra:
        extra()

    with st.container(horizontal=True):
        if st.button("Reset", icon=":material/restart_alt:", type="tertiary", help="Back to the default model and settings"):
            st.session_state[dialog._settings_key] = dialog.defaults()
            st.rerun()
        st.space("stretch")
        if st.button("Done", type="primary"):
            st.rerun()
