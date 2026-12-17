"""The ASGI applications that serve the Studio API in front of an upstream
host, and the opened notebook's views, shell, and workspace API to browsers.

They authenticate clients, authorize each operation against a grant,
forward stable requests as bytes, relay event streams frame by frame, and
dispatch Studio's own operations to the capabilities composed with them.
Each view's pages and API share an origin of the view's own, its session,
and the grant of the view's published manifest. The shell and the workspace
API have an origin and a session of their own, and the host surface a port
of its own.
"""
