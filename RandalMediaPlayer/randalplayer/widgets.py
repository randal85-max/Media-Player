"""Reusable widgets: seek bar, video surface and playlist view."""
from PyQt6.QtCore import QPoint, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QAbstractItemView, QListWidget, QToolTip, QWidget

from . import APP_NAME, CREDIT
from .media import format_time

ACCENT = "#ff8c1a"


class SeekBar(QWidget):
    """Click or drag to seek; hovering shows the timestamp under the pointer."""
    seekRequested = pyqtSignal(int)
    MARGIN = 8

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFixedHeight(20)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.length, self.position, self.seekable = 0, 0, False
        self.dragging = False
        self._hover = False

    def set_progress(self, position, length, seekable):
        self.seekable, self.length = seekable and length > 0, length
        if not self.seekable:
            self.dragging = False
        if not self.dragging:
            self.position = position
        self.update()

    def time_at(self, x):
        span = max(1, self.width() - 2 * self.MARGIN)
        return int(min(1.0, max(0.0, (x - self.MARGIN) / span)) * self.length)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.seekable:
            self.dragging = True
            self._drag_to(event.position().x())

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self.length > 0:
            self._hover = True
            QToolTip.showText(self.mapToGlobal(QPoint(int(x) - 20, -34)),
                              format_time(self.time_at(x)), self)
        if self.dragging:
            self._drag_to(x)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.dragging:
            self.dragging = False
            self._drag_to(event.position().x())

    def leaveEvent(self, _event):
        self._hover = False
        QToolTip.hideText()
        self.update()

    def _drag_to(self, x):
        self.position = self.time_at(x)
        self.seekRequested.emit(self.position)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        span = self.width() - 2 * self.MARGIN
        middle = self.height() / 2
        painter.setBrush(QColor("#3a3a3a"))
        painter.drawRoundedRect(QRectF(self.MARGIN, middle - 3, span, 6), 3, 3)
        if self.length > 0:
            done = span * min(1.0, max(0.0, self.position / self.length))
            painter.setBrush(QColor(ACCENT))
            painter.drawRoundedRect(QRectF(self.MARGIN, middle - 3, done, 6), 3, 3)
            if self.seekable and (self._hover or self.dragging):
                painter.setBrush(QColor("white"))
                painter.drawEllipse(QRectF(self.MARGIN + done - 6, middle - 6, 12, 12))


class VideoFrame(QWidget):
    """Native window libVLC draws into. Shows a placeholder when there is no picture."""
    doubleClicked = pyqtSignal()
    menuRequested = pyqtSignal(QPoint)
    scrolled = pyqtSignal(int)
    resized = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setMinimumSize(240, 135)
        self.setMouseTracking(True)
        self.headline, self.detail = APP_NAME, "Drop files here or press Ctrl+O"
        self.has_video = False

    def set_message(self, headline, detail, has_video):
        if (headline, detail, has_video) != (self.headline, self.detail, self.has_video):
            self.headline, self.detail, self.has_video = headline, detail, has_video
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("black"))
        if self.has_video:
            return
        area = self.rect().adjusted(16, 16, -16, -16)
        font = painter.font()
        font.setPointSize(18)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#e8e8e8"))
        flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
        painter.drawText(area.adjusted(0, 0, 0, -60), flags, self.headline)
        font.setPointSize(10)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor("#9a9a9a"))
        painter.drawText(area.adjusted(0, 30, 0, 0), flags, self.detail)
        painter.setPen(QColor(ACCENT))
        painter.drawText(area, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, CREDIT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()

    def contextMenuEvent(self, event):
        self.menuRequested.emit(event.globalPos())

    def wheelEvent(self, event):
        if event.angleDelta().y():
            self.scrolled.emit(1 if event.angleDelta().y() > 0 else -1)


class PlaylistView(QListWidget):
    """Reorder by dragging inside the list; drop files from outside to add them."""
    filesDropped = pyqtSignal(list, int)
    orderChanged = pyqtSignal()
    removeRequested = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            row = self.indexAt(event.position().toPoint()).row()
            self.filesDropped.emit(event.mimeData().urls(), row if row >= 0 else self.count())
            event.acceptProposedAction()
        elif event.source() is self:
            self.move_rows(sorted(self.row(i) for i in self.selectedItems()),
                           self._drop_row(event.position().toPoint()))
            # Tell Qt nothing was "moved", or it would delete the dragged rows.
            event.setDropAction(Qt.DropAction.IgnoreAction)
            event.accept()

    def _drop_row(self, point):
        index = self.indexAt(point)
        if not index.isValid():
            return self.count()
        below = point.y() > self.visualRect(index).center().y()
        return index.row() + int(below)

    def move_rows(self, rows, target):
        if not rows:
            return
        target -= sum(1 for row in rows if row < target)
        taken = [self.takeItem(row) for row in reversed(rows)][::-1]
        for offset, item in enumerate(taken):
            self.insertItem(target + offset, item)
            item.setSelected(True)
        self.orderChanged.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.removeRequested.emit()
        else:
            super().keyPressEvent(event)
