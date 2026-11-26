__version__ = "0.1.0"

from shincad import _plugins

# Optional feature packages register here and load lazily on first
# feature-type lookup (see shincad._plugins).  Never import them eagerly:
# lightweight entry points like shincad.llm must stay free of cadquery.
_plugins.register_provider("shincad.sketch")
