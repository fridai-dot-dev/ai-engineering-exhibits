# Golden-QA Eval Loop (evals as ship gates)

The eval harness my demo chatbots must pass before deploy: replays
multi-turn cases against the chat API, reasserts SSE-assembled answers
against must/mustNot regexes and a word cap; global mustNot guards
catch leaked chain-of-thought, provider/model-name leaks, and "As an
AI". `--base` re-runs the full suite against the live URL post-deploy.
Ship gates recorded in git history (33/33 required to go live).
`golden-qa.sample.json` is the template's fictional-client sample set.
