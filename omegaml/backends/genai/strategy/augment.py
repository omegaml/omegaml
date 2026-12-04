from uuid import uuid4

from jinja2.sandbox import SandboxedEnvironment

from omegaml.backends.genai.retrieval.index import DocumentIndex
from omegaml.backends.genai.strategy.mixinbase import ConversationModelMixinBase
from omegaml.util import ensure_list, utcnow

STRING_ONLY_MARKER = '_content_is_string_only'


class AugmentationMixin(ConversationModelMixinBase):
    @property
    def _default_template(self):
        return """
        {% if documents -%} 
            consider these documents: {{ documents }} 
        {%- endif %} 
        {{ prompt }}
        """

    def _system_message(self, prompt, conversation_id=None):
        return {
            "role": self.strategy['system_role'],
            "content": prompt,
            "conversation_id": conversation_id or uuid4().hex,
        }

    def _augment_prompt(self, prompt, documents: DocumentIndex = None, query=None, template=None):
        query = query or prompt
        template = template or self.template
        if not documents:
            context = dict(prompt=prompt, query=query, documents=None, datetime=utcnow())
            return self._resolve_template(template, **context)
        retrieve_kwargs = self.strategy.get('retrieve', {})
        if documents:
            docs = documents.retrieve(query, **retrieve_kwargs)
        else:
            docs = []
        docs = (
            self.pipeline(
                method='retrieve',
                prompt_message=prompt,
                messages=None,  # FIXME
                docs=docs,
                template=template,
            )
            or docs
        )
        if docs:
            retrieved = '\n\n'.join(str(d.get('text') if isinstance(d, dict) else d) for d in docs)
        elif documents:
            retrieved = '(no documents found)'
        else:
            retrieved = None
        context = dict(prompt=prompt, query=query, documents=retrieved, datetime=utcnow())
        return self._resolve_template(template, **context)

    def _resolve_template(self, template, **context):
        env = SandboxedEnvironment()
        template = env.from_string(template)
        return template.render(**context).strip()

    def _augment_message(self, message, documents: DocumentIndex = None, query=None, template=None):
        # ensure common message structure
        # -- ensure 'content' is a list of dicts for easy augmentation of text parts
        # -- e.g. [{"type": "text", "text": content}]
        content = message.get('content', '')
        if content is None:
            return message
        if isinstance(content, str):
            content = message['content'] = [{"type": "text", "text": content}]
            message[STRING_ONLY_MARKER] = True
        for msgpart in ensure_list(content):
            if msgpart.get('type') == 'text':
                augmented = self._augment_prompt(
                    msgpart.get('text', ''), documents=documents, query=query, template=template
                )
                msgpart['text'] = augmented or msgpart.get('text', '')
        # revert back string-only content
        if message.pop(STRING_ONLY_MARKER, False):
            message['content'] = message['content'][0]['text']
        return message
