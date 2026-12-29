On a server with multiple databases, select the database first by requesting
`/web/login?db=DATABASE`. Keep the anonymous session cookie.

Send `Authorization: Bearer WEBSOCKET_API_KEY` in the opening HTTP request
to `/websocket`. The key is also accepted by the WebSocket notification
polling and closure endpoints.

A client that persists the notification cursor can obtain the current bus ID
before opening the socket by sending a JSON-RPC POST to
`/websocket/peek_notifications` with the same Authorization header:

```json
{
  "jsonrpc": "2.0",
  "method": "call",
  "params": {"channels": [], "last": null, "is_first_poll": true},
  "id": 1
}
```

For an authenticated WebSocket key the response includes `last_id`.
Use it as the initial cursor if no saved cursor exists.

The session remains anonymous on ordinary HTTP or RPC routes. An ordinary
RPC key does not authenticate WebSocket subscriptions.

Revoke the key from the user's Security preferences and disconnect the client.
Do not share or log the key.
