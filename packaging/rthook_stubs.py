"""PyInstaller runtime hook: stand-ins for packages that CadQuery imports but ShinCAD never calls.

``import cadquery`` unconditionally imports ``casadi`` (CadQuery's assembly constraint solver) and
``nlopt`` (its sketch solver).  ShinCAD only uses CadQuery's shapes and booleans, so the build
leaves both packages out (~25 MB) and these stubs make the import succeed.  Using one of them
raises a clear error instead of a confusing AttributeError.

``import cadquery`` also loads OCP.IVtkOCC, which needs a module called ``vtk`` (the aggregator that
imports every VTK module, ~200 MB of DLLs).  The build leaves it out; ``install_mini_vtk`` registers
a ``vtk`` module holding just the core and data-model classes, which is all OCP's VTK bridge needs.
"""

import importlib
import sys
import types

_STUBBED = ("casadi", "nlopt")


class _Unavailable:
    """Placeholder for any attribute of a stubbed package: importable, annotatable, never callable."""

    def __init__(self, path: str) -> None:
        self._path = path

    def __getattr__(self, name: str) -> "_Unavailable":
        if name.startswith("__"):
            raise AttributeError(name)
        return _Unavailable(f"{self._path}.{name}")

    def __getitem__(self, item: object) -> "_Unavailable":
        return self

    def __call__(self, *args: object, **kwargs: object) -> object:
        raise RuntimeError(f"{self._path} is not part of this ShinCAD build")


def install() -> None:
    for name in _STUBBED:
        if name in sys.modules:
            continue
        module = types.ModuleType(name)
        module.__dict__["__getattr__"] = lambda attr, _name=name: _Unavailable(f"{_name}.{attr}")
        module.__file__ = f"<stub {name}>"
        sys.modules[name] = module


def install_mini_vtk() -> None:
    if "vtk" in sys.modules:
        return
    module = types.ModuleType("vtk")
    for source_name in ("vtkmodules.vtkCommonCore", "vtkmodules.vtkCommonDataModel"):
        source = importlib.import_module(source_name)
        for attr in dir(source):
            if not attr.startswith("__"):
                setattr(module, attr, getattr(source, attr))
    sys.modules["vtk"] = module


install()
install_mini_vtk()
