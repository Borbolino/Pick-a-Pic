import argparse
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QPolygonF, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

register_heif_opener()
Image.MAX_IMAGE_PIXELS = None  # allow large panoramas

EXTENSIONS = {
    ".jpg", ".jpeg", ".jfif", ".png", ".gif", ".webp", ".bmp",
    ".tif", ".tiff", ".heic", ".heif", ".avif",
}
DISCARD, FAVOURITE, KEEP = "discard", "favourite", "keep"
PRELOAD = 3
MARGIN = 24

STYLE = """
QWidget { background: #1b1b1d; color: #e8e8ea; font-size: 14px; }
QLabel#dim { color: #8b8b90; }
QLabel#title { font-size: 26px; font-weight: 600; }
QPushButton { background: #e8e8ea; color: #1b1b1d; border-radius: 18px; padding: 9px 22px; }
QPushButton:hover { background: #ffffff; }
"""


def natural_key(path):
    parts = re.split(r"(\d+)", path.name.lower())
    return [int(p) if i % 2 else p for i, p in enumerate(parts)]


def free_path(path):
    """Return path, or 'name (n).ext' if something is already there."""
    candidate, n = path, 1
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


class Sorter:
    """Keeps track of the photos left in a folder and moves them around."""

    def __init__(self, folder):
        self.folder = folder
        self.queue = sorted(
            (p for p in folder.iterdir()
             if p.suffix.lower() in EXTENSIONS and not p.name.startswith(".") and p.is_file()),
            key=natural_key,
        )
        self.history = []

    @property
    def current(self):
        return self.queue[0] if self.queue else None

    def sort(self, choice):
        photo = self.current
        if photo.exists():
            target_dir = self.folder / choice
            target_dir.mkdir(exist_ok=True)
            target = free_path(target_dir / photo.name)
            photo.rename(target)
            self.history.append((photo, target, choice))
        self.queue.pop(0)

    def undo(self):
        photo, target, _ = self.history[-1]
        if photo.exists():
            raise FileExistsError(f"{photo.name} already exists in {self.folder}")
        target.rename(photo)
        self.history.pop()
        self.queue.insert(0, photo)

    def count(self, choice):
        return sum(c == choice for _, _, c in self.history)


def load_image(path, limit):
    """Read a photo, upright and no larger than limit pixels. Null image if unreadable."""
    try:
        with Image.open(path) as im:
            im.thumbnail((limit, limit))
            im = ImageOps.exif_transpose(im).convert("RGBA")
        return QImage(im.tobytes(), im.width, im.height, im.width * 4, QImage.Format_RGBA8888).copy()
    except Exception:
        return QImage()


class PhotoView(QWidget):
    """Shows one photo and throws the previous one off to the side."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.photo = None
        self.card = None
        self.leaving = None
        self.direction = None
        self.message = ""
        self.animation = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=280)
        self.animation.setEasingCurve(QEasingCurve.InQuad)
        self.animation.valueChanged.connect(lambda _: self.update())
        self.animation.finished.connect(self.clear_leaving)

    def show_photo(self, photo, message=""):
        self.photo = photo
        self.message = message
        self.card = self.make_card()
        self.update()

    def throw(self, direction):
        self.animation.stop()
        self.leaving, self.direction = self.card, direction
        self.animation.start()

    def clear_leaving(self):
        self.leaving = None
        self.update()

    def make_card(self):
        """Scale the photo to the widget and round its corners."""
        if self.photo is None:
            return None
        ratio = self.devicePixelRatioF()
        size = self.photo.size()
        available = QSize(int((self.width() - 2 * MARGIN) * ratio), int(self.height() * ratio))
        if size.width() > available.width() or size.height() > available.height():
            size = size.scaled(available, Qt.KeepAspectRatio).expandedTo(QSize(1, 1))
        scaled = self.photo.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        card = QPixmap(size)
        card.fill(Qt.transparent)
        painter = QPainter(card)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(scaled))
        painter.drawRoundedRect(card.rect(), 14 * ratio, 14 * ratio)
        painter.end()
        card.setDevicePixelRatio(ratio)
        return card

    def resizeEvent(self, event):
        self.card = self.make_card()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if self.card:
            self.draw_card(painter, self.card)
        elif self.message:
            painter.setPen(QColor("#8b8b90"))
            painter.drawText(self.rect(), Qt.AlignCenter, self.message)
        if self.leaving:
            t = self.animation.currentValue()
            dx = {DISCARD: -1, FAVOURITE: 0, KEEP: 1}[self.direction]
            dy = -1 if self.direction == FAVOURITE else 0
            painter.setOpacity(1 - t * 0.6)
            self.draw_card(painter, self.leaving, dx * t * self.width(), dy * t * self.height(), dx * t * 12)

    def draw_card(self, painter, card, dx=0, dy=0, angle=0):
        size = card.deviceIndependentSize()
        painter.save()
        painter.translate(self.width() / 2 + dx, self.height() / 2 + dy)
        painter.rotate(angle)
        painter.drawPixmap(QPointF(-size.width() / 2, -size.height() / 2), card)
        painter.restore()


class ChoiceButton(QAbstractButton):
    COLOURS = {DISCARD: "#ec5f59", FAVOURITE: "#f0b93a", KEEP: "#4fb477"}
    DIAMETER = 64

    def __init__(self, choice):
        super().__init__()
        self.choice = choice
        self.setText(choice.capitalize())
        self.setFixedSize(96, 92)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)

    def flash(self):
        self.setDown(True)
        QTimer.singleShot(120, lambda: self.setDown(False))

    def paintEvent(self, event):
        colour = QColor(self.COLOURS[self.choice])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        circle = QRectF((self.width() - self.DIAMETER) / 2, 1, self.DIAMETER, self.DIAMETER)
        fill = colour if self.isDown() else QColor("#38383c" if self.underMouse() else "#29292c")
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(circle)

        painter.setPen(QColor("#8b8b90"))
        painter.drawText(self.rect(), Qt.AlignHCenter | Qt.AlignBottom, self.text())

        icon = QColor("#1b1b1d") if self.isDown() else colour
        painter.translate(circle.center())
        painter.setPen(QPen(icon, 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if self.choice == DISCARD:
            painter.drawLine(-9, -9, 9, 9)
            painter.drawLine(-9, 9, 9, -9)
        elif self.choice == KEEP:
            painter.setBrush(Qt.NoBrush)
            painter.drawPolyline(QPolygonF([QPointF(-11, 1), QPointF(-3, 9), QPointF(12, -8)]))
        else:
            points = []
            for i in range(10):
                radius = 6 if i % 2 else 13
                angle = math.radians(36 * i - 90)
                points.append(QPointF(radius * math.cos(angle), radius * math.sin(angle)))
            painter.setPen(QPen(icon, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(icon)
            painter.drawPolygon(QPolygonF(points))


class Window(QWidget):
    loaded = Signal(object, QImage)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Pick-a-Pic")
        self.resize(900, 760)
        self.sorter = None
        self.photos = {}
        self.loading = set()
        self.pool = ThreadPoolExecutor(2)
        self.loaded.connect(self.on_loaded)

        self.pages = QStackedWidget()
        self.pages.addWidget(self.build_message_page())
        self.pages.addWidget(self.build_photo_page())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 18, 0, 18)
        layout.addWidget(self.pages)

        for key, choice in ((Qt.Key_Left, DISCARD), (Qt.Key_Up, FAVOURITE), (Qt.Key_Right, KEEP)):
            self.add_shortcut(key, lambda c=choice: self.choose(c))
        self.add_shortcut(QKeySequence.Undo, self.undo)
        self.add_shortcut(QKeySequence.Open, self.pick_folder)

        self.show_message("Pick-a-Pic", "Choose a folder of photos to sort.", "Open folder")

    def add_shortcut(self, key, action):
        shortcut = QShortcut(QKeySequence(key), self, activated=action)
        shortcut.setAutoRepeat(False)  # holding a key must not sort a whole folder

    def build_message_page(self):
        self.title = QLabel(objectName="title", alignment=Qt.AlignCenter)
        self.subtitle = QLabel(objectName="dim", alignment=Qt.AlignCenter, wordWrap=True)
        self.title.setTextFormat(Qt.PlainText)
        self.subtitle.setTextFormat(Qt.PlainText)
        self.open_button = QPushButton(clicked=self.pick_folder)
        self.open_button.setCursor(Qt.PointingHandCursor)

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(14)
        layout.addStretch()
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        layout.addSpacing(8)
        layout.addWidget(self.open_button, alignment=Qt.AlignCenter)
        layout.addStretch()
        return page

    def build_photo_page(self):
        self.name = QLabel()
        self.name.setTextFormat(Qt.PlainText)
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.left = QLabel(objectName="dim")
        header = QHBoxLayout()
        header.setContentsMargins(MARGIN, 0, MARGIN, 0)
        header.addWidget(self.name, 1)
        header.addWidget(self.left)

        self.view = PhotoView()

        self.buttons = {}
        footer = QHBoxLayout()
        footer.setSpacing(20)
        footer.addStretch()
        for choice in (DISCARD, FAVOURITE, KEEP):
            button = self.buttons[choice] = ChoiceButton(choice)
            button.clicked.connect(lambda _=False, c=choice: self.choose(c))
            footer.addWidget(button)
        footer.addStretch()

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addLayout(header)
        layout.addWidget(self.view, 1)
        layout.addLayout(footer)
        return page

    def show_message(self, title, subtitle, button):
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.open_button.setText(button)
        self.pages.setCurrentIndex(0)

    def pick_folder(self):
        start = self.sorter.folder if self.sorter else Path.home()
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder", str(start))
        if folder:
            self.open_folder(Path(folder))

    def open_folder(self, folder):
        try:
            self.sorter = Sorter(folder)
        except OSError as error:
            self.warn("Could not open this folder.", error)
            return
        self.photos.clear()
        self.refresh()

    def choose(self, choice):
        # Wait for the photo to be on screen, so nothing is sorted unseen.
        if not self.sorter or self.sorter.current not in self.photos:
            return
        try:
            self.sorter.sort(choice)
        except OSError as error:
            self.warn("Could not move this photo.", error)
            return
        self.buttons[choice].flash()
        self.view.throw(choice)
        self.refresh()

    def undo(self):
        if not self.sorter or not self.sorter.history:
            return
        try:
            self.sorter.undo()
        except OSError as error:
            self.warn("Could not undo.", error)
            return
        self.refresh()

    def refresh(self):
        self.preload()
        photo = self.sorter.current
        if photo:
            self.name.setText(photo.name)
            self.left.setText(f"{len(self.sorter.queue)} left")
            self.show_current()
            self.pages.setCurrentIndex(1)
        elif self.sorter.history:
            counts = (f"{self.sorter.count(KEEP)} kept, {self.sorter.count(FAVOURITE)} favourite, "
                      f"{self.sorter.count(DISCARD)} discarded")
            self.show_message("All sorted", counts, "Open another folder")
        else:
            self.show_message("No photos here", str(self.sorter.folder), "Open another folder")

    def show_current(self):
        photo = self.photos.get(self.sorter.current)
        if photo is None:
            self.view.show_photo(None)
        elif photo.isNull():
            self.view.show_photo(None, "This photo can't be displayed")
        else:
            self.view.show_photo(photo)

    def preload(self):
        wanted = self.sorter.queue[:PRELOAD]
        self.photos = {path: photo for path, photo in self.photos.items() if path in wanted}
        screen = self.screen()
        limit = int(max(screen.size().toTuple()) * screen.devicePixelRatio())
        for path in wanted:
            if path not in self.photos and path not in self.loading:
                self.loading.add(path)
                self.pool.submit(lambda p=path: self.loaded.emit(p, load_image(p, limit)))

    def on_loaded(self, path, image):
        self.loading.discard(path)
        if path in self.sorter.queue[:PRELOAD]:
            self.photos[path] = QPixmap.fromImage(image)
            if path == self.sorter.current:
                self.show_current()

    def warn(self, text, error):
        QMessageBox.warning(self, "Pick-a-Pic", f"{text}\n\n{error}")

    def closeEvent(self, event):
        self.pool.shutdown(cancel_futures=True)


def main():
    parser = argparse.ArgumentParser(prog="pick-a-pic", description="Sort photos into keep, discard and favourite.")
    parser.add_argument("folder", nargs="?", type=Path, help="folder of photos to sort")
    args = parser.parse_args()
    if args.folder and not args.folder.is_dir():
        parser.error(f"not a folder: {args.folder}")

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Pick-a-Pic")
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    if args.folder:
        window.open_folder(args.folder.resolve())
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
