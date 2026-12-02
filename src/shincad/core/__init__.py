"""ShinCAD core: document, commands, undo, feature tree, parameters, save/load."""

from shincad.core.extra_features import register_extra_features
from shincad.core.feature_types import register_builtin_features
from shincad.core.pattern_features import register_pattern_features
from shincad.core.reference_features import register_reference_features
from shincad.core.routing_features import register_routing_features
from shincad.core.solid_features import register_solid_features

register_builtin_features()
register_reference_features()
register_solid_features()
register_pattern_features()
register_routing_features()
register_extra_features()
