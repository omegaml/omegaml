import inspect
from pathlib import Path
from typing import cast
from uuid import uuid4

from omegaml.backends.genai.modality.multicontent import guess_type, is_base64
from omegaml.backends.genai.providers import MultimodalProvider
from omegaml.backends.genai.strategy.mixinbase import ConversationModelMixinBase
from omegaml.util import tryOr

ALLOWED_EXTENSIONS = {"mp3", "mp4", "mpeg", "mpga", "m4a", "wav", "webm"}


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


class AudioMixin(ConversationModelMixinBase):
    def transcribe(
        self,
        audio,
        language=None,
        response_format=None,
        data_store=None,
        as_dict=False,
        raw=False,
        stream=False,
        **kwargs,
    ):
        """transcribe an audio file

        Args:
            audio (Path|dataset|bytes): path to audio file, dataset name in om.datasets or bytes
            language (str): optional, language code, defaults to the model's default language
            response_format (str): optional, response format requested from the model provider, defaults to 'json',
              see MultimodalProvider.transcribe() for more options
            data_store (OmegaStore): the om.datasets instance to use if audio is a string, defaults to self.data_store
            as_dict (bool): if True response will be provided as a dict of format
            stream (bool): if True returns in iterator over results, implies raw=True
            raw (bool): if True return the raw format as by the provider

        Returns:
            obj (str|dict): the response in the specified format, defaults to dict for response_format=='json'

        .. versionchanged:: NEXT
            pipeline('prepare') and pipeline('transcribe') are called in sequence, previously only 'prepare'
        """
        response_format = response_format or 'json'
        data_store = data_store or self.data_store
        conversation_id = uuid4().hex
        messages = [{'role': 'user', 'content': audio}]
        kwargs.update(
            language=language,
            response_format=response_format,
            model=self.model,
        )
        kwargs.update(self.strategy.get('transcribe', {}))
        self.pipeline(method='prepare', audio=audio, **kwargs)
        # see if we can read from the datastore
        maybe_dataset = isinstance(audio, str) and not is_base64(audio)
        is_dataset = maybe_dataset and data_store and audio in data_store
        audio = data_store.get(audio) if is_dataset else audio
        # transcribe
        self.pipeline(method='transcribe', audio=audio, **kwargs)
        provider = cast(MultimodalProvider, self.provider)
        resp = self.pipeline(method='transcribe', audio=audio, **kwargs) or provider.transcribe(audio, **kwargs)
        self.pipeline(method='process', audio_response=resp, **kwargs)
        self.eval_guardrails(messages + [resp], 'response', conversation_id=conversation_id)
        if (not stream and not raw) or as_dict:
            resp = {
                'format': response_format,
                **(resp if isinstance(resp, dict) else {'response': resp}),
            }
        self.eval_guardrails(messages + [resp], 'output', conversation_id=conversation_id)
        self._log_events('transcribe', conversation_id, resp) if not inspect.isgenerator(resp) else None
        return resp

    def speech(
        self,
        text,
        voice=None,
        language=None,
        speed=None,
        response_format=None,
        stream=None,
        stream_format=None,
        dataset=None,
        data_store=None,
        output_path=None,
        as_dict=False,
        raw: bool = False,
        **kwargs,
    ):
        """synthesize speech from text

        Args:
            text (str): the text to synthesize
            voice (str): the voice to synthesize, defaults to 'alloy', options are ["alloy", "echo", "fable", "onyx", "nova", "shimmer"]
            language (str): optional, language code, defaults to the model's default language
            speed (float): the speed to synthesize in, defaults to 1.0, range in 0.25 to 4.0
            response_format (str): the response format requested from the model provider, see MultimodalProvider.speech()
               for more options, defaults to 'wav'
            stream (bool): if True returns an iterator over all chunks in the response, defaults to False
            dataset (str): optional, the name of the output file in om.dataset, mutually exclusive with output_path
            data_store (OmegaStore): optional, the om.datasets store, defaults to self.data_store
            output_path (str|Path): optional, the fully qualified filename for the output file, prefer dataset for efficiency
            as_dict (bool): defaults to False, if True response will be provided as a dict of format {'audio': response, 'is_dataset': True
               if dataset is not None, 'format': response_format}
            raw (bool): if True return the raw format as by the provider

        Returns:
            obj (dict|str|Metadata|iterable): the response in the specified format, defaults to dict for as_dict=True

        .. versionchanged:: NEXT
            pipeline('prepare') and pipeline('speech') are called in sequence, previously only 'prepare'
        """
        response_format = response_format or 'wav'
        conversation_id = uuid4().hex
        messages = [{'role': 'user', 'content': text}]
        self.pipeline(method='prepare', text=text, **kwargs)
        self.eval_guardrails(messages, 'input', conversation_id=conversation_id)
        provider = cast(MultimodalProvider, self.provider)
        if dataset is not None:
            data_store = data_store or self.data_store
            assert data_store is not None, f"need a datastore to save audio file to {dataset}"
            kwargs.update(output_path=Path(data_store.tmppath) / f'{uuid4().hex}.wav')
        kwargs.update(
            response_format=response_format,
            language=language,
            voice=voice,
            speed=speed,
            model=self.model,
            output_path=output_path,
            stream=stream,
            stream_format=stream_format or 'sse' if stream else stream_format,
        )
        kwargs.update(
            self.strategy.get('speech', {}),
        )
        self.pipeline(method='input', text=text, **kwargs)
        resp = self.pipeline(method='speech', text=text, **kwargs) or provider.speech(
            text,
            **kwargs,
        )
        self.pipeline(method='process', speech_response=resp, **kwargs)
        if dataset is not None:
            meta = data_store.put(kwargs['output_path'], dataset, replace=True)
            resp = meta
        if (not stream and not raw) or as_dict:
            resp = {
                'format': tryOr(lambda: guess_type(resp), response_format),
                **(resp if isinstance(resp, dict) else {'response': resp}),
            }
            self.eval_guardrails(messages + [resp], 'output', conversation_id=conversation_id)
        self._log_events('speech', conversation_id, resp)
        self._log_events('transcribe', conversation_id, resp) if not inspect.isgenerator(resp) else None
        return resp
