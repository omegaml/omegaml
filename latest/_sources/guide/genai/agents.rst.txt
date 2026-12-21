Event Agents
============

.. contents::
   :local:
   :depth: 1

.. _omegaml-event-agents:

In omega-ml, an **EventAgent** is a persistent, stateful agentic system that coordinates LLM inference,
tool execution, inter-agent communication, and human-in-the-loop handoffs. Unlike simple conversational
assistants, event agents maintain a **state machine** that survives across invocations, tracking pending
actions, deferred responses, and full conversation history.


Agent as a State Machine
------------------------

An event agent operates on a **state machine** with the following states:

.. list-table:: Agent Lifecycle States
   :widths: 25 75
   :header-rows: 1

   * - State
     - Description
   * - ``inception``
     - Initial state; the agent has not yet processed any prompt.
   * - ``processing``
     - The agent is actively calling the model for completion.
   * - ``awaiting``
     - The agent has issued deferred actions (tool calls, sub-agent invocations, or human requests)
       and is waiting for responses.
   * - ``done``
     - All actions are resolved and the agent has a final output.
   * - ``terminated``
     - The agent session has been cleaned up.

Each agent is identified by a unique ``sessionid`` and may optionally carry a user-assigned ``name``.

Configuration Parameters
------------------------

The ``EventAgent`` is initialized with the following parameters:

.. list-table:: EventAgent Configuration
   :widths: 20 80
   :header-rows: 1

   * - Parameter
     - Description
   * - ``name``
     - Optional user-provided name; defaults to a UUID hex string.
   * - ``sessionid``
     - Optional session identifier; auto-generated if not provided.
   * - ``model``
     - The registered LLM model (e.g., ``'llm'``).
   * - ``context``
     - An optional dictionary of extra context carried across invocations.
   * - ``tracking``
     - An ``OmegaSimpleTracker`` instance for persistence; auto-created from
       ``om.runtime.experiment(self.name)`` if omitted.
   * - ``memory``
     - Name of the episode memory dataset; defaults to the agent ``name``.

Core Lifecycle
--------------

1. Initialization
+++++++++++++++++

The ``initialize()`` method sets up the agent's internal state dictionary:

.. code-block:: python

    def initialize(self, load=False, **kwargs):
        self.sessionid = self.sessionid or uuid4().hex
        self.name = self.name or uuid4().hex
        self.memory = self.memory or self.name
        self.context = {
            'id': self.sessionid,
            'name': self.name,
            'model': self.model,
            'memory': self.memory,
            'state': 'inception',
            'history': [],
            'actions': [],
            'inputs': [],
            'response': None,
        }
        self.load() if load else None

The ``context`` dictionary carries all agent state and is persisted to the tracking store after
every state change via the ``save()`` method.

2. Loading Resources
++++++++++++++++++++

The ``load()`` method resolves the underlying ``ConversationModel``, sets up **EpisodeMemory**,
and registers built-in **handoff tools**:

.. code-block:: python

    def load(self):
        import omega-ml as om
        if self.tracking is None:
            self.tracking = om.runtime.experiment(self.name)
        # restore context from tracking if this is a resumed session
        if self.sessionid:
            data = self.tracking.data(event='agent:session', key=self.sessionid)
            self.context = data.iloc[-1]['value'] if data is not None and not data.empty else self.context
        # load the model and register handoff tools
        if self._model is None:
            self._model = om.models.get(self.model, data_store=om.datasets)
            self._model.tools.append(self.handoff_to_agent)
            self._model.tools.append(self.handoff_to_human)
        # set up episode memory
        if self._memory is None:
            self.context.setdefault('memory', self.name)
            self._memory = EpisodeMemory(self.context.get('memory'),
                                         data_store=self._model.data_store)
            self._model.tools.append(self._memory.memory_tool)

Three built-in tools are **always** registered on the model:

* ``handoff_to_agent(agent, prompt)`` -- delegates to a sub-agent.
* ``handoff_to_human(prompt)`` -- hands off to a human operator.
* ``memory_tool(op, scope, title, item, tags)`` -- add, get, list, or wipe remembered facts
  via ``EpisodeMemory``.

3. Invoking the Agent
+++++++++++++++++++++

The entry point is ``invoke()``:

.. code-block:: python

    def invoke(self, prompt, conversation_id=None, raw=False, **kwargs):
        self.initialize(sessionid=conversation_id or self.sessionid, load=True)
        if self.context['state'] in 'awaiting':
            # resume from a previous awaiting state
            self.handle_deferred_actions()
            for action, response in self.iter_responses():
                message = self.invoke_one(response, conversation_id=self.sessionid)
                self.update_action_state(action, 'processed')
        elif self.context['state'] == 'inception':
            # fresh start with system prompt prepended
            system_prompt = dedent('''
            you are an agentic AI assistant
            ''')
            prompt = f'{system_prompt}\n\n{prompt}'
            message = self.invoke_one(prompt, conversation_id=self.sessionid, raw=raw, **kwargs)
        else:
            message = self.invoke_one(prompt, conversation_id=self.sessionid, raw=raw, **kwargs)
        self.save()
        return message if not raw else message

The method branches on the current state:

* **``inception``** -- prepends a system prompt and makes the first model call.
* **``awaiting``** -- resolves pending deferred actions (tool calls or sub-agent invocations),
  feeds the responses back into the model, and continues processing.
* **other** -- makes a standard model call.

4. Processing a Single Model Call
+++++++++++++++++++++++++++++++++

``invoke_one()`` sends a prompt to the model and processes the response:

.. code-block:: python

    def invoke_one(self, prompt, conversation_id=None, raw=False, **kwargs):
        self.context['state'] = 'processing'
        self.context['conversation_id'] = conversation_id
        resp = self._model.complete(prompt, conversation_id=conversation_id,
                                    raw=True, use_tools=False)
        message = resp['choices'][0]['message']
        self.context['history'].append({'input': prompt, 'response': message})
        self.context['response'] = message

        tool_calls = message.get('tool_calls')
        if tool_calls:
            for toolcall in tool_calls:
                self.handoff_to_tool(toolcall)
        else:
            self.context['state'] = 'done'
            self.context['final_output'] = message.get('content')
        return resp if raw else message

If the model returns **tool calls**, each triggers ``handoff_to_tool()``, which creates a
**deferred action** of type ``tool:call``. Otherwise, the state is set to ``done``.

Deferred Actions
----------------

Deferred actions are the core mechanism by which an event agent stalls for external input
(tool results, sub-agent responses, or human input) and resumes later.

An action record has the following structure:

.. code-block:: python

    action = {
        'op': 'tool:call',       # or 'agent:invoke' or 'human:ask'
        'sessionid': self.sessionid,
        'actionid': uuid4().hex,
        'state': 'pending',      # 'pending' | 'responded' | 'processed' | 'terminated'
        'params': {...},         # tool call dict or sub-agent parameters
    }

Actions are created through the following handoff methods:

1. **Tool Handoff**
+++++++++++++++++++

.. code-block:: python

    def handoff_to_tool(self, toolcall):
        self.add_deferred_action('tool:call', toolcall)
        return "awaiting tool response"

2. **Sub-Agent Handoff**
++++++++++++++++++++++++

.. code-block:: python

    def handoff_to_agent(self, agent, prompt):
        self.add_deferred_action('agent:invoke', dict(agent=agent, prompt=prompt))
        return f"waiting {agent} agent response"


This launches a new ``EventAgent(name=params.get('name'), model=self.model)`` and calls
``subagent.invoke(params.get('prompt'))``, then feeds the result back as a deferred response.

3. **Human Handoff**
++++++++++++++++++++

.. code-block:: python

    def handoff_to_human(self, prompt, **kwargs):
        self.add_deferred_action('human:ask', dict(prompt=prompt))
        return "awaiting human response"


Currently a stub; in practice the ``human:ask`` action must be handled externally
(e.g., by a UI or worker) and the response injected via ``add_deferred_response()``.

Resolving Actions
+++++++++++++++++

When the agent is re-inoked with ``state='awaiting'``, the ``handle_deferred_actions()`` method
processes all pending actions:

.. code-block:: python

    def handle_deferred_actions(self):
        for action in self.iter_actions(pending=True):
            op = action.get('op')
            params = action.get('params')
            if op == 'tool:call':
                results, tool_prompts = self._model._call_tools([params], self.sessionid)
                for prompt in tool_prompts:
                    self.add_deferred_response(action, prompt)
            if op == 'agent:invoke':
                subagent = EventAgent(name=params.get('name'), model=self.model)
                message = subagent.invoke(params.get('prompt'))
                self.add_deferred_response(
                    action,
                    {'role': 'user',
                     'content': f'agent:{subagent.name} response:' + message.get('content')}
                )
            # human:ask -- handled externally

Each completed action generates a **deferred response** via ``add_deferred_response()``, which
stores the ``(action, response)`` pair and sets the agent state back to ``awaiting`` so that
``invoke()`` can continue processing with ``iter_responses()``.

Episode Memory
--------------

Each agent is equipped with an ``EpisodeMemory`` instance that provides a persistent tool for
storing and retrieving factual knowledge. The memory tool is registered automatically on the
model and supports four operations:

.. list-table:: EpisodeMemory Operations
   :widths: 15 85
   :header-rows: 1

   * - Operation
     - Description
   * - ``add``
     - Store a fact with scope (``'sessionid'`` or ``'agent'``), a title, the item text, and optional tags.
   * - ``get``
     - Retrieve items filtered by scope, title substring, or tags.
   * - ``list``
     - List all matching entries with scope, title, and tags.
   * - ``wipe``
     - Delete entries by scope/title/tags.

The memory tool signature is:

.. code-block:: python

    memory_tool(op='add', scope='sessionid', title='meeting notes',
                item='The deadline is Friday.', tags=['deadline','meeting'])

Memory items are scoped either to the **current session** (``'sessionid'``) or to the **agent**
across sessions (``'agent'``).

Session Persistence
-------------------

All agent state is persisted to omega-ml's **tracking** store after every state transition:

.. code-block:: python

    def save(self):
        with self.tracking:
            self.tracking.log_event('agent:session', self.sessionid, self.context)

The tracking record uses ``event='agent:session'`` and ``key=self.sessionid``. When an agent is
re-loaded with the same ``sessionid``, the last tracked context is restored, enabling the agent
to pick up exactly where it left off.

Listing Sessions
++++++++++++++++

``sessions()`` returns all tracked sessions for the agent:

.. code-block:: python

    def sessions(self, raw=False, load=False):
        data = self.tracking.data(event='agent:session', run='*')
        agents = (
            EventAgent(model=self.model, name=self.name, sessionid=sid, load=load)
            for sid in data['key'].unique()
        )
        return data.to_dict('records') if raw else list(agents)

Background Processing
---------------------

For fully autonomous agents, omega-ml provides a utility function ``process_pending_agents()``
that iterates over in-memory sessions, resolves ``human:ask`` prompts via ``input()``, and
continues execution until all agents reach ``'done'`` or ``'terminated'``:

.. code-block:: python

    def process_pending_agents():
        for sessionid, context in AGENT_SESSIONS.items():
            if context['state'] == 'awaiting':
                for op, content, request in context['actions']:
                    data = input('? ')  # human input
                    context['inputs'].append(data)
                context['actions'] = []
            agent = EventAgent(sessionid)
            agent.invoke('continue')
            if context['state'] == 'terminated':
                continue

In production this function is typically replaced by a scheduled task or message queue
consumer.

Typical Usage Pattern
---------------------

.. code-block:: python

        import omegaml as om
        from omegaml.backends.genai.eventagent import EventAgent

        # 1. Register an LLM model
        om.models.put('openai+https://YOUR_APIKEY@openrouter.ai/api/v1;model=qwen3.6', 'myllm')

        # 2. Define a custom tool
        def weather(city:str):
            return f"The weather in {city} is 22°C and sunny."

        om.models.put(weather, 'tools/weather')

        # 3. Create and invoke the event agent
        agent = EventAgent('advisory', model='myllm', tools=['tools/weather'])
        om.models.put(agent, 'agents/advisory')

        # First invocation -- agent processes the prompt
        agent = om.models.get('agents/advisory')
        result = agent.invoke('What is the weather in Paris? Remember this fact.')
        print(result)

        # Second invocation -- agent resumes and processes tool call and sends response to model
        result = agent.invoke('What was the weather in Paris?')
        print(result['content'])

        # Third invocation -- agent resumes and processes tool call and sends response to model
        result = agent.invoke('What was the weather in Paris?')
        print(result['content'])

        # List all sessions
        sessions = agent.sessions()
        for session in sessions:
            print(session)


State Transition Diagram
------------------------

.. code-block::

    inception
       |
       |  invoke(prompt)
       v
    processing  <------  awaiting
       |      (model returns tool calls) ^
       |   |                             |
       v   |                             |
    done   |  handle_deferred_actions()  |
           |  (tool/agent/human resolve) |
           +-----------------------------+


* Arrows from **awaiting** back to **processing** represent the ``invoke('continue')`` and
   ``handle_deferred_actions()`` cycle.

* Once **done**, the agent stores ``final_output`` and no further action is pending.

Relationship to Assistants
--------------------------

Event agents are a **superset** of the ``Assistant`` class:

* **Assistant** -- simple conversational wrapper with RAG and tool support; single-turn or
  short multi-turn conversations with no persistent action queue.
* **EventAgent** -- full agentic system with a persistent state machine, deferred action queue,
  inter-agent delegation, human handoff, and cross-session memory via ``EpisodeMemory``.

Use ``Assistant`` for chat-style bots; use ``EventAgent`` for multi-step agentic workflows that
require tool execution, sub-agent delegation, or human-in-the-loop coordination.

