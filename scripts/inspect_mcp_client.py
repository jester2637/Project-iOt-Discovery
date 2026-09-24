import inspect

try:
    from mcp.client.streamable_http import streamable_http_client
    print("client", streamable_http_client)
    print("sig", inspect.signature(streamable_http_client))
except Exception as exc:
    print("client error", type(exc).__name__, exc)

try:
    from mcp import ClientSession
    print("session", ClientSession)
    print("session init", inspect.signature(ClientSession))
    for name in ["initialize", "list_tools", "call_tool", "list_resources", "read_resource"]:
        value = getattr(ClientSession, name, None)
        print(name, inspect.signature(value) if value else None)
except Exception as exc:
    print("session error", type(exc).__name__, exc)
