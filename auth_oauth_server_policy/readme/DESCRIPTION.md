This addon adds administrator approval to the OAuth authorization server. Manual
clients are approved automatically; self-registered clients need approval unless
their Client ID Metadata Document belongs to an explicitly trusted auto-approval
domain. It reuses the original authorization and resource validation, and adapts
the approval and pending registration limits from OCA/ai#172.
