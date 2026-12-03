import sys
from pathlib import Path

# the assembly test helpers (assembly_helpers, wave_v_helpers) live next to the assembly tests
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))
