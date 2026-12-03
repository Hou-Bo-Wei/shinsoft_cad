"""標準件庫: parametric standard parts (ISO screws, bolts, nuts, washers, bearings, pins) generated on demand."""

from shincad.stdparts.catalog import STANDARDS, StdPart, StdSpec, all_standards, get_standard, parse_size
from shincad.stdparts.generate import MateFaces, build_part, cache_dir, ensure_part, mate_faces, spec_of

__all__ = [
    "MateFaces",
    "STANDARDS",
    "StdPart",
    "StdSpec",
    "all_standards",
    "build_part",
    "cache_dir",
    "ensure_part",
    "get_standard",
    "mate_faces",
    "parse_size",
    "spec_of",
]
