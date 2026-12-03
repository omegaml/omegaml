import warnings
from base64 import b64decode

from omegaml import load_class
from omegaml.backends.genai import is_base64


class GenericResourceMixin:
    def __init__(self, om, raw=False, stream=None, is_async=False, **kwargs):
        super().__init__(**kwargs)
        self.om = om
        self.is_async = is_async
        self.stream = stream
        self.raw = raw


class OmegaResourceBase:
    def _convert_binary_body(self, body, headers):
        # convert raw responses according to mimetype
        # -- if we have raw mime-type formatted data, output that
        # -- applies in particular to transcriptions, audio and other raw format output
        # -- see https://w3c.github.io/webvtt/
        #        https://svn.apache.org/repos/asf/httpd/httpd/trunk/docs/conf/mime.types
        binary_formats = ('audio', 'image', 'video', 'multipart', 'text', 'vtt', 'webvtt', 'srt')
        body_format_mime = {
            'text': 'text/plain',
            'vtt': 'text/vtt',
            'webvtt': 'text/vtt',
            'srt': 'application/x-subrip',
        }
        mime_prefix = lambda f: f.split('/', 1)[0]
        body_format = mime_prefix(body['format']) if isinstance(body, dict) and 'format' in body else 'json'
        if body_format in binary_formats:
            format = body.get('format', '')
            data = body.get('response') or body.get('data') or b''
            data = b64decode(data) if is_base64(data) else data
            headers = headers or {}
            headers.update({'Content-Type': body_format_mime.get(format, format)})
            return True, data, headers
        return False, body, headers

    def _get_resource_method(self, resource_name, method_name, **kwargs):
        RESOURCE_REGISTRY = {
            '_generic_model_resource': 'omegaml.backends.restapi.model.GenericModelResource',
            '_generic_script_resource': 'omegaml.backends.restapi.script.GenericScriptResource',
            '_generic_service_resource': 'omegaml.backends.restapi.service.GenericServiceResource',
            '_generic_job_resource': 'omegaml.backends.restapi.job.GenericJobResource',
        }
        resource_cls = load_class(RESOURCE_REGISTRY[resource_name])
        resource = resource_cls(self._omega, **kwargs)
        meth = getattr(resource, method_name)
        return meth

    def acceptable_document_format(self, name, data, mime_types=None):
        from omegaml import _base_config

        default_mime_types = getattr(_base_config, 'OMEGA_UPLOAD_MIMETYPES', None) or '*'
        mime_types = mime_types or default_mime_types
        try:
            from omegaml.backends.genai.modality.multicontent import guess_type

            mime = guess_type(data)
            acceptable = mime in mime_types
        except Exception as e:
            warnings.warn(f'format checking is disabled, cannot load modality.multicontent.guess_type due to {e}')
            from mimetypes import guess_type

            mime, encoding = guess_type(name)
            acceptable = mime in mime_types
        if mime_types != '*' and not acceptable:
            raise ValueError(f'inacceptable document format, got {mime}')
        return data
