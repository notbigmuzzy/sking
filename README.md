# King Scraper

Python/Selenium script that searches OceanofPDF for titles by the specified author and
downloads EPUB files, falling back to PDF when no EPUB option is available.
Only English results are selected; an unspecified language is treated as English.
Use only for downloads you are authorized to make.

## Setup

Requires Python 3, a Linux desktop, Firefox, and `xdg-user-dir`.

Run from the project directory:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Create [titles.txt](./titles.txt) with one title per line, without years or
numbering. Blank lines and lines starting with `#` are ignored; duplicates are
processed once.

Close all Firefox windows, then start Firefox in a separate terminal:

```bash
firefox --marionette
```

Configure Firefox to save EPUB/PDF files automatically to the directory shown by
`xdg-user-dir DOWNLOAD`, rather than asking where to save or opening them.
Selenium resolves geckodriver automatically; the first run may download it.

## Usage

`--author` is required. Replace `"Stephen King"` with the author's name.

```bash
# Process the first 10 unique titles
.venv/bin/python -u download.py --author "Stephen King" --limit 10

# Skip the first 10 and process the next 10
.venv/bin/python -u download.py --author "Stephen King" --skip 10 --limit 10

# Process the entire list
.venv/bin/python -u download.py --author "Stephen King"
```

Downloads remain in Firefox's download directory. Unavailable titles are recorded
in [missing.txt](./missing.txt); errors are printed separately.
Successful titles are not automatically removed from the list.

The script pauses five seconds before navigation and form submission. This does
not guarantee access: if Cloudflare blocks the site, stop and avoid repeated
restarts. Press `Ctrl+C` to interrupt the script.
