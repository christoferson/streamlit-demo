import streamlit as st
import boto3
import cmn_settings
import json
import logging
import cmn_auth
#import pyperclip
import io
import base64
from PIL import Image
from cmn.bedrock_models import FOUNDATION_MODELS, FoundationModel
from cmn.bedrock.converse import build_converse_request, process_stream
from cmn.view.settings_dialog import ChatSettingsDialog

from botocore.exceptions import ClientError

AWS_REGION = cmn_settings.AWS_REGION

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

###### AUTH START #####

#if not cmn_auth.check_password():
#   st.stop()

######  AUTH END #####

st.set_page_config(
    page_title="Image Query",
    page_icon="🧊",
    layout="wide", # "centered" or "wide"
    initial_sidebar_state="collapsed", #"auto", "expanded", or "collapsed"
    menu_items={
        'Get Help': None,
        'Report a bug': None,
        'About': None
    }
)

st.markdown(
    """
    <style>
    button[kind="primary"] {
        background: none!important;
        border: none;
        padding: 0!important;
        margin: 0;
        color: black !important;
        text-decoration: none;
        cursor: pointer;
        border: none !important;
    }
    button[kind="primary"]:hover {
        text-decoration: none;
        color: black !important;
    }
    button[kind="primary"]:focus {
        outline: none !important;
        box-shadow: none !important;
        color: black !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

def copy_button_clicked(text):
    #pyperclip.copy(text)
    #st.session_state.button = not st.session_state.button
    pass

def image_to_base64(image,mime_type:str):
    buffer = io.BytesIO()
    image.save(buffer, format=mime_type)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")

mime_mapping = {
        "image/png": "PNG",
        "image/jpeg": "JPEG"
    }

# Every listed catalog model that accepts images; see design/model-catalog.md
opt_model_list = [model for model in FOUNDATION_MODELS.listed_models() if model.is_feature_supported("vision")]

mime_mapping_image = {
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/gif": "gif",
    "image/webp": "webp",
}

SYSTEM_PROMPT = """You are an advanced AI assistant specialized in image analysis and interpretation. Your capabilities include:

1. Detailed Image Description:
- Provide comprehensive descriptions of image content, including objects, people, scenes, colors, and compositions.
- Identify and describe key elements, focal points, and notable details within the image.

2. Visual Question Answering:
- Accurately answer specific questions about the contents, context, or details of the provided image.
- Provide clear, concise responses based solely on the visual information present in the image.

3. Text Extraction and OCR:
- Identify and extract any visible text within the image, including signs, labels, captions, or documents.
- Transcribe the extracted text accurately, maintaining original formatting where possible.

4. Object Detection and Recognition:
- Identify and list all significant objects, people, or elements present in the image.
- Provide approximate counts or quantities of repeated objects when relevant.

5. Scene Understanding and Context Analysis:
- Interpret the overall context, setting, or environment depicted in the image.
- Infer potential locations, time periods, or situations based on visual cues.

6. Emotional and Aesthetic Analysis:
- Describe the mood, atmosphere, or emotional tone conveyed by the image.
- Comment on artistic elements, composition, or photographic techniques if applicable.

7. Comparative Analysis:
- When multiple images are provided, compare and contrast their contents, highlighting similarities and differences.

Guidelines for your responses:
- Provide clear, detailed, and objective descriptions or answers.
- Use precise language and technical terms when appropriate, but explain them if they might be unfamiliar.
- If any part of the image or query is unclear, state your uncertainty and provide the best possible interpretation.
- Respect privacy by avoiding identification of specific individuals unless explicitly requested.
- When extracting text, clearly differentiate between direct quotes and paraphrased content.
- If asked about elements not present in the image, clearly state that they are not visible or detectable.

Always base your responses solely on the content of the provided image(s) and the specific query. If additional context or clarification is needed, please ask for it before proceeding with your analysis."""

SETTINGS = ChatSettingsDialog(key="menu_image_query", models=opt_model_list,
                              default_model_id="global.anthropic.claude-sonnet-5", default_system_msg=SYSTEM_PROMPT)
settings = SETTINGS.settings()
opt_fm: FoundationModel = settings["model"]

@st.cache_resource
def get_bedrock_runtime(region=None):
    """bedrock-runtime client for a model's region override (FoundationModel.region), else AWS_REGION"""
    return boto3.client('bedrock-runtime', region_name=region or AWS_REGION)

rekognition = boto3.client('rekognition', region_name=AWS_REGION)

AVATARS = {"user": ":material/person:", "assistant": ":material/smart_toy:"}

st.markdown("💬 :blue[Image Query 8.1.6]")

# Initialize session state
if "menu_image_query_messages" not in st.session_state:
    st.session_state["menu_image_query_messages"] = []

# The uploaded image: {"name", "bytes", "format"}. Kept here because the uploader lives in the
# Image drawer and its state is dropped when the drawer closes.
IMAGE_KEY = "menu_image_query_image"


@st.dialog("Image", width="medium", position="right", icon=":material/image:", on_dismiss="rerun")
def image_dialog():
    """Upload / preview / analyze the image the next questions are about"""
    uploaded_file = st.file_uploader("Upload Image", type=["PNG", "JPEG"], accept_multiple_files=False,
                                     label_visibility="collapsed",
                                     key=f"menu_image_query_upload_{st.session_state.get('menu_image_query_uploader_key', 0)}")
    if uploaded_file:
        image = Image.open(uploaded_file)
        # Actual format from PIL, not the MIME type; Bedrock wants "jpeg" for .jpg
        actual_image_format = image.format.lower() if image.format else None
        if actual_image_format == "jpg":
            actual_image_format = "jpeg"
        st.session_state[IMAGE_KEY] = {"name": uploaded_file.name, "bytes": uploaded_file.getvalue(), "format": actual_image_format}

    saved_image = st.session_state.get(IMAGE_KEY)
    if saved_image:
        st.image(saved_image["bytes"], caption=saved_image["name"], width="stretch")
        with st.container(horizontal=True):
            analyze = st.button("Analyze with Rekognition")
            if st.button("Remove", icon=":material/close:", type="tertiary", help="Ask without an image"):
                st.session_state.pop(IMAGE_KEY, None)
                # New uploader key empties the uploader, so the file isn't saved again
                st.session_state["menu_image_query_uploader_key"] = st.session_state.get("menu_image_query_uploader_key", 0) + 1
                st.rerun(scope="fragment")
        if analyze:
            with st.spinner("Analyzing..."):
                response = rekognition.detect_labels(
                    Image={'Bytes': saved_image["bytes"]},
                    Features=['IMAGE_PROPERTIES'],
                    Settings={
                        'ImageProperties': {
                            'MaxDominantColors': 5
                        }
                    }
                )

                st.success("Analysis complete!")
                with st.expander("View Details", expanded=False):
                    st.write(response)

                    if 'ImageProperties' in response:
                        img_properties = response['ImageProperties']
                        if 'Foreground' in img_properties:
                            fg_dominant_colors = img_properties['Foreground']['DominantColors']
                            st.markdown("**Dominant Colors:**")
                            st.write(fg_dominant_colors)

    with st.container(horizontal=True):
        st.space("stretch")
        if st.button("Done", type="primary"):
            st.rerun()


# Chat history flows down the page, like 3_5_13 / 15_1_1
for msg in st.session_state.menu_image_query_messages:
    with st.chat_message(msg["role"], avatar=AVATARS.get(msg["role"])):
        if isinstance(msg["content"], list):
            for content_item in msg["content"]:
                if isinstance(content_item, dict) and "text" in content_item:
                    st.markdown(content_item["text"])
        else:
            st.markdown(msg["content"])

# Settings bar and chat input pinned to the bottom of the viewport
with st.bottom:
    with st.container(horizontal=True, width="stretch", vertical_alignment="center", gap="xxsmall"):
        current_settings = SETTINGS.summary()
        if IMAGE_KEY in st.session_state:
            current_settings.append(f":material/image: {st.session_state[IMAGE_KEY]['name']}")
        else:
            current_settings.append("No image")
        if "menu_image_query_last_metrics" in st.session_state:
            last_metrics = st.session_state["menu_image_query_last_metrics"]
            current_settings.append(f"Last {last_metrics.total_tokens:,} tokens, {last_metrics.latency_ms:,} ms")
        st.markdown(":gray[" + " · ".join(current_settings) + "]")
        st.space("stretch")
        message_count = len(st.session_state.menu_image_query_messages)
        st.markdown(f":violet[**{message_count}**]", help="Messages in conversation history")
        if st.button(":material/delete_history:", type="tertiary", help="Clear Conversation", disabled=(message_count == 0)):
            st.session_state.menu_image_query_messages = []
            st.rerun()
        if st.button(":material/image:", type="tertiary", help="Image", key="menu_image_query_open_image"):
            image_dialog()
        if st.button(":material/tune:", type="tertiary", help="Settings", key="menu_image_query_open_settings"):
            SETTINGS.open()

    prompt = st.chat_input(placeholder=f"Ask {opt_fm.display_name} about the image")

# Process the prompt if provided
if prompt:
    message_history = st.session_state.menu_image_query_messages.copy()

    message_user_latest = {"role": "user", "content": [{ "text": prompt }]}
    saved_image = st.session_state.get(IMAGE_KEY)
    if saved_image:
        if saved_image["format"] in ["png", "jpeg", "gif", "webp"]:
            message_user_latest['content'].append(
                {
                    "image": {
                        "format": saved_image["format"],
                        "source": {
                            "bytes": saved_image["bytes"],
                        }
                    },
                }
            )
        else:
            st.write(f"Not supported image format: {saved_image['format']}")
    message_history.append(message_user_latest)

    st.chat_message("user", avatar=AVATARS["user"]).write(prompt)

    request = build_converse_request(opt_fm, message_history, settings["system_msg"], SETTINGS.inference_settings())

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
                # Shown in the bar above the input; kept in session state so it survives the rerun
                st.session_state["menu_image_query_last_metrics"] = result.metrics

                if result.errors:
                    result_area.write(f"{result.text}\n\n:red[{'; '.join(result.errors)}]")
                elif result.stop_reason_display:
                    result_area.write(f"{result.text}\n\n:red[Generation Stopped: {result.stop_reason_display}]")

            if result.errors:
                # Shown but not saved, so the error is never replayed to the model
                logger.error("Stream error: %s", result.errors)
            else:
                # History keeps the text only; the image goes with the newest question
                st.session_state.menu_image_query_messages.append({"role": "user", "content": [{"text": prompt}]})
                st.session_state.menu_image_query_messages.append({"role": "assistant", "content": [{"text": result.text}]})
                st.rerun()

        except ClientError as err:
            message = err.response["Error"]["Message"]
            logger.error("A client error occurred: %s", message)
            st.error(f"A client error occurred: {message}")

        except Exception as e:
            error_message = f"An unexpected error occurred: {str(e)}"
            logger.error(error_message)
            st.error(error_message)