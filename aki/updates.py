"""Manual, hash-verified upgrades and rollbacks from an explicitly chosen repository."""

import os, re, subprocess
from dataclasses import dataclass
import requests
from . import __version__
from .models import download, digest


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    sha: str

    @property
    def newer(self):
        return version(self.version) > version(__version__)


def version(tag):
    if not re.fullmatch(r"v?\d{1,5}\.\d{1,5}\.\d{1,5}", tag):
        raise ValueError("Неверная версия.")
    return tuple(int(x) for x in tag.lstrip("v").split("."))


def releases(repo):
    if not re.fullmatch(r"[\w-]{1,39}/[\w.-]{1,80}", repo, re.ASCII) or ".." in repo:
        raise ValueError("Укажите доверенный репозиторий в формате владелец/проект.")
    r = requests.get(f"https://api.github.com/repos/{repo}/releases", timeout=12)
    r.raise_for_status()
    items = []
    for release in r.json():
        tag = release.get("tag_name", "")
        if release["draft"] or release["prerelease"]:
            continue
        try:
            version(tag)
        except ValueError:
            continue
        url = f"https://github.com/{repo}/releases/download/{tag}/AKI-Setup.exe"
        for asset in release["assets"]:
            sha = asset.get("digest") or ""
            if (
                asset.get("browser_download_url") == url
                and re.fullmatch("sha256:[a-f0-9]{64}", sha)
                and 0 < asset["size"] <= 2**31
            ):
                items.append(Release(tag, url, asset["size"], sha[7:]))
    return sorted(items, key=lambda r: version(r.version), reverse=True)


def fetch(root, r, progress):
    folder = root / "updates"
    folder.mkdir(exist_ok=True)
    file = folder / f"AKI-Setup-{r.version}.exe"
    if not file.exists() or digest(file) != r.sha:
        download(r.url, file, r.size, r.sha, progress)
    if digest(file) != r.sha:
        raise ValueError("Нарушена целостность обновления.")
    return file


def panel(w):
    from .ui import label, button, row
    from PySide6.QtWidgets import QComboBox, QMessageBox, QProgressBar

    l = w.pages[10]
    l.addWidget(label("AKI  " + __version__, "title"))
    l.addWidget(
        label(
            "Укажите только доверенный репозиторий GitHub. Проверка SHA-256 подтверждает целостность файла. Владельцу репозитория необходимо доверять. Для отката выберите более ранний выпуск.",
            "muted",
            True,
        )
    )
    repo = w.pref(10, "Репозиторий GitHub", "repo", "")
    repo.setPlaceholderText("owner/project")
    w.pref(10, "Проверять обновления при запуске", "check_start", False)
    choices = QComboBox()
    note = label("Проверка ещё не запускалась.", "muted", True)
    bar = QProgressBar()
    bar.setValue(0)

    def ready(items):
        choices.clear()
        for r in items:
            choices.addItem(
                r.version
                + ("   •   обновление" if r.newer else "   •   установка / откат"),
                r,
            )
        note.setText(
            "Нет выпусков с SHA-256."
            if not items
            else "Выберите версию и подтвердите установку."
        )
        if items and items[0].newer:
            from datetime import datetime
            from .productivity import quiet

            if not quiet(w.db, datetime.now().hour):
                w.notify("Доступна AKI " + items[0].version)

    def check():
        name = repo.text().strip()
        choices.clear()
        note.setText("Проверяю GitHub Releases…")
        w.job(
            lambda: releases(name),
            lambda items: ready(items) if name == repo.text().strip() else None,
            lambda s: note.setText(s),
        )

    def install():
        r = choices.currentData()
        if not r:
            return w.error("Сначала выберите проверенный выпуск.")
        if os.name != "nt":
            return w.error("Установка доступна на Windows.")
        if (
            QMessageBox.question(
                w,
                "Установить выпуск и закрыть AKI?",
                r.url + "\nSHA-256 " + r.sha,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return

        def launch(p):
            action.setEnabled(True)
            try:
                subprocess.Popen([str(p)])
                w.quit()
            except OSError as ex:
                w.error(str(ex))

        action.setEnabled(False)
        w.job(
            lambda: fetch(
                w.db.root,
                r,
                lambda n, total: w.bus.post.emit(
                    lambda: bar.setValue(100 * n // total)
                ),
            ),
            launch,
            lambda s: (action.setEnabled(True), w.error(s)),
        )

    action = button("Скачать и установить", install)
    repo.textChanged.connect(choices.clear)
    l.addWidget(row(button("Проверить", check, "action"), choices, action, None))
    l.addWidget(note)
    l.addWidget(bar)
    w.check_updates = check
