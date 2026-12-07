from uuid import uuid4

from omegaml.backends.genai.strategy.mixinbase import ConversationModelMixinBase


class EmbeddingsMixin(ConversationModelMixinBase):
    def embed(self, documents, dimensions=None, raw=False, conversation_id=None, **kwargs):
        dimensions = dimensions or self.kwargs.get('dimensions', 256)
        messages = [{'role': 'user', 'documents': documents, 'dimensions': dimensions}]
        self.pipeline(method='prepare', documents=documents, dimensions=dimensions, **kwargs)
        self.eval_guardrails(messages, 'input', conversation_id=conversation_id)
        response = self.provider.embed(documents, dimensions=dimensions, model=self.model, **kwargs)
        conversation_id = conversation_id or uuid4().hex
        transformed = (d.get('embedding', d) for d in response.get('data', response))
        self.pipeline(method='process', transformed=transformed, documents=documents, dimensions=dimensions, **kwargs)
        self.eval_guardrails(messages + [transformed], 'output', conversation_id=conversation_id)
        self._log_events('embed', conversation_id, transformed)
        self._track_usage(response, conversation_id=conversation_id)
        return response if raw else list(transformed)
