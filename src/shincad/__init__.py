__version__ = "0.1.0"

from shincad import _plugins

# Optional feature packages register here and load lazily on first
# feature-type lookup (see shincad._plugins).  Never import them eagerly:
# lightweight entry points like shincad.llm must stay free of cadquery.
_plugins.register_provider("shincad.sketch")
# Sheet metal (鈑金): ``sheet_metal`` / ``edge_flange`` (core) and the sketch-based ``base_flange`` / ``sketched_bend``.
_plugins.register_provider("shincad.core.sheetmetal_features")
_plugins.register_provider("shincad.sketch.sheetmetal_features")
# Wave AA: hem and closed corner (the miter flange comes with shincad.sketch.sheetmetal_features).
_plugins.register_provider("shincad.core.sheetmetal_more_features")
# Wave AB: imported bodies, multibody editing and direct face editing (split_body needs sketches).
_plugins.register_provider("shincad.core.body_features")
_plugins.register_provider("shincad.sketch.split_features")
# Wave AC: 3D sketch (sketch3d) and weldments (structural members, trim/extend, end caps, gussets, cut list).
_plugins.register_provider("shincad.sketch3d")
_plugins.register_provider("shincad.core.weldment_features")
# Wave AE: cosmetic thread, modeled thread and replace face.
_plugins.register_provider("shincad.core.thread_features")
_plugins.register_provider("shincad.core.face_replace_features")

# Wave AD: surfaces (曲面): surface bodies, trim / knit / thicken / cut with a surface.
_plugins.register_provider("shincad.core.surface_features")
_plugins.register_provider("shincad.sketch.surface_features")

# Wave AI: wrap and split line (sketch-based), scale and flex (core).
_plugins.register_provider("shincad.sketch.wrap_features")
_plugins.register_provider("shincad.core.scale_features")

# Wave AJ: sheet-metal forming tools / convert / unfold / fold, custom-profile edge flange, and mold tools.
_plugins.register_provider("shincad.core.sheetmetal_forming_features")
_plugins.register_provider("shincad.core.sheetmetal_convert_features")
_plugins.register_provider("shincad.sketch.sheetmetal_profile_features")
_plugins.register_provider("shincad.core.mold_features")
_plugins.register_provider("shincad.sketch.mold_features")

# Wave AM: 結合參考 (mate reference) feature of parts.
_plugins.register_provider("shincad.assembly.mate_ref_features")
