# Pick-a-Pic

Go through a folder of photos one at a time and sort them into `keep`, `discard` and `favourite`.

| Key | Button | Photo goes to |
| --- | --- | --- |
| ← | Discard | `discard/` |
| ↑ | Favourite | `favourite/` and `keep/` |
| → | Keep | `keep/` |
| ↓ | Undo | back where it was |

**Favourites are saved twice:** the photo goes to `keep/` and a copy goes to `favourite/`, so
`keep/` always has everything you wanted to keep.

Undo (also Ctrl+Z or Backspace) takes back your choices one by one, all the way to the
start of the session. The buttons at the top right show the photos you have discarded,
favourited and kept. Ctrl+O opens another folder.

The three folders are created inside the one you open. Your photos are never deleted
or overwritten (undoing a favourite only removes the extra copy), so you can stop at any point
and pick up later where you left off.

## Install

Needs Python 3.10 or newer.

```
git clone https://github.com/Borbolino/Pick-a-Pic.git
cd Pick-a-Pic
python3 -m venv .venv
.venv/bin/pip install .
```

On Windows, use `.venv\Scripts\` instead of `.venv/bin/`.

## Run

```
.venv/bin/pick-a-pic [folder]
```

Opens JPEG, PNG, GIF, WebP, BMP, TIFF, HEIC and AVIF. Subfolders are left alone.
