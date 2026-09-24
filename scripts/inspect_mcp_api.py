import inspect
from mcp.server.mcpserver import MCPServer

print("MCPServer", MCPServer)
print("INIT", inspect.signature(MCPServer))
for name in ["tool", "resource", "prompt", "run", "streamable_http_app", "sse_app", "asgi_app"]:
    value = getattr(MCPServer, name, None)
    if value is None:
        print(name, None)
    else:
        try:
            sig = inspect.signature(value)
        except Exception:
            sig = "?"
        print(name, value, sig)
