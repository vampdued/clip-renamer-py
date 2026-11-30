"""design_system.components — Reusable UI Components for PySide6."""

from clip_renamer.design_system.components.button import DSButton, DSToolButton
from clip_renamer.design_system.components.card import DSCard
from clip_renamer.design_system.components.dialog import DSDialog, clamp_dialog_to_screen
from clip_renamer.design_system.components.flow_layout import DSFlowLayout
from clip_renamer.design_system.components.input import DSComboBox, DSLineEdit, DSSearchInput
from clip_renamer.design_system.components.master_detail import DSMasterDetailView
from clip_renamer.design_system.components.menu import DSMenu
from clip_renamer.design_system.components.table import DSTableWidget
from clip_renamer.design_system.components.tabs import DSSegmentedTabs
from clip_renamer.design_system.smooth_border import DSFrame, DSPillLabel

__all__ = [
    "DSButton",
    "DSCard",
    "DSComboBox",
    "DSDialog",
    "DSFlowLayout",
    "DSFrame",
    "DSLineEdit",
    "DSMasterDetailView",
    "DSMenu",
    "DSPillLabel",
    "DSSearchInput",
    "DSSegmentedTabs",
    "DSTableWidget",
    "DSToolButton",
    "clamp_dialog_to_screen",
]
