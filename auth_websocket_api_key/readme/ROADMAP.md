- Investigate whether passing an authorization header directly to the
  WebSocket is compatible with both Odoo's direct WebSocket handling and the
  notification polling endpoints used by Odoo.sh.
- A directly handled WebSocket may still receive notifications after its key
  is revoked, until the connection is closed or processes another event.
  Disconnect the client when revoking its key.
