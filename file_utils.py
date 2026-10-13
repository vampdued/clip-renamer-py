import os
import json
import xml.etree.ElementTree as ET
from typing import List, Dict, Any

def save_nfo(video_data: Dict[str, Any], output_path: str):
    """
    Generate an NFO file in Kodi-compatible XML format.
    `video_data` should contain: title, year, plot, tags (list), actresses (list)
    """
    movie = ET.Element("movie")

    title = ET.SubElement(movie, "title")
    title.text = video_data.get("title", "Untitled Clip")

    year = ET.SubElement(movie, "year")
    year.text = str(video_data.get("year", "2025"))

    plot = ET.SubElement(movie, "plot")
    plot.text = video_data.get("plot", "")

    for tag_text in video_data.get("tags", []):
        tag = ET.SubElement(movie, "tag")
        tag.text = tag_text

    for actress in video_data.get("actresses", []):
        actor = ET.SubElement(movie, "actor")
        name = ET.SubElement(actor, "name")
        name.text = actress

    tree = ET.ElementTree(movie)
    nfo_filename = os.path.splitext(output_path)[0] + ".nfo"
    try:
        tree.write(nfo_filename, encoding="utf-8", xml_declaration=True)
    except Exception as e:
        print(f"Error writing NFO file {nfo_filename}: {e}")

def load_history(history_file: str) -> List[Dict[str, Any]]:
    """Loads the rename history from a JSON file."""
    if os.path.exists(history_file):
        try:
            with open(history_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            print(f"Could not load history file {history_file}: {e}")
    return []

def save_history(history_data: List[Dict[str, Any]], history_file: str):
    """Saves the rename history to a JSON file."""
    try:
        with open(history_file, 'w', encoding='utf-8') as f:
            json.dump(history_data, f, indent=2, ensure_ascii=False)
    except IOError as e:
        print(f"Could not save history file {history_file}: {e}")

def load_heroine_codes(filename: str) -> Dict[str, Dict[str, Any]]:
    """Loads heroine codes from a JSON file."""
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # Basic validation
        return {k: v for k, v in data.items() if isinstance(v, dict) and 'code' in v}
    except (FileNotFoundError, json.JSONDecodeError, IOError) as e:
        print(f"Could not load heroine codes file {filename}: {e}")
        return {}
