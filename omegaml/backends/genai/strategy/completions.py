import logging
from datetime import datetime
from itertools import chain
from uuid import uuid4

from omegaml.backends.genai.strategy.mixinbase import ConversationModelMixinBase
from omegaml.util import dict_merge, safeformat

logger = logging.getLogger(__name__)


class CompletionsMixin(ConversationModelMixinBase):
    def complete(
        self,
        prompt,
        messages=None,
        conversation_id=None,
        raw=False,
        data=None,
        stream=False,
        use_tools=True,
        chat=False,
        trace=None,
        agentic=False,
        tools=None,
        **kwargs,
    ):
        """complete a prompt

        Will call the provider's chat.completion endpoint. Can be called in two modes:
        1) completion without conversation tracking (no conversation id, chat=False),
        2) chat completion with conversation tracking (chat=True, or conversation id).

        Args:
            prompt (str|dict|list): the input prompt to pass to the model. A string will
               be converted to an input message; a dict is expected to contain the 'messages' list,
               or to be a message to be appended as the last message to all messages, a list is assumed to be a list
               of fully formed messages as required by the openai /chat/completions endpoint
            messages (list[dict]): optional, a list of previous messages. If a conversation_id is
               specified and if tracking is enabled, the messages are retrieved from the tracking provider
            conversation_id (str): optional, a unique id for the conversation, defaults to uuid4().hex
            raw (bool): optional, defaults to False. If True returns messages in the original format of the
               provider API. If False returns just the latest response in a simplified format.
            data (dict): optional, if specified will be used to replace {placeholders} in the model's template,
               using template.format_map(data)
            stream (bool): optional, defaults to False. If True a generator is returned to consume response messages
            chat (bool): optional, defaults to False. If True will use ConversationModel.chat() to complete the call. requires a tracking
               provider and a data_store to track all 'conversation' events (input + output messages)
            use_tools (bool): optional, defaults to True. If True, and tools have been specified for the model, the
               model is asked to choose a tool for execution, and any chosen tool will be executed by ConversationModel
               as part of the completion. If False, no tools will be provided to the model.
            agentic (bool): optional, defaults to False. If True, will recursively resolve tool calls until no further
                tools are called by the model. This implies tools=True if tools are present. Tool calls are not
                streamed. This can also be set permanently by saving a model with models.put(..., strategy={
                'agentic': True})
            **kwargs:

        Returns:
            response (dict|iterator): if stream==False, returns a dict of all model responses, if stream==True
              returns an iterator of streamed responses.

        .. versionchanged:: NEXT
            ConversationModel.complete(..., agentic=True) will recursively resolve calls until no further tools are
            called by the model. This implies tools=True if tools are present. Tool calls are not streamed. This
            can also be set permanently by saving a model with models.put(..., strategy={'agentic': True})

        .. versionchanged:: NEXT
            'conversation_id' is optionally extracted from the prompt or messages parameters, while the
            conversation_id= kwarg takes precedence if provided
        """
        self.trace(trace) if locals().get('trace') else None

        messages = messages if messages is not None else []
        if self.strategy.get('use_client_conversation_id', False):
            conversation_id = (
                conversation_id
                or (prompt.get('conversation_id') if isinstance(prompt, dict) else None)
                or (
                    messages[0].get('conversation_id')
                    if messages and isinstance(messages, list) and isinstance(messages[0], dict)
                    else None
                )
            )
        agentic = agentic or self.strategy.get('agentic', False)
        if agentic:
            use_tools = True
            conversation_id = conversation_id or uuid4().hex
        if tools:
            self.tools.extend(tools)

        def parse_completion_response(r):
            response, _, response_message, raw_response = r
            return cleaned(response_message) if not raw else raw_response

        def parse_chat_response(r):
            conversation_id, response, _, response_message, raw_response = r
            return cleaned(response_message) if not raw else raw_response

        def cleaned(message):
            # remove any None fields, except content
            keep_empty_fields = ('content',)
            return {k: v for k, v in message.items() if v is not None or k in keep_empty_fields}

        def generate_response_stream_once(prompt, messages, use_tools):
            if not chat and conversation_id is None:
                responses = self._do_complete(
                    prompt, messages=messages, data=data, stream=stream, use_tools=use_tools, raw=raw, **kwargs
                )
                response_parser = parse_completion_response
            else:
                # chat or conversation id provided
                responses = self._do_chat(
                    prompt,
                    messages=messages,
                    conversation_id=conversation_id,
                    data=data,
                    stream=stream,
                    use_tools=use_tools,
                    raw=raw,
                    **kwargs,
                )
                response_parser = parse_chat_response
            # return response(s)
            # -- parse, then check if parsed is a valid object (avoid passing on a generator)
            parsed_gen = (response_parser(response) for response in responses)
            response_gen = (parsed for parsed in parsed_gen if isinstance(parsed, (list, dict, tuple)))
            return response_gen

        def maybe_handle_tool_calls(response, messages):
            # handle tool calls, if any
            tool_calls = self._has_tool_calls(response)
            should_call_tools = (agentic or use_tools) and self.tools
            if response and tool_calls and should_call_tools:
                intermediate_results, tool_prompts = self._handle_toolcalls(response, tool_calls, conversation_id)
                # echo tool call back to model
                # -- some models need this, get confused if it is not there
                # -- some providers outright deny a tool result if there is no previous tool call in messages
                if tool_prompts:
                    if messages and messages[-1].get('tool_calls') is None:
                        messages.append({
                            'role': 'assistant',
                            'content': None,
                            'tool_calls': tool_calls,
                        })
                    return tool_prompts, intermediate_results
            return None

        def generate_response_loop(prompt, messages, use_tools):
            turn_count = 0
            max_turns = self.strategy.get('max_turns')
            # prompt events is the list of pending events in this loop
            # -- events are tuples of (prompt, messages, intermediate_results)
            # -- gets extended for tool calls
            # -- we process events until none are left
            # -- this simplifies processing of tool calls (no global variables required), and is easy to extend
            prompt_events = []
            prompt_events.append((prompt, messages, {}))
            while (turn_count < max_turns) and prompt_events:
                turn_count += 1
                turn_prompt, messages, intermediate_results = prompt_events.pop(0)
                try:
                    for response in generate_response_stream_once(turn_prompt, messages, use_tools=use_tools):
                        if not raw and intermediate_results:
                            # FIXME move to conversation state
                            response.setdefault('intermediate_results', []).append(intermediate_results)
                            intermediate_results = None
                        response.setdefault('conversation_id', conversation_id)
                        # -- check for tool calls across (finish_reason == 'tool_calls)
                        # -- use_tools=True triggers tool choices, actual decision to run below
                        if tool_results := maybe_handle_tool_calls(response, messages):
                            tool_prompts, intermediate_results = tool_results
                            prompt_events.append((tool_prompts, messages, intermediate_results))
                            break  # for loop
                        # no tool calls, or all tool calls completed, yield response
                        yield response
                except Exception as e:
                    logger.exception(f'could not process response due to {e} in {conversation_id=}')
                    response = {"error": {"message": f"could not process response in {conversation_id=}"}}
                    prompt_events = []  # clear all pending events to end the response loop
                    yield response

            if turn_count >= max_turns:
                response = {"error": {"message": "maximum completion turns exceeded"}}
                yield response

        response_gen = generate_response_loop(prompt, messages, use_tools)
        return response_gen if stream else [response for response in response_gen][-1]

    def _do_complete(
        self, prompt, messages=None, conversation_id=None, data=None, stream=False, use_tools=False, raw=False, **kwargs
    ):
        conversation_id = conversation_id or uuid4().hex
        messages = messages if messages is not None else []
        kwargs.update(self.strategy.get('complete', {}))
        kwargs.update(stream=stream)
        # prepare template
        _template = self._prepare_template(self.template, data=data)
        template = (
            self.pipeline(
                method='template',
                prompt_message=prompt,
                messages=messages,
                template=self.template,
                conversation_id=conversation_id,
                **kwargs,
            )
            or _template
        )
        self.eval_guardrails(messages, 'prompt', conversation_id=conversation_id)
        if prompt and isinstance(prompt, str):
            # support direct text input
            prompt_message = {"role": "user", "content": prompt, "conversation_id": conversation_id}
            messages.insert(0, self._system_message(self.prompt, conversation_id=conversation_id))
            messages += [self._augment_message(prompt_message, documents=self.documents, template=template)]
        elif isinstance(prompt, dict):
            # support structured input
            # -- see OpenAI /chat/completions endpoint, the full body
            #    https://platform.openai.com/docs/api-reference/chat
            # -- assume prompt is a fully formed provider-compatible message,e.g. from a chat client
            messages.insert(0, self._system_message(self.prompt, conversation_id=conversation_id))
            if 'content' in prompt:
                # a single message as input
                prompt_message = prompt
                messages += [self._augment_message(prompt_message, documents=self.documents, template=template)]
            elif 'messages' in prompt:
                # list of messages as input
                messages[-1] = self._augment_message(messages[-1], documents=self.documents, template=template)
                prompt_message = messages[-1]
            else:
                raise ValueError('unknown input format, expected messages in prompt, got {prompt.keys()}')
            # extract tools provided by client
            # -- model-specified tools extend client tools
            # -- if we have own tools, tool choice is set by strategy
            self.client_tools = prompt.pop('tools', [])
        elif isinstance(prompt, list) and len(prompt) > 0:
            # support structured input, as messages
            # -- see OpenAI /chat/completions endpoint, "messages" parameter
            #    https://platform.openai.com/docs/api-reference/chat
            # -- assume prompt is a fully formed provider-compatible message,e.g. from a chat client
            messages.insert(0, self._system_message(self.prompt, conversation_id=conversation_id))
            # augment last message only
            if len(prompt) > 1:
                messages += prompt[:-1]
            messages += [self._augment_message(prompt[-1], documents=self.documents, template=template)]
            prompt_message = messages[-1]
        else:
            # raw prompt, assume messages contains the user prompt
            messages.insert(0, self._system_message(self.prompt, conversation_id=conversation_id))
            # augment last message only
            messages[-1] = self._augment_message(messages[-1], documents=self.documents, template=template)
            prompt_message = messages[-1]

        # prepare tools
        # -- tools are passed to the model whenever available
        if self.tools or self.client_tools:
            kwargs.update(
                tools=self.tools_specs(self.tools) + self.client_tools,
                tool_choice=self.strategy.get('tool_choice', 'auto'),
                parallel_tool_calls=self.strategy.get('parallel_tool_calls', False),
            )
        # prepare messages
        _default_messages = messages
        messages = (
            self.pipeline(
                method='prepare',
                prompt_message=prompt_message,
                messages=messages,
                template=template,
                conversation_id=conversation_id,
                **kwargs,
            )
            or _default_messages
        )
        # produce a response by calling the pipeline or the model
        self.eval_guardrails(messages, 'input', conversation_id=conversation_id)
        response = self.pipeline(
            method='complete',
            prompt_message=prompt_message,
            messages=messages,
            template=template,
            conversation_id=conversation_id,
            **kwargs,
        )
        # finally call the model provider, if needed
        self._log_events('conversation', conversation_id, prompt_message)
        start_time = datetime.now()
        response = response or self.provider.complete(messages=messages, model=self.model, **kwargs)

        def capture_tool_calls(
            response, prompt_message, response_message, use_tools=False, as_delta=False, chunks=None
        ):
            """capture toolcalls across stream messages to consolidate into a single, fully formatted toolcall

            Combines previously streamed 'tool_calls' messages into a properly formatted, combined tool call. This
            is because tool calls can be sent as partial specifications across several streamed messages

            See Also:
                - https://developers.openai.com/api/docs/guides/function-calling#streaming
                - https://www.perplexity.ai/search/718b5969-fce4-4ad6-bd4b-e1fe66de9d8e
            """
            tool_message = self._get_response_message(response_message)
            should_call = self._get_finish_reason(response) == 'tool_calls'
            if use_tools and should_call and self.tools:
                if chunks:
                    # consolidate previous chunks, if any
                    # -- in streaming mode, tool_calls can be sent in multiple chunks
                    # -- merge partial tool_calls by index, append values to existing keys
                    # -- e.g. { key: foo } may arrive as three deltas, { key: f }, { key: o }, { key: o }
                    tool_calls_map = {}
                    chunked_msgs = (self._get_response_message(c) for c in chunks)
                    chunked_calls = (c.get('tool_calls') for c in chunked_msgs if 'tool_calls' in c)
                    partial_calls = chain.from_iterable(c for c in chunked_calls)
                    for partial_call in partial_calls:
                        idx = partial_call.get('index', 0)
                        tool_calls_map.setdefault(idx, tool_message.get('tool_calls') or {})
                        # dict_merge(..., override=False) to append values
                        dict_merge(tool_calls_map[idx], partial_call, override=False)
                    # -- finalize tool call message
                    tool_calls = sorted(tool_calls_map.values(), key=lambda v: v.get('index'))
                else:
                    tool_calls = tool_message.get('tool_calls')
                if use_tools and tool_calls:
                    tool_calls = (
                        self.pipeline(
                            method='toolprepare',
                            prompt_message=prompt_message,
                            response_message=response_message,
                            messages=messages,
                            tool_calls=tool_calls,
                            template=template,
                            conversation_id=conversation_id,
                            **kwargs,
                        )
                        or tool_calls
                    )
                    response_message['tool_calls'] = tool_calls
                    self.eval_guardrails(messages + [response_message], 'action', conversation_id=conversation_id)
            return response, prompt_message, response_message

        def resolve_response(response, prompt_message, use_tools=False):
            """
            process a canonical provider response in openai /chat/completions format
            -- see https://github.com/TomzxCode/llm-message-specs/blob/main/02-openai-chat-completions.md
            """
            raw_response = response.to_dict() if hasattr(response, 'to_dict') else response
            if len(raw_response['choices']) == 0:
                # this should not happen per the protocol - if it does, simulate an empty delta
                raw_response['choices'].append({'message': {'content': None}})
            if 'error' in response:
                return (
                    response,
                    prompt_message,
                    {
                        "role": "system",
                        "content": response['error'].get('message', str(response['error'])),
                        "conversation_id": conversation_id,
                        "error": response['error'],
                    },
                    raw_response,
                )
            # always align the message format with resolve_chunk
            # -- not using a common function because chunk processed needs to consolidate across events
            if response['choices']:
                raw_message = self._get_response_message(response)
                response_message = {
                    "role": raw_message.get('role'),
                    'reasoning': raw_message.get('reasoning') or raw_message.get('reasoning_content'),
                    "content": raw_message.get('content'),
                    "conversation_id": conversation_id,
                    "tool_calls": raw_message.get('tool_calls'),
                    "finish_reason": response['choices'][0].get('finish_reason'),
                }
                response_message.setdefault('conversation_id', conversation_id)
                response, prompt_message, response_message = capture_tool_calls(
                    response, prompt_message, response_message, use_tools=use_tools
                )
            else:
                response_message = {}
            response_message = (
                self.pipeline(
                    method='process',
                    response_message=response_message,
                    prompt_message=prompt_message,
                    messages=messages,
                    template=template,
                    conversation_id=conversation_id,
                    **kwargs,
                )
                or response_message
            )
            self.eval_guardrails(messages + [response_message], 'response', conversation_id=conversation_id)
            raw_response['model'] = self.model
            return response, prompt_message, response_message, raw_response

        def resolve_chunk(response, chunk, chunks, prompt_message, consolidated_response, use_tools=False):
            """resolve a single chunk of a streamed response

            Args:
                response (OpenAIResponse): the full response object
                chunk (OpenAIResponseChunk): the current chunk of the response
                chunks (list): list of all chunks received so far
                prompt_message (dict): the prompt message used for this request
                consolidated_response (dict): the consolidated response so far
                use_tools (bool): whether to use tools in this response

            Returns:
                tuple: (response, prompt_message, response_message, raw_response)

                where:
                    response: the full response object
                    prompt_message: the prompt message used for this request
                    response_message: the response message as a dictionary (choices[0].delta)
                    raw_response: the raw response chunk as a dictionary

            """
            raw_response = chunk.to_dict() if hasattr(chunk, 'to_dict') else chunk
            # consolidate content
            content = ''.join(
                c['choices'][0]['delta'].get('content') or ''  # fmt:asis
                for c in chunks
                if c['choices']
            )
            reasoning = ''.join(
                c['choices'][0]['delta'].get('reasoning') or c['choices'][0]['delta'].get('reasoning_content') or ''
                for c in chunks
                if c['choices']
            )
            if chunk['choices']:
                content += str(chunk['choices'][0]['delta'].get('content') or '')
                reasoning += str(
                    chunk['choices'][0]['delta'].get('reasoning')
                    or chunk['choices'][0]['delta'].get('reasoning_content')
                    or ''
                )
                response_message = {
                    "role": chunk['choices'][0]['delta'].get('role'),
                    "delta": chunk['choices'][0]['delta'].get('content'),
                    'reasoning': reasoning,
                    "content": content,
                    "conversation_id": conversation_id,
                    "tool_calls": chunk['choices'][0]['delta'].get('tool_calls'),
                    "finish_reason": chunk['choices'][0].get('finish_reason'),
                }
                # response_message.update(consolidated)
                response_message.setdefault('conversation_id', conversation_id)
                response, prompt_message, response_message = capture_tool_calls(
                    chunk, prompt_message, response_message, use_tools=use_tools, as_delta=True, chunks=chunks
                )
                response_message = (
                    self.pipeline(
                        method='process',
                        response_message=response_message,
                        prompt_message=prompt_message,
                        messages=messages,
                        template=template,
                        conversation_id=conversation_id,
                        **kwargs,
                    )
                    or response_message
                )
                self.eval_guardrails(messages + [response_message], 'response', conversation_id=conversation_id)
            else:
                response_message = {}
            # consolidate response
            consolidated_response.update({'content': content, 'reasoning': reasoning})
            consolidated_response.update(response_message)
            chunks.append(raw_response)
            raw_response['model'] = self.model
            return response, prompt_message, response_message, raw_response

        if stream:
            chunks = []
            consolidated_response = {}
            # -- wrap generator in try/finally to ensure we capture consolidated response even if client aborts
            try:
                for chunk in response:
                    if len(chunks) == 0:
                        ttft_metric = (datetime.now() - start_time).total_seconds()
                        self._log_events('timings', conversation_id, ttft_metric, key='first_token')
                    try:
                        self._track_usage(chunk, conversation_id)
                        resolved = resolve_chunk(
                            response, chunk, chunks, prompt_message, consolidated_response, use_tools=use_tools
                        )
                    except Exception as e:
                        logger.warning(f"could not process chunk {chunk.get('id')} due to {e}", exc_info=True)
                        self._log_events(
                            'error', conversation_id, f'could not process stream chunk due to {e} {chunk=}'
                        )
                        response_message = {
                            'error': {'message': f'could not process stream chunk for {conversation_id=}'}
                        }
                        consolidated_response.update(response_message)
                        self.eval_guardrails(
                            messages + [consolidated_response], 'output', conversation_id=conversation_id
                        )
                        yield response, prompt_message, response_message, response_message
                    else:
                        self.eval_guardrails(
                            messages + [consolidated_response], 'output', conversation_id=conversation_id
                        )
                        yield resolved
            finally:
                # log consolidated response only
                if consolidated_response:
                    self._log_events('conversation', conversation_id, consolidated_response)
        else:
            try:
                ttft_metric = (datetime.now() - start_time).total_seconds()
                self._log_events('timings', conversation_id, ttft_metric, key='first_token')
                self._track_usage(response, conversation_id)
                resolved = resolve_response(response, prompt_message, use_tools=use_tools)
            except Exception as e:
                logger.warning(f"Could not process chunk {response.get('id')} due to {e}")
                self._log_events('error', conversation_id, [response])
                response_message = {'error': {"message": f'could not process chunk for {conversation_id=}'}}
                self.eval_guardrails(messages + [response_message], 'output', conversation_id=conversation_id)
                yield response, prompt_message, response_message, response_message
            else:
                response_message = resolved[2]
                self.eval_guardrails(messages + [response_message], 'output', conversation_id=conversation_id)
                yield resolved
            finally:
                self._log_events('conversation', conversation_id, self._get_response_message(response))

    def _parsed_completion(self, response):
        return response['choices'][0]['message'].get('content')

    def _prepare_template(self, template, data=None):
        _template = (template or '').format_map(safeformat(data or {}))
        return template

    def _get_response_message(self, response):
        # return the current response message or chunk
        if 'role' in response or 'error' in response:
            # that's already a message
            return response
        if response.get('choices'):
            if 'delta' in response['choices'][0]:
                message = response['choices'][0]['delta']
            else:
                message = response['choices'][0]['message']
        else:
            message = {}
        return message

    def _get_finish_reason(self, response):
        return (response.get('choices') or [response])[-1].get('finish_reason')

    def _has_tool_calls(self, response, implicit=False):
        message = self._get_response_message(response)
        finish_reason = self._get_finish_reason(response)
        tool_calls = message.get('tool_calls', [])
        return tool_calls if (finish_reason == 'tool_calls' or implicit) else False
