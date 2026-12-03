import logging

import numpy as np
import pandas as pd

from omegaml import _base_config
from omegaml.backends.restapi.resource import GenericResourceMixin
from omegaml.backends.restapi.streamable import StreamableResourceMixin
from omegaml.util import ensure_json_serializable, isTrue, tryOr

logger = logging.getLogger(__name__)


class GenericModelResource(GenericResourceMixin, StreamableResourceMixin):
    def __init__(self, om, *args, **kwargs):
        super().__init__(om, *args, **kwargs)
        # reset StreamableResourceMixin.streamer
        self.streamer = self.streamer or _base_config.OMEGA_EVENTS_STREAMER

    def is_eager(self):
        return getattr(self.om.runtime.celeryapp.conf, 'CELERY_ALWAYS_EAGER', False)

    def metadata(self, model_id, query, payload):
        meta = self.om.models.metadata(model_id)
        if meta is not None:
            data = {
                'model': meta.name,
                'result': {
                    'name': meta.name,
                    'kind': meta.kind,
                    'created': meta.created,
                    'modified': meta.modified,
                    'bucket': meta.bucket,
                },
            }
        else:
            data = {}
        return data

    def _result_format_kwargs(self, query, payload):
        return {
            'raw': isTrue(self.raw or payload.get('raw', False) or query.get('raw')),
            'stream': isTrue(self.stream or payload.get('stream', False) or query.get('stream')),
        }

    def predict(self, model_id, query, payload):
        """
        Args:
            model_id (str): the name of the model
            query (dict): the query parameters
            payload (dict): the json body

        Returns:
            dict(model: id, result: dict)
        """
        data = (payload or {}).get('data')
        dataset = query.get('datax')
        if data is not None:
            columns = payload.get('columns')
            shape = payload.get('shape')
            df = pd.DataFrame(data)[columns]
            if shape is not None:
                assert len(columns) == 1, "only 1 column allowed to be reshaped"
                col = columns[0]
                df[col] = df[col].apply(lambda v: np.array(v).reshape(shape))
                df = np.stack(df[col])
            promise = self.om.runtime.model(model_id).predict(df)
        elif dataset:
            promise = self.om.runtime.model(model_id).predict(dataset)
        else:
            raise ValueError('require either "data" key in body, or ?datax=dataset')
        result = self.prepare_result(promise, resource_name=model_id) if not self.is_async else promise
        return result

    def prepare_result(self, promise, resource_name=None, model_id=None, raw=False, stream=False, **kwargs):
        if stream:
            result = self.prepare_streaming_result(promise, resource_name=model_id, raw=raw)
        else:
            resource_name = resource_name or model_id
            bare_result = promise.get() if hasattr(promise, 'ready') else promise  # check for async result
            result = {
                'model': resource_name,
                'result': ensure_json_serializable(bare_result),
                'resource_uri': resource_name,
            }
            if raw:
                if isinstance(bare_result, dict):
                    result.update(result.pop('result', {}))
                else:
                    result = result.pop('result')
        return result

    def fit(self, model_id, query, payload):
        datax = query.get('datax')
        datay = query.get('datay')
        promise = self.om.runtime.model(model_id).fit(datax, datay)
        result = self.prepare_result(promise, model_id=model_id) if not self.is_async else promise
        return result

    def predict_proba(self, model_id, query, payload):
        datax = query.get('datax')
        datay = query.get('datay')
        promise = self.om.runtime.model(model_id).predict_proba(datax, datay)
        result = self.prepare_result(promise, model_id=model_id) if not self.is_async else promise
        return result

    def partial_fit(self, model_id, query, payload):
        datax = query.get('datax')
        datay = query.get('datay')
        promise = self.om.runtime.model(model_id).partial_fit(datax, datay)
        result = self.prepare_result(promise, model_id=model_id) if not self.is_async else promise
        return result

    def score(self, model_id, query, payload):
        datax = query.get('datax')
        datay = query.get('datay')
        promise = self.om.runtime.model(model_id).score(datax, datay)
        result = self.prepare_result(promise, model_id=model_id) if not self.is_async else promise
        return result

    def transform(self, model_id, query, payload):
        datax = query.get('datax')
        promise = self.om.runtime.model(model_id).transform(datax)
        result = self.prepare_result(promise, model_id=model_id) if not self.is_async else promise
        return result

    def decision_function(self, model_id, query, payload):
        datax = query.get('datax')
        promise = self.om.runtime.model(model_id).decision_function(datax)
        result = self.prepare_result(promise, model_id=model_id) if not self.is_async else promise
        return result

    def complete(self, model_id, query, payload):
        model_id = self._resolve_model_id(model_id, payload)
        format_kwargs = self._result_format_kwargs(query, payload)
        datax = payload or (query.get('datax') or query.get('prompt') or payload)
        promise = self.om.runtime.model(model_id).complete(datax, **format_kwargs)
        result = self.prepare_result(promise, model_id=model_id, **format_kwargs) if not self.is_async else promise
        return result

    def embed(self, model_id, query, payload):
        model_id = self._resolve_model_id(model_id, payload)
        format_kwargs = self._result_format_kwargs(query, payload)
        format_kwargs.pop('stream', False)
        datax = payload or (query.get('datax') or query.get('prompt') or payload)
        promise = self.om.runtime.model(model_id).embed(datax, **format_kwargs)
        result = self.prepare_result(promise, model_id=model_id, **format_kwargs) if not self.is_async else promise
        return result

    def transcribe(self, model_id, query, payload):
        model_id = self._resolve_model_id(model_id, payload)
        format_kwargs = self._result_format_kwargs(query, payload)
        datax = payload or (query.get('dataX') or query.get('audio') or payload)
        # files are standardized by OmegaFlaskResourceMixin.get_query_payload()
        # -- 'files' is a dict of name => b64encode(file.read()), where name is 'file' by default
        # -- 'audio' could be a deliberately set parameter by the json version of the API (takes precedence)
        # -- at most one file is accepted
        files = payload.pop('files', payload)
        audio = files.get('file') or tryOr(lambda: files.get(next(files.keys())), None)
        payload.setdefault('audio', audio)
        # as_dict=False ensures we get a dictionary
        # => {'format': '...', 'response': <raw data> }
        # -- this will be converted to an actual result by self.prepare_result()
        promise = self.om.runtime.model(model_id).transcribe(
            datax,
            **{
                **format_kwargs,
                'as_dict': not format_kwargs.get('stream', False),
            },
        )
        result = self.prepare_result(promise, model_id=model_id, **format_kwargs) if not self.is_async else promise
        return result

    def speech(self, model_id, query, payload):
        model_id = self._resolve_model_id(model_id, payload)
        format_kwargs = self._result_format_kwargs(query, payload)
        datax = payload or (query.get('dataX') or query.get('input') or payload)
        promise = self.om.runtime.model(model_id).speech(datax, **format_kwargs)
        result = self.prepare_result(promise, model_id=model_id, **format_kwargs) if not self.is_async else promise
        return result

    def generate_image(self, model_id, query, payload):
        model_id = self._resolve_model_id(model_id, payload)
        format_kwargs = self._result_format_kwargs(query, payload)
        format_kwargs.pop('stream', False)
        datax = payload or (query.get('dataX') or query.get('input') or payload)
        promise = self.om.runtime.model(model_id).generate_image(datax, **format_kwargs)
        result = self.prepare_result(promise, model_id=model_id, **format_kwargs) if not self.is_async else promise
        return result

    def edit_image(self, model_id, query, payload):
        model_id = self._resolve_model_id(model_id, payload)
        format_kwargs = self._result_format_kwargs(query, payload)
        format_kwargs.pop('stream', False)
        datax = payload or (query.get('dataX') or query.get('input') or payload)
        # files are standardized by OmegaFlaskResourceMixin.get_query_payload()
        # -- 'files' is a dict of name => b64encode(file.read()), where name is 'file' by default
        # -- 'image' could be a deliberately set parameter by the json version of the API (takes precedence)
        # -- at most one file is accepted
        files = payload.pop('files', payload)
        image = files.get('file') or tryOr(lambda: files.get('image'), None)
        mask = tryOr(lambda: files.get('mask'), None)
        payload.setdefault('image', image)
        payload.setdefault('mask', mask)
        promise = self.om.runtime.model(model_id).edit_image(datax, **format_kwargs)
        result = self.prepare_result(promise, model_id=model_id, **format_kwargs) if not self.is_async else promise
        return result

    def models(self, model_id, query, payload):
        """list all models

        The list of models is filtered according to filter metadata.attributes['api/models'] of 'models/.system/dashboard',
        using patterns specified as {'excludes': ['pattern', ...], 'includes': ['pattern', ...]}. Each pattern is
        passed to om.models.list() to build the set of models included - set the set of models excluded.

        The default patterns are defined as::

            default_patterns = {
               'excludes': ['experiments/', '_*'],
               'includes': ['prompts/*', 'assistants/*', 'llms/*'],
            }

        .. versionadded:: 0.17.0

        .. versionchanged:: NEXT
            enable user-specified list of inclusiosn and exclusions
        """
        # endpoint according to https://platform.openai.com/docs/api-reference/models/
        # same code as AIPromptsView.members
        default_patterns = {
            'excludes': ['experiments/', '_*'],
            'includes': ['prompts/*', 'assistants/*', 'llms/*'],
        }
        dashboard_meta = self.om.models.metadata('.system/dashboard')
        meta_patterns = dashboard_meta.attributes.get('api/models', {}) if dashboard_meta else {}
        patterns = {**default_patterns, **meta_patterns}
        excludes = {m for p in patterns['excludes'] for m in self.om.models.list(p)}
        items = [m for p in patterns['includes'] for m in self.om.models.list(p, raw=True) if m.name not in excludes]
        models = {
            "object": "list",
            "data": [
                {
                    "id": m.name,
                    "object": "model",
                    "docs": m.attributes.get('docs'),
                    "created": int(m.created.timestamp()),
                    "owned_by": "omegaml",
                }
                for m in items
            ],
        }
        return models

    def _resolve_model_id(self, model_id, payload):
        if model_id == '_query_':
            model_id = payload.get('model')
        return model_id
