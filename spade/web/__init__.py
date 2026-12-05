"""
The web interface of an agent.

* :class:`~spade.web.app.WebApp` (``agent.web``): the web server and the routes of
  the developer.
* :class:`~spade.web.dashboard.AgentDashboard` (``agent.web.dashboard``): the pages
  of the agent.
* :class:`~spade.web.rendering.TemplateRenderer` (``agent.web.renderer``): the
  Jinja2 templates.

They are imported here too (``from spade.web import WebApp``).
"""

# explicit re-exports ("as"): without __all__, autodoc documents each class once
from .app import WebApp as WebApp
from .app import unused_port as unused_port
from .dashboard import AgentDashboard as AgentDashboard
from .rendering import WEBAPP_KEY as WEBAPP_KEY
from .rendering import Handler as Handler
from .rendering import TemplateRenderer as TemplateRenderer
from .rendering import with_json as with_json
from .rendering import with_template as with_template
