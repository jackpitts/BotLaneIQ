"""Download public Riot Data Dragon artwork into the offline application bundle.

No account, key or live client is involved. Original image bytes are retained.
Only explicit champion IDs from the local catalogue are requested.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    catalogue = json.loads((ROOT / "data/champions_official.json").read_text())
    knowledge = json.loads((ROOT / "data/knowledge.json").read_text())
    patch = catalogue["patch"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", patch):
        raise ValueError("Invalid asset patch")
    tasks = []
    for champion in catalogue["champions"]:
        ident = champion["id"]
        if not re.fullmatch(r"[A-Za-z0-9]+", ident):
            raise ValueError("Invalid champion ID")
        tasks.append((ident, "portrait", f"data/portraits/{ident}.png",
                      f"https://ddragon.leagueoflegends.com/cdn/{patch}/img/champion/{ident}.png"))
    for champion in knowledge["champions"]:
        ident = champion["id"]
        tasks.append((ident, "splash", f"data/splashes/{ident}.jpg",
                      f"https://ddragon.leagueoflegends.com/cdn/img/champion/splash/{ident}_0.jpg"))

    def fetch(task):
        ident, kind, relative, url = task
        path = ROOT / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file():
            request = urllib.request.Request(url, headers={"User-Agent": "BotLaneIQ-assets/0.4.0"})
            with urllib.request.urlopen(request, timeout=30) as response:
                if not response.url.startswith("https://ddragon.leagueoflegends.com/"):
                    raise ValueError("Unexpected asset origin")
                blob = response.read(4_000_001)
            if len(blob) > 4_000_000:
                raise ValueError("Oversized image")
            if not (blob.startswith(b"\x89PNG\r\n\x1a\n") if kind == "portrait" else blob.startswith(b"\xff\xd8")):
                raise ValueError("Invalid image signature")
            path.write_bytes(blob)
        blob = path.read_bytes()
        return {"champion": ident, "kind": kind, "path": relative, "url": url,
                "patch": patch if kind == "portrait" else None,
                "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}

    entries, failures = [], []
    with ThreadPoolExecutor(max_workers=8) as pool:
        pending = {pool.submit(fetch, task): task for task in tasks}
        for future in as_completed(pending):
            task = pending[future]
            try:
                entries.append(future.result())
            except Exception as exc:
                failures.append({"champion": task[0], "kind": task[1], "error": str(exc)})
    manifest = {"source": "Riot Games Data Dragon", "documentation": "https://developer.riotgames.com/docs/lol#data-dragon",
                "captured_at": datetime.now(timezone.utc).isoformat(), "portrait_patch": patch,
                "splash_notice": "Official base-skin splash URLs are not versioned; hashes pin the included bytes.",
                "attribution": "Champion names and artwork © Riot Games. BotLane IQ is not endorsed by Riot Games.",
                "assets": sorted(entries, key=lambda x: (x["kind"], x["champion"])), "failures": failures}
    (ROOT / "data/artwork_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"downloaded": len(entries), "bytes": sum(x["bytes"] for x in entries), "failures": failures}))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
