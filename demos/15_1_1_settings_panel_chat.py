"""
Streamlit lab: the 3_5_13 chat with its settings in a right-side drawer, st.dialog(position="right")
(Streamlit 1.68+), instead of the sidebar.

Dialog state: the dialog only renders while open, and Streamlit drops the state of widgets that
aren't rendered, so the settings live in a plain session-state dict (SETTINGS_KEY). Opening the
dialog copies that dict into the widget keys; every dialog rerun copies the widget values back.
Closing it (Done, X, Esc, click outside) reruns the whole page so the chat picks up the changes.
"""
import streamlit as st
import boto3
import cmn_settings
import cmn_constants
import cmn_security
import json
import logging
from io import BytesIO

from cmn.bedrock_models import FOUNDATION_MODELS, FoundationModel
from cmn.view.mime_constants import mime_mapping_document, mime_mapping_image
from cmn.bedrock.converse import (
    InferenceSettings, build_converse_request, process_stream,
    strip_binary_content, trim_conversation_history, validate_conversation_structure,
)
from datetime import datetime

from botocore.exceptions import ClientError, ReadTimeoutError

AWS_REGION = cmn_settings.AWS_REGION
MAX_MESSAGES = 80 * 2

PAGE_TITLE = "Chat with a settings panel"
AVATARS = {"user": ":material/person:", "assistant": ":material/smart_toy:", "system": ":material/error:"}

MESSAGES_KEY = "lab_chat_messages"
METRICS_KEY = "lab_chat_last_metrics"
SETTINGS_KEY = "lab_chat_settings"
WIDGET_PREFIX = "lab_chat_w_"   # widget keys inside the dialog: lab_chat_w_<setting name>

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

####################################################################################

@st.cache_resource
def get_bedrock_runtime(region=None):
    """bedrock-runtime client for a model's region override (FoundationModel.region), else AWS_REGION"""
    return boto3.client('bedrock-runtime', region_name=region or AWS_REGION)

####################################################################################

st.set_page_config(
    page_title=PAGE_TITLE,
    page_icon=":material/right_panel_open:",
    layout="wide",
    menu_items={
        'Get Help': None,
        'Report a bug': None,
        'About': None
    },
)

st.logo(icon_image="images/logo.png", image="images/logo_text.png")

st.markdown(cmn_constants.css_button_primary, unsafe_allow_html=True)

opt_model_list = FOUNDATION_MODELS.listed_models()

opt_system_msg_int = """You are a smart and helpful Assistant. Your tasks include:
- Providing detailed, step-by-step, and professional responses to user queries.
- Ensuring accuracy and depth in your explanations.
- Adapting your language and complexity to suit the user's level of understanding.
- Offering relevant examples or analogies to clarify complex concepts.
- Citing reliable sources when appropriate to support your information.
Please think through each step carefully before responding to ensure clarity, completeness, and coherence in your answer.
If any part of the query is unclear, don't hesitate to ask for clarification to provide the most accurate and helpful response possible.
"""


def default_settings():
    fm = FOUNDATION_MODELS.find("global.anthropic.claude-sonnet-5")
    return {
        "model": fm,
        "temperature": 0.1,
        "top_p": 1.0,
        "top_k": 250,
        "max_tokens": fm.inference_parameters.max_tokens.default_value,
        "system_msg": opt_system_msg_int,
    }


if MESSAGES_KEY not in st.session_state:
    st.session_state[MESSAGES_KEY] = []
if SETTINGS_KEY not in st.session_state:
    st.session_state[SETTINGS_KEY] = default_settings()

settings = st.session_state[SETTINGS_KEY]

####################################################################################

def clear_conversation():
    st.session_state[MESSAGES_KEY] = []
    st.session_state.pop(METRICS_KEY, None)


def delete_message_pair(index):
    if index < len(st.session_state[MESSAGES_KEY]):
        del st.session_state[MESSAGES_KEY][index:index+2]


def get_download_data():
    """Signed conversation JSON, or None if there is nothing to download"""
    if not st.session_state[MESSAGES_KEY]:
        return None
    try:
        security = cmn_security.ConversationSecurity()
        secure_package = security.secure_conversation(
            strip_binary_content(trim_conversation_history(st.session_state[MESSAGES_KEY], MAX_MESSAGES))
        )
        return BytesIO(json.dumps(secure_package, indent=2).encode())
    except Exception as e:
        st.error(f"Error preparing conversation: {str(e)}")
        return None


def upload_conversation(uploaded_file):
    """Load a signed conversation file; returns True on success"""
    try:
        conversation_package = json.loads(uploaded_file.getvalue().decode("utf-8"))
        if not cmn_security.ConversationSecurity().verify_conversation(conversation_package):
            st.error("Security verification failed. The conversation may have been tampered with.")
            return False
        validate_conversation_structure(conversation_package["messages"], MAX_MESSAGES)
        st.session_state[MESSAGES_KEY] = conversation_package["messages"]
        return True
    except json.JSONDecodeError:
        st.error("Invalid JSON file format")
    except ValueError as e:
        st.error(f"Error in conversation structure: {str(e)}")
    except Exception as e:
        st.error(f"An error occurred: {str(e)}")
        logging.error(f"Upload error: {str(e)}", exc_info=True)
    return False


def build_attachment_blocks(files):
    """chat_input attachments -> Converse content blocks. Returns (blocks, unsupported_names)."""
    blocks = []
    unsupported = []
    for f in files:
        if f.type in mime_mapping_image:
            blocks.append({"image": {"format": mime_mapping_image[f.type], "source": {"bytes": f.getvalue()}}})
        elif f.type in mime_mapping_document:
            blocks.append({"document": {
                "format": mime_mapping_document[f.type],
                "name": f.name.replace(".", "_").replace(" ", "_"),
                "source": {"bytes": f.getvalue()},
            }})
        else:
            unsupported.append(f"{f.name} ({f.type})")
    return blocks, unsupported

####################################################################################
# Settings drawer

def open_settings():
    """Copy the saved settings into the dialog's widget keys, then open it"""
    for name, value in st.session_state[SETTINGS_KEY].items():
        st.session_state[WIDGET_PREFIX + name] = value
    settings_dialog()


@st.dialog("Settings", width="medium", position="right", icon=":material/tune:", on_dismiss="rerun")
def settings_dialog():
    w = lambda name: WIDGET_PREFIX + name  # noqa: E731

    st.markdown(":blue[**Model**]")
    fm: FoundationModel = st.selectbox("Model", options=opt_model_list, format_func=lambda model: model.display_name,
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
    saved = st.session_state[SETTINGS_KEY]
    st.session_state[SETTINGS_KEY] = {name: st.session_state.get(w(name), saved[name]) for name in saved}

    if METRICS_KEY in st.session_state:
        last_model_name, last_metrics = st.session_state[METRICS_KEY]
        st.markdown(":blue[**Last Response**]")
        with st.container(border=True):
            st.caption(last_model_name)
            with st.container(horizontal=True):
                st.metric("Tokens In", f"{last_metrics.input_tokens:,}")
                st.metric("Tokens Out", f"{last_metrics.output_tokens:,}")
                st.metric("Latency", f"{last_metrics.latency_ms:,} ms")

    st.markdown(":blue[**Conversation**]")
    uploaded_conversation = st.file_uploader("Load a downloaded conversation", type=["json"], key=w("upload"))
    if uploaded_conversation is not None and st.button("Load Conversation", icon=":material/upload:"):
        if upload_conversation(uploaded_conversation):
            st.rerun()

    with st.container(horizontal=True):
        if st.button("Reset", icon=":material/restart_alt:", type="tertiary", help="Back to the default model and settings"):
            st.session_state[SETTINGS_KEY] = default_settings()
            st.rerun()
        st.space("stretch")
        if st.button("Done", type="primary"):
            st.rerun()

####################################################################################
# Chat

opt_fm: FoundationModel = settings["model"]
params = opt_fm.inference_parameters

st.markdown(f"#### :material/right_panel_open: :blue[{PAGE_TITLE}]")

idx = 1
for msg in st.session_state[MESSAGES_KEY]:
    idx = idx + 1
    contents = msg["content"]
    with st.chat_message(msg["role"], avatar=AVATARS.get(msg["role"])):
        content_text = contents[0]["text"]
        if "user" == msg["role"]:
            del_idx = idx - 2
            with st.container(horizontal=True, vertical_alignment="top", border=False):
                st.write(f"{content_text}")
                st.space("stretch")
                if st.button(":material/delete:", key=f"lab_chat_delete_{del_idx}", type="tertiary", help="Delete this exchange"):
                    delete_message_pair(del_idx)
                    st.rerun()
            for extra in contents[1:]:
                if "document" in extra:
                    st.caption(f":green[Document: {extra['document']['name']}]")
                elif "image" in extra:
                    img_bytes = extra["image"]["source"].get("bytes")
                    if img_bytes:
                        st.image(img_bytes, width=200)

        if "assistant" == msg["role"]:
            st.markdown(f"{content_text}")

chat_input_file_types = []
if opt_fm.is_feature_supported("document_chat"):
    chat_input_file_types.extend(["txt", "csv", "pdf", "md"])
if opt_fm.is_feature_supported("vision"):
    chat_input_file_types.extend(["png", "jpg", "jpeg", "gif", "webp"])

with st.bottom:
    with st.container(horizontal=True, width="stretch", horizontal_alignment="right", vertical_alignment="center", border=False, height="content", gap="xxsmall", autoscroll=False):
        current_settings = [f":material/smart_toy: **{opt_fm.display_name}**"]
        if params.temperature.is_supported:
            current_settings.append(f"Temperature {settings['temperature']:.1f}")
        current_settings.append(f"Max tokens {settings['max_tokens']:,}")
        if METRICS_KEY in st.session_state:
            _, last_metrics = st.session_state[METRICS_KEY]
            current_settings.append(f"Last {last_metrics.total_tokens:,} tokens, {last_metrics.latency_ms:,} ms")
        st.markdown(":gray[" + " · ".join(current_settings) + "]")
        st.space("stretch")
        st.markdown(f":violet[**{len(st.session_state[MESSAGES_KEY])}/{MAX_MESSAGES}**]", help="Messages in conversation history")
        if st.button(":material/delete_history:", type="tertiary", help="Clear Conversation"):
            clear_conversation()
            st.rerun()

        download_data = get_download_data()
        if download_data:
            st.download_button(
                label=":material/archive:",
                data=download_data,
                file_name=f"conversation_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
                mime="application/json",
                type="tertiary",
                help="Download Conversation",
            )
        else:
            st.button(":material/archive:", type="tertiary", help="Download Conversation (no data)", disabled=True)
        if st.button(":material/tune:", type="tertiary", help="Settings", key="lab_chat_open_settings"):
            open_settings()
        st.space(size="small")

    chat_input_prompt = st.chat_input(
        accept_file="multiple" if chat_input_file_types else False,
        file_type=chat_input_file_types or None,
        placeholder=f"Ask {opt_fm.display_name}",
    )

if chat_input_prompt and chat_input_prompt.text:
    prompt = chat_input_prompt.text

    message_history = st.session_state[MESSAGES_KEY].copy()
    message_user_latest = {"role": "user", "content": [{"text": prompt}]}

    # .files raises AttributeError when the model takes no attachments (accept_file=False)
    chat_input_files = (chat_input_prompt.files if chat_input_file_types else None) or []

    if chat_input_files:
        attachment_blocks, unsupported = build_attachment_blocks(chat_input_files)
        message_user_latest["content"].extend(attachment_blocks)
        if unsupported:
            st.warning(f"Unsupported file type(s) skipped: {', '.join(unsupported)}")

    message_history.append(message_user_latest)
    with st.chat_message("user", avatar=AVATARS["user"]):
        st.write(prompt)
        for f in chat_input_files:
            if f.type in mime_mapping_image:
                st.image(f.getvalue(), caption=f.name, width=300)
            elif f.type in mime_mapping_document:
                st.caption(f":green[Document: {f.name}]")

    request = build_converse_request(
        opt_fm,
        message_history,
        settings["system_msg"],
        # Values for parameters the model doesn't support are dropped by the builder
        InferenceSettings(max_tokens=settings["max_tokens"], temperature=settings["temperature"],
                          top_p=settings["top_p"], top_k=settings["top_k"]),
    )

    with st.spinner('Processing...'):
        try:
            response = get_bedrock_runtime(opt_fm.region).converse_stream(**request)

            with st.chat_message("assistant", avatar=AVATARS["assistant"]):
                result_area = st.empty()
                streamed_chunks = []

                def show_text_delta(chunk):
                    streamed_chunks.append(chunk)
                    result_area.write("".join(streamed_chunks))

                result = process_stream(response["stream"], on_text_delta=show_text_delta)
                st.session_state[METRICS_KEY] = (opt_fm.display_name, result.metrics)

                if result.errors:
                    result_area.write(f"{result.text}\n\n:red[{'; '.join(result.errors)}]")
                elif result.stop_reason_display:
                    result_area.write(f"{result.text}\n\n:red[Generation Stopped: {result.stop_reason_display}]")

            if result.errors:
                # Shown but not saved, so the error is never replayed to the model
                logger.error("Stream error: %s", result.errors)
            else:
                st.session_state[MESSAGES_KEY].append(message_user_latest)
                st.session_state[MESSAGES_KEY].append({"role": "assistant", "content": [{"text": result.text}]})
                st.session_state[MESSAGES_KEY] = trim_conversation_history(st.session_state[MESSAGES_KEY], MAX_MESSAGES)
                st.rerun()

        except ClientError as err:
            message = err.response["Error"]["Message"]
            logger.error("A client error occurred: %s", message)
            st.chat_message("system", avatar=AVATARS["system"]).write(message)
        except ReadTimeoutError as err:
            logger.error("A client error occurred: %s", err)
            st.chat_message("system", avatar=AVATARS["system"]).write(str(err))
