"""Move known gameplay exports into game, format, and generation-date folders."""
import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
from upload_ledger import LEDGER_FILENAME, load_state, save_state

GAMES = {"Delta Force": "Delta-Force", "Genshin Impact": "Genshin-Impact",
         "World War Z": "World-War-Z", "Fortnite": "Fortnite"}


def game_for(name):
    lower = name.casefold()
    for game in GAMES:
        if game.casefold().replace(" ", "") in lower.replace("-", "").replace(" ", ""):
            return game
    if lower.startswith(("df-", "delta-")):
        return "Delta Force"
    if lower == "automatic":
        return "Delta Force"
    if lower.startswith(("gi", "abyss", "genshin")):
        return "Genshin Impact"
    return None


def date_for(path):
    stamp = path.stat().st_mtime
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d")


def replace_paths(value, moves):
    if isinstance(value, str):
        for old, new in moves:
            if value.casefold().startswith(old.casefold()) and ".." not in Path(value).parts:
                return new + value[len(old):]
    if isinstance(value, list):
        return [replace_paths(item, moves) for item in value]
    if isinstance(value, dict):
        return {key: replace_paths(item, moves) for key, item in value.items()}
    return value


def organize(base, state_dir):
    state_file = state_dir / LEDGER_FILENAME
    state = load_state(state_file)
    moves = []
    for root in (base / "exports", ROOT / "exports"):
        root = root.resolve()
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            if not folder.is_dir() or folder.name in GAMES.values() or folder.name == "Queued Videos":
                continue
            videos = list(folder.rglob("*.mp4"))
            game = game_for(folder.name)
            if not game or not videos:
                continue
            formats = {"Long Videos" if "pair" in folder.name.casefold() and path.parent.name == "full"
                       else "Long Videos" if path.stat().st_size and duration(path) > 180
                       else "Shorts" for path in videos}
            if len(formats) == 1:
                kind = formats.pop()
                target = root / GAMES[game] / kind / date_for(folder) / folder.name
                if not target.resolve().is_relative_to(root) or not folder.resolve().is_relative_to(root):
                    raise ValueError("Export path escapes its root")
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(folder), str(target))
                moves.append((str(folder.resolve()), str(target.resolve())))
            elif (folder / "full").is_dir() or (folder / "short").is_dir():
                for sub in ("full", "short"):
                    source = folder / sub
                    if not source.is_dir():
                        continue
                    kind = "Long Videos" if sub == "full" else "Shorts"
                    target = root / GAMES[game] / kind / date_for(source) / folder.name
                    if not target.resolve().is_relative_to(root) or not source.resolve().is_relative_to(root):
                        raise ValueError("Export path escapes its root")
                    if target.exists():
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(source), str(target))
                    moves.append((str(source.resolve()), str(target.resolve())))
                if not any(folder.iterdir()):
                    folder.rmdir()
            else:
                target = root / GAMES[game] / "Shorts" / date_for(folder) / folder.name
                if not target.resolve().is_relative_to(root):
                    raise ValueError("Export path escapes its root")
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(folder), str(target))
                    moves.append((str(folder.resolve()), str(target.resolve())))
        for game_name in GAMES.values():
            game_root = root / game_name
            if not game_root.is_dir():
                continue
            for folder in list(game_root.iterdir()):
                if not folder.is_dir() or folder.name in {"Shorts", "Long Videos", "Saved Footage"}:
                    continue
                videos = list(folder.rglob("*.mp4"))
                if not videos or "verification" in folder.name.casefold():
                    continue
                target = game_root / "Shorts" / date_for(folder) / folder.name
                if not target.resolve().is_relative_to(root) or not folder.resolve().is_relative_to(root):
                    raise ValueError("Export path escapes its root")
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(folder), str(target))
                moves.append((str(folder.resolve()), str(target.resolve())))
        if root == (base / "exports").resolve():
            archive = base / "data" / "export-artifacts"
            if not archive.resolve().is_relative_to(base.resolve()):
                raise ValueError("Artifact path escapes the workspace")
            for folder in list(root.iterdir()):
                if not folder.is_dir() or folder.name in GAMES.values() or folder.name == "Queued Videos":
                    continue
                target = archive / folder.name
                if target.exists():
                    continue
                archive.mkdir(parents=True, exist_ok=True)
                shutil.move(str(folder), str(target))
                moves.append((str(folder.resolve()), str(target.resolve())))
            for file in list(root.iterdir()):
                if not file.is_file():
                    continue
                if file.suffix.casefold() == ".csv":
                    target = base / "reports" / file.name
                elif "test" in file.stem.casefold():
                    target = archive / "loose-files" / file.name
                elif game := game_for(file.name):
                    target = root / GAMES[game] / "Shorts" / date_for(file) / file.name
                else:
                    target = archive / "loose-files" / file.name
                if not target.resolve().is_relative_to(base.resolve()):
                    raise ValueError("File path escapes the workspace")
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(file), str(target))
                moves.append((str(file.resolve()), str(target.resolve())))
    legacy = ROOT / "exports"
    unified = base / "exports"
    for game in GAMES.values():
        source_game = legacy / game
        if not source_game.is_dir():
            continue
        for kind in ("Shorts", "Long Videos"):
            source_kind = source_game / kind
            if not source_kind.is_dir():
                continue
            for day in list(source_kind.iterdir()):
                if not day.is_dir():
                    continue
                for session in list(day.iterdir()):
                    if not session.is_dir():
                        continue
                    if "verification" in session.name.casefold():
                        target = base / "data" / "export-artifacts" / session.name
                    else:
                        target = unified / game / kind / day.name / session.name
                    if not session.resolve().is_relative_to(legacy.resolve()) or not target.resolve().is_relative_to(base.resolve()):
                        raise ValueError("Export path escapes the workspace")
                    if target.exists():
                        target = target.with_name(target.name + "-legacy")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    old = str(session.resolve())
                    shutil.move(str(session), str(target))
                    moves.append((old, str(target.resolve())))
                if not any(day.iterdir()):
                    day.rmdir()
            if not any(source_kind.iterdir()):
                source_kind.rmdir()
        if not any(source_game.iterdir()):
            source_game.rmdir()
    if legacy.is_dir() and not any(legacy.iterdir()):
        legacy.rmdir()
    if moves:
        changed = replace_paths(state, moves)
        # Ledger keys may be absolute export paths as well as arbitrary source IDs.
        changed = {replace_paths(key, moves): value for key, value in changed.items()}
        save_state(state_file, changed)
        for path in base.rglob("source.json"):
            if "retention-test" in str(path):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            updated = replace_paths(data, moves)
            if updated != data:
                path.write_text(json.dumps(updated, indent=2), encoding="utf-8")
        for name in ("inventory.json", "plan.json"):
            path = state_dir / "retention-v1" / name
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                updated = replace_paths(data, moves)
                if updated != data:
                    path.write_text(json.dumps(updated, indent=2), encoding="utf-8")
    return moves


def duration(path):
    import subprocess
    try:
        return float(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)], timeout=10))
    except (OSError, ValueError, subprocess.CalledProcessError):
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, default=ROOT.parent)
    parser.add_argument("--state", type=Path, default=ROOT / "state")
    args = parser.parse_args()
    print(f"Moved {len(organize(args.base, args.state))} export folders.")
