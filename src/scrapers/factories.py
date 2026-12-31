from __future__ import annotations

from pathlib import Path

from src.scrapers.base import BaseScraper
from src.scrapers.sites.bpd_woningfonds import BpdWoningfondsScraper
from src.scrapers.sites.ikwilhuren import IkwilhurenScraper
from src.scrapers.sites.nrw_wonen import NRWonenScraper
from src.scrapers.sites.interhouse import InterhouseScraper
from src.scrapers.sites.rotsvast import RotsvastScraper
from src.scrapers.sites.thehaguerealestate import TheHagueRealEstateScraper
from src.scrapers.sites.vastgoed_nederland import VastgoedNederlandScraper
from src.scrapers.sites.vbent import VBentScraper
from src.scrapers.sites.verra import VerraScraper
from src.scrapers.sites.vesteda import VestedaScraper
from src.scrapers.sites.wobeco import WobecoScraper
from src.scrapers.sites.wonen123 import Wonen123Scraper


REGISTRY_FILE = Path("src/config/sources.yaml")

SOURCE_FACTORIES: dict[str, type[BaseScraper]] = {
    "nrw_wonen": NRWonenScraper,
    "thehaguerealestate": TheHagueRealEstateScraper,
    "wobeco": WobecoScraper,
    "verra": VerraScraper,
    "vesteda": VestedaScraper,
    "vbent": VBentScraper,
    "bpd_woningfonds": BpdWoningfondsScraper,
    "ikwilhuren": IkwilhurenScraper,
    "interhouse": InterhouseScraper,
    "123wonen": Wonen123Scraper,
    "rotsvast": RotsvastScraper,
    "vastgoed_nederland": VastgoedNederlandScraper,
}
