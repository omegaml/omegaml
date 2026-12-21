Assistants
==========

.. contents::
   :local:
   :depth: 1

.. _omegaml-assistants:

In OmegaMl, an **Assistant** is a high-level wrapper around a generative AI model that provides a
simplified, conversational interface. It manages conversation state, handles system prompts,
integrates with tools, and supports Retrieval-Augmented Generation (RAG) out of the box.


Key Components
--------------

An ``Assistant`` is initialized with the following configurable parameters:

.. list-table:: Assistant Configuration Parameters
   :widths: 20 80
   :header-rows: 1

   * - Parameter
     - Purpose
   * - ``model``
     - A registered LLM (e.g., OpenAI, OpenRouter, vLLM)
   * - ``prompt``
     - A system prompt (e.g., ``"You are a helpful assistant."``)
   * - ``documents``
     - A document store for RAG (e.g., pgvector)
   * - ``tools``
     - Callable functions the model can invoke
   * - ``pipeline``
     - Custom preprocessing/postprocessing logic
   * - ``guardrails``
     - Content/security checks on input and output
   * - ``strategy``
     - Additional processing strategy

How It Works
------------

1. Loading the Assistant
++++++++++++++++++++++++

The ``Assistant.load()`` method retrieves the underlying ``ConversationModel`` from the model store:

.. code-block:: python

    def load(self):
        self._model = self._model or om.models.get(
            self.model,
            data_store=om.datasets,
            tracking=getattr(self, 'tracking', None),
            **subdict_except(self.specs, ['model', 'tracking']),
        )
        self.conversation_id = getattr(self, 'conversation_id', None)

2. Conversation State Management
++++++++++++++++++++++++++++++++

Each assistant instance tracks a ``conversation_id``:

.. code-block:: python

    def reset(self):
        self.conversation_id = uuid.uuid4().hex
        return self.conversation_id

This ensures conversation history is isolated per session.

3. Generating Completions
+++++++++++++++++++++++++

The core interaction method is ``complete()``:

.. code-block:: python

    def complete(
        self, prompt, messages=None, conversation_id=None,
        stream=False, use_tools=True, agentic=False, **kwargs
    ):
        self.initialize(load=True)
        self.conversation_id = conversation_id or self.conversation_id or self.reset()
        resp = self._model.complete(
            prompt,
            messages=messages,
            conversation_id=self.conversation_id,
            stream=stream,
            use_tools=use_tools,
            agentic=agentic,
            **kwargs,
        )
        return resp

The completion process works as follows:

* **Prompt preprocessing**: The ``template`` (system prompt) is applied.
* **RAG**: If ``documents`` are configured, the prompt is used to query the document store,
  and relevant documents are injected into the context.
* **Tool calling**: If ``use_tools=True`` and tools are registered, the model can invoke them.
* **Agentic mode**: If ``agentic=True``, the model can iteratively call tools and re-respond.
* **Conversation history**: Responses are automatically stored and retrieved for subsequent turns.

4. Retrieving Conversation History
++++++++++++++++++++++++++++++++++

.. code-block:: python

    def conversation(self, conversation_id=None, raw=False, **filter):
        self.initialize(load=True)
        conversation_id = conversation_id or self.conversation_id
        return self._model.conversation(conversation_id=conversation_id, raw=raw, **filter)

This fetches the full message history for a given conversation.

5. Tracking / Stats
+++++++++++++++++++

.. code-block:: python

    @property
    def stats(self):
        return self._model.tracking.stats

All interactions are automatically logged to OmegaMl's tracking system for monitoring and auditing.

Backend Architecture
--------------------

The ``AssistantBackend`` bridges the ``Assistant`` class and OmegaMl's model store:

.. code-block:: python

    class AssistantBackend(ConversationModelBackendMixin, SpecsBackend):
        KIND = 'genai.assistant'
        SPECS_CLASS = Assistant

It inherits from:

* ``ConversationModelBackendMixin`` -- handles input resolution, result preparation, and the core
  ``complete()`` method that delegates to the ``ConversationModel``.
* ``SpecsBackend`` -- provides metadata and spec management (the ``__init__`` arguments such as
  ``model``, ``template``, ``documents``, etc.).

Pipeline / Guardrails
-------------------------

If a custom ``pipeline`` is provided, it intercepts the following stages of the completion process:

.. list-table:: Pipeline Steps
   :widths: 20 80
   :header-rows: 1

   * - Step
     - Description
   * - ``template``
     - Generate the system prompt template
   * - ``prepare``
     - Assemble messages (template + prompt + RAG context) before sending to the model
   * - ``process``
     - Post-process the model's raw output
   * - ``toolcall``
     - Process tool call requests from the model
   * - ``toolresult``
     - Process tool execution results before sending back to the model

This makes the Assistant highly extensible: you can implement guardrails, logging, custom
formatting, or leverage third-party code and frameworks.

Typical Usage Pattern
-------------------------

.. code-block:: python

    import omegaml as om
    from omegaml.backends.genai.assistant import Assistant

    # 1. Register an LLM model
    om.models.put('openai+https://YOUR_APIKEY@openrouter.ai/api/v1;model=qwen3.6', 'myllm')

    # 2. Register a tool
    def calculate_sum(numbers:str):
        return sum(map(int, numbers.split(',')))

    om.models.put(calculate_sum, 'tools/sum_tool')

    # 3. Create the assistant
    assistant = Assistant(model='myllm',
                          prompt='You are a helpful math assistant.',
                          tools=['tools/sum_tool'])
    om.models.put(assistant, 'assistants/calculator')

    # 4. Interact
    assistant = om.models.get('assistants/calculator')
    response = assistant.complete('What is the sum of 7, 9, 24?')
    print(response['content'])
    > The sum of 7, 9, and 24 is 40.
