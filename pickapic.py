import argparse
import filecmp
import math
import re
import shutil
import sys
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from PySide6.QtCore import QAbstractAnimation, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QPixmapCache, QPolygonF, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

register_heif_opener()
Image.MAX_IMAGE_PIXELS = None  # allow large panoramas

EXTENSIONS = {
    ".jpg", ".jpeg", ".jfif", ".png", ".gif", ".webp", ".bmp",
    ".tif", ".tiff", ".heic", ".heif", ".avif",
}
DISCARD, FAVOURITE, KEEP = CHOICES = "discard", "favourite", "keep"
COLOURS = {DISCARD: "#ec5f59", FAVOURITE: "#f0b93a", KEEP: "#4fb477"}
GALLERY_TITLES = {DISCARD: "Discarded", FAVOURITE: "Favourites", KEEP: "Kept"}
MESSAGE_PAGE, PHOTO_PAGE, GALLERY_PAGE = range(3)
PRELOAD = 3
MARGIN = 24

STYLE = """
QWidget { background: #1b1b1d; color: #e8e8ea; font-size: 14px; }
QLabel#dim { color: #8b8b90; }
QLabel#title { font-size: 26px; font-weight: 600; }
QPushButton { background: #e8e8ea; color: #1b1b1d; border-radius: 18px; padding: 9px 22px; }
QPushButton:hover { background: #ffffff; }
QPushButton#small { background: #29292c; color: #e8e8ea; border-radius: 15px; padding: 6px 14px; }
QPushButton#small:hover { background: #38383c; }
QPushButton#small:disabled { color: #5c5c61; }
QListWidget { border: none; }
"""

Action = namedtuple("Action", "folder photo targets choice")


def natural_key(path):
    parts = re.split(r"(\d+)", path.name.lower())
    return [int(p) if i % 2 else p for i, p in enumerate(parts)]


def list_photos(folder):
    if not folder.is_dir():
        return []
    return sorted(
        (p for p in folder.iterdir()
         if p.suffix.lower() in EXTENSIONS and not p.name.startswith(".") and p.is_file()),
        key=natural_key,
    )


def free_path(path):
    """Return path, or 'name (n).ext' if something is already there."""
    candidate, n = path, 1
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


class Sorter:
    """Keeps track of the photos in a folder and moves them around.

    The history is shared between folders, so a whole session can be undone.
    """

    def __init__(self, folder, history):
        self.folder = folder
        self.history = history
        self.queue = list_photos(folder)
        self.rescan()

    def rescan(self):
        self.sorted = {choice: list_photos(self.folder / choice) for choice in CHOICES}

    @property
    def current(self):
        return self.queue[0] if self.queue else None

    def sort(self, choice):
        """Move the current photo. Favourites go to keep, with a copy in favourite."""
        photo = self.current
        if photo.exists():
            target = self.target(photo, KEEP if choice == FAVOURITE else choice)
            targets = [target]
            if choice == FAVOURITE:
                copy = self.target(photo, FAVOURITE)
                targets.append(copy)
                try:
                    shutil.copy2(photo, copy)
                    photo.rename(target)
                except OSError:
                    copy.unlink(missing_ok=True)
                    raise
            else:
                photo.rename(target)
            self.history.append(Action(self.folder, photo, targets, choice))
            for path in targets:
                self.sorted[path.parent.name].append(path)
        self.queue.pop(0)

    def target(self, photo, choice):
        folder = self.folder / choice
        folder.mkdir(exist_ok=True)
        return free_path(folder / photo.name)

    def undo(self):
        """Put back the last photo moved, which must come from this folder."""
        action = self.history[-1]
        found = [path for path in action.targets if path.exists()]
        if self.folder.is_dir() and not found:
            # Forget it, or it would block every older action.
            self.history.pop()
            self.rescan()
            raise FileNotFoundError(f"{action.targets[0]} is gone.")
        photo = free_path(action.photo)
        (found or action.targets)[0].rename(photo)
        self.history.pop()
        self.queue.insert(0, photo)
        for path in action.targets:
            if path in self.sorted[path.parent.name]:
                self.sorted[path.parent.name].remove(path)
        for copy in found[1:]:
            if filecmp.cmp(photo, copy, shallow=False):
                copy.unlink()
            else:  # edited since, so not ours to remove
                self.sorted[copy.parent.name].append(copy)
        return action


def load_image(path, limit):
    """Read a photo, upright and no larger than limit pixels. Null image if unreadable."""
    try:
        with Image.open(path) as im:
            im.thumbnail((limit, limit))
            im = ImageOps.exif_transpose(im).convert("RGBA")
        return QImage(im.tobytes(), im.width, im.height, im.width * 4, QImage.Format_RGBA8888).copy()
    except Exception:
        return QImage()


def round_corners(pixmap, radius):
    rounded = QPixmap(pixmap.size())
    rounded.fill(Qt.transparent)
    painter = QPainter(rounded)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(pixmap))
    painter.drawRoundedRect(rounded.rect(), radius, radius)
    painter.end()
    return rounded


def draw_badge(painter, choice, center, diameter, fill, icon):
    """Draw the symbol of a choice inside a circle."""
    painter.save()
    painter.translate(center)
    painter.scale(diameter / 64, diameter / 64)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(fill))
    painter.drawEllipse(QPointF(0, 0), 32, 32)
    icon = QColor(icon)
    painter.setPen(QPen(icon, 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if choice == DISCARD:
        painter.drawLine(-9, -9, 9, 9)
        painter.drawLine(-9, 9, 9, -9)
    elif choice == KEEP:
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
    painter.restore()


class PhotoView(QWidget):
    """Shows one photo, and animates it when it is sorted or brought back."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.photo = None
        self.card = None
        self.moving = None  # card being thrown away or brought back
        self.below = None  # what a returning card lands on
        self.choice = None
        self.backwards = False
        self.message = ""
        self.animation = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=450)
        self.animation.valueChanged.connect(lambda _: self.update())
        self.animation.finished.connect(self.end_animation)

    @property
    def animating(self):
        return self.animation.state() == QAbstractAnimation.Running

    def show_photo(self, photo, message=""):
        self.photo = photo
        self.message = message
        self.card = self.make_card()
        self.update()

    def throw(self, choice):
        """Send the current photo away. Call before showing the next one."""
        self.animate(choice, self.card)

    def bring_back(self, choice, below):
        """Bring the current photo back from where it was thrown, over the one below."""
        self.animate(choice, self.card, below, backwards=True)

    def animate(self, choice, moving, below=None, backwards=False):
        self.animation.stop()
        self.choice, self.moving, self.below, self.backwards = choice, moving, below, backwards
        self.animation.start()

    def end_animation(self):
        self.moving = self.below = None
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
        card = round_corners(scaled, 14 * ratio)
        card.setDevicePixelRatio(ratio)
        return card

    def resizeEvent(self, event):
        self.card = self.make_card()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        resting = self.below if self.animating and self.backwards else self.card
        if resting:
            self.draw_card(painter, resting)
        elif self.message:
            painter.setPen(QColor("#8b8b90"))
            painter.drawText(self.rect(), Qt.AlignCenter, self.message)
        if self.animating:
            self.draw_animation(painter)

    def draw_animation(self, painter):
        t = self.animation.currentValue()
        if self.backwards:
            t = 1 - t
        if self.moving:
            dx = {DISCARD: -1, FAVOURITE: 0, KEEP: 1}[self.choice]
            dy = -1 if self.choice == FAVOURITE else 0
            distance = t * t
            painter.setOpacity(1 - distance * 0.5)
            self.draw_card(
                painter, self.moving,
                dx * distance * self.width(), dy * distance * self.height(), dx * distance * 12,
                tint=min(t / 0.25, 1) * 0.65,
            )
        if not self.backwards:
            painter.setOpacity(min(1, (1 - t) / 0.35))
            diameter = 130 * (0.5 + 0.5 * min(t / 0.15, 1))
            center = QPointF(self.width() / 2, self.height() / 2)
            draw_badge(painter, self.choice, center, diameter, COLOURS[self.choice], "#1b1b1d")

    def draw_card(self, painter, card, dx=0, dy=0, angle=0, tint=0):
        size = card.deviceIndependentSize()
        painter.save()
        painter.translate(self.width() / 2 + dx, self.height() / 2 + dy)
        painter.rotate(angle)
        corner = QPointF(-size.width() / 2, -size.height() / 2)
        painter.drawPixmap(corner, card)
        if tint:
            tinted = QPixmap(card)
            tinter = QPainter(tinted)
            tinter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            tinter.fillRect(tinted.rect(), QColor(COLOURS[self.choice]))
            tinter.end()
            painter.setOpacity(painter.opacity() * tint)
            painter.drawPixmap(corner, tinted)
        painter.restore()


class ChoiceButton(QAbstractButton):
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
        colour = COLOURS[self.choice]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        center = QPointF(self.width() / 2, self.DIAMETER / 2 + 1)
        if self.isDown():
            draw_badge(painter, self.choice, center, self.DIAMETER, colour, "#1b1b1d")
        else:
            fill = "#38383c" if self.underMouse() else "#29292c"
            draw_badge(painter, self.choice, center, self.DIAMETER, fill, colour)
        painter.setPen(QColor("#8b8b90"))
        painter.drawText(self.rect(), Qt.AlignHCenter | Qt.AlignBottom, self.text())


class Gallery(QListWidget):
    """Grid of thumbnails, loaded as they scroll into view."""

    SIZE = 180
    loaded = Signal(str, QImage)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QListWidget.NoSelection)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setItemDelegate(ThumbnailDelegate(self))
        self.loading = set()
        self.pool = ThreadPoolExecutor(2)
        self.loaded.connect(self.on_loaded)
        QPixmapCache.setCacheLimit(200 * 1024)  # KB

    def show_photos(self, paths):
        QPixmapCache.clear()
        self.clear()
        for path in paths:
            QListWidgetItem(str(path), self)
        self.scrollToTop()

    def thumbnail(self, path):
        """Return the thumbnail of a photo, or None while it loads."""
        pixmap = QPixmap()
        if QPixmapCache.find(path, pixmap):
            return pixmap
        if path not in self.loading:
            self.loading.add(path)
            limit = int(self.SIZE * self.devicePixelRatioF())
            self.pool.submit(lambda: self.loaded.emit(path, load_image(path, limit)))
        return None

    def on_loaded(self, path, image):
        self.loading.discard(path)
        ratio = self.devicePixelRatioF()
        if image.isNull():
            pixmap = QPixmap(int(self.SIZE * ratio), int(self.SIZE * ratio))
            pixmap.fill(QColor("#29292c"))
        else:
            pixmap = QPixmap.fromImage(image)
        pixmap = round_corners(pixmap, 8 * ratio)
        pixmap.setDevicePixelRatio(ratio)
        QPixmapCache.insert(path, pixmap)
        self.viewport().update()


class ThumbnailDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(Gallery.SIZE + 16, Gallery.SIZE + 40)

    def paint(self, painter, option, index):
        path = index.data()
        area = QRectF(option.rect).adjusted(8, 8, -8, -32)
        pixmap = self.parent().thumbnail(path)
        if pixmap:
            size = pixmap.deviceIndependentSize()
            painter.drawPixmap(area.center() - QPointF(size.width() / 2, size.height() / 2), pixmap)
        painter.setPen(QColor("#8b8b90"))
        name = option.fontMetrics.elidedText(Path(path).name, Qt.ElideMiddle, int(area.width()))
        painter.drawText(QRectF(area.left(), area.bottom() + 4, area.width(), 22), Qt.AlignCenter, name)


class Window(QWidget):
    loaded = Signal(object, QImage)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Pick-a-Pic")
        self.resize(900, 760)
        self.sorter = None
        self.history = []
        self.photos = {}
        self.loading = set()
        self.pool = ThreadPoolExecutor(2)
        self.loaded.connect(self.on_loaded)

        self.top_bar = self.build_top_bar()
        self.pages = QStackedWidget()
        self.pages.addWidget(self.build_message_page())
        self.pages.addWidget(self.build_photo_page())
        self.pages.addWidget(self.build_gallery_page())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 14, 0, 18)
        layout.setSpacing(14)
        layout.addWidget(self.top_bar)
        layout.addWidget(self.pages, 1)
        self.top_bar.hide()

        # The arrow keys only sort while a photo is on screen.
        arrows = [
            self.add_shortcut(key, lambda c=choice: self.choose(c))
            for key, choice in ((Qt.Key_Left, DISCARD), (Qt.Key_Up, FAVOURITE), (Qt.Key_Right, KEEP))
        ]
        self.pages.currentChanged.connect(
            lambda page: [arrow.setEnabled(page == PHOTO_PAGE) for arrow in arrows])
        down = self.add_shortcut(Qt.Key_Down, self.undo)
        self.pages.currentChanged.connect(  # it scrolls the gallery
            lambda page: down.setEnabled(page != GALLERY_PAGE))
        self.add_shortcut("Ctrl+Z", self.undo)
        self.add_shortcut(Qt.Key_Backspace, self.undo)
        self.add_shortcut(QKeySequence.Open, self.pick_folder)
        self.add_shortcut(Qt.Key_Escape, self.close_gallery)

        self.show_message("Pick-a-Pic", "Choose a folder of photos to sort.", "Open folder")

    def add_shortcut(self, key, action):
        shortcut = QShortcut(QKeySequence(key), self, activated=action)
        shortcut.setAutoRepeat(False)  # holding a key must not sort a whole folder
        return shortcut

    def small_button(self, text, action):
        button = QPushButton(text, objectName="small")
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda: action())
        return button

    def build_top_bar(self):
        self.undo_button = self.small_button("Undo", self.undo)
        self.undo_button.setToolTip("Down, Ctrl+Z or Backspace")
        bar = QWidget()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(MARGIN, 0, MARGIN, 0)
        layout.addWidget(self.undo_button)
        layout.addStretch()
        self.gallery_buttons = {}
        for choice in CHOICES:
            button = self.small_button("", lambda c=choice: self.toggle_gallery(c))
            button.setCheckable(True)
            button.setStyleSheet(
                f"QPushButton:checked {{ background: {COLOURS[choice]}; color: #1b1b1d; }}")
            self.gallery_buttons[choice] = button
            layout.addWidget(button)
        return bar

    def build_gallery_page(self):
        self.gallery = Gallery()
        self.gallery_title = QLabel()
        header = QHBoxLayout()
        header.addWidget(self.gallery_title, 1)
        header.addWidget(self.small_button("Back", self.close_gallery))
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(MARGIN, 0, MARGIN, 0)
        layout.addLayout(header)
        layout.addWidget(self.gallery, 1)
        return page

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
        self.view.animation.finished.connect(self.on_animation_finished)

        self.buttons = {}
        footer = QHBoxLayout()
        footer.setSpacing(20)
        footer.addStretch()
        for choice in CHOICES:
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
        self.pages.setCurrentIndex(MESSAGE_PAGE)

    def pick_folder(self):
        start = self.sorter.folder if self.sorter else Path.home()
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder", str(start))
        if folder:
            self.open_folder(Path(folder).resolve())

    def open_folder(self, folder):
        try:
            self.sorter = Sorter(folder, self.history)
        except OSError as error:
            self.warn("Could not open this folder.", error)
            return False
        self.photos.clear()
        self.refresh()
        return True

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
        if not self.history:
            return
        folder = self.history[-1].folder
        if folder != self.sorter.folder and not self.open_folder(folder):
            return
        below = self.view.card
        try:
            action = self.sorter.undo()
        except OSError as error:
            self.warn("Could not undo.", error)
            self.refresh()
            return
        self.refresh()
        if self.view.card:
            self.view.bring_back(action.choice, below)

    def toggle_gallery(self, choice):
        if not self.gallery_buttons[choice].isChecked():
            self.close_gallery()
            return
        self.sorter.rescan()
        self.gallery_title.setText(GALLERY_TITLES[choice])
        self.gallery.show_photos(self.sorter.sorted[choice])
        self.pages.setCurrentIndex(GALLERY_PAGE)
        self.update_top_bar(choice)

    def close_gallery(self):
        if self.pages.currentIndex() == GALLERY_PAGE:
            self.refresh()

    def update_top_bar(self, open_gallery=None):
        self.top_bar.show()
        self.undo_button.setEnabled(bool(self.history))
        for choice, button in self.gallery_buttons.items():
            count = len(self.sorter.sorted[choice])
            button.setText(f"{GALLERY_TITLES[choice]}  {count}")
            button.setEnabled(count > 0 or choice == open_gallery)
            button.setChecked(choice == open_gallery)

    def on_animation_finished(self):
        if self.sorter.current is None and self.pages.currentIndex() == PHOTO_PAGE:
            self.refresh()

    def refresh(self):
        """Show whatever comes next: a photo, or a message when there are none left."""
        self.update_top_bar()
        self.preload()
        photo = self.sorter.current
        counts = {choice: len(photos) for choice, photos in self.sorter.sorted.items()}
        if photo:
            self.name.setText(photo.name)
            self.left.setText(f"{len(self.sorter.queue)} left")
            self.show_current()
            self.pages.setCurrentIndex(PHOTO_PAGE)
            return
        self.view.show_photo(None)
        if self.view.animating and self.pages.currentIndex() == PHOTO_PAGE:
            self.name.clear()  # let the last photo fly off first
            self.left.clear()
        elif any(counts.values()):
            text = f"{counts[KEEP]} in keep, {counts[FAVOURITE]} in favourite, {counts[DISCARD]} in discard"
            self.show_message("All sorted", text, "Open another folder")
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
        # Hold on to the last few sorted photos too, so undo is instant.
        recent = [action.photo for action in self.history[-PRELOAD:]]
        self.photos = {path: photo for path, photo in self.photos.items() if path in wanted + recent}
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
        self.gallery.pool.shutdown(cancel_futures=True)


def main():
    parser = argparse.ArgumentParser(prog="pick-a-pic", description="Sort photos into keep, discard and favourite.")
    parser.add_argument("folder", nargs="?", type=Path, help="folder of photos to sort")
    args = parser.parse_args()
    if args.folder and not args.folder.is_dir():
        parser.error(f"not a folder: {args.folder}")

    QApplication.setDesktopFileName("pickapic")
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
