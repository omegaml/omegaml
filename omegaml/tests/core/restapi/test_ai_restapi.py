import json
import unittest
from base64 import b64encode
from io import BytesIO
from pathlib import Path
from unittest import mock

import omegaml
from omegaml import Omega
from omegaml.backends.genai import GenAIBaseBackend, GenAIModelHandler
from omegaml.backends.genai.models.conversation import ConversationModelBackend
from omegaml.client.auth import OmegaRestApiAuth
from omegaml.client.util import subdict
from omegaml.server import restapi
from omegaml.tests.core.restapi.util import RequestsLikeTestClient
from omegaml.tests.util import OmegaTestMixin


class GenAITestCase(OmegaTestMixin, unittest.TestCase):
    def setUp(self):
        app = restapi.create_app()
        self.client = RequestsLikeTestClient(app, is_json=True)
        self.om = Omega()
        self.auth = OmegaRestApiAuth('user', 'pass')
        self.clean()
        self.om.models.register_backend(GenAIBaseBackend.KIND, GenAIBaseBackend)
        self.om.models.register_backend(ConversationModelBackend.KIND, ConversationModelBackend)

    @property
    def _headers(self):
        return {}

    def test_openai_models(self):
        """Test the /v1/model/models API endpoint."""
        om = self.om
        self.om.models.put('openai+http://localhost/v1;model=foo', 'llms/foomodel')
        resp = self.client.get(
            '/api/openai/v1/models',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            subdict(resp.json.get('data')[0], ['id', 'object', 'owned_by']),
            {'id': 'llms/foomodel', 'object': 'model', 'owned_by': 'omegaml'},
        )
        # add more models
        self.om.models.put('openai+http://localhost/v1;model=foo', 'assistants/foomodel')
        self.om.models.put('openai+http://localhost/v1;model=foo', 'prompts/foomodel')
        resp = self.client.get(
            '/api/openai/v1/models',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            {d['id'] for d in resp.json.get('data')},
            {'assistants/foomodel', 'prompts/foomodel', 'llms/foomodel'},
        )
        # specify some subset via .system/dashboard metadata
        meta = om.models.put({}, '.system/dashboard')
        meta.attributes['api/models'] = {'includes': ['prompts/*']}
        meta.save()
        resp = self.client.get(
            '/api/openai/v1/models',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            {d['id'] for d in resp.json.get('data')},
            {'prompts/foomodel'},
        )
        # specify exclude list via .system/dashboard metadata
        meta = om.models.put({}, '.system/dashboard')
        meta.attributes['api/models'] = {'excludes': ['llms/*']}
        meta.save()
        resp = self.client.get(
            '/api/openai/v1/models',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            {d['id'] for d in resp.json.get('data')},
            {'prompts/foomodel', 'assistants/foomodel'},
        )

    def test_model_completion(self):
        """Test the /v1/model/complete API endpoint."""
        self._setup_chat_model()
        # get a single response
        resp = self.client.put(
            '/api/v1/model/mymodel/complete',
            json={
                "prompt": "hello",
            },
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        self.assertEqual(
            resp.json,
            {
                'model': 'mymodel',
                'result': {
                    'model': 'mymodel',
                    'content': 'hello',
                },
                'resource_uri': 'mymodel',
            },
        )
        # stream
        resp = self.client.put(
            '/api/v1/model/mymodel/complete',
            json={
                "prompt": "hello",
                "stream": True,
            },
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'text/event-stream')
        # we get SSE-formated responses
        # -- data: { ... } # every streamed response is a json object
        # -- https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events
        data = [json.loads(d.split(b'data: ')[-1]) if d.startswith(b'data:') else d for d in resp.iter_encoded()]
        self.assertEqual(len(data), len('hello'))
        # FIXME the 'result' should really be 'content' (for consistency with OpenAI?)
        self.assertEqual(
            data[-1],
            {
                'model': 'mymodel',
                'result': {'content': 'hello', 'delta': 'o', 'model': 'mymodel'},
                'resource_uri': 'mymodel',
            },
        )

    def test_model_embedding(self):
        """Test the /v1/model/embed API endpoint."""
        om = self.om

        self._create_embedding_model()
        # get a single response
        resp = self.client.put(
            '/api/v1/model/myembedding/embed',
            json={"documents": ["hello", "world"]},
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        self.assertEqual(
            resp.json,
            {
                'model': 'myembedding',
                'result': {'model': 'myembedding', 'embeddings': [[1.0] * 10] * 2},
                'resource_uri': 'myembedding',
            },
        )

    def test_openai_embeddings(self):
        self._create_embedding_model()
        # get a single response
        resp = self.client.post(
            '/api/openai/v1/embeddings',
            json={"model": 'myembedding', "documents": ["hello", "world"]},
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        self.assertEqual(
            resp.json,
            {
                'model': 'myembedding',
                'embeddings': [[1.0] * 10] * 2,
                'resource_uri': 'myembedding',
            },
        )

    def test_openai_chat_completions(self):
        self._setup_chat_model()
        # openai api
        # -- non-streaming
        resp = self.client.post(
            '/api/openai/v1/chat/completions',
            json={
                "model": "mymodel",
                "messages": [
                    {
                        "role": "user",
                        "content": "hello",
                    }
                ],
            },
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        self.assertEqual(
            resp.json,
            {
                'model': 'mymodel',
                'content': 'hello',
                'resource_uri': 'mymodel',
            },
        )
        # -- streaming
        resp = self.client.post(
            '/api/openai/v1/chat/completions',
            json={
                "model": "mymodel",
                "messages": [
                    {
                        "role": "user",
                        "content": "hello",
                    }
                ],
                "stream": True,
            },
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'text/event-stream')
        data = [json.loads(d.split(b'data: ')[-1]) if d.startswith(b'data:') else d for d in resp.iter_encoded()]
        self.assertEqual(len(data[-1]['content']), len('hello'))
        self.assertEqual(
            subdict(data[-1], ['content', 'delta']),
            {
                'content': 'hello',
                'delta': 'o',
            },
        )

    def test_openai_chat_completions_toolcall(self):
        self._setup_chat_model()
        # openai api
        # -- non-streaming
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "web_search",
                    "description": "Search the web for up-to-date information",
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": ["query"],
                    },
                },
            }
        ]
        resp = self.client.post(
            '/api/openai/v1/chat/completions',
            json={
                "model": "mymodel",
                "messages": [
                    {
                        "role": "user",
                        "content": "hello",
                    }
                ],
                "tools": tools,
                "tool_choice": "auto",
            },
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        self.assertEqual(
            resp.json,
            {
                'model': 'mymodel',
                'content': 'hello',
                'tool_call': [{'name': 'web_search'}],
                'resource_uri': 'mymodel',
            },
        )
        # -- streaming
        resp = self.client.post(
            '/api/openai/v1/chat/completions',
            json={
                "model": "mymodel",
                "messages": [
                    {
                        "role": "user",
                        "content": "hello",
                    }
                ],
                "stream": True,
            },
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'text/event-stream')
        data = [json.loads(d.split(b'data: ')[-1]) if d.startswith(b'data:') else d for d in resp.iter_encoded()]
        self.assertEqual(len(data[-1]['content']), len('hello'))
        self.assertEqual(
            subdict(data[-1], ['content', 'delta']),
            {
                'content': 'hello',
                'delta': 'o',
            },
        )

    def test_openai_audio_transcribe(self):
        self._setup_voice_model()
        wav_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        self.client.is_json = False
        # TODO: use an actual model to test end to end (whisper-1 does not exist)
        resp = self.client.post(
            '/api/openai/v1/audio/transcriptions',
            data={
                'file': (wav_file_path, 'test.wav'),
                'model': 'voicemodel',
            },
            content_type='multipart/form-data',
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        self.assertEqual(
            resp.json,
            {
                'model': 'voicemodel',
                'text': 'hello world',
                'resource_uri': 'voicemodel',
            },
        )

    def test_openai_audio_transcribe_invalid_file(self):
        self._setup_voice_model()
        file = BytesIO(b'invalid file')
        # TODO: use an actual model to test end to end (whisper-1 does not exist)
        resp = self.client.post(
            '/api/openai/v1/audio/transcriptions',
            data={
                'file': file,
                'name': 'test.wav',
                'model': 'voicemodel',
            },
            content_type='multipart/form-data',
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 400)

    def test_openai_audio_transcribe_stream(self):
        self._setup_voice_model()
        wav_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        self.client.is_json = False
        resp = self.client.post(
            '/api/openai/v1/audio/transcriptions',
            data={
                'file': (wav_file_path, 'test.wav'),
                'model': 'voicemodel',
                'stream': True,
            },
            content_type='multipart/form-data',
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'text/event-stream')
        data = [json.loads(d.split(b'data: ')[-1]) if d.startswith(b'data:') else d for d in resp.iter_encoded()]
        self.assertEqual(''.join(d['delta'] for d in data), 'hello world')
        for d, c in zip(data, 'hello world'):
            self.assertEqual(
                subdict(d, ['delta', 'type']),
                {
                    'delta': c,
                    'type': 'transcript.text.delta',
                },
            )

    def test_openai_audio_speech(self):
        self._setup_voice_model()
        wav_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        self.client.is_json = False
        # TODO: use an actual model to test end to end (whisper-1 does not exist)
        resp = self.client.post(
            '/api/openai/v1/audio/speech',
            json={
                'model': 'voicemodel',
                'input': 'hello world',
            },
            auth=self.auth,
            headers=self._headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        self.assertEqual(
            resp.json,
            {
                'model': 'voicemodel',
                'dataset': './audio/speech',
                'resource_uri': 'voicemodel',
            },
        )

    def test_openai_embeddings_provider(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.embed.side_effect = lambda *args, **kwargs: {
                'data': [
                    {
                        'embedding': [0, 1, 2],
                        'index': 0,
                        'object': 'embedding',
                    }
                ],
                'object': 'list',
                'model': 'foo',
            }
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            resp = self.client.post(
                '/api/openai/v1/embeddings',
                json={
                    'model': 'foomodel',
                    'input': 'hello world',
                },
                auth=self.auth,
                headers=self._headers,
            )
            mock_provider.embed.assert_called_once()
            mock_provider.embed.assert_called_with(
                'hello world',
                dimensions=256,
                model='foo',
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'application/json')
            self.assertEqual(
                resp.json,
                {
                    'data': [
                        {
                            'embedding': [0, 1, 2],
                            'index': 0,
                            'object': 'embedding',
                        }
                    ],
                    'object': 'list',
                    'model': 'foo',
                    'resource_uri': 'foomodel',
                },
            )

    def test_openai_embeddings_multiple_provider(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.embed.side_effect = lambda *args, **kwargs: {
                'data': [
                    {
                        'embedding': [0, 1, 2],
                        'index': 0,
                        'object': 'embedding',
                    },
                    {
                        'embedding': [3, 4, 5],
                        'index': 1,
                        'object': 'embedding',
                    },
                ],
                'object': 'list',
                'model': 'foo',
            }
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            resp = self.client.post(
                '/api/openai/v1/embeddings',
                json={
                    'model': 'foomodel',
                    'input': ['hello world', 'hello again'],
                },
                auth=self.auth,
                headers=self._headers,
            )
            mock_provider.embed.assert_called_once()
            mock_provider.embed.assert_called_with(
                ['hello world', 'hello again'],
                dimensions=256,
                model='foo',
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'application/json')
            self.assertEqual(
                resp.json,
                {
                    'data': [
                        {
                            'embedding': [0, 1, 2],
                            'index': 0,
                            'object': 'embedding',
                        },
                        {
                            'embedding': [3, 4, 5],
                            'index': 1,
                            'object': 'embedding',
                        },
                    ],
                    'object': 'list',
                    'model': 'foo',
                    'resource_uri': 'foomodel',
                },
            )

    def test_openai_audio_transcribe_provider(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        wav_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        with open(wav_file_path, 'rb') as fin:
            audio_bytes = fin.read()
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.transcribe.side_effect = lambda *args, **kwargs: {
                'text': 'hello world',
                'language': kwargs.get('language'),
            }
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            self.client.is_json = False
            # file uploading
            # -- 'file' key takes a value fileobj|tuple
            #    => which calls werkzeug.EnvironBuilder.add_file('file', *tuple)
            #    => add_file(name, file, [filename[, content_type]])
            # -- see https://werkzeug.palletsprojects.com/en/stable/test/
            # -- see https://werkzeug.palletsprojects.com/en/stable/datastructures/#werkzeug.datastructures
            #        .FileMultiDict.add_file
            resp = self.client.post(
                '/api/openai/v1/audio/transcriptions',
                data={
                    'file': (wav_file_path, 'test.wav'),
                    'model': 'foomodel',
                    'language': 'de',  # test overriding defaults
                },
                content_type='multipart/form-data',
                auth=self.auth,
                headers=self._headers,
            )
            mock_provider.transcribe.assert_called_once()
            mock_provider.transcribe.assert_called_once_with(
                audio_bytes,
                response_format='json',
                language='de',
                model='foo',
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'application/json')
            self.assertEqual(
                resp.json,
                {
                    'model': 'foomodel',
                    'format': 'json',
                    'text': 'hello world',
                    'language': 'de',
                    'resource_uri': 'foomodel',
                },
            )

    def test_openai_audio_transcribe_direct_provider(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        wav_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        with open(wav_file_path, 'rb') as fin:
            audio_bytes = fin.read()
        for response_format in ('text', 'vtt', 'webvtt', 'srt'):
            self._run_openai_audio_transcribe_direct_provider(response_format, wav_file_path, audio_bytes)

    def _run_openai_audio_transcribe_direct_provider(self, response_format, wav_file_path, audio_bytes):
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.transcribe.side_effect = lambda *args, **kwargs: {
                'format': response_format,
                'response': f'{response_format.upper()} hello world',
                'language': kwargs.get('language'),
            }
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            self.client.is_json = False
            # file uploading
            # -- 'file' key takes a value fileobj|tuple
            #    => which calls werkzeug.EnvironBuilder.add_file('file', *tuple)
            #    => add_file(name, file, [filename[, content_type]])
            # -- see https://werkzeug.palletsprojects.com/en/stable/test/
            # -- see https://werkzeug.palletsprojects.com/en/stable/datastructures/#werkzeug.datastructures
            #        .FileMultiDict.add_file
            resp = self.client.post(
                '/api/openai/v1/audio/transcriptions',
                data={
                    'file': (wav_file_path, 'test.wav'),
                    'model': 'foomodel',
                    'language': 'xy',  # test parameters get passed on (overriding defaults)
                    'response_format': response_format,
                },
                content_type='multipart/form-data',
                auth=self.auth,
                headers=self._headers,
            )
            mock_provider.transcribe.assert_called_once()
            mock_provider.transcribe.assert_called_once_with(
                audio_bytes,
                response_format=response_format,
                language='xy',
                model='foo',
            )
            self.assertEqual(resp.status_code, 200)
            expected_mime = {
                'text': 'text/plain',
                'vtt': 'text/vtt',
                'webvtt': 'text/vtt',
                'srt': 'application/x-subrip',
            }
            content_type = expected_mime.get(response_format)
            self.assertEqual(resp.headers['Content-Type'], content_type)
            self.assertEqual(resp.data, f'{response_format.upper()} hello world'.encode())

    def test_openai_chat_completions_provider(self):
        self._setup_provider_model()
        response_body = {
            "id": "chatcmpl-abcdef",
            "object": "chat.completion",
            "model": "foo",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "The capital of France, is Paris",
                        "reasoning_content": "Okay, so I need to find out the population of Paris. Let me think ...",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 15,
            },
            "timings": {
                "predicted_ms": 2154.45,
            },
        }
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.complete.side_effect = lambda *args, **kwargs: response_body
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            resp = self.client.post(
                '/api/openai/v1/chat/completions',
                json={
                    "model": "foomodel",
                    "messages": [{"role": "user", "content": "What is the capital of France?"}],
                    "stream": False,
                    'conversation_id': '1234',
                },
                auth=self.auth,
                headers=self._headers,
            )
            # FIXME developer message should be once only (due to conversation_id)
            self.assertEqual(
                mock_provider.complete.call_args.kwargs,
                {
                    'messages': [
                        {
                            'content': 'You are a helpful assistant.',
                            'conversation_id': '1234',
                            'role': 'developer',
                        },
                        {
                            'content': 'You are a helpful assistant.',
                            'conversation_id': '1234',
                            'role': 'developer',
                        },
                        {'content': 'What is the capital of France?', 'role': 'user'},
                    ],
                    'model': 'foo',
                    'stream': False,
                    'tool_choice': None,
                    'tools': None,
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'application/json')
            self.assertEqual(
                resp.json,
                {
                    **response_body,
                    'resource_uri': 'foomodel',
                },
            )

    def test_openai_chat_completions_image_url_provider(self):
        self._setup_provider_model()
        response_body = {
            "id": "chatcmpl-abcdef",
            "object": "chat.completion",
            "model": "foo",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "The image shows an apple",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 15,
            },
            "timings": {
                "predicted_ms": 2154.45,
            },
        }
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.complete.side_effect = lambda *args, **kwargs: response_body
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            resp = self.client.post(
                '/api/openai/v1/chat/completions',
                json={
                    "model": "foomodel",
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "describe this image"},
                                {"type": "image_url", "image_url": "data:image/jpeg;base64,b64data"},
                            ],
                        }
                    ],
                    "stream": False,
                    'conversation_id': '1234',
                },
                auth=self.auth,
                headers=self._headers,
            )
            # FIXME developer message should be once only (due to conversation_id)
            self.assertEqual(
                mock_provider.complete.call_args.kwargs,
                {
                    'messages': [
                        {
                            'content': 'You are a helpful assistant.',
                            'conversation_id': '1234',
                            'role': 'developer',
                        },
                        {
                            'content': 'You are a helpful assistant.',
                            'conversation_id': '1234',
                            'role': 'developer',
                        },
                        {
                            'role': 'user',
                            'content': [
                                {"type": "text", "text": "describe this image"},
                                {"type": "image_url", "image_url": "data:image/jpeg;base64,b64data"},
                            ],
                        },
                    ],
                    'model': 'foo',
                    'stream': False,
                    'tool_choice': None,
                    'tools': None,
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'application/json')
            self.assertEqual(
                resp.json,
                {
                    **response_body,
                    'resource_uri': 'foomodel',
                },
            )

    def test_openai_audio_speech_provider(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        wav_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        with open(wav_file_path, 'rb') as fin:
            audio_bytes = fin.read()
            audio_bytes_b64 = b64encode(audio_bytes)
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.speech.side_effect = lambda *args, **kwargs: audio_bytes
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            self.client.is_json = False
            resp = self.client.post(
                '/api/openai/v1/audio/speech',
                json={
                    'model': 'foomodel',
                    'input': 'hello world',
                    # test parameters get passed on (overriding defaults)
                    'language': 'xy',
                    'response_format': 'wax',
                    'speed': 5.0,
                    'voice': 'robot',
                },
                auth=self.auth,
                headers=self._headers,
            )
            mock_provider.speech.assert_called_once()
            self.assertEqual(mock_provider.speech.call_args.args[0], 'hello world')
            self.assertEqual(
                mock_provider.speech.call_args.kwargs,
                {
                    'language': 'xy',
                    'model': 'foo',
                    'response_format': 'wax',
                    'speed': 5.0,
                    'voice': 'robot',
                    'stream': False,
                    'stream_format': None,
                    'output_path': None,
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'audio/mpeg')
            self.assertEqual(resp.data, audio_bytes)

    # @skip("cannot currently test for lack of a streaming backend")
    def test_openai_audio_speech_provider_stream(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        wav_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/sample.wav'
        with open(wav_file_path, 'rb') as fin:
            audio_bytes = fin.read()
        streamed_chunks = []

        def mock_speech_response(audio_path):

            def stream_file(audio_path):
                with audio_path.open("rb") as audio_file:
                    while chunk := audio_file.read(10 * 1024):
                        streamed_chunks.append(chunk)
                        yield {"type": "speech.audio.delta", "audio": b64encode(chunk).decode('utf-8')}
                    yield {"type": "speech.audio.done", "usage": {'tokens': 1000}}

            return stream_file(audio_path)

        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.speech.side_effect = lambda *args, **kwargs: mock_speech_response(wav_file_path)
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            self.client.is_json = False
            resp = self.client.post(
                '/api/openai/v1/audio/speech',
                json={
                    'model': 'foomodel',
                    'input': 'hello world',
                    'language': 'de',
                    'response_format': 'mp3',
                    'voice': 'robot',
                    'stream': True,
                },
                auth=self.auth,
                headers=self._headers,
            )
            mock_provider.speech.assert_called_once()
            self.assertEqual(mock_provider.speech.call_args.args[0], 'hello world')
            self.assertEqual(
                mock_provider.speech.call_args.kwargs,
                {
                    'language': 'de',
                    'model': 'foo',
                    'response_format': 'mp3',
                    'voice': 'robot',
                    'stream': True,
                    'stream_format': 'sse',
                    'speed': None,
                    'output_path': None,
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'text/event-stream')
            streamed_events = [
                json.loads(d.split(b'data: ')[-1]) if d.startswith(b'data:') else d for d in resp.iter_encoded()
            ]
            self.assertEqual(len(streamed_events), len(streamed_chunks) + 1)  # +1 is the completion chunk
            for event, chunk in zip(streamed_events, streamed_chunks):
                self.assertEqual(event['audio'], b64encode(chunk).decode('utf-8'))
            self.assertEqual(
                subdict(streamed_events[-1], ['type', 'usage']),
                {
                    "type": "speech.audio.done",
                    "usage": {
                        'tokens': 1000,
                    },
                },
            )

    def test_openai_image_generation_provider(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            mock_provider = mock.MagicMock()
            mock_provider.generate_image.side_effect = lambda *args, **kwargs: {
                "data": [
                    {
                        "url": "https:/images.com/generated/a1b2c3d4e5f6.png",
                        "revised_prompt": "A geometric circle in a solid red color centered on a solid blue background",
                    },
                    {
                        "url": "https://images.com/generated/f6e5d4c3b2a1.png",
                        "revised_prompt": "A geometric circle in a solid red color centered on a solid blue background",
                    },
                    {
                        "b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
                        "revised_prompt": "A geometric circle in a solid red color centered on a solid blue background",
                    },
                ],
            }
            payload = {
                "model": "foomodel",
                "prompt": "A simple geometric shape: a red circle on a blue background",
                "size": "512x512",
                "n": 3,
            }
            resp = self.client.post(
                "/api/openai/v1/images/generations",  # Flask route (may vary)
                json=payload,
                auth=self.auth,
                headers=self._headers,
            )
        # check provider was called
        mock_provider.generate_image.assert_called_once()
        self.assertEqual(
            mock_provider.generate_image.call_args.args[0],
            'A simple geometric shape: a red circle on a blue background',
        )
        self.assertEqual(
            mock_provider.generate_image.call_args.kwargs,
            {
                'model': 'foo',
                'n': 3,
                'response_format': 'b64_json',
                'size': "512x512",
                'steps': 4,
            },
        )
        # check valid response
        self.assertEqual(resp.status_code, 200, f"Expected 200, got {resp.status_code}")
        self.assertEqual(resp.headers['Content-Type'], 'application/json')
        data = resp.get_json()
        self.assertIsNotNone(data)
        self.assertIn("data", data, "Expected 'data' key in resp")
        self.assertIsInstance(data["data"], list)
        self.assertGreater(len(data["data"]), 0, "Expected at least one image")
        # check response
        image = data["data"][0]
        has_url = bool(image.get("url"))
        has_b64 = bool(image.get("b64_json"))
        self.assertTrue(
            has_url or has_b64,
            "Expected either 'url' or 'b64_json' in image resp",
        )
        if has_b64:
            import base64

            raw = base64.b64decode(image["b64_json"])
            self.assertGreater(len(raw), 0, "Expected non-empty image bytes")

    def test_openai_image_edit_provider(self):
        # e2e test from rest api to provider
        self._setup_provider_model()
        image_file_path = Path(omegaml.__file__).parent / 'example/demo/multimodal/resources/boat.png'
        with open(image_file_path, 'rb') as fin:
            image_bytes = fin.read()
        with mock.patch.dict('omegaml.backends.genai.strategy.provider.PROVIDERS') as MOCK_PROVIDERS:
            mock_provider = mock.MagicMock()
            mock_provider.edit_image.side_effect = lambda *args, **kwargs: {
                "data": [
                    {
                        "b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
                        "revised_prompt": "A geometric circle in a solid red color centered on a solid blue background",
                    },
                ],
            }
            # PROVIDERS is a list of classes => instantiated at runtime, so we return a callable
            MOCK_PROVIDERS['openai'] = lambda *args, **kwargs: mock_provider
            self.client.is_json = False
            # file uploading
            # -- 'file' key takes a value fileobj|tuple
            #    => which calls werkzeug.EnvironBuilder.add_file('file', *tuple)
            #    => add_file(name, file, [filename[, content_type]])
            # -- see https://werkzeug.palletsprojects.com/en/stable/test/
            # -- see https://werkzeug.palletsprojects.com/en/stable/datastructures/#werkzeug.datastructures
            #        .FileMultiDict.add_file
            resp = self.client.post(
                '/api/openai/v1/images/edits',
                data={
                    'file': (image_file_path, 'image.png'),
                    'model': 'foomodel',
                    'prompt': 'edit this image',  # test overriding defaults
                    'size': '512x512',
                },
                content_type='multipart/form-data',
                auth=self.auth,
                headers=self._headers,
            )
            mock_provider.edit_image.assert_called_once()
            mock_provider.edit_image.assert_called_once_with(
                'edit this image',
                image_bytes,
                model='foo',
                n=1,
                response_format='b64_json',
                size="512x512",
                steps=4,
                mask=None,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers['Content-Type'], 'application/json')
            # check valid response
            self.assertEqual(resp.status_code, 200, f"Expected 200, got {resp.status_code}")
            data = resp.get_json()
            self.assertIsNotNone(data)
            self.assertIn("data", data, "Expected 'data' key in resp")
            self.assertIsInstance(data["data"], list)
            self.assertGreater(len(data["data"]), 0, "Expected at least one image")
            # check response
            image = data["data"][0]
            has_url = bool(image.get("url"))
            has_b64 = bool(image.get("b64_json"))
            self.assertTrue(
                has_url or has_b64,
                "Expected either 'url' or 'b64_json' in image resp",
            )
            if has_b64:
                import base64

                raw = base64.b64decode(image["b64_json"])
                self.assertGreater(len(raw), 0, "Expected non-empty image bytes")

    def _create_embedding_model(self):
        # test save and restore
        class MyEmbeddingModel(GenAIModelHandler):
            def embed(self, documents, **kwargs):
                return {'model': 'myembedding', 'embeddings': [[1.0] * 10] * len(documents)}

        self.om.models.put(MyEmbeddingModel, 'myembedding', replace=True)

    def _setup_chat_model(self):
        # test save and restore
        class MyModel(GenAIModelHandler):
            def complete(
                self, prompt, messages=None, conversation_id=None, data=None, stream=False, raw=False, **kwargs
            ):
                empty_prompt = not prompt
                tools = []
                if empty_prompt and isinstance(messages, list):
                    prompt = '\n'.join([m['content'] for m in messages if m['role'] == 'user'])
                elif isinstance(prompt, dict) and isinstance(messages, list):
                    # simulate openai style prompt
                    tools = prompt.get('tools', [])
                    prompt = messages[-1].get('content')
                elif isinstance(prompt, str):
                    prompt = prompt  # explicit use of just the prompt, as a string  # ruff: ignore[self-assigning-variable]
                else:
                    raise ValueError(f'Invalid input data, expected string or dict, got {type(prompt)}')

                if stream:

                    def stream_result():
                        for i, c in enumerate(prompt):
                            yield {'model': 'mymodel', 'delta': c, 'content': prompt[:i] + c}

                    return stream_result()
                result = {'model': 'mymodel', 'content': prompt}
                if tools:
                    result.update(tool_call=[{'name': t['function']['name']} for t in tools])
                return result

        self.om.models.put(MyModel, 'mymodel', replace=True)
        del MyModel

    def _setup_voice_model(self):
        # test save and restore
        class VoiceModel(GenAIModelHandler):
            def transcribe(self, audio, response_format='json', stream=False, **kwargs):
                resp = None
                if response_format == 'json':
                    resp = {'text': 'hello world'}
                    if stream:

                        def stream_result(content):
                            for c in content:
                                yield {
                                    'type': 'transcript.text.delta',
                                    'delta': c,
                                }

                        resp = stream_result(resp['text'])
                return resp

            def speech(self, text, **kwargs):
                return {
                    'dataset': './audio/speech',
                }

        self.om.models.put(VoiceModel, 'voicemodel', replace=True)

    def _setup_provider_model(self):
        self.om.models.put('openai+http://localhost/v1;model=foo', 'foomodel')


if __name__ == '__main__':
    unittest.main()
