STYLE = """
* { font-family: "Segoe UI"; font-size: 10pt; }
QWidget { background: #14181f; color: #d9dee7; }
QTabWidget::pane { border: 0; border-top: 1px solid #2b323d; }
QTabBar::tab { padding: 9px 18px; color: #93a0b4; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #f0c869; border-bottom-color: #f0c869; }
QTabBar::tab:hover { color: #ffffff; }
QGroupBox { border: 1px solid #2b323d; border-radius: 6px; margin-top: 11px; padding: 10px 8px 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #f0c869; }
QGroupBox QWidget, QLabel, QCheckBox { background: transparent; }
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QListWidget, QTableWidget, QTreeWidget {
  background: #1c222b; border: 1px solid #313a47; border-radius: 4px; padding: 4px;
  selection-background-color: #3c5578; }
QGroupBox QLineEdit, QGroupBox QSpinBox, QGroupBox QComboBox, QGroupBox QListWidget,
QGroupBox QPlainTextEdit { background: #1c222b; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: #f0c869; }
QComboBox QAbstractItemView { background: #1c222b; }
QHeaderView::section { background: #1a2029; color: #93a0b4; border: 0; padding: 6px; }
QTableWidget, QTreeWidget { alternate-background-color: #181d25; }
QPushButton { background: #28303c; border: 1px solid #3a4453; border-radius: 4px; padding: 6px 14px; }
QPushButton:hover { background: #333d4c; }
QPushButton:focus { border-color: #f0c869; }
QPushButton:disabled { color: #667083; background: #1b2028; border-color: #28303c; }
QPushButton#primary { background: #b98b2d; border-color: #d3a542; color: #14181f; font-weight: 600; }
QPushButton#primary:hover { background: #d3a542; }
QPushButton#primary:disabled { background: #3a3222; color: #8a7b59; border-color: #4a4029; }
QCheckBox::indicator, QListWidget::indicator { width: 15px; height: 15px; border: 1px solid #5b6880; border-radius: 3px;
  background: #1c222b; }
QCheckBox::indicator:hover, QCheckBox:focus::indicator { border-color: #f0c869; }
QCheckBox::indicator:checked, QListWidget::indicator:checked { width: 9px; height: 9px; background: #d3a542; border: 4px solid #1c222b; outline: none; }
QLabel#hint { color: #93a0b4; }
QLabel#title { font-size: 13pt; font-weight: 600; }
QFrame#banner { background: #3a2f17; border: 1px solid #7a6025; border-radius: 6px; }
QFrame#banner QLabel { background: transparent; }
"""
