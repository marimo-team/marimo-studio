"""The application behind the workspace API.

`Development` keeps a notebook's views built and served while the gateway
runs: it watches their build inputs, rebuilds what changed, swaps each
view's served publication, and publishes every change on its `Feed`.
`Authoring` performs the API's operations over Studio's authoring services
and that loop. The gateway serves both over HTTP.
"""
