# MCP Server (FastMCP, Streamable HTTP)

From a consumer AI product I'm building (private beta, concept
undisclosed; this exhibit shows capabilities only). A hand-written MCP
server exposing 5 tools, 3 resources, and 3 prompts over stateless
Streamable HTTP, with: bearer-token auth resolution (bcrypt-verified
keys), per-tool rate limiting (60/min read, 5/min write),
`readOnlyHint` annotations so clients confirm writes, and BFS graph
traversal for the related-content tool.
