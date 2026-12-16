"""WebSocket routing for the opp workbench.

The workspace is in the path: `OppConsumer` authorizes against it and scopes
its group and edit buffer by it (docs/architecture/realtime.md § OppConsumer).
"""
from django.urls import re_path

from .consumers import OppConsumer

websocket_urlpatterns = [
    re_path(
        r"^ws/w/(?P<workspace_slug>[^/]+)/opps/(?P<slug>[^/]+)/runs/(?P<run_id>[^/]+)/$",
        OppConsumer.as_asgi(),
    ),
    re_path(
        r"^ws/w/(?P<workspace_slug>[^/]+)/opps/(?P<slug>[^/]+)/$",
        OppConsumer.as_asgi(),
    ),
]
