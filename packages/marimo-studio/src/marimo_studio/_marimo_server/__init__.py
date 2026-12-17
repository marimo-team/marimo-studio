"""Studio inside marimo's editor, as an extension of marimo's server.

marimo's server loads `extension.lifespan` and `extension.middleware` from
the entry point groups `marimo.server.asgi.lifespan` and
`marimo.server.asgi.middleware`. `compose` assembles the dock from Studio's
adapters, `runtime` owns Studio for the server's notebooks, `registry` their
compositions, `dock` the requests on marimo's origin, and `server` what
Studio reads from marimo's application.
"""
