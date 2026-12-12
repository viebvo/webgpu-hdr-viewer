# HDR Pano Converter and Viewer (portable)

## HDRPano-View.exe - look, don't convert

`HDRPano-View-windows-x64.exe` ([releases](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest)) - the local viewer for Windows (or `python portable/viewer_app.py`): one file, nothing is installed, no registry entries.

* Start it: a window with a **quick preview** (thumbnails of a folder, HDR files too). Double-click = view, folders open with a double-click.
  **File -> Open** (Ctrl+O) and **drag & drop** into the window work as usual.
* Drop pictures / package folders onto the exe icon, or choose it yourself in Explorer under **Open with -> Choose another app**:
  the picture opens in the viewer.
* Shown in a Chrome / Edge app window (WebGPU + HDR), through a small server on 127.0.0.1 that ends with the window.
  .hdr / .pic / .jpg / .png / .webp / .avif and packages are shown directly; .exr / .tif are first turned into a temporary
  package in `%TEMP%\HDRPano-View` (reused while the file is unchanged).
* A second start while the viewer runs hands the files to the running one.
* `viewer.html` is the same viewer as a single page (drop files into it in Chrome).

## HDRPano-Converter.exe

A single program, no Python and no server needed ([releases](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest)).

* Drop .hdr / .exr files (or folders with them) into the window, or onto the .exe icon. **Browse with preview…** picks them by thumbnail.
* **Light probes** (a round picture of the whole sphere): set the picture type to *Light probe: Angular map* (e.g. from HDRShop)
  or *Mirror ball* (a photo of a chrome ball). The viewer then opens them as a panorama to look around in; the overview
  shows them unrolled as a 2:1 thumbnail. In the viewer, the projection button (or P) switches by hand.
* Full 360x180 panoramas are stored as a **cube map** (about 20 % smaller, fits phones); untick it in the settings for equirectangular.
* Settings: start EV (0 = scene values as they are, empty = automatic), max width, optional reference.hdr, output folder
  (default: `HDRPano-output` next to the .exe; settings are remembered in `HDRPano-Converter-settings.json`).
* Every package also gets `view.html` (self-contained: double-click it in the file explorer, no server needed) and the
  output folder gets an `index.html` overview with thumbnails (grouped by the pictures' **Groups**, made from a template: Defaults ->
  Overview page; see the main README, section "Overview page"). "Open viewer file" regenerates and opens view.html.
* The list also shows everything already in the output folder (status "existing"); select a row for preview / viewer file /
  start EV. "Refresh list" rescans, changing the output folder rescans automatically.
* Images that are not 2:1 are not converted blindly: select the row and use "Edit 2:1 frame…". A 2:1 frame lies over the
  picture - move it (wide images start with the frame at the top, i.e. area is added at the bottom; "move up/down only"
  keeps the width), scale it with the corner handles / mouse wheel, or type x / y / width. Blue area = added, dimmed picture
  = cut. Fill for added area: fade to average (pole), edge color, mirror, black. "Convert anyway" stretches as before.
* **Preview/Edit** (or a double-click on a picture) = start view: in the preview page (opened from the converter) the panel shows yaw / tilt / fov live; double-click a value
  to type it (degrees; tilt up = positive), "Reset view" returns to the stored start view. "Save start view" writes the current
  view (`view: {yaw, pitch, fov}`) and the current exposure (`viewExposure`) into that package's pano.json. The button only
  exists in the converter's local preview (it needs the one-time secret in the URL). Viewers (online, view.html) apply
  `view` as the start view; `?yaw=&pitch=&fov=` in the URL override it for a shared link.
* "Delete…" (or the Delete key) moves the selected package folder to the Windows Recycle Bin (undoable) after a confirmation that
  shows folder, file count and size. Only folders directly inside the output folder that contain a pano.json qualify; it is
  removed from the list and from the overview index.html. The original .hdr/.exr and anything uploaded to a server are not touched.
* "Preview/Edit" opens the package in the HDR viewer in your browser (hidden server on 127.0.0.1, ends with the window).
* The overview page is rebuilt automatically after every conversion / change / delete; **More -> Rebuild overview page** does it on demand,
  **More -> Open overview page** shows it.
* The list shows a small picture of every panorama (width in Defaults, 0 = none; cached in `<output>\.thumbcache`), title, type, date and the
  columns below. **Click a heading to sort** (again = reverse; names in natural order, Yaw / Tilt / FOV as numbers). The small field under each
  heading **searches live** while you type (any part of the text, upper / lower case ignored; fields combine; Esc clears a field). Rows that do
  not match are hidden, not deleted - and are never reached by Apply / Delete.
* The list shows type, initial **Yaw / Tilt / FOV** (what the viewer starts with: 0 / 0 / 90 unless a start view is stored) and the **Group** of every picture.
* The inspector changes pano.json instantly (no re-encoding) for ALL selected pictures: type, start EV, start view (Yaw / Tilt / FOV - e.g. the
  same FOV for 40 pictures at once), Groups, **Title** and **Date** (free text such as `May 2012`, shown on the overview page). In a title,
  `{nr}` becomes the first number of the folder name (`DSC_4093_...` -> 4093) and `{name}` the folder name, so one bulk edit titles many pictures:
  `Cement Works, Kaltenleutgeben (ID: {nr})`. Packages that are already online keep their old title until they are uploaded again
  (`upload.py <package> --update-meta` sends only the changed pano.json). Only the fields you edit are applied; other values of each picture stay as they are
  (a field that differs inside the selection is shown empty). Groups: a check list (click = on / off for all selected, `▣` = only some have it); a new name is typed in the field below the list + **Add**;
  unused groups vanish from the list. The list column **EV** shows the start exposure of each picture (`auto` = none saved).
* Output per file: `<output>/<name>/pano.json, base.webp, gain.webp` - same packages as convert.py.
* Upload is NOT part of the .exe (use upload.py).

Build it yourself: `pip install -r requirements-build.txt`, then `python portable/build.py`.
Self test without window: `HDRPano-Converter --selftest file.hdr` (log in the temp folder).
