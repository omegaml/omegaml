import base64
import os
import unittest
from pathlib import Path
from unittest import skipUnless

from openai import OpenAI

from omegaml.backends.genai.modality.multicontent import guess_type


@skipUnless(os.environ.get('LIVE_TEST', False), f"this live test is supported only by running {__file__}")
class OpenAIClientLiveTests(unittest.TestCase):
    """Test /chat/completions with a base64-encoded image on a custom server."""

    def setUp(self):
        import omegaml as om

        om.setup()
        om_restapi_url = getattr(om.defaults, 'OMEGA_RESTAPI_URL', 'http://localhost:5000/')
        om_userid = getattr(om.defaults, 'OMEGA_USERID', '')
        om_apikey = getattr(om.defaults, 'OMEGA_APIKEY', '')
        om_openai_base_url = f"{om_restapi_url}/api/openai/v1".replace('//api', '/api')
        # multimodal LLM
        OPENAI_BASEURL = 'openai+http://arwen-192.168.1.175.nip.io:13305/v1'
        API_MODEL = 'Qwen2.5-Omni-7B-GGUF'
        OMEGA_MODEL = 'llms/qwen'
        om.models.put(f'{OPENAI_BASEURL};model={API_MODEL}', OMEGA_MODEL)
        API_MODEL = 'nomic-embed-text-v1-GGUF'
        OMEGA_MODEL = 'llms/nomic-embed'
        om.models.put(f'{OPENAI_BASEURL};model={API_MODEL}', OMEGA_MODEL)
        API_MODEL = 'Whisper-Tiny'
        OMEGA_MODEL = 'llms/whisper'
        om.models.put(f'{OPENAI_BASEURL};model={API_MODEL}', OMEGA_MODEL)
        API_MODEL = 'kokoro-v1'
        OMEGA_MODEL = 'llms/kokoro'
        om.models.put(f'{OPENAI_BASEURL};model={API_MODEL}', OMEGA_MODEL)
        # image generation model
        OPENAI_BASEURL = 'openai+http://arwen-192.168.1.175.nip.io:13305/v1'
        API_MODEL = 'Flux-2-Klein-9B-GGUF'
        OMEGA_MODEL = 'llms/flux'
        om.models.put(f'{OPENAI_BASEURL};model={API_MODEL}', OMEGA_MODEL)
        self.base_url = os.getenv("OPENAI_BASE_URL", om_openai_base_url)
        self.api_key = os.getenv("OPENAI_API_KEY", f"{om_userid}:{om_apikey}") if om_userid else 'no-apikey'
        self.model = os.getenv("CHAT_MODEL", "llms/qwen")
        print(f"using {self.base_url} {self.api_key}")
        # Path to the test image file — override via env var if needed
        self.image_path = Path(om.__file__).parent / 'example/demo/multimodal/resources/boat.png'
        self.audio_path = Path(om.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        self.client = OpenAI(base_url=self.base_url, api_key=self.api_key)

    def _image_to_base64(self, image_path: str, media_type: str = "image/jpeg") -> str:
        """Read an image file and return its base64-encoded data URI string."""
        with open(image_path, "rb") as f:
            data = f.read()
        encoded = base64.b64encode(data).decode("utf-8")
        return f"data:{media_type};base64,{encoded}"

    def test_chat_completions_with_base64_image(self):
        """Send a base64-encoded image and verify we get a valid assistant response."""
        image_data_uri = self._image_to_base64(self.image_path)

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What is in this image? Answer in one sentence."},
                        {
                            "type": "image_url",
                            "image_url": {"url": image_data_uri},
                        },
                    ],
                }
            ],
            max_tokens=100,
        )

        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertTrue(len(response.choices) > 0, "Expected at least one choice")
        message = response.choices[0].message
        self.assertEqual(message.role, "assistant")
        self.assertIsNotNone(message.content)
        self.assertIsInstance(message.content, str)
        self.assertGreater(len(message.content.strip()), 0, "Expected a non-empty assistant message")
        self.assertIn('boat', message.content.lower())
        print(f"Assistant reply: {message.content}")

    def test_embeddings(self):
        """Send a text embedding request and verify the response structure."""
        response = self.client.embeddings.create(
            model=os.getenv("EMBEDDING_MODEL", 'llms/nomic-embed'),
            input="This is a test sentence for embeddings.",
        )
        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertTrue(len(response.data) > 0, "Expected at least one embedding")
        embedding = response.data[0].embedding
        self.assertIsInstance(embedding, list)
        self.assertGreater(len(embedding), 0, "Expected a non-empty embedding vector")
        self.assertGreater(
            sum(abs(x) for x in embedding),
            0,
            "Expected a non-zero embedding vector",
        )
        print(f"Embedding dimension: {len(embedding)}")

    def test_speech_generation(self):
        """Generate audio from text and verify we get a valid response."""
        response = self.client.audio.speech.create(
            model=os.getenv("TTS_MODEL", "llms/kokoro"),
            voice=os.getenv("TTS_VOICE", "alloy"),
            input="This is a test of text-to-speech generation.",
        )

        # --- assertions ---
        self.assertIsNotNone(response)
        content = response.content
        self.assertIsInstance(content, bytes)
        self.assertGreater(len(content), 0, "Expected non-empty audio response")
        self.assertGreater(len(content), 100, "Expected a reasonable audio payload (not just metadata)")
        self.assertEqual(guess_type(content), 'audio/wav')
        print(f"Audio generated: {len(content)} bytes")

    def test_transcription(self):
        """Transcribe an audio file and verify we get a valid text response."""
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
        )
        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertIsNotNone(response.text)
        self.assertIsInstance(response.text, str)
        self.assertGreater(len(response.text.strip()), 0, "Expected a non-empty transcription")
        print(f"Transcription: {response.text}")

    def test_transcription_json(self):
        """Transcribe with verbose JSON format and verify timestamps and structure."""
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
            response_format="verbose_json",
        )

        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertIsNotNone(response.text)
        self.assertIsInstance(response.text, str)
        self.assertGreater(len(response.text.strip()), 0, "Expected non-empty transcription")

        # Verify verbose JSON structure
        self.assertTrue(hasattr(response, "duration"), "Expected duration field")
        self.assertTrue(hasattr(response, "language"), "Expected language field")
        self.assertEqual(response.language[:2], "en", "Expected English language")
        print(f"Transcription: {response.text}")
        print(f"Duration: {response.duration:.2f}s, Language: {response.language}")

    def test_transcription_srt(self):
        """Transcribe to SRT subtitle format and verify structure."""
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
            response_format="srt",
        )

        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertIsInstance(response, str)
        self.assertGreater(len(response.strip()), 0, "Expected non-empty SRT response")
        self.assertIn("-->", response, "Expected SRT timestamp separator")
        print(f"SRT output:\n{response}")

    def test_transcription_vtt(self):
        """Transcribe to WebVTT format and verify structure."""
        response = self.client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "llms/whisper"),
            file=self.audio_path,
            response_format="vtt",
        )

        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertIsInstance(response, str)
        self.assertGreater(len(response.strip()), 0, "Expected non-empty VTT response")
        self.assertIn("WEBVTT", response, "Expected VTT header")
        print(f"VTT output:\n{response}")

    def test_image_generation(self):
        """Generate an image and verify we get a valid response."""
        response = self.client.images.generate(
            model=os.getenv("IMAGE_MODEL", "llms/flux"),
            prompt="A simple geometric shape: a red circle on a blue background",
            size="256x256",
            n=1,
        )
        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertTrue(len(response.data) > 0, "Expected at least one image")
        image = response.data[0]
        # Some servers may return b64_json instead of url
        has_url = bool(image.url)
        has_b64 = bool(getattr(image, "b64_json", None))
        self.assertTrue(
            has_url or has_b64,
            "Expected either 'url' or 'b64_json' in response",
        )
        if has_b64:
            import base64

            raw = base64.b64decode(image.b64_json)
            self.assertGreater(len(raw), 0, "Expected non-empty image bytes")
        print(f"Image generated: url={image.url or '(b64)'}")

    def test_image_edit(self):
        """Edit an image and verify we get a valid response."""
        response = self.client.images.edit(
            model=os.getenv("IMAGE_MODEL", "llms/flux"),
            image=self.image_path,
            prompt='edit this image',
            n=1,
            size="256x256",
        )
        # --- assertions ---
        self.assertIsNotNone(response)
        self.assertTrue(len(response.data) > 0, "Expected at least one image")
        image = response.data[0]
        # Some servers may return b64_json instead of url
        has_url = bool(image.url)
        has_b64 = bool(getattr(image, "b64_json", None))
        self.assertTrue(
            has_url or has_b64,
            "Expected either 'url' or 'b64_json' in response",
        )
        if has_b64:
            import base64

            raw = base64.b64decode(image.b64_json)
            self.assertGreater(len(raw), 0, "Expected non-empty image bytes")
        print(f"Image generated: url={image.url or '(b64)'}")


if __name__ == "__main__":
    import sys

    import pytest

    os.environ.setdefault('LIVE_TEST', '1')
    args = [__file__] + sys.argv[1:]  # pass through any additional args
    pytest.main(args)
