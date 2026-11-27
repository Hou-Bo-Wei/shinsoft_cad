"""Interactive sketch editor (GUI side of the sketch engine).

``geometry2d``, ``workspace``, ``tools`` and ``dimensioning`` are pure Python
(no Qt, no VTK) so the editing logic is unit-testable with synthetic clicks.
``picking`` and ``render`` use VTK only; ``editor`` and ``panel`` use Qt.
"""
