# Translations

Trawler uses Qt's translation system (`.ts` source catalogs → `.qm` compiled files).

## Workflow

1. Wrap user-visible strings in `self.tr("…")` (widgets) or
   `QCoreApplication.translate("Context", "…")` (module-level functions).
2. Update the catalogs (Qt Linguist tools; on Arch `pacman -S qt6-tools`,
   binaries live in `/usr/lib/qt6/bin`):

   ```sh
   /usr/lib/qt6/bin/lupdate -extensions py trawler -ts translations/trawler_de.ts
   ```

3. Translate the entries in the `.ts` file with Qt Linguist
   (`/usr/lib/qt6/bin/linguist`) or any text editor.
4. Compile:

   ```sh
   /usr/lib/qt6/bin/lrelease translations/trawler_de.ts -qm translations/trawler_de.qm
   ```

5. Pick the language in **Settings → Interface → Language**, or set
   `"language": "de"` in `config.json`.

The app looks for `translations/trawler_<locale>.qm` next to the package
(falling back from `de_DE` to `de`). English needs no catalog.

## Status

German, French and Spanish catalogs exist for the main window (menus, tabs,
buttons, labels and context menus). The rest of the UI is wrapped
incrementally; run `lupdate` again after wrapping more strings.
