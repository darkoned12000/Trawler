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

## Drafting with machine assistance

`translations/drafts/<code>.json` holds a source → translation mapping per
language, and `fill_catalog.py` applies it to the matching catalog:

```sh
python3 translations/fill_catalog.py nl
```

The script reports placeholder (`{name}`) and markup (`<b>`) mismatches, which
are the usual mechanical translation bugs. Filled entries are written as
*unfinished*, so Qt Linguist flags them for review, while `lrelease` still
compiles them into the `.qm` so the result can be tried immediately.

## Verifying a draft

1. `lrelease translations/trawler_<code>.ts -qm translations/trawler_<code>.qm`
2. Pick the language in **Settings → Interface → Language** and walk the main
   windows: menus, Browse, Downloads, Settings (every section), Learning Center.
3. Open the `.ts` in Linguist and filter by **Unfinished** to review each entry
   in context; errors usually show up as cut-off labels or wrong placeholders.
4. Have a native speaker review before calling the language supported -
   machine drafts are a starting point, not a substitute.

## Status

German, French and Spanish are human translations. Dutch, Brazilian
Portuguese, Italian, Swedish, Norwegian, Danish, Polish, Russian and Japanese
are **machine-drafted** (see `drafts/`) and compiled into `.qm` files so they
can be tried, but they have not been reviewed by native speakers yet - treat
them as a starting point, not as supported languages.

Name a catalog after what `QLocale` reports for it (`pt_BR`, `nb`, `ja`, …) -
the app tries `trawler_<locale>.qm` and then `trawler_<language>.qm`. The
Learning Center content is translated separately in `learning_<code>.json`
(German, French and Spanish exist).
