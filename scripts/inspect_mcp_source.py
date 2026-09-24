import inspect
from mcp.server.mcpserver import MCPServer

for name in ["streamable_http_app", "run_streamable_http_async"]:
    value = getattr(MCPServer, name, None)
    print("===", name, "===")
    if value is None:
        print("missing")
    else:
        print(inspect.getsource(value))
