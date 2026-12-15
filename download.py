#!/usr/bin/env python3
import argparse
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

from selenium import webdriver
from selenium.common.exceptions import (
    NoAlertPresentException,
    NoSuchWindowException,
    TimeoutException,
    UnexpectedAlertPresentException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support.ui import WebDriverWait


ROOT = Path(__file__).resolve().parent
BASE_URL = "https://oceanofpdf.com/"


def normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("\u2018", "'").replace("\u2019", "'")
    return " ".join(text.casefold().split())


def site_url(url, base=BASE_URL):
    url = urljoin(base, url)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "oceanofpdf.com":
        raise RuntimeError(f"Neocekivana adresa sajta: {url}")
    return url


def field(metadata, name):
    match = re.search(
        rf"(?:^|\s){re.escape(name)}:\s*(.*?)(?=\s*(?:Author|Language|Genre):|$)",
        metadata,
        flags=re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def title_matches(result, title, author):
    result = normalize(result)
    title = normalize(title)
    if result in (title, f"{title} by {normalize(author)}"):
        return True
    return bool(re.fullmatch(rf"{re.escape(title)} \([^()]*#\d+[^()]*\)", result))


def check_access(driver):
    title = normalize(driver.title)
    if any(message in title for message in ("just a moment", "attention required", "access denied", "403 forbidden")):
        raise RuntimeError(f"Sajt zahteva proveru ili odbija pristup: {driver.title}")


def load_search_page(driver, url):
    def search_heading(browser):
        check_access(browser)
        headings = browser.find_elements(By.CSS_SELECTOR, "main h1")
        for heading in headings:
            text = normalize(heading.text)
            if any(message in text for message in ("verify you are human", "checking your browser", "attention required")):
                raise RuntimeError(f"Sajt zahteva proveru: {heading.text}")
            if "search results" in text:
                return True
        return False

    for attempt in range(2):
        time.sleep(5)
        driver.get(url)
        check_access(driver)
        try:
            WebDriverWait(driver, 10).until(search_heading)
            return
        except TimeoutException as error:
            check_access(driver)
            if attempt == 0 and "you searched for" in normalize(driver.title):
                print("Pretraga nije ucitana; pokusavam jos jednom.", flush=True)
                continue
            raise RuntimeError(f"Stranica pretrage nije ucitana: {driver.title!r} ({driver.current_url})") from error


def find_book(driver, title, author):
    url = BASE_URL + "?" + urlencode({"s": f"{title} {author}"})
    visited = set()
    while url:
        url = site_url(url)
        if url in visited:
            raise RuntimeError("Pretraga se vratila na vec posecenu stranicu")
        visited.add(url)
        load_search_page(driver, url)
        try:
            articles = WebDriverWait(driver, 10).until(
                lambda browser: browser.find_elements(By.CSS_SELECTOR, "main article")
                or ("sorry, no content matched" in normalize(browser.find_element(By.CSS_SELECTOR, "main").text) and True)
            )
        except TimeoutException as error:
            check_access(driver)
            raise RuntimeError(f"Rezultati pretrage nisu ucitani: {driver.current_url}") from error
        if articles is True:
            return None
        for article in articles:
            links = article.find_elements(By.CSS_SELECTOR, "h2.entry-title a")
            metadata = article.find_elements(By.CSS_SELECTOR, ".postmetainfo")
            if not links or not metadata or not title_matches(links[0].text, title, author):
                continue
            text = " ".join(metadata[0].text.split())
            result_author = field(text, "Author")
            language = field(text, "Language")
            if result_author and normalize(author) in normalize(result_author) and (not language or normalize(language) == "english"):
                return site_url(links[0].get_attribute("href"), driver.current_url)
        next_links = driver.find_elements(By.CSS_SELECTOR, "a.next")
        url = site_url(next_links[0].get_attribute("href"), driver.current_url) if next_links else None
    return None


def matching_downloads(directory, filename):
    path = Path(filename)
    pattern = re.compile(
        rf"^(?:_OceanofPDF\.com_)?{re.escape(path.stem)}(?: ?\(\d+\))?{re.escape(path.suffix)}$",
        re.IGNORECASE,
    )
    return {entry for entry in directory.iterdir() if pattern.fullmatch(entry.name) and entry.is_file()}


def wait_for_download(directory, filename, existing):
    deadline = time.monotonic() + 120
    last_sizes = {}
    while time.monotonic() < deadline:
        candidates = matching_downloads(directory, filename) - existing
        if len(candidates) > 1:
            raise RuntimeError("Pronadjeno je vise novih fajlova sa istim nazivom")
        if candidates:
            candidate = next(iter(candidates))
            if not candidate.with_name(candidate.name + ".part").exists():
                size = candidate.stat().st_size
                if size and last_sizes.get(candidate) == size:
                    return candidate
                last_sizes[candidate] = size
        time.sleep(1)
    raise RuntimeError(f"Preuzimanje nije pronadjeno u {directory}; proveri Firefox podesavanje za preuzimanja")


def download_book(driver, book_url, downloads):
    time.sleep(5)
    driver.get(book_url)
    check_access(driver)
    selected = None
    filename = ""
    for extension in (".epub", ".pdf"):
        for form in driver.find_elements(By.CSS_SELECTOR, "article form"):
            inputs = form.find_elements(By.CSS_SELECTOR, 'input[name="filename"]')
            value = inputs[0].get_attribute("value") if inputs else ""
            if value and value.lower().endswith(extension):
                selected, filename = form, value
                break
        if selected:
            break
    if selected is None:
        return False
    if filename != Path(filename).name:
        raise RuntimeError("Neocekivano ime fajla")
    existing = matching_downloads(downloads, filename)
    before = set(driver.window_handles)
    time.sleep(5)
    selected.find_element(By.CSS_SELECTOR, 'input[type="image"]').click()

    refreshed = set()

    def verification_page(browser):
        for handle in set(browser.window_handles) - before:
            try:
                browser.switch_to.window(handle)
                if browser.find_elements(By.CSS_SELECTOR, "#dg-codeInput") and browser.find_elements(By.CSS_SELECTOR, "#dg-code"):
                    return handle
                body = browser.find_elements(By.TAG_NAME, "body")
                if (
                    urlsplit(browser.current_url).hostname == "oceanofpdf.com"
                    and body and body[0].text.strip() == "Unable to open file!"
                ):
                    if handle in refreshed:
                        raise RuntimeError("Stranica za preuzimanje i posle osvezavanja vraca PHP gresku")
                    refreshed.add(handle)
                    print("Stranica za preuzimanje vratila je gresku; osvezavam jednom.", flush=True)
                    time.sleep(5)
                    try:
                        browser.refresh()
                    except UnexpectedAlertPresentException:
                        alert = browser.switch_to.alert
                        if "Firefox must send information" not in alert.text:
                            raise RuntimeError("Firefox trazi neocekivanu potvrdu")
                        alert.accept()
                    else:
                        try:
                            alert = browser.switch_to.alert
                        except NoAlertPresentException:
                            pass
                        else:
                            if "Firefox must send information" not in alert.text:
                                raise RuntimeError("Firefox trazi neocekivanu potvrdu")
                            alert.accept()
            except NoSuchWindowException:
                continue
        return False

    popup = WebDriverWait(driver, 60).until(verification_page)
    try:
        driver.switch_to.window(popup)
        def loaded_code(browser):
            value = browser.find_element(By.CSS_SELECTOR, "#dg-code").text.strip()
            return value if re.fullmatch(r"[A-Za-z0-9]{4}", value) else False

        try:
            code = WebDriverWait(driver, 10).until(loaded_code)
        except TimeoutException as error:
            raise RuntimeError("Kod za preuzimanje nije ucitan ili je neocekivanog formata") from error
        driver.find_element(By.CSS_SELECTOR, "#dg-codeInput").send_keys(code)
        button = WebDriverWait(driver, 120).until(
            lambda browser: browser.find_element(By.CSS_SELECTOR, "#dg-go")
            if browser.find_element(By.CSS_SELECTOR, "#dg-go").is_enabled() else False
        )
        time.sleep(5)
        button.click()
        source = wait_for_download(downloads, filename, existing)
        with source.open("rb") as downloaded:
            header = downloaded.read(5)
        if extension == ".pdf" and not header.startswith(b"%PDF-"):
            raise RuntimeError("Preuzeti fajl nije PDF")
        if extension == ".epub" and not header.startswith(b"PK\x03\x04"):
            raise RuntimeError("Preuzeti fajl nije EPUB")
    finally:
        if popup in driver.window_handles:
            driver.switch_to.window(popup)
            driver.close()
    print(f"Preuzeto: {source.name}", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description="Preuzimanje knjiga iz spiska naslova.")
    parser.add_argument("--author", required=True, help="Ime autora za pretragu i proveru rezultata.")
    parser.add_argument("--limit", type=int, help="Obradi najvise ovoliko razlicitih naslova.")
    parser.add_argument("--skip", type=int, default=0, help="Preskoci ovoliko naslova na pocetku.")
    args = parser.parse_args()
    args.author = args.author.strip()
    if not args.author:
        parser.error("--author ne moze biti prazan")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit mora biti pozitivan broj")
    if args.skip < 0:
        parser.error("--skip ne moze biti negativan")
    titles = [
        line.strip() for line in (ROOT / "titles.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not titles:
        raise RuntimeError("Spisak naslova je prazan")
    titles = list(dict.fromkeys(titles))[args.skip:]
    if args.limit is not None:
        titles = titles[:args.limit]
    if not titles:
        raise RuntimeError("Nema naslova nakon preskakanja")
    downloads = Path(subprocess.check_output(["xdg-user-dir", "DOWNLOAD"], text=True).strip())
    if not downloads.is_dir():
        raise RuntimeError(f"Folder za preuzimanja ne postoji: {downloads}")
    missing_path = ROOT / "missing.txt"
    missing = missing_path.read_text(encoding="utf-8").splitlines() if missing_path.exists() else []
    errors = []
    service = Service(service_args=["--connect-existing", "--marionette-port", "2828"])
    options = webdriver.FirefoxOptions()
    options.set_capability("unhandledPromptBehavior", "ignore")
    driver = webdriver.Firefox(service=service, options=options)
    original = driver.current_window_handle
    try:
        driver.switch_to.new_window("tab")
        work_tab = driver.current_window_handle
        for title in titles:
            for attempt in range(2):
                try:
                    driver.switch_to.window(work_tab)
                    print(f"Trazenje: {title}", flush=True)
                    book_url = find_book(driver, title, args.author)
                    if not book_url or not download_book(driver, book_url, downloads):
                        print(f"Nije pronadjeno: {title}", flush=True)
                        if title not in missing:
                            missing.append(title)
                    elif title in missing:
                        missing.remove(title)
                    break
                except UnexpectedAlertPresentException as error:
                    if attempt == 0 and error.alert_text and "Firefox must send information" in error.alert_text:
                        driver.switch_to.alert.dismiss()
                        print("Firefox je zatvorio potvrdu; pokusavam naslov jos jednom.", flush=True)
                        continue
                    print(f"Greska za {title}: {error}", file=sys.stderr, flush=True)
                    errors.append(title)
                    break
                except NoSuchWindowException as error:
                    if attempt == 0 and original in driver.window_handles:
                        print("Radni tab je zatvoren; otvaram novi i pokusavam jos jednom.", flush=True)
                        driver.switch_to.window(original)
                        driver.switch_to.new_window("tab")
                        work_tab = driver.current_window_handle
                        continue
                    print(f"Greska za {title}: {error}", file=sys.stderr, flush=True)
                    errors.append(title)
                    break
                except (OSError, RuntimeError, WebDriverException) as error:
                    print(f"Greska za {title}: {error}", file=sys.stderr, flush=True)
                    errors.append(title)
                    break
            if errors:
                break
    finally:
        try:
            if "work_tab" in locals() and work_tab in driver.window_handles:
                driver.switch_to.window(work_tab)
                driver.close()
            if original in driver.window_handles:
                driver.switch_to.window(original)
        finally:
            service.stop()
            missing_path.write_text("".join(f"{title}\n" for title in missing), encoding="utf-8")
    return 1 if errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError, WebDriverException) as error:
        print(f"Greska: {error}", file=sys.stderr)
        sys.exit(1)
