#!/usr/bin/env python3
"""
Torrent TUI Search - Strumento potenziato con molteplici indexer.
Ispirato a FMHY e ai search plugin di qBittorrent.
Richiede: pip install textual aiohttp beautifulsoup4 rich
"""

import asyncio
import aiohttp
import urllib.parse
import re
from bs4 import BeautifulSoup
from dataclasses import dataclass

from textual.app import App, ComposeResult
from textual.widgets import Header, Footer, Input, DataTable
from rich.text import Text

@dataclass
class TorrentResult:
    title: str
    size: str
    seeders: int
    leechers: int
    magnet: str
    source: str
    lang_score: int = 0

    def get_title_formatted(self) -> Text:
        """Evidenzia i torrent in Italiano o Inglese."""
        if self.lang_score == 2:
            return Text(f"🇮🇹 {self.title}", style="bold cyan")
        elif self.lang_score == 1:
            return Text(f"🇬🇧 {self.title}", style="white")
        return Text(self.title, style="dim")

    def get_seeders_formatted(self) -> Text:
        """Formatta i seeders con colori in base alla salute del torrent."""
        if self.seeders > 100:
            return Text(str(self.seeders), style="bold green")
        elif self.seeders > 10:
            return Text(str(self.seeders), style="green")
        elif self.seeders > 0:
            return Text(str(self.seeders), style="yellow")
        else:
            return Text(str(self.seeders), style="bold red")

    def get_leechers_formatted(self) -> Text:
        return Text(str(self.leechers), style="red")

def format_size(bytes_size) -> str:
    """Converte i byte in formati leggibili, se non lo sono già."""
    try:
        bytes_size = float(bytes_size)
    except (ValueError, TypeError):
        return str(bytes_size) # Se è già una stringa (es. '1.5 GB'), la ritorna
        
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if bytes_size < 1024.0:
            return f"{bytes_size:.2f} {unit}"
        bytes_size /= 1024.0
    return f"{bytes_size:.2f} PB"

def detect_language(title: str) -> int:
    """Assegna un punteggio alla lingua: 2 (ITA), 1 (ENG/Multi), 0 (Altro)."""
    t = title.lower()
    # Cerca tag italiani comuni o famose crew di release italiane
    if re.search(r'\b(ita|italian|sub\s*ita|mircrew|icv)\b', t):
        return 2
    # Cerca tag inglesi
    elif re.search(r'\b(eng|english|multi|en)\b', t):
        return 1
    return 0

# --- NUOVI SCRAPERS (Basati su API e sorgenti FMHY) ---

async def search_solidtorrents(query: str, session: aiohttp.ClientSession) -> list[TorrentResult]:
    """Cerca utilizzando l'eccellente API DHT di SolidTorrents."""
    url = f"https://solidtorrents.to/api/v1/search?q={urllib.parse.quote(query)}&category=all&sort=seeders"
    results = []
    try:
        async with session.get(url, timeout=10) as resp:
            if resp.status == 200:
                data = await resp.json()
                for item in data.get("results", []):
                    results.append(TorrentResult(
                        title=item.get("title", "Sconosciuto"),
                        size=format_size(item.get("size", 0)),
                        seeders=item.get("swarm", {}).get("seeders", 0),
                        leechers=item.get("swarm", {}).get("leechers", 0),
                        magnet=item.get("magnet", ""),
                        source="SolidTorrents"
                    ))
    except Exception:
        pass
    return results

async def search_torrentscsv(query: str, session: aiohttp.ClientSession) -> list[TorrentResult]:
    """Interroga il database pubblico Torrents-CSV (velocissimo)."""
    url = f"https://torrents-csv.com/service/search?q={urllib.parse.quote(query)}&size=30"
    results = []
    try:
        async with session.get(url, timeout=10) as resp:
            if resp.status == 200:
                data = await resp.json()
                for item in data.get("torrents", []):
                    infohash = item.get("infohash", "")
                    name = item.get("name", "Sconosciuto")
                    magnet = f"magnet:?xt=urn:btih:{infohash}&dn={urllib.parse.quote(name)}"
                    results.append(TorrentResult(
                        title=name,
                        size=format_size(item.get("size_bytes", 0)),
                        seeders=item.get("seeders", 0),
                        leechers=item.get("leechers", 0),
                        magnet=magnet,
                        source="TorrentsCSV"
                    ))
    except Exception:
        pass
    return results

async def search_eztv(query: str, session: aiohttp.ClientSession) -> list[TorrentResult]:
    """Ottimo per le Serie TV, raschia i risultati diretti di EZTV."""
    url = f"https://eztvx.to/search/{urllib.parse.quote(query)}"
    results = []
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        async with session.get(url, headers=headers, timeout=10) as resp:
            if resp.status == 200:
                html = await resp.text()
                soup = BeautifulSoup(html, 'html.parser')
                rows = soup.select('tr.forum_header_border')
                for row in rows:
                    cols = row.select('td')
                    if len(cols) >= 6:
                        title_a = cols[1].select_one('a.epinfo')
                        title = title_a.text.strip() if title_a else "Sconosciuto"

                        magnet_a = cols[2].select_one('a.magnet')
                        magnet = magnet_a['href'] if magnet_a else ""

                        size = cols[3].text.strip()
                        seeders_text = cols[5].text.strip().replace('-', '0')
                        seeders = int(seeders_text) if seeders_text.isdigit() else 0

                        if magnet:
                            results.append(TorrentResult(
                                title=title, size=size, seeders=seeders, leechers=0, magnet=magnet, source="EZTV"
                            ))
    except Exception:
        pass
    return results

# --- SCRAPER 1337x (Avanzato con sub-requests parallele) ---

async def fetch_1337x_magnet(url: str, session: aiohttp.ClientSession) -> str:
    """Funzione helper per prelevare il magnet dalla pagina specifica del torrent."""
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        async with session.get(url, headers=headers, timeout=5) as resp:
            if resp.status == 200:
                html = await resp.text()
                soup = BeautifulSoup(html, 'html.parser')
                for a in soup.select('a'):
                    href = a.get('href', '')
                    if href.startswith('magnet:'):
                        return href
    except Exception:
        pass
    return ""

async def search_1337x(query: str, session: aiohttp.ClientSession) -> list[TorrentResult]:
    """Cerca su 1337x e scarica i magnet in parallelo."""
    domain = "https://1337x.to"
    url = f"{domain}/search/{urllib.parse.quote(query)}/1/"
    results = []
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        async with session.get(url, headers=headers, timeout=10) as resp:
            if resp.status == 200:
                html = await resp.text()
                soup = BeautifulSoup(html, 'html.parser')
                rows = soup.select('table.table-list tbody tr')
                
                tasks = []
                temp_results = []
                
                # Limitiamo a 15 risultati per non sovraccaricare con troppe sub-request
                for row in rows[:15]: 
                    cols = row.select('td')
                    if len(cols) >= 4:
                        name_a = cols[0].select('a')
                        if len(name_a) >= 2:
                            title = name_a[1].text.strip()
                            link = domain + name_a[1]['href']
                            
                            seeders = int(cols[1].text.strip()) if cols[1].text.strip().isdigit() else 0
                            leechers = int(cols[2].text.strip()) if cols[2].text.strip().isdigit() else 0
                            
                            # Rimuove il testo spurio della barra seeders presente nell'HTML
                            size_parts = cols[3].text.split()
                            size = f"{size_parts[0]} {size_parts[1]}" if len(size_parts) >= 2 else "0 B"
                            
                            temp_results.append({
                                'title': title, 'size': size, 'seeders': seeders, 'leechers': leechers
                            })
                            tasks.append(fetch_1337x_magnet(link, session))
                
                # Aspettiamo il fetch di tutti i magnet in parallelo (Velocissimo!)
                magnets = await asyncio.gather(*tasks)
                
                for i, t_res in enumerate(temp_results):
                    magnet = magnets[i]
                    if magnet:
                        results.append(TorrentResult(
                            title=t_res['title'], size=t_res['size'], seeders=t_res['seeders'],
                            leechers=t_res['leechers'], magnet=magnet, source="1337x"
                        ))
    except Exception:
        pass
    return results

# --- SCRAPER ESISTENTI MANTENUTI ---

async def search_apibay(query: str, session: aiohttp.ClientSession) -> list[TorrentResult]:
    url = f"https://apibay.org/q.php?q={urllib.parse.quote(query)}"
    results = []
    try:
        async with session.get(url, timeout=10) as resp:
            if resp.status == 200:
                for item in await resp.json():
                    if item.get("id") == "0": continue
                    info_hash = item.get("info_hash", "")
                    encoded_name = urllib.parse.quote(item.get("name", "Sconosciuto"))
                    results.append(TorrentResult(
                        title=item.get("name", ""), size=format_size(item.get("size", 0)),
                        seeders=int(item.get("seeders", 0)), leechers=int(item.get("leechers", 0)),
                        magnet=f"magnet:?xt=urn:btih:{info_hash}&dn={encoded_name}", source="TPB"
                    ))
    except Exception: pass
    return results

async def search_yts(query: str, session: aiohttp.ClientSession) -> list[TorrentResult]:
    url = f"https://yts.mx/api/v2/list_movies.json?query_term={urllib.parse.quote(query)}"
    results = []
    try:
        async with session.get(url, timeout=10) as resp:
            if resp.status == 200:
                data = await resp.json()
                for movie in data.get("data", {}).get("movies", []):
                    title = movie.get("title_long", "")
                    for t in movie.get("torrents", []):
                        hash_val = t.get("hash", "")
                        encoded = urllib.parse.quote(f"{title} [{t.get('quality', '')}]")
                        results.append(TorrentResult(
                            title=f"{title} [{t.get('quality', '')}]", size=t.get("size", "0 B"),
                            seeders=t.get("seeds", 0), leechers=t.get("peers", 0),
                            magnet=f"magnet:?xt=urn:btih:{hash_val}&dn={encoded}", source="YTS"
                        ))
    except Exception: pass
    return results

async def search_nyaa(query: str, session: aiohttp.ClientSession) -> list[TorrentResult]:
    url = f"https://nyaa.si/?f=0&c=0_0&q={urllib.parse.quote(query)}"
    results = []
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        async with session.get(url, headers=headers, timeout=10) as resp:
            if resp.status == 200:
                soup = BeautifulSoup(await resp.text(), 'html.parser')
                for row in soup.select('table.torrent-list tbody tr'):
                    cols = row.select('td')
                    if len(cols) >= 6:
                        title_a = cols[1].select('a:not(.comments)')
                        title = title_a[-1].text.strip() if title_a else ""
                        magnet = next((link['href'] for link in cols[2].select('a') if link.get('href', '').startswith('magnet:')), "")
                        try:
                            seeders, leechers = int(cols[4].text.strip()), int(cols[5].text.strip())
                        except ValueError:
                            seeders, leechers = 0, 0
                        if magnet:
                            results.append(TorrentResult(
                                title=title, size=cols[3].text.strip(), seeders=seeders,
                                leechers=leechers, magnet=magnet, source="Nyaa"
                            ))
    except Exception: pass
    return results


# --- APP INTERFACCIA TUI ---

class TorrentApp(App):
    TITLE = "Ricerca Torrent Multidownload TUI (Powered by FMHY Sources)"
    CSS = """
    Screen { layout: vertical; }
    Input { dock: top; margin: 1 2; }
    DataTable { height: 1fr; margin: 0 2; border: solid green; }
    """
    BINDINGS = [("ctrl+q", "quit", "Esci"), ("ctrl+c", "quit", "Esci")]

    def __init__(self):
        super().__init__()
        self.current_results: list[TorrentResult] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Input(placeholder="Cerca torrent (es. Ubuntu, Matrix)...", id="search_input")
        yield DataTable(id="results_table")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_columns("Titolo", "Dimensione", "Seeders", "Leechers", "Fonte")
        table.cursor_type = "row"

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        query = event.value.strip()
        if not query: return

        table = self.query_one(DataTable)
        table.clear()
        table.add_row(f"Ricerca in corso per '{query}' (incluso filtro ITA)...", "", "", "", "")
        self.current_results.clear()
        
        self.notify(f"Ricerca base + varianti ITA in parallelo...", title="Ricerca avviata")

        # Raccoglie dati da tutte le fonti simultaneamente
        async with aiohttp.ClientSession() as session:
            queries = [query]
            # Aggiunge automaticamente la variante "ita" se non l'hai già scritta
            if not re.search(r'\bita\b', query.lower()):
                queries.append(f"{query} ita")

            tasks = []
            # Lancia le doppie query sui motori di ricerca generali
            for q in queries:
                tasks.extend([
                    search_1337x(q, session),
                    search_solidtorrents(q, session),
                    search_torrentscsv(q, session),
                    search_apibay(q, session)
                ])
            # Per fonti specifiche (Film in lingua originale o Anime), basta la query base
            tasks.extend([
                search_eztv(query, session),
                search_yts(query, session),
                search_nyaa(query, session)
            ])
            
            results_lists = await asyncio.gather(*tasks)

        # Unisce i risultati, elimina i duplicati e valuta la lingua
        unique_results = {}
        for r_list in results_lists:
            for res in r_list:
                # Usiamo il magnet come chiave per evitare cloni tra la query base e quella 'ita'
                if res.magnet and res.magnet not in unique_results:
                    res.lang_score = detect_language(res.title)
                    unique_results[res.magnet] = res

        self.current_results = list(unique_results.values())

        # Ordina PRIMA per Lingua (ITA > ENG > Altro), POI per Seeders
        self.current_results.sort(key=lambda x: (x.lang_score, x.seeders), reverse=True)

        table.clear()
        for i, res in enumerate(self.current_results):
            table.add_row(
                res.get_title_formatted(), res.size, res.get_seeders_formatted(),
                res.get_leechers_formatted(), res.source, key=str(i)
            )

        if not self.current_results:
            self.notify("Nessun risultato trovato tra le sorgenti.", title="Attenzione", severity="warning")
        else:
            self.notify(f"Trovati {len(self.current_results)} risultati!", title="Completato")

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        try:
            selected_torrent = self.current_results[int(event.row_key.value)]
            self.copy_to_clipboard(selected_torrent.magnet)
            self.notify(
                f"Magnet copiato negli appunti! Fonte: {selected_torrent.source}", 
                title="Copiato!", severity="information", timeout=3
            )
        except Exception:
            pass

if __name__ == "__main__":
    app = TorrentApp()
    app.run()
