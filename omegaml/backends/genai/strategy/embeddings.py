from uuid import uuid4

from omegaml.backends.genai.strategy.mixinbase import ConversationModelMixinBase


class EmbeddingsMixin(ConversationModelMixinBase):
    def embed(self, documents, dimensions=None, raw=False, conversation_id=None, **kwargs):
        dimensions = dimensions or self.kwargs.get('dimensions', 256)
        self.pipeline(method='prepare', documents=documents, dimensions=dimensions, **kwargs)
        self.pipeline(method='embed', documents=documents, dimensions=dimensions, **kwargs)
        response = self.provider.embed(documents, dimensions=dimensions, model=self.model, **kwargs)
        conversation_id = conversation_id or uuid4().hex
        self._track_usage(response, conversation_id=conversation_id)
        transformed = (d.get('embedding', d) for d in response.get('data', response))
        self.pipeline(method='process', documents=documents, dimensions=dimensions, embeddings=transformed, **kwargs)
        return response if raw else list(transformed)
