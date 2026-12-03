from base64 import b64decode
from types import FunctionType

from omegaml.backends.genai.modality.multicontent import is_base64 as is_base64
from omegaml.backends.virtualobj import VirtualObjectBackend, VirtualObjectHandler


class ConversationModelBackendMixin:
    def _resolve_input_data(self, method, Xname, **kwargs):
        # TODO this should not be necessary, the data should be resolved by super()
        #      we need this only due to VirtualObjectBackend not being a ModelBackend
        data = self.data_store.get(Xname)
        meta = self.data_store.metadata(Xname)
        if self.tracking:
            self.tracking.log_event(method, 'X', {'Xname': Xname, 'data': data, 'kind': meta.kind})
        return data

    def _prepare_result(self, method, result, rName=None, pure_python=False, **kwargs):
        # TODO this should not be necessary, the data should be resolved by super()
        #      we need this only due to VirtualObjectBackend not being a ModelBackend
        if pure_python:
            result = result.tolist()
        if rName:
            meta = self.data_store.put(result, rName)
            result = meta
        if self.tracking and getattr(self.tracking, 'autotrack', False):
            self.tracking.log_data(
                'Y', result, dataset=rName, kind=str(type(result)) if rName is None else meta.kind, event=method
            )
        return result

    def complete(self, modelname, Xname, rName=None, pure_python=True, stream=False, **kwargs):
        # Xname is the input given by the user
        model: GenAIModel
        model = self.get(modelname)
        model.load()
        data = self._resolve_input_data('complete', Xname, **kwargs)
        data = data[0] if isinstance(data, list) else data
        if isinstance(data, dict):
            # a qualified prompt, possibly as a chat
            prompt = data.get('prompt', data)
            messages = data.get('messages')
            user_data = data.get('data')
            chat = data.get('chat', False)
            conversation_id = data.get('conversation_id')
        elif isinstance(data, str):
            # just a single prompt, assume no chat
            prompt = data or ''
            chat = False
            messages = None
            conversation_id = None
            user_data = None
        else:
            raise ValueError(f'Invalid input data, expected dict or str, got {type(data)}')
        return model.complete(
            prompt,
            messages=messages,
            conversation_id=conversation_id,
            data=user_data,
            chat=chat,
            stream=stream,
            **kwargs,
        )

    def generate(self, modelname, Xname, rName=None, pure_python=True, **kwargs):
        model = self.get(modelname)
        model.load()
        data = self._resolve_input_data('generate', Xname, **kwargs)
        data = data[0] if isinstance(data, list) else data
        return model.generate(data)

    def embed(self, modelname, Xname, rName=None, pure_python=True, **kwargs):
        model = self.get(modelname)
        model.load()
        data = self._resolve_input_data('embed', Xname, **kwargs)
        if isinstance(data, str):
            # a single document
            documents = [data]
            dimensions = None  # default to None, let the model decide
        elif isinstance(data, list):
            # a list of documents
            data = data[0] if isinstance(data, list) else data
            documents = data.get('documents') or data.get('input') or data if isinstance(data, dict) else data
            dimensions = data.get('dimensions', None) if isinstance(data, dict) else None
        elif isinstance(data, dict):
            # a dict with documents, e.g. {'documents': ['doc1', 'doc2']}
            # -- 'input' is the openai format
            # -- 'documents' is the omegaml format
            documents = data.get('documents', []) or data.get('input', [])
            dimensions = data.get('dimensions', None)
        return model.embed(documents, dimensions=dimensions, **kwargs)

    def transcribe(self, modelname, Xname, rName=None, pure_python=True, **kwargs):
        model = self.get(modelname)
        model.load()
        data = self._resolve_input_data('transcribe', Xname, **kwargs)
        data = data[0] if isinstance(data, list) else data
        # unpack task payload to match model's method signature
        audio = data.pop('audio', b'') if isinstance(data, dict) else data
        audio = b64decode(audio) if is_base64(audio) else audio
        kwargs.update(data if isinstance(data, dict) else {})
        return model.transcribe(audio, **kwargs)

    def speech(self, modelname, Xname, rName=None, pure_python=True, **kwargs):
        model = self.get(modelname)
        model.load()
        data = self._resolve_input_data('speech', Xname, **kwargs)
        data = data[0] if isinstance(data, list) else data
        # unpack task payload to match model's method signature
        text = data.pop('input', '') if isinstance(data, dict) else data
        kwargs.update(data if isinstance(data, dict) else {})
        return model.speech(text, **kwargs)

    def generate_image(self, modelname, Xname, rName=None, pure_python=True, **kwargs):
        model = self.get(modelname)
        model.load()
        data = self._resolve_input_data('generate_image', Xname, **kwargs)
        data = data[0] if isinstance(data, list) else data
        # unpack task payload to match model's method signature
        prompt = data.pop('prompt', '') if isinstance(data, dict) else data
        kwargs.update(data if isinstance(data, dict) else {})
        return model.generate_image(prompt, **kwargs)

    def edit_image(self, modelname, Xname, rName=None, pure_python=True, **kwargs):
        model = self.get(modelname)
        model.load()
        data = self._resolve_input_data('generate_image', Xname, **kwargs)
        data = data[0] if isinstance(data, list) else data
        # unpack task payload to match model's method signature
        image = data.pop('image', b'') if isinstance(data, dict) else data
        mask = data.pop('mask', None) if isinstance(data, dict) else data
        prompt = data.pop('prompt', '') if isinstance(data, dict) else data
        image = b64decode(image) if is_base64(image) else image
        mask = b64decode(mask or b'') if is_base64(mask) else mask
        kwargs.update(data if isinstance(data, dict) else {})
        return model.edit_image(prompt, image, mask=mask, **kwargs)

    def predict(self, *args, **kwargs):
        raise NotImplementedError('A GenAIModel does not support prediction, use complete or generate')


class GenAIBaseBackend(ConversationModelBackendMixin, VirtualObjectBackend):
    """Generic backend to store user-implemented AI model handlers

    This handles storage and retrieval for GenAIModelHandler subclasses
    and instances, and provides bindings for the runtime to call using
    e.g. backend.perform('complete', 'mymodel', 'X'). Works the same
    as VirtualObjectBackend, but with a different KIND and supports
    other methods.

    .. versionadded:: 0.17.0

    .. versionchanged:: NEXT
        enable edit_image(), generate_image(), transcribe(), speech()
    """

    KIND = 'genai.llm'

    @classmethod
    def supports(self, obj, name, **kwargs):
        is_aimodel = isinstance(obj, GenAIModel) or hasattr(obj, '_omega_virtual_genai')
        is_tool = isinstance(obj, FunctionType) and any(name.startswith(v) for v in self.TOOLS_PATHS)
        return is_aimodel or is_tool

    def _ensure_handler_instance(self, obj):
        # always return a handler instance
        obj = super()._ensure_handler_instance(obj)
        if hasattr(obj, '_omega_virtual_genai') and isinstance(obj, FunctionType):
            obj = GenAIModelHandler(fn=obj)
        return obj


class GenAIModel:
    # model interface for GenAIModelHandler, should not be used directly
    def load(self):
        pass

    def complete(self, prompt, messages=None, conversation_id=None, raw=False, data=None, stream=False, **kwargs):
        raise NotImplementedError

    def generate(self, *args, **kwargs):
        raise NotImplementedError

    def finetune(self, *args, **kwargs):
        raise NotImplementedError

    def embed(self, *args, **kwargs):
        raise NotImplementedError


class GenAIModelHandler(GenAIModel, VirtualObjectHandler):
    """
    A base class to implement user-provided AI model handlers

    Usage:
        class MyModelHandler(GenAIModelHandler):
            def load(self):
                # code to load the model or pipeline
                self.model = ...

            def complete(self, ):
                # code to run model's completion
                return X

            ...

        # publish model
        om.models.put(MyModelHandler, 'mygenai')

        # get model
        model = om.models.get('mygenai')
        model.complete()

        # use via runtime
        om.runtime.model('mygenai').complete(prompt='hello, how are you'?)

    Notes:
        * as with other VirtualObjectHandlers, the implementation of each
          method must be self-contained and not rely on global objects or
          imports
        * if you need global imports, use .load() to import them
          and store them as instance attributes (e.g. import torch, self.torch = torch)
        * all methods called are guaranteed to call .load() before calling the
          actual method, subsequent calls will re-instantiate the handler and thus
          call .load() again (i.e. do not assume caching across calls)

    .. versionadded:: 0.17.0

    .. versionchanged:: NEXT
        enable edit_image, generate_image, transcribe, speech
    """

    _omega_virtual = False
    _omega_virtual_genai = True

    handler_methods = [
        'template',
        'prepare',
        'chat',
        'complete',
        'generate_image',
        'edit_image',
        'embed',
        'toolcall',
        'toolresult',
        'process',
        'retrieve',
        'transcribe',
        'speech',
    ]

    def __init__(self, *args, fn=None, **kwargs):
        if callable(fn):
            # map this instance's GenAIModel methods to the fn
            fn_caller = lambda m: lambda *a, **kw: fn(*a, method=m, **kw)
            for method in self.handler_methods:
                setattr(self, method, fn_caller(method))

        super().__init__(*args, **kwargs)

    def _genai_method(self, *args, **kwargs):
        raise NotImplementedError

    def _vobj_call_map(self):
        return {m: getattr(self, m, self._genai_method) for m in self.handler_methods} | super()._vobj_call_map()


def virtual_genai(fn):
    """
    function decorator to create a virtual genai model handler from any
    callable

    Args:
        fn: the virtual handler function

    Usage:

        .. code::

            @virtual_genai
            def myvirtualobj(data=None, method=None, **kwargs):
                ...

    The syntax of the actual function is:

        Args:
            *args: positional arguments
            method (str): the name of the pipeline step
            template (str): the template to use
            prompt_message (str): the prompt message
            messages (list): the list of messages, this is in the format of the model provider,
              e.g. [{'role': 'user', 'content': 'hello world'}, ...]
            response_message (dict): the response message, this is the format of the model provider,
              e.g. {'role': 'assistant', 'content': 'hello world'}
            conversation_id (str): the conversation id
            **kwargs: keyword arguments

        Returns:
            * None: to continue the pipeline without changes
            * for method=template: the template string to use
            * for method=prepare: the list of messages to use, each message must of
                format {'role': 'user', 'content': 'hello world'}
            * for method=process: the response message to use as a dict of format
                {'role': 'assistant', 'content': 'hello world'}
            * for method=toolcall: the list of messages to use, each message must of
                format {'role': 'tool', 'content': 'hello world'}
            * for method=toolresult: the response message to use as a dict of format
                {'role': 'assistant', 'content': 'hello world'}

    Returns:
        fn

    .. versionadded:: 0.17.0
    """
    fn._omega_virtual_genai = True
    return fn
