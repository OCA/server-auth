On a server with multiple databases, select the database first by requesting
`/web/login?db=DATABASE`. Keep the resulting session cookie.

Send a JSON-RPC POST request to `/websocket/authenticate?db=DATABASE`
with the following parameters:

```json
{
  "jsonrpc": "2.0",
  "method": "call",
  "params": {
    "db": "DATABASE",
    "key": "WEBSOCKET_API_KEY"
  },
  "id": 1
}
```

The response contains `authenticated: true` and `bus_info` with the current
bus notification ID. Use the returned session cookie for the WebSocket
connection and the bus notification ID for the initial subscription.

The scoped cookie does not authenticate ordinary HTTP or RPC routes.
An ordinary RPC API key cannot be exchanged for this cookie.

Revoke the WebSocket key from the user's Security preferences. Treat the
session cookie as a credential and do not share or log it.
