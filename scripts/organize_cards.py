#!/usr/bin/env python3
"""
Organize Unity assets by character and card.

The source directory is expected to be flat (files directly inside it).

Default mode is a dry run. Use --execute to create directories and copy files.
Only known asset filename families are matched, using exact numeric IDs.
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_API_BASE = "https://starlight.kirara.ca"
USER_AGENT = "starlight-card-asset-organizer/1.0"
CARD_BATCH_SIZE = 100
TRANSLATION_BATCH_SIZE = 100
TRANSLATION_ENDPOINT = "/api/v1/read_tl"

# Known filename families:
#   3d_chara_body_{dress}.unity3d
#   3d_chara_head_{character}_{dress}[_{variant}].unity3d
#   3d_md_body{dress}[_{variant}].unity3d
#   3d_tx_body{dress}[_{variant}].unity3d
#   3d_stage_{dress}[_{variant}].unity3d
#   3d_particle_{dress}[_{variant}].unity3d
ASSET_PATTERNS = [
    re.compile(r"3d_chara_body_(?P<dress>\d+)\.unity3d$", re.IGNORECASE),
    re.compile(
        r"3d_chara_head_(?P<char>\d+)_(?P<dress>\d+)(?:_[A-Za-z0-9_-]+)?\.unity3d$",
        re.IGNORECASE,
    ),
    re.compile(r"3d_md_body(?P<dress>\d+)(?:_[A-Za-z0-9_-]+)?\.unity3d$", re.IGNORECASE),
    re.compile(r"3d_tx_body(?P<dress>\d+)(?:_[A-Za-z0-9_-]+)?\.unity3d$", re.IGNORECASE),
    re.compile(r"3d_stage_(?P<dress>\d+)(?:_[A-Za-z0-9_-]+)?\.unity3d$", re.IGNORECASE),
    re.compile(r"3d_particle_(?P<dress>\d+)(?:_[A-Za-z0-9_-]+)?\.unity3d$", re.IGNORECASE),
]


def api_get_json(api_base: str, endpoint: str, timeout: int) -> Any:
    url = urllib.parse.urljoin(api_base.rstrip("/") + "/", endpoint.lstrip("/"))
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} for {url}: {body[:500]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach {url}: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"API returned invalid JSON for {url}") from exc

    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(f"API error for {url}: {payload['error']}")
    return payload


def get_result(payload: Any, endpoint: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("result"), list):
        raise RuntimeError(f"Unexpected API response from {endpoint}: expected an object with a result array")
    return [item for item in payload["result"] if isinstance(item, dict)]


def fetch_characters(api_base: str, timeout: int) -> list[dict[str, Any]]:
    endpoint = "/api/v1/list/char_t"
    return get_result(api_get_json(api_base, endpoint, timeout), endpoint)


def fetch_cards(
    api_base: str, card_ids: list[int], timeout: int
) -> dict[int, dict[str, Any]]:
    cards: dict[int, dict[str, Any]] = {}
    for start in range(0, len(card_ids), CARD_BATCH_SIZE):
        batch = card_ids[start : start + CARD_BATCH_SIZE]
        endpoint = "/api/v1/card_t/" + ",".join(str(card_id) for card_id in batch)
        result = get_result(api_get_json(api_base, endpoint, timeout), endpoint)

        # The API documents results in requested-ID order, with null for missing IDs.
        # get_result filters nulls, so use the returned object's own id for association.
        for card in result:
            try:
                card_id = int(card["id"])
            except (KeyError, TypeError, ValueError):
                continue
            cards[card_id] = card
    return cards


def api_post_json(api_base: str, endpoint: str, data: Any, timeout: int) -> Any:
    """POST JSON to Starlight and decode the JSON response."""
    url = urllib.parse.urljoin(api_base.rstrip("/") + "/", endpoint.lstrip("/"))
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} for {url}: {body_text[:500]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach {url}: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"API returned invalid JSON for {url}") from exc


def fetch_crowd_translations(
    api_base: str, titles: list[str], timeout: int
) -> dict[str, str]:
    """Return existing community translations; missing titles stay untranslated."""
    translations: dict[str, str] = {}
    unique_titles = sorted({title.strip() for title in titles if title and title.strip()})
    for start in range(0, len(unique_titles), TRANSLATION_BATCH_SIZE):
        batch = unique_titles[start : start + TRANSLATION_BATCH_SIZE]
        try:
            payload = api_post_json(api_base, TRANSLATION_ENDPOINT, batch, timeout)
        except RuntimeError as exc:
            print(f"WARNING: Crowd Translations lookup failed for batch: {exc}", file=sys.stderr)
            continue
        if not isinstance(payload, dict):
            print("WARNING: Crowd Translations returned an unexpected response; ignoring this batch.", file=sys.stderr)
            continue
        for original, translated in payload.items():
            if isinstance(original, str) and isinstance(translated, str):
                translated = translated.strip()
                if translated and translated != original:
                    translations[original] = translated
    return translations


def add_title_translation(card: dict[str, Any], translations: dict[str, str]) -> dict[str, Any]:
    """Add title_en to a copy while preserving the original API title."""
    enriched = dict(card)
    title = card.get("title")
    if isinstance(title, str) and title in translations:
        enriched["title_en"] = translations[title]
    return enriched


def safe_folder_name(value: Any, fallback: str) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        text = fallback
    # Remove characters invalid on Windows as well as path separators/control chars.
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    text = text.rstrip(" .")
    return text or fallback


def card_folder_name(card: dict[str, Any]) -> str:
    """Keep '<card_id> - <title>'; append Japanese when English is available."""
    card_id = card.get("id", "unknown")
    original_title = card.get("title")
    translated_title = card.get("title_en")
    if translated_title and original_title and translated_title != original_title:
        folder = f"{card_id} - {translated_title} ({original_title})"
    else:
        folder = f"{card_id} - {original_title or card.get('name_only') or 'Untitled'}"
    return safe_folder_name(folder, f"Card {card_id}")


def inventory_source(source_dir: Path) -> list[Path]:
    if not source_dir.is_dir():
        raise RuntimeError(f"Source directory does not exist or is not a directory: {source_dir}")
    files = [p for p in source_dir.iterdir() if p.is_file()]
    return sorted(files, key=lambda p: p.name.casefold())


def parse_asset(path: Path) -> dict[str, Any] | None:
    for pattern in ASSET_PATTERNS:
        match = pattern.fullmatch(path.name)
        if match:
            groups = match.groupdict()
            return {
                "path": path,
                "dress_id": int(groups["dress"]),
                "character_id": int(groups["char"]) if groups.get("char") else None,
            }
    return None


def match_assets(
    source_files: list[Path], chara_id: int, dress_id: int
) -> list[Path]:
    matches: list[Path] = []
    for path in source_files:
        parsed = parse_asset(path)
        if not parsed or parsed["dress_id"] != dress_id:
            continue

        # Head files encode both IDs and must match both.
        # Other supported families encode only the dress ID.
        asset_character_id = parsed["character_id"]
        if asset_character_id is not None and asset_character_id != chara_id:
            continue
        matches.append(path)
    return matches


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Organize flat Unity asset files into Starlight character/card folders."
    )
    parser.add_argument("source", type=Path, help="Flat directory containing extracted .unity3d files")
    parser.add_argument("output", type=Path, help="Destination directory")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually create folders and copy files. Without this option, only preview the operation.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace destination files that already exist (requires --execute).",
    )
    parser.add_argument(
        "--character",
        type=int,
        help="Process only this Starlight chara_id (for example: 174).",
    )
    parser.add_argument("--api-base", default=DEFAULT_API_BASE, help=f"API base URL (default: {DEFAULT_API_BASE})")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds (default: 30)")
    parser.add_argument(
        "--no-translations",
        action="store_true",
        help="Disable Crowd Translations lookup and retain Japanese card titles.",
    )
    args = parser.parse_args()

    if args.overwrite and not args.execute:
        parser.error("--overwrite requires --execute")

    source_dir = args.source.expanduser().resolve()
    output_dir = args.output.expanduser().resolve()

    if source_dir == output_dir or source_dir in output_dir.parents:
        parser.error("Output directory must not be the source directory or a directory inside the source directory.")

    try:
        print(f"Fetching character list from {args.api_base} ...")
        characters = fetch_characters(args.api_base, args.timeout)

        if args.character is not None:
            characters = [
                character for character in characters
                if int(character.get("chara_id", -1)) == args.character
            ]
            if not characters:
                raise RuntimeError(f"Character chara_id={args.character} was not found in the API.")

        # Use each character's cards array as the primary ownership relationship.
        card_owner: dict[int, int] = {}
        character_by_id: dict[int, dict[str, Any]] = {}
        for character in characters:
            try:
                chara_id = int(character["chara_id"])
            except (KeyError, TypeError, ValueError):
                continue
            character_by_id[chara_id] = character
            for raw_card_id in character.get("cards") or []:
                try:
                    card_id = int(raw_card_id)
                except (TypeError, ValueError):
                    continue
                card_owner.setdefault(card_id, chara_id)

        card_ids = sorted(card_owner)
        print(f"Found {len(characters)} characters and {len(card_ids)} referenced cards.")
        print(f"Fetching detailed cards in batches of up to {CARD_BATCH_SIZE} ...")
        cards_by_id = fetch_cards(args.api_base, card_ids, args.timeout)

        translations: dict[str, str] = {}
        if not args.no_translations:
            titles = [
                card.get("title")
                for card in cards_by_id.values()
                if isinstance(card.get("title"), str) and card.get("title").strip()
            ]
            print(f"Looking up Crowd Translations for {len(set(titles))} unique card titles ...")
            translations = fetch_crowd_translations(args.api_base, titles, args.timeout)
            print(f"Found {len(translations)} community title translations.")
        else:
            print("Crowd Translations lookup disabled.")

        # Enrich a copy of each card; the original Japanese title remains unchanged.
        cards_by_id = {
            card_id: add_title_translation(card, translations)
            for card_id, card in cards_by_id.items()
        }

        source_files = inventory_source(source_dir)
        print(f"Found {len(source_files)} files in source directory.")

        eligible: list[dict[str, Any]] = []
        skipped_cards: list[dict[str, Any]] = []
        duplicate_groups: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)

        for card_id in card_ids:
            chara_id = card_owner[card_id]
            character = character_by_id[chara_id]
            card = cards_by_id.get(card_id)

            if card is None:
                skipped_cards.append({
                    "card_id": card_id,
                    "chara_id": chara_id,
                    "reason": "Detailed card object was not returned by the API",
                })
                continue

            # Prefer the character's cards[] ownership; flag a disagreement for audit.
            api_chara_id = card.get("chara_id")
            try:
                api_chara_id_int = int(api_chara_id) if api_chara_id is not None else chara_id
            except (TypeError, ValueError):
                api_chara_id_int = -1
            if api_chara_id_int != chara_id:
                skipped_cards.append({
                    "card_id": card_id,
                    "chara_id": chara_id,
                    "api_chara_id": api_chara_id,
                    "reason": "Card chara_id disagrees with character.cards[] ownership",
                })
                continue

            raw_dress_id = card.get("open_dress_id")
            if raw_dress_id is None or raw_dress_id == "":
                skipped_cards.append({
                    "card_id": card_id,
                    "chara_id": chara_id,
                    "card_name": card.get("name_only"),
                    "reason": "Missing open_dress_id",
                })
                continue

            try:
                dress_id = int(raw_dress_id)
            except (TypeError, ValueError):
                skipped_cards.append({
                    "card_id": card_id,
                    "chara_id": chara_id,
                    "open_dress_id": raw_dress_id,
                    "reason": "Invalid open_dress_id",
                })
                continue

            if dress_id <= 0:
                skipped_cards.append({
                    "card_id": card_id,
                    "chara_id": chara_id,
                    "open_dress_id": raw_dress_id,
                    "reason": "open_dress_id is not a positive ID",
                })
                continue

            entry = {
                "character": character,
                "card": card,
                "chara_id": chara_id,
                "dress_id": dress_id,
            }
            eligible.append(entry)
            duplicate_groups[dress_id].append({
                "chara_id": chara_id,
                "card_id": card_id,
                "card_name": card.get("name_only"),
            })

        duplicate_dress_ids = {
            str(dress_id): entries
            for dress_id, entries in duplicate_groups.items()
            if len(entries) > 1
        }

        matched_source_names: set[str] = set()
        cards_without_assets: list[dict[str, Any]] = []
        planned_copies = 0
        copied_count = 0
        existing_count = 0

        mode = "EXECUTE" if args.execute else "DRY RUN"
        print(f"\nMode: {mode}")
        print(f"Cards with valid open_dress_id: {len(eligible)}")
        print(f"Cards skipped: {len(skipped_cards)}")
        print(f"Duplicate dress IDs: {len(duplicate_dress_ids)}\n")

        # Keep track of card folder collisions within a character.
        folder_usage: collections.Counter[tuple[int, str]] = collections.Counter()

        for entry in eligible:
            character = entry["character"]
            card = entry["card"]
            chara_id = entry["chara_id"]
            dress_id = entry["dress_id"]

            character_name = safe_folder_name(
                character.get("conventional"), f"Character {chara_id}"
            )
            character_folder = f"{character_name} - {chara_id:03d}"

            base_card_folder = card_folder_name(card)
            collision_key = (chara_id, base_card_folder.casefold())
            folder_usage[collision_key] += 1
            if folder_usage[collision_key] > 1:
                base_card_folder = f"{base_card_folder} - {card.get('id')}"

            destination = output_dir / character_folder / base_card_folder
            assets = match_assets(source_files, chara_id, dress_id)

            print(
                f"[{chara_id:04d}] {character_name} / {base_card_folder} "
                f"(card={card.get('id')}, dress={dress_id})"
            )

            if not assets:
                cards_without_assets.append({
                    "chara_id": chara_id,
                    "character": character_name,
                    "card_id": card.get("id"),
                    "card_name": card.get("name_only"),
                    "open_dress_id": dress_id,
                })
                print("  [NO MATCHING ASSETS]")
            else:
                for source_file in assets:
                    matched_source_names.add(source_file.name)
                    target = destination / source_file.name
                    planned_copies += 1

                    if target.exists() and not args.overwrite:
                        existing_count += 1
                        print(f"  [EXISTS, SKIP] {source_file.name}")
                        continue

                    if args.execute:
                        destination.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source_file, target)
                        copied_count += 1
                        print(f"  [COPIED] {source_file.name}")
                    else:
                        print(f"  [DRY-RUN] {source_file.name}")

            if args.execute:
                destination.mkdir(parents=True, exist_ok=True)
                write_json(destination / "card.json", card)
                write_json(
                    output_dir / character_folder / "character.json",
                    character,
                )

        recognized_source_files = [
            path for path in source_files if parse_asset(path) is not None
        ]
        unmatched_assets = [
            {
                "filename": path.name,
                "reason": "Recognized asset filename did not match any processed eligible card",
            }
            for path in recognized_source_files
            if path.name not in matched_source_names
        ]

        summary = {
            "mode": mode.lower().replace(" ", "_"),
            "api_base": args.api_base,
            "crowd_translations_enabled": not args.no_translations,
            "crowd_translations_found": len(translations),
            "source": str(source_dir),
            "output": str(output_dir),
            "characters_processed": len(characters),
            "cards_referenced": len(card_ids),
            "detailed_cards_returned": len(cards_by_id),
            "cards_with_open_dress_id": len(eligible),
            "cards_skipped": len(skipped_cards),
            "cards_without_matching_assets": len(cards_without_assets),
            "recognized_source_assets": len(recognized_source_files),
            "matched_unique_source_assets": len(matched_source_names),
            "planned_copy_operations": planned_copies,
            "copied_files": copied_count,
            "existing_files_skipped": existing_count,
            "duplicate_dress_id_count": len(duplicate_dress_ids),
        }

        if args.execute:
            reports_dir = output_dir / "_reports"
            write_json(reports_dir / "skipped_cards.json", skipped_cards)
            write_json(reports_dir / "cards_without_assets.json", cards_without_assets)
            write_json(reports_dir / "unmatched_assets.json", unmatched_assets)
            write_json(reports_dir / "duplicate_dress_ids.json", duplicate_dress_ids)
            write_json(reports_dir / "summary.json", summary)

        print("\nSummary")
        print(json.dumps(summary, indent=2, ensure_ascii=False))

        if not args.execute:
            print("\nThis was a dry run; no files or directories were created.")
            print("Run again with --execute to perform the copies.")
        else:
            print(f"\nReports written to: {output_dir / '_reports'}")

        return 0

    except (RuntimeError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
