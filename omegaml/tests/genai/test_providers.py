import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from omegaml.backends.genai.providers import MultimodalProvider, OpenAIProvider


class TestMultimodalProvider(unittest.TestCase):
    def setUp(self):
        self.p = MultimodalProvider(api_key="k", base_url="https://localhost/v1")

    @patch("requests.post")
    def test_speech(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.content = b"a"
        mock_resp.raise_for_status = MagicMock()
        mock_post.return_value = mock_resp
        self.p.speech("Hi")
        mock_post.assert_called_once()

    @patch("requests.post")
    def test_transcribe(self, mock_post):
        tmp = Path("/tmp/_test_audio.wav")
        tmp.write_bytes(b"x")
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"text": "t"}
        mock_resp.raise_for_status = MagicMock()
        mock_post.return_value = mock_resp
        self.p.transcribe(tmp)
        mock_post.assert_called_once()

    @patch("requests.post")
    def test_generate_image(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"b64_json": "b"}]}
        mock_resp.raise_for_status = MagicMock()
        mock_post.return_value = mock_resp
        self.p.generate_image("prompt")
        mock_post.assert_called_once()

    @patch("requests.post")
    def test_completions(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"choices": []}
        mock_resp.raise_for_status = MagicMock()
        mock_post.return_value = mock_resp
        self.p.completions([{"role": "user", "content": "Hi"}])
        mock_post.assert_called_once()

    @patch("requests.post")
    def test_edit_image(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"b64_json": "edited"}]}
        mock_resp.raise_for_status = MagicMock()
        mock_post.return_value = mock_resp
        self.p.edit_image(image=b"img", mask=b"mask", prompt="change to blue")
        mock_post.assert_called_once()


class TestOpenAIProvider(unittest.TestCase):
    def setUp(self):
        self.p = OpenAIProvider(api_key="k", base_url="https://localhost/v1", model="x")

    @patch.object(OpenAIProvider, "__init__", lambda s, *a, **k: None)
    def test_embed(self):
        mock_resp = MagicMock()
        mock_resp.to_dict.return_value = {"embeddings": []}
        self.p.client = MagicMock()
        self.p.client.embeddings.create.return_value = mock_resp
        self.p.embed("doc")
        self.p.client.embeddings.create.assert_called_once()

    @patch.object(OpenAIProvider, "__init__", lambda s, *a, **k: None)
    def test_complete_non_stream(self):
        mock_resp = MagicMock()
        mock_resp.to_dict.return_value = {"choices": []}
        self.p.client = MagicMock()
        self.p.client.chat.completions.create.return_value = mock_resp
        self.p.complete([{"role": "user", "content": "Hi"}])
        self.p.client.chat.completions.create.assert_called_once()

    @patch.object(OpenAIProvider, "__init__", lambda s, *a, **k: None)
    def test_complete_stream(self):
        mock_resp = MagicMock()
        mock_resp.__iter__ = lambda self: iter([])
        self.p.client = MagicMock()
        self.p.client.chat.completions.create.return_value = mock_resp
        self.p.complete([{"role": "user", "content": "Hi"}], stream=True)
        self.p.client.chat.completions.create.assert_called_once()
