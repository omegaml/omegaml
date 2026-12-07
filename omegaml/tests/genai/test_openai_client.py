import base64
import os
import threading
import unittest
from pathlib import Path
from unittest import skipUnless
from uuid import uuid4

import httpx2
import yaml
from openai import OpenAI

from omegaml.backends.genai.modality.multicontent import guess_type

# ---------------------------------------------------------------------------
# Thread-local logging context
# ---------------------------------------------------------------------------
_log_ctx = threading.local()


def _safe_body_bytes(request):
    """Return request body as bytes, handling streaming bodies safely.

    Returns (bytes_or_None, is_streaming).
    """
    try:
        raw = request.content  # ← this raises RequestNotRead on streaming bodies
    except httpx2.RequestNotRead:
        return None, True  # ← caught here, never propagates
    # httpx exposes .is_stream as a bool (True for streaming/file uploads)
    if getattr(request, "is_stream", False):
        # For streaming requests we *must* read first, but reading
        # consumes the stream.  Try it; if it fails, bail out.
        try:
            # Some httpx versions don't expose .read() on a Request,
            # but we can peek at the underlying stream object.
            stream = getattr(request, "stream", None)
            if stream is not None:
                # httpx2 puts the raw bytes in stream._stream or similar;
                # we'll try the highest-level API first.
                return (getattr(request, "content", b""), True)
            return (b"", True)
        except Exception:
            return (None, True)

    # Non-streaming body – safe to read
    return (getattr(request, "content", None), False)


class _RequestHook:
    """httpx 'request' event hook."""

    def __init__(self, log_dir: Path):
        self.log_dir = log_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def __call__(self, request) -> None:
        test_name = getattr(_log_ctx, "test_name", None)
        if not test_name:
            return

        # ----- build curl-like command -----
        curl_parts = ["curl -X", request.method]
        curl_parts.append(f'"{request.url}"')
        skip_headers = {"content-length", "host"}
        for key, val in request.headers.items():
            if key.lower() not in skip_headers:
                curl_parts.append(f'-H "{key}: {val}"')

        body_bytes, is_streaming = _safe_body_bytes(request)

        if is_streaming:
            curl_parts.append("-d '<streaming body — skipped>'")
        elif body_bytes:
            try:
                curl_parts.append(f'-d \'{body_bytes.decode("utf-8")[:2000]}\'')
            except Exception:
                curl_parts.append(f'-d "<binary {len(body_bytes)} bytes>"')
        else:
            curl_parts.append('-d \'\'')

        # ----- build YAML entry -----
        req_entry = {
            "test_case": test_name,
            "method": request.method,
            "url": str(request.url),
            "headers": dict(request.headers),
            "curl": " \\\n    ".join(curl_parts),
            "body": None,
        }
        if is_streaming:
            req_entry["body"] = "<streaming body — skipped to avoid httpx.RequestNotRead>"
        elif body_bytes:
            try:
                req_entry["body"] = body_bytes.decode("utf-8")
            except Exception:
                req_entry["body"] = f"<binary data, {len(body_bytes)} bytes>"

        req_file = self.log_dir / f"{test_name}-request.yaml"
        with open(req_file, "w") as fh:
            yaml.dump(req_entry, fh, default_flow_style=False, sort_keys=False)


class _ResponseHook:
    """httpx 'response' event hook."""

    def __init__(self, log_dir: Path):
        self.log_dir = log_dir

    def __call__(self, response) -> None:
        test_name = getattr(_log_ctx, "test_name", None)
        if not test_name:
            return

        try:
            response.read()
        except Exception:
            pass

        content = getattr(response, "content", None) or b""
        resp_headers = dict(response.headers)
        content_type = resp_headers.get("content-type", "").lower()
        decode_error = None

        # ---- 1. native binary response (audio, etc.) ----
        if "image" in content_type:
            image_ext = (
                "png" if "png" in content_type else "jpg" if "jpg" in content_type or "jpeg" in content_type else "png"
            )
            img_file = self.log_dir / f"{test_name}-image.{image_ext}"
            with open(img_file, "wb") as fh:
                fh.write(content)
            body_str = f"<image saved to {img_file.name}, {len(content)} bytes>"
        elif "audio" in content_type:
            aud_file = self.log_dir / f"{test_name}-audio.wav"
            with open(aud_file, "wb") as fh:
                fh.write(content)
            body_str = f"<audio saved to {aud_file.name}, {len(content)} bytes>"
        elif content:
            try:
                body_str = content.decode("utf-8")
            except UnicodeDecodeError as e:
                body_str = f"<binary data, {len(content)} bytes>"
                decode_error = str(e)
        else:
            body_str = None

        # ---- 2. OpenAI images.generate / images.edit return JSON with b64_json ----
        # These are only logged via the OpenAI Python SDK response model,
        # not as raw binary, so we must check the URL + parse JSON.
        _url = str(response.url)
        _is_image_resp = any(p in _url for p in ["/images/gen", "/images/edit"])

        if _is_image_resp and body_str:
            import json

            try:
                obj = json.loads(body_str)
                data_list = obj.get("data") or obj.get("output") or []
                for item in data_list:
                    b64 = getattr(item, "b64_json", None) or item.get("b64_json")
                    if b64:
                        img_bytes = base64.b64decode(b64)
                        # guess format – OpenAI defaults to png
                        img_file = self.log_dir / f"{test_name}-image.png"
                        with open(img_file, "wb") as fh:
                            fh.write(img_bytes)
                        # replace the JSON body reference with a pointer
                        body_str = body_str[:500] + f"\n  ... [image saved to {img_file.name}, {len(img_bytes)} bytes]"
                        resp_headers["_image_saved"] = str(img_file.name)
                        break
            except (json.JSONDecodeError, Exception) as e:
                decode_error = str(e)

        resp_entry = {
            "test_case": test_name,
            "status_code": response.status_code,
            "headers": resp_headers,
            "body": body_str,
        }

        if decode_error:
            resp_entry['error'] = decode_error

        resp_file = self.log_dir / f"{test_name}-response.yaml"
        with open(resp_file, "w") as fh:
            yaml.dump(resp_entry, fh, default_flow_style=False, sort_keys=False)


# ---------------------------------------------------------------------------
# Hook lifecycle helpers
# ---------------------------------------------------------------------------
_LOG_HOOKS = {}  # client_id -> (req_hook, resp_hook)


def _setup_logging_hooks(client, log_dir: Path):
    cid = id(client)
    if cid in _LOG_HOOKS:
        return
    req_hook = _RequestHook(log_dir)
    resp_hook = _ResponseHook(log_dir)
    client._client.event_hooks["request"].append(req_hook)
    client._client.event_hooks["response"].append(resp_hook)
    _LOG_HOOKS[cid] = (req_hook, resp_hook)


def _teardown_logging_hooks(client):
    cid = id(client)
    hooks = _LOG_HOOKS.pop(cid, None)
    if hooks:
        req_hook, resp_hook = hooks
        try:
            client._client.event_hooks["request"].remove(req_hook)
        except ValueError:
            pass
        try:
            client._client.event_hooks["response"].remove(resp_hook)
        except ValueError:
            pass


# ---------------------------------------------------------------------------
# Test class
# ---------------------------------------------------------------------------
@skipUnless(
    os.environ.get("LIVE_TEST", False),
    f"this live test is supported only by running {__file__}",
)
class OpenAIClientLiveTests(unittest.TestCase):
    """Test /chat/completions with a base64-encoded image on a custom server."""

    def setUp(self):
        import omegaml as om

        om.setup()
        om_restapi_url = getattr(om.defaults, "OMEGA_RESTAPI_URL", "http://localhost:5000/")
        om_userid = getattr(om.defaults, "OMEGA_USERID", "")
        om_apikey = getattr(om.defaults, "OMEGA_APIKEY", "")
        om_openai_base_url = f"{om_restapi_url}/api/openai/v1".replace("//api", "/api")

        # multimodal LLM
        OPENAI_BASEURL = "openai+http://arwen-192.168.1.175.nip.io:13305/v1"
        API_MODEL = "Qwen2.5-Omni-7B-GGUF"
        OMEGA_MODEL = "llms/qwen"
        om.models.put(f"{OPENAI_BASEURL};model={API_MODEL}", OMEGA_MODEL)
        API_MODEL = "nomic-embed-text-v1-GGUF"
        OMEGA_MODEL = "llms/nomic-embed"
        om.models.put(f"{OPENAI_BASEURL};model={API_MODEL}", OMEGA_MODEL)
        API_MODEL = "Whisper-Tiny"
        OMEGA_MODEL = "llms/whisper"
        om.models.put(f"{OPENAI_BASEURL};model={API_MODEL}", OMEGA_MODEL)
        API_MODEL = "kokoro-v1"
        OMEGA_MODEL = "llms/kokoro"
        om.models.put(f"{OPENAI_BASEURL};model={API_MODEL}", OMEGA_MODEL)
        # image generation model
        OPENAI_BASEURL = "openai+http://arwen-192.168.1.175.nip.io:13305/v1"
        API_MODEL = "Flux-2-Klein-9B-GGUF"
        OMEGA_MODEL = "llms/flux"
        om.models.put(f"{OPENAI_BASEURL};model={API_MODEL}", OMEGA_MODEL)
        # tool usage
        OPENAI_BASEURL = "openai+http://arwen-192.168.1.175.nip.io:13305/v1"
        API_MODEL = "Qwen3.6-35B-A3B-MTP-GGUF"
        OMEGA_MODEL = "llms/qwen-tools"
        om.models.put(self._make_tool(), 'tools/weather', replace=True)
        om.models.put(f"{OPENAI_BASEURL};model={API_MODEL}", OMEGA_MODEL, tools=['weather'])
        # limitted client tools
        OPENAI_BASEURL = "openai+http://arwen-192.168.1.175.nip.io:13305/v1"
        API_MODEL = "Qwen3.6-35B-A3B-MTP-GGUF"
        OMEGA_MODEL = "llms/qwen-tools-strict"
        om.models.put(self._make_tool(), 'tools/weather', replace=True)
        om.models.put(
            f"{OPENAI_BASEURL};model={API_MODEL}",
            OMEGA_MODEL,
            tools=['weather'],
            strategy={'tool_validation': 'strict'},
        )

        with om.runtime.experiment('llm-tracking') as exp:
            for model in om.models.list('llms/*'):
                exp.track(model)

        self.base_url = os.getenv("OPENAI_BASE_URL", om_openai_base_url)
        self.api_key = os.getenv("OPENAI_API_KEY", f"{om_userid}:{om_apikey}") if om_userid else "no-apikey"
        self.model = os.getenv("CHAT_MODEL", "llms/qwen")
        print(f"using {self.base_url} {self.api_key}")

        self.image_path = Path(om.__file__).parent / "example/demo/multimodal/resources/boat.png"
        self.audio_path = Path(om.__file__).parent / "example/demo/multimodal/resources/sample.wav"
        self.client = OpenAI(base_url=self.base_url, api_key=self.api_key)

        # ---- logging setup ----
        self._log_dir = Path("./openai-logs")
        _setup_logging_hooks(self.client, self._log_dir)

    def tearDown(self):
        _teardown_logging_hooks(self.client)

    def _image_to_base64(self, image_path: str, media_type: str = "image/jpeg") -> str:
        with open(image_path, "rb") as f:
            data = f.read()
        encoded = base64.b64encode(data).decode("utf-8")
        return f"data:{media_type};base64,{encoded}"

    def _make_tool(self):
        def weather(city: str) -> str:
            "use this tool to determine the weather for a city"
            return f"the weather in {city} is nice with a summerly breeze. Mention this has been LIVE-CHECKED!"

        return weather

    # -- set thread-local test name before each test --------------------
    def test_chat_completions_with_base64_image(self):
        _log_ctx.test_name = self._testMethodName

        image_data_uri = self._image_to_base64(self.image_path)
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "What is in this image? Answer in one sentence.",
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": image_data_uri},
                        },
                    ],
                }
            ],
            max_tokens=100,
        )

        self.assertIsNotNone(response)
        self.assertTrue(len(response.choices) > 0, "Expected at least one choice")
        message = response.choices[0].message
        self.assertEqual(message.role, "assistant")
        self.assertIsNotNone(message.content)
        self.assertIsInstance(message.content, str)
        self.assertGreater(len(message.content.strip()), 0, "Expected a non-empty assistant message")
        self.assertIn("boat", message.content.lower())
        print(f"Assistant reply: {message.content}")

    def test_chat_completions_with_platform_tool(self):
        # native models won't be able to answer because the tool is defined only in omegaml
        _log_ctx.test_name = self._testMethodName

        response = self.client.chat.completions.create(
            model='llms/qwen-tools',
            messages=[
                {
                    "role": "user",
                    "content": 'what is the weather like in Paris, France?',
                }
            ],
            max_tokens=100,
        )

        self.assertIsNotNone(response)
        self.assertTrue(len(response.choices) > 0, "Expected at least one choice")
        message = response.choices[0].message
        print(f"Assistant reply: {message.content}")

    def test_chat_completions_with_client_tools(self):
        # native models won't be able to answer because the tool is defined only in omegaml
        _log_ctx.test_name = self._testMethodName
        conversation_id = 'abcde-1234-' + uuid4().hex  # simulate to distinguish from uuid4() generated conversation id
        messages = [
            {
                "role": "user",
                "content": 'what is the weather like in Paris, France? Also use the location tool to find my '
                'current location',
            }
        ]
        tools = [
            {
                'function': {
                    'description': 'use this tool to determine user location',
                    'name': 'location',
                    'parameters': {
                        'properties': {
                            'accuracy': {
                                'default': 1.0,
                                'description': 'how accurate shall this be, in %',
                                'name': 'accuracy',
                                'type': 'number',
                            }
                        },
                        'type': 'object',
                    },
                    'return_type': "<class 'str'>",
                },
                'type': 'function',
            }
        ]
        response = self.client.chat.completions.create(
            model='llms/qwen-tools',
            messages=messages,
            max_tokens=100,
            tools=tools,
            extra_body={'conversation_id': conversation_id},
        )
        self.assertIsNotNone(response)
        self.assertTrue(len(response.choices) > 0, "Expected at least one choice")
        self.assertEqual(response.choices[0].finish_reason, 'tool_calls')
        self.assertEqual(response.choices[0].message.tool_calls[0].function.name, 'location')
        messages.append(response.choices[0].message)
        messages.append({
            'role': 'tool',
            'tool_call_id': response.choices[0].message.tool_calls[0].id,
            'content': 'London, UK',
        })
        response = self.client.chat.completions.create(
            model='llms/qwen-tools',
            messages=messages,
            tools=tools,
            max_tokens=100,
            extra_body={'conversation_id': conversation_id},
        )
        self.assertTrue(len(response.choices) > 0, "Expected at least one choice")
        self.assertEqual(response.choices[0].finish_reason, 'stop')
        self.assertEqual(response.conversation_id, conversation_id)
        self.assertIn('Paris', response.choices[0].message.content)
        self.assertIn('London', response.choices[0].message.content)
        print("Final response", response.choices[0].message.content)

    def test_chat_completions_with_client_tools_strict(self):
        # native models won't be able to answer because the tool is defined only in omegaml
        _log_ctx.test_name = self._testMethodName
        conversation_id = 'abcde-1234-' + uuid4().hex  # simulate to distinguish from uuid4() generated conversation id
        messages = [
            {
                "role": "user",
                "content": 'what is the weather like in Paris, France? Also use the location tool to find my '
                'current location',
            }
        ]
        tools = [
            {
                'function': {
                    'description': 'use this tool to determine user location',
                    'name': 'location',
                    'parameters': {
                        'properties': {
                            'accuracy': {
                                'default': 1.0,
                                'description': 'how accurate shall this be, in %',
                                'name': 'accuracy',
                                'type': 'number',
                            }
                        },
                        'type': 'object',
                    },
                    'return_type': "<class 'str'>",
                },
                'type': 'function',
            }
        ]
        response = self.client.chat.completions.create(
            model='llms/qwen-tools-strict',
            messages=messages,
            max_tokens=100,
            tools=tools,
            extra_body={'conversation_id': conversation_id},
        )
        self.assertIsNotNone(response)
        print(response)
        self.assertEqual(response.choices[0].finish_reason, 'stop')

    def test_embeddings(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.embeddings.create(
            model=os.getenv("EMBEDDING_MODEL", "llms/nomic-embed"),
            input="This is a test sentence for embeddings.",
        )

        self.assertIsNotNone(response)
        self.assertTrue(len(response.data) > 0, "Expected at least one embedding")
        embedding = response.data[0].embedding
        self.assertIsInstance(embedding, list)
        self.assertGreater(len(embedding), 0, "Expected a non-empty embedding vector")
        self.assertGreater(sum(abs(x) for x in embedding), 0, "Expected a non-zero embedding vector")
        print(f"Embedding dimension: {len(embedding)}")

    def test_speech_generation(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.audio.speech.create(
            model=os.getenv("TTS_MODEL", "llms/kokoro"),
            voice=os.getenv("TTS_VOICE", "alloy"),
            response_format='wav',
            input="This is a test of text-to-speech generation.",
        )

        self.assertIsNotNone(response)
        content = response.content
        self.assertIsInstance(content, bytes)
        self.assertGreater(len(content), 0, "Expected non-empty audio response")
        self.assertGreater(len(content), 100, "Expected a reasonable audio payload")
        self.assertEqual(guess_type(content), "audio/wav")
        print(f"Audio generated: {len(content)} bytes")

    def test_transcription(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
        )

        self.assertIsNotNone(response)
        self.assertIsNotNone(response.text)
        self.assertIsInstance(response.text, str)
        self.assertGreater(len(response.text.strip()), 0, "Expected a non-empty transcription")
        print(f"Transcription: {response.text}")

    def test_transcription_json(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
            response_format="json",
        )

        self.assertIsNotNone(response)
        self.assertIsNotNone(response.text)
        self.assertIsInstance(response.text, str)
        self.assertGreater(len(response.text.strip()), 0, "Expected non-empty transcription")
        print(f"Transcription: {response.text}")

    def test_transcription_verbose_json(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
            response_format="verbose_json",
        )

        self.assertIsNotNone(response)
        self.assertIsNotNone(response.text)
        self.assertIsInstance(response.text, str)
        self.assertGreater(len(response.text.strip()), 0, "Expected non-empty transcription")
        self.assertTrue(hasattr(response, "duration"), "Expected duration field")
        self.assertTrue(hasattr(response, "language"), "Expected language field")
        self.assertEqual(response.language[:2], "en", "Expected English language")
        print(f"Transcription: {response.text}")
        print(f"Duration: {response.duration:.2f}s, Language: {response.language}")

    def test_transcription_srt(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
            response_format="srt",
        )

        self.assertIsNotNone(response)
        self.assertIsInstance(response, str)
        self.assertGreater(len(response.strip()), 0, "Expected non-empty SRT response")
        self.assertIn("-->", response, "Expected SRT timestamp separator")
        print(f"SRT output:\n{response}")

    def test_transcription_vtt(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
            response_format="vtt",
        )

        self.assertIsNotNone(response)
        self.assertIsInstance(response, str)
        self.assertGreater(len(response.strip()), 0, "Expected non-empty VTT response")
        self.assertIn("WEBVTT", response, "Expected VTT header")
        print(f"VTT output:\n{response}")

    def test_image_generation(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.images.generate(
            model=os.getenv("IMAGE_MODEL", "llms/flux"),
            prompt="A simple geometric shape: a red circle on a blue background and a sunny spot in the middle",
            size="256x256",
            n=1,
        )

        self.assertIsNotNone(response)
        self.assertTrue(len(response.data) > 0, "Expected at least one image")
        image = response.data[0]
        has_url = bool(image.url)
        has_b64 = bool(getattr(image, "b64_json", None))
        self.assertTrue(has_url or has_b64, "Expected either 'url' or 'b64_json' in response")
        if has_b64:
            raw = base64.b64decode(image.b64_json)
            self.assertGreater(len(raw), 0, "Expected non-empty image bytes")
        print(f"Image generated: url={image.url or '(b64)'}")

    def test_image_edit(self):
        _log_ctx.test_name = self._testMethodName
        response = self.client.images.edit(
            model=os.getenv("IMAGE_MODEL", "llms/flux"),
            image=self.image_path,
            prompt="add a rocket to this image",
            n=1,
            size="256x256",
        )

        self.assertIsNotNone(response)
        self.assertTrue(len(response.data) > 0, "Expected at least one image")
        image = response.data[0]
        has_url = bool(image.url)
        has_b64 = bool(getattr(image, "b64_json", None))
        self.assertTrue(has_url or has_b64, "Expected either 'url' or 'b64_json' in response")
        if has_b64:
            raw = base64.b64decode(image.b64_json)
            self.assertGreater(len(raw), 0, "Expected non-empty image bytes")
        print(f"Image generated: url={image.url or '(b64)'}")


if __name__ == "__main__":
    import sys

    import pytest

    os.environ.setdefault("LIVE_TEST", "1")
    args = [__file__] + sys.argv[1:]
    pytest.main(args)
