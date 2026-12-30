"""Обновляет yt-dlp в папке downloader. Старая версия заменяется, только если новая запустилась."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request

folder = os.path.abspath(sys.argv[1])
new, old = folder + ".new", folder + ".old"


def pip(*packages):
    subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", "--only-binary=:all:",
                    "--target", new, *packages], check=True)


def main():
    with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=20) as answer:
        latest = json.load(answer)["info"]["version"]
    if glob.glob(os.path.join(folder, f"yt_dlp-{latest}.dist-info")):
        return print("SAME")
    for extra in (new, old):
        shutil.rmtree(extra, ignore_errors=True)
    pip(f"yt-dlp=={latest}")
    with open(glob.glob(os.path.join(new, "yt_dlp-*.dist-info", "METADATA"))[0], encoding="utf-8") as f:
        ejs = re.search(r"^Requires-Dist: (yt-dlp-ejs==[\w.]+)", f.read(), re.M)
    if ejs:  # дополнение для YouTube должно быть ровно той версии, которую просит yt-dlp
        pip(ejs[1])
    subprocess.run([sys.executable, "-m", "yt_dlp", "--ignore-config", "--version"], check=True, cwd=new,
                   env={**os.environ, "PYTHONPATH": new})
    if os.path.isdir(folder):
        os.rename(folder, old)
    try:
        os.rename(new, folder)
    except OSError:
        if os.path.isdir(old):
            os.rename(old, folder)
        raise
    shutil.rmtree(old, ignore_errors=True)
    print("NEW")


main()
