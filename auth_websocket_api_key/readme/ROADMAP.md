- A directly handled WebSocket may still receive notifications after its key
  is revoked, until the connection is closed or processes another event.
  Disconnect the client when revoking its key.
