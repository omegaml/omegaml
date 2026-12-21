Concepts in omega-ml for Generative AI
======================================

omega-ml's promise is to deliver complex AI workflows with minimal code. This is
achieved by providing a set of components that can be easily combined to create
powerful AI applications. The components are designed to be modular and reusable,
allowing users to mix and match according to requirements.

.. contents::
    :local:
    :depth: 1

Conversation model
------------------

A conversation model is a type of AI model that can generate new content based on
a given input, also known as a prompt. In omega-ml we can define a generative model
by specifying the URL to a model provider, the model name, and the model type (embedding model,
text or multi-modal model), and give these specifications a name to store in the model
repository.

While models can be used for generation of content or responses to user input, other models
are used to create embeddings. Embeddings are numerical representations of data that can be used
to compare and retrieve similar data. For example, a text embedding model can convert
a piece of text into a numeric representation (a vector), which can then be used to find similar
pieces of text.

In omega-ml both types of models are defined in the same way, namely by specifying the URL
to a model provider, the model name, and the model type.

.. versionchanged:: 0.18.1
    Conversation models are the drop-in replacement to (generative AI) text models in previous
    versions. Conversation models support multi-modal input and output (text, audio, speech, images),
    and can work with a wide range of open source and commercial model providers and backends.

Model Provider
--------------

A model provider is a service that hosts and serves AI models. omega-ml
provides a transparent interface to various model providers, allowing users to easily switch
between them without changing their code. This enables users to leverage the best models
available for their specific use cases.

omega-ml supports any provider offering a OpenAI-compatible set of APIs, specifically /completions,
/chat/completions, /embeddings, /audio/transcriptions, /audio/speech, /images/generations and
/images/edit. Other APIs can be supported using a custom Python model.

.. versionchanged:: 0.18.1
    added /audio/transcriptions, /audio/speech, /images/generations, /images/edit

Pipelines and Guardrails
------------------------

Every generative AI model in omega-ml is part of a pipeline, a sequence of steps
that are executed in order to process some part of the completion process. For example, the
steps include prompt preprocessing, model inference, and postprocessing. Each step in the pipeline
can adjust the input to the model, how the model is called, and process or modify the output
after inference.

A pipeline in omega-ml is simply a callable object attached to a model, that takes inputs and
returns an output. For example, the pipeline implement guardrails (content or security checks)
by checking the input and output to the model, and modifying it if necessary.

A guardrail in omega-ml represents a specific policy, implemented in code, that controls
the processing of model inference inputs, actions and outputs. While guardrails can use LLMs
as judges, their main advantage is that they are external to the model's processing loop and
cannot be accessed, changed or ignored by the LLM itself.

.. versionchanged:: 0.18.1
    guardrails are now first-class citizens, separate from pipelines

Documents storage
-----------------

Document storage is a key component of generative AI workflows, as it allows users to
store and retrieve documents which provide additional context to a model when completing a
user's input. Similarly to other transparent data access in omega-ml, we can define a
a document storage by providing the URL to a supported database, and storing this definition
in the dataset repository.

For a document storage to be useful, we also need an embedding model, which is a type of
a generative AI model that can convert documents into embeddings. These embeddings are then
stored in the document storage, allowing for efficient retrieval and comparison of documents.

Conversation history
--------------------

Conversation history is a key component of generative AI workflows, as it allows users
to store and retrieve the history of a conversation with a model. This is useful for
maintaining context and providing a more coherent experience for the user.

In omega-ml, conversation history is automatically stored in its database, and and can be
retrieved and used to inform the model's responses. This is particularly useful for chatbots
and other conversational agents, where maintaining context is crucial for providing relevant
responses across a longer conversation.

Tools
-----

Tools are a key component of generative AI workflows, as they allow users to extend the
functionality of their models and pipelines. A tool is some external functionality that
can be provided to a model, such as a database lookup, a custom function to calculate
a result, or a call to an external API. Tools can be used to augment the capabilities of a model,
whereby the model can call the tool to perform some action, and then use the result of that action
to inform its response to the user.

In omega-ml, tools are defined as a callable object that can be attached to a model and can
be called by the model during inference. Tool calls are processed as part of the pipeline in
order to modify the input to the tool, replace the tool call, or modify its output.

Assistants and Agents
---------------------

Assistants in omegaml are light-weight, user-specified agents that can act on a user's behalf,
by accessing user-specific documents, calling tools and providing answers. Technically assistants
are thin wrappers to conversation models and allow administrators to offer customizations of
the same model to different use case scenarios, such as specialised prompts, document libraries
or pipelines.

Agents provide an event-based harness that can use, and exchange messages with models, assistants
and other other agents. Agents manage state and keep a conversation history across multiple
interactions, and thus are well suited to implement long-running tasks that are not bound to
a user's presence. Agents can request human assistance to ensure "human-in-the-loop" requirements.

.. versionchanged:: 0.18.1
    added assistans and agents as first-class citizens that can be specified in code, enabling
    easier deployment and future extensibility.


Generative AI runtime and REST services
---------------------------------------

omegaml provides a customizable runtime to meet the specific resource and distribution
requirements of generative AI models. For example, in a corporate environment the runtime
can be configured to use a local model provider, such as vLLM or LocalAI, to ensure that
data is not sent to a third-party provider. The runtime can also be configured to use
autoscaling for scalability and high availability, and to automatically distribute
inference requests across multiple nodes.

Multi-model Repository
----------------------

It is often useful to configure multiple models, templates and pipelines to implement
different use case scenarios. For example, one generative AI model can be configured to
answer questions about a company's products, while another model can be configured to
provide guidances on human resources policies.

In omega-ml we can define multiple models, templates and pipelines in a single repository,
and then use these models in different workflows. This allows users to easily switch
between different models and pipelines, and to reuse them in different workflows.

OCI Repository Model Deployments
------------------------------

.. versionadded:: 0.18.0

AI models tend to be several GB in size, requiring specialized storage. OCI repositories, also
known as container/docker image repositories, are a perfect match. They have been built to
support arbitrary storage sizes efficiently and serve as a backbone for deployment to clusters.

omega-ml's model store provides transparent support for storing any model into a OCI repository.
This enables AI teams to use the same simplified approach to deploying customized AI models that
omega-ml provides for ML models, namely by saving the model to the omega-ml model store and using
the omega-ml runtime for training and inference. omega-ml transparently handles the storage,
distribution and runtime loading using a registered OCI repository.

Tracking and Monitoring
-----------------------

omega-ml provides a built-in model tracking and monitoring system. This works the same
way for all models, including generative AI models. The tracking system automatically logs
all interactions with a model, including the input, output, and any metadata associated with the
interaction. All interactions are stored to the model repository for later query and analysis.

All metrics provided by the LLM provider, such as token usage metrics, in addition to time-to-first-token metrics
(TTFT) are logged automatically when a model is tracked by an experiment.

.. versionchanged:: 0.18.1
    automatically track time to first token (TTFT), log consistently across all forms of invocation




