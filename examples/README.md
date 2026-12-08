# NZB, PAR2 and archive examples

This folder gives you something concrete to test Trawler's Phase 3 features
with. Nothing here is copyrighted content – it is small demo data.

## What is an NZB?

An NZB is an XML "index card" for a Usenet post – think of it as a `.torrent`
file for Usenet. It contains no content, only pointers:

- the newsgroup(s) the post went to,
- one `<file>` per file, with its subject/poster/date,
- one `<segment>` per article: the **message-ID**, its size in bytes and its
  part number.

Trawler imports an NZB, turns each file into a queue item and downloads the
segments by message-ID. That is why an NZB keeps working even when the post's
subject is obfuscated – the message-IDs are what matter.

`sample.nzb` is a syntactically valid example, but its message-IDs are fake
(`@trawler.invalid`), so importing it will queue a file that the server cannot
find. It is for checking the import/queue/error path, not for a real download.

### The best NZB test: export then import your own post

1. Subscribe to a group and fetch some headers (any small text post works).
2. Select a post or collection, right-click → **Export as NZB…**
3. **File → Import NZB…** and pick the file you just exported.

The message-IDs come from your own cache, so your provider should still have
them – the download should complete. Importing the same file twice also
exercises duplicate detection (the second import is skipped).

Other ways to feed NZBs in:

- drag an `.nzb` file onto the Trawler window,
- `python3 -m trawler /path/to/file.nzb`,
- set an **NZB watch folder** in Settings → Downloads and drop files there –
  they are imported and moved to an `imported/` subfolder.

## What is PAR2?

PAR2 is parity/recovery data for a set of files – like RAID parity, but as
separate files. A set looks like:

```
release.par2            <- index: file names, sizes, hashes (no recovery data)
release.vol00+01.par2    <- recovery blocks
release.vol01+02.par2
...
```

If a download is missing or damaged, `par2 repair` uses the recovery blocks to
rebuild it. The index also stores the original file names and hashes, which is
how Trawler can rename deliberately obfuscated files.

### Try it with the demo set

`par2-demo/hello.txt` is protected by `hello.par2` and `hello.vol0+1.par2`:

```sh
# see that it verifies
par2 verify examples/par2-demo/hello.par2

# damage the file, then check and repair
echo "corrupted line" >> examples/par2-demo/hello.txt
par2 verify examples/par2-demo/hello.par2     # reports damage
par2 repair examples/par2-demo/hello.par2     # restores hello.txt
```

Trawler does this automatically after a download batch finishes (Settings →
Post-processing → "Verify and repair with PAR2"). The console shows
`PAR2: all files verified`, `repair successful` or `repair failed`.

## Search and indexers

Trawler's global search box (top of the Browse tab) searches every cached
header with SQLite FTS5, and can also query Newznab indexers. To try the
indexer flow without an account, run the bundled fake indexer:

```sh
python3 examples/fake_indexer.py        # http://127.0.0.1:8089
```

Then add it under **Settings → Indexers** (name `Fake`, URL
`http://127.0.0.1:8089`, any API key), type a word in the global search box and
press **Enter**. The fake indexer returns one result per query; its Download
fetches `sample.nzb` (fake message-IDs, so the actual download will fail, but
the search → NZB → queue path is exercised).

Saved searches live under **Saved ▾** next to the search box; entries show how
many new matches arrived since you last opened them.

## Archives

When a batch contains `.rar`, `.zip` or `.7z` files, Trawler can extract them
with `7z`/`unrar`/`unzip`, try passwords from Settings → Post-processing, delete
the archives afterwards (optional) and move the results to a category folder.

Quick manual demo:

```sh
mkdir -p /tmp/trawler-archive && cd /tmp/trawler-archive
echo "hello" > hello.txt
7z a demo.7z hello.txt && rm hello.txt
7z l demo.7z
```

Then download a real post containing an archive and watch the post-processing
lines in Trawler's console.

## Tools used (all optional except one of the extractors)

| Tool | Used for | Install (Arch) |
| --- | --- | --- |
| `par2` | verification/repair | `pacman -S par2cmdline` |
| `7z` | extraction (rar/zip/7z) | `pacman -S p7zip` |
| `unrar` | RAR fallback | `yay -S unrar` or `pacman -S unrar` |
| `unzip` | ZIP fallback | `pacman -S unzip` |

Trawler shows which of these it found under Settings → Post-processing.

## What Trawler cannot do yet

- Decrypt AES/encrypted payloads or guess unknown archive passwords.
- Fetch extra PAR2 recovery volumes on demand (repair uses the `.par2` files
  that were downloaded with the post).
- Import embedded NZB passwords into the extraction step (the password list in
  Settings is used instead).
