"""Left pane of the window: SolidWorks' FeatureManager / PropertyManager / parameter tabs.

The 特徵管理員 tab holds the design tree. While a feature form or a sketch is open, the
PropertyManager replaces the tree in this pane (the 屬性管理員 tab is raised and the tree
moves to a small fly-out in the graphics area, see ``flyout_tree``); closing the form brings
the tree back.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QTabWidget, QTreeWidget, QVBoxLayout, QWidget

from shincad.gui.scroll_stack import ScrollStack

FEATURE_MANAGER = "特徵管理員"
PROPERTY_MANAGER = "屬性管理員"
PARAMETERS = "參數"
CONFIGURATION_MANAGER = "組態管理員"
IDLE_TEXT = "選取特徵或開啟特徵／草圖時，\n這裡會顯示屬性管理員。"


class LeftPane(QWidget):
    """Tab strip with the feature tree, the property manager pages and the global parameters."""

    def __init__(
        self, tree: QTreeWidget, parameters: QWidget, configurations: QWidget | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.tree = tree
        self.parameters = parameters
        self.configurations = configurations
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs)

        self.tree_page = QWidget()
        self.tree_layout = QVBoxLayout(self.tree_page)
        self.tree_layout.setContentsMargins(0, 0, 0, 0)
        self.tree_layout.addWidget(tree)
        self.tabs.addTab(self.tree_page, FEATURE_MANAGER)

        self.property_stack = ScrollStack()  # tall forms scroll, so the window can be as low as 720 px
        idle = QLabel(IDLE_TEXT)
        idle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        idle.setStyleSheet("color: #7a7a7a;")
        self.idle_page = idle
        self.property_stack.addWidget(idle)
        self.tabs.addTab(self.property_stack, PROPERTY_MANAGER)
        if configurations is not None:  # SolidWorks order: feature, property, configuration manager
            self.tabs.addTab(configurations, CONFIGURATION_MANAGER)
        self.tabs.addTab(parameters, PARAMETERS)
        self.tabs.setTabEnabled(1, False)
        self._tree_in_pane = True

    # -- pages ---------------------------------------------------------------------------------

    def add_property_page(self, widget: QWidget) -> None:
        """Register a PropertyManager page (the feature form, the sketch panel)."""
        self.property_stack.addWidget(widget)

    @property
    def property_manager_open(self) -> bool:
        return self.tabs.isTabEnabled(1)

    def _configurations_enabled(self, enabled: bool) -> None:
        if self.configurations is not None:
            self.tabs.setTabEnabled(self.tabs.indexOf(self.configurations), enabled)

    def current_page(self) -> QWidget:
        return self.property_stack.currentWidget()

    def current_tab(self) -> str:
        return self.tabs.tabText(self.tabs.currentIndex())

    def show_property_manager(self, page: QWidget) -> None:
        """The PropertyManager ``page`` replaces the feature tree."""
        self.property_stack.setCurrentWidget(page)
        self.tabs.setTabEnabled(1, True)
        self.tabs.setTabEnabled(0, False)
        self._configurations_enabled(False)  # switching configuration under an open form would change the data it edits
        self.tabs.setCurrentIndex(1)

    def show_feature_manager(self) -> None:
        """Back to the design tree."""
        self.property_stack.setCurrentWidget(self.idle_page)
        self.tabs.setTabEnabled(0, True)
        self.tabs.setCurrentIndex(0)
        self.tabs.setTabEnabled(1, False)
        self._configurations_enabled(True)

    # -- the tree moves to the fly-out while a form is open -----------------------------------------

    def release_tree(self) -> QTreeWidget:
        """Take the tree out of the pane (the fly-out shows it meanwhile)."""
        if self._tree_in_pane:
            self.tree_layout.removeWidget(self.tree)
            self.tree.setParent(None)
            self._tree_in_pane = False
        return self.tree

    def take_back_tree(self) -> None:
        if not self._tree_in_pane:
            self.tree_layout.addWidget(self.tree)
            self.tree.show()
            self._tree_in_pane = True

    def show_parameters(self) -> None:
        self.tabs.setCurrentWidget(self.parameters)
