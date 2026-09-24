from mcp.server.mcpserver import MCPServer

server = MCPServer("test")
for path in ["/mcp", "/", ""]:
    print("PATH", repr(path))
    try:
        app = server.streamable_http_app(streamable_http_path=path, stateless_http=True, json_response=True, host="0.0.0.0")
        print("routes", [(getattr(r, "path", None), type(r).__name__) for r in app.routes])
        print("lifespan", app.router.lifespan_context)
    except Exception as exc:
        print("ERR", type(exc).__name__, exc)
