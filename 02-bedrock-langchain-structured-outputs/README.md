# AWS Bedrock + LangChain Structured Outputs

From the same platform's sovereign-deployment work (my authorship).
Wraps Meta Llama 3 8B/70B on AWS Bedrock via `langchain_aws.ChatBedrock`
with `.with_structured_output(schema)` returning validated Pydantic
instances; botocore retry `Config` for transport resilience.
`models_excerpt.py` holds the response schemas (enums + validators).

Context: part of an AWS migration I led (Bedrock evaluation, GPU
self-hosting of Llama 70B via Ollama on p3-class instances, RunPod
test rigs) for a data-sovereignty-constrained client.
