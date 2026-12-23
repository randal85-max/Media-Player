"""Effects (equalizer + video filters) dialog."""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel,
                             QPushButton, QSlider, QTabWidget, QVBoxLayout, QWidget)

from .engine import ADJUST_DEFAULTS


class EffectsDialog(QDialog):
    changed = pyqtSignal()

    def __init__(self, engine, parent=None, state=None):
        super().__init__(parent)
        self.setWindowTitle("Effects and Filters")
        self.engine = engine
        state = state or {}
        self.presets = engine.presets()
        tabs = QTabWidget()
        tabs.addTab(self._equalizer_tab(state), "Audio Equalizer (10-band)")
        tabs.addTab(self._video_tab(), "Video Adjustments")
        self.tabs = tabs
        QVBoxLayout(self).addWidget(tabs)

    # ----- equalizer -----------------------------------------------------
    def _equalizer_tab(self, state):
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QHBoxLayout()
        self.enable = QCheckBox("Enable equalizer")
        self.preset = QComboBox()
        self.preset.addItem("Custom")
        self.preset.addItems(list(self.presets))
        top.addWidget(self.enable)
        top.addStretch()
        top.addWidget(QLabel("Preset:"))
        top.addWidget(self.preset)
        layout.addLayout(top)

        grid = QGridLayout()
        names = ["Preamp"] + [f"{f / 1000:g} kHz" if f >= 1000 else f"{f:g} Hz"
                              for f in self.engine.band_frequencies()]
        saved = [state.get("preamp", 0.0)] + list(state.get("gains", []))
        self.sliders, self.values = [], []
        for column, name in enumerate(names):
            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(-200, 200)  # tenths of a dB
            slider.setMinimumHeight(160)
            value = QLabel()
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value.setMinimumWidth(48)
            grid.addWidget(value, 0, column, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(slider, 1, column, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(QLabel(name), 2, column, Qt.AlignmentFlag.AlignHCenter)
            self.sliders.append(slider)
            self.values.append(value)
            gain = saved[column] if column < len(saved) else 0.0
            slider.setValue(round(gain * 10))
            value.setText(f"{slider.value() / 10:+.1f}")
            slider.valueChanged.connect(self._slider_moved)
        layout.addLayout(grid)

        flat = QPushButton("Reset to flat")
        flat.clicked.connect(self.reset_equalizer)
        layout.addWidget(flat, alignment=Qt.AlignmentFlag.AlignRight)
        self.enable.setChecked(bool(state.get("enabled")))
        self.enable.toggled.connect(self._apply_equalizer)
        self.preset.activated.connect(self._choose_preset)
        return page

    def equalizer_state(self):
        return {"enabled": self.enable.isChecked(), "preamp": self.sliders[0].value() / 10,
                "gains": [s.value() / 10 for s in self.sliders[1:]]}

    def _set_sliders(self, preamp, gains):
        for slider, label, gain in zip(self.sliders, self.values, [preamp, *gains]):
            slider.blockSignals(True)
            slider.setValue(round(gain * 10))
            slider.blockSignals(False)
            label.setText(f"{slider.value() / 10:+.1f}")

    def _slider_moved(self):
        for slider, label in zip(self.sliders, self.values):
            label.setText(f"{slider.value() / 10:+.1f}")
        self.preset.setCurrentIndex(0)
        if self.enable.isChecked():
            self._apply_equalizer()
        else:
            self.enable.setChecked(True)  # applies through toggled

    def _choose_preset(self, index):
        if index > 0:
            self._set_sliders(*self.presets[self.preset.itemText(index)])
            if self.enable.isChecked():
                self._apply_equalizer()
            else:
                self.enable.setChecked(True)

    def reset_equalizer(self):
        self._set_sliders(0.0, [0.0] * (len(self.sliders) - 1))
        self.preset.setCurrentIndex(0)
        self._apply_equalizer()

    def _apply_equalizer(self, *_):
        state = self.equalizer_state()
        self.engine.set_equalizer(state["preamp"], state["gains"] if state["enabled"] else None)
        self.changed.emit()

    # ----- video ---------------------------------------------------------
    def _video_tab(self):
        page = QWidget()
        grid = QGridLayout(page)
        self.video = {}
        for row, name in enumerate(ADJUST_DEFAULTS):
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 300 if name == "saturation" else 200)
            slider.setMinimumWidth(320)
            slider.setValue(round(self.engine.adjust[name] * 100))
            value = QLabel(f"{slider.value()}%")
            value.setMinimumWidth(44)
            slider.valueChanged.connect(lambda v, n=name, lab=value: (
                lab.setText(f"{v}%"), self.engine.set_adjust(n, v / 100)))
            grid.addWidget(QLabel(name.capitalize()), row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(value, row, 2)
            self.video[name] = slider
        reset = QPushButton("Reset video")
        reset.clicked.connect(self.reset_video)
        grid.addWidget(reset, len(ADJUST_DEFAULTS), 1, Qt.AlignmentFlag.AlignRight)
        grid.setRowStretch(len(ADJUST_DEFAULTS) + 1, 1)
        return page

    def reset_video(self):
        for name, slider in self.video.items():
            slider.setValue(round(ADJUST_DEFAULTS[name] * 100))
        self.engine.reset_adjust()
