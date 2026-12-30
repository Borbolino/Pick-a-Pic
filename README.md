# Pick-a-Pic

Go through a folder of photos one at a time and sort them into `keep`, `discard` and `favourite`.

| Key | Button | Photo goes to |
| --- | --- | --- |
| ← | Discard | `discard/` |
| ↑ | Favourite | `favourite/` |
| → | Keep | `keep/` |

Ctrl+Z undoes the last choice and Ctrl+O opens another folder.

The three folders are created inside the one you open. Photos are only moved, never deleted
or overwritten, so you can stop at any point and pick up later where you left off.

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
