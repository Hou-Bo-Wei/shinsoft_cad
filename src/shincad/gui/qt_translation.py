"""Qt's own Traditional Chinese texts (context menus, standard buttons)."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QTranslator

_LOCALE = "zh_TW"
_MODULES = ("qtbase",)
_PROPERTY = "_shincad_qt_translators"


def install_qt_translations(app: QCoreApplication | None = None) -> bool:
    """Install the zh_TW Qt translations once per application; False if none was found."""
    app = app or QCoreApplication.instance()
    if app is None:
        return False
    if app.property(_PROPERTY):
        return True
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    translators: list[QTranslator] = []
    for module in _MODULES:
        translator = QTranslator(app)
        if translator.load(f"{module}_{_LOCALE}", folder):
            app.installTranslator(translator)
            translators.append(translator)
    app.setProperty(_PROPERTY, bool(translators))
    return bool(translators)
