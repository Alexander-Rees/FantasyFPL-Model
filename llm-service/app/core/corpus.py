"""Season boundaries and Chroma filters shared by ingestion and retrieval."""
import re


def collection_name(base, season):
    if not re.fullmatch(r"\d{4}-\d{2}", season):
        raise ValueError("FPL_SEASON must use YYYY-YY")
    return f"{base}_{season.replace('-', '_')}"


def metadata_filter(season, category=None, gameweek=None):
    terms = [{"season": season}]
    if category:
        terms.append({"category": category})
    if gameweek is not None:
        if not 1 <= gameweek <= 38:
            raise ValueError("Expected gameweek 1–38")
        terms.append({"gameweek": gameweek})
    return {"$and": terms} if len(terms) > 1 else terms[0]
