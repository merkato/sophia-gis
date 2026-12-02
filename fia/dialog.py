"""Okno konfiguracji. Konfiguracja zapisywana jest w samym projekcie (sekcja "sophia"),
więc podróżuje razem z plikiem .qgz; plik .portal.json jest generowany przy zapisie/publikacji."""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata

from qgis.core import QgsLayerTreeGroup, QgsProject, QgsRasterLayer, QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import basemap_sources, checks, credentials, photosync, publish, rasters
from .raster_upload_tab import RasterUploadTab
from .scope_tab import ScopeTab
from .tools import ToolsTab

SCOPE = "sophia"
LEVEL_COLORS = {"error": QColor("#c92a2a"), "warning": QColor("#e67700"), "info": QColor("#1971c2")}


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("ł", "l").replace("Ł", "L"))
    text = text.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "projekt"


def load_config() -> dict:
    raw, ok = QgsProject.instance().readEntry(SCOPE, "config", "")
    try:
        return json.loads(raw) if ok and raw else {}
    except ValueError:
        return {}


def save_config(cfg: dict) -> None:
    QgsProject.instance().writeEntry(SCOPE, "config", json.dumps(cfg, ensure_ascii=False))
    QgsProject.instance().setDirty(True)


def _check_item(checked: bool, enabled: bool = True) -> QTableWidgetItem:
    item = QTableWidgetItem()
    flags = Qt.ItemFlag.ItemIsUserCheckable | (Qt.ItemFlag.ItemIsEnabled if enabled else Qt.ItemFlag.NoItemFlags)
    item.setFlags(flags)
    item.setCheckState(Qt.CheckState.Checked if checked and enabled else Qt.CheckState.Unchecked)
    return item


class FiaDialog(QDialog):
    LAYER_COLS = ["Warstwa", "Edycja", "Zdjęcia / pliki", "Popup", "Tylko w QGIS", "Suwak krycia", "Stan"]

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.setWindowTitle("Fia – konfiguracja projektu Sophia")
        self.resize(900, 600)
        self.cfg = load_config()
        self.prj = QgsProject.instance()

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_layers_tab(), "Warstwy")
        self.tabs.addTab(self._build_rasters_tab(), "Rastry")
        self._token_cache: tuple[str, str, str, float] | None = None
        self.upload_tab = RasterUploadTab(
            iface, server=lambda: (self.url.text().strip(), self.verify.isChecked()), token=self._token,
            slug=lambda: self.cfg.get("slug") or self.slug.text())
        self.tabs.addTab(self.upload_tab, "Wysyłka rastrów")
        self.tabs.addTab(self._build_reports_tab(), "Raporty")
        self.tabs.addTab(self._build_files_tab(), "Pliki")
        self.tools_tab = ToolsTab(self.cfg.get("tools", []))
        self.tabs.addTab(self.tools_tab, "Narzędzia pobierania")
        self.scope_tab = ScopeTab(self.cfg.get("scope") or {}, self.cfg.get("layers", {}))
        self.tabs.addTab(self.scope_tab, "Zakres danych")
        self.tabs.addTab(self._build_diag_tab(), "Diagnostyka")
        self.tabs.addTab(self._build_publish_tab(), "Serwer")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Zapisz konfigurację")
        buttons.accepted.connect(self.on_save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)
        lay.addWidget(buttons)

    # ------------------------------------------------------------------ Warstwy
    def _build_layers_tab(self) -> QWidget:
        w = QWidget()
        self.layer_table = QTableWidget(0, len(self.LAYER_COLS))
        self.layer_table.setHorizontalHeaderLabels(self.LAYER_COLS)
        self.layer_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.layer_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.layer_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.layer_table.itemChanged.connect(self._on_layer_item_changed)
        self._fill_layers()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(
            "Pola, aliasy, widżety formularza, relacje i wydruki są odczytywane automatycznie z projektu.\n"
            "Tutaj wskazujesz tylko, co ma być edytowalne w portalu. Zdjęcia i pliki: widżet „Załącznik” "
            "w polu albo tabela w relacji (docs/user/zalaczniki.md).\n"
            "„Suwak krycia” — przezroczystość warstwy wektorowej ustawiana w portalu (osobny obraz z serwera). "
            "Tryb mieszania (np. Mnożenie) portal bierze ze stylu warstwy."))
        lay.addWidget(self.layer_table)
        return w

    def _fill_layers(self):
        layer_cfg = self.cfg.get("layers", {})
        # wektory i rastry z usług sieciowych (WMS/WMTS/XYZ — np. podkłady „Tylko w QGIS” do wydruków)
        vectors = [lyr for lyr in self.prj.mapLayers().values()
                   if isinstance(lyr, QgsVectorLayer) or (isinstance(lyr, QgsRasterLayer) and lyr.providerType() == "wms")]
        self.layer_table.blockSignals(True)
        self.layer_table.setRowCount(len(vectors))
        for row, lyr in enumerate(sorted(vectors, key=lambda x: x.name().lower())):
            c = layer_cfg.get(lyr.id(), {})
            is_pg = lyr.providerType() == "postgres"
            name = QTableWidgetItem(lyr.name())
            name.setData(Qt.ItemDataRole.UserRole, lyr.id())
            name.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.layer_table.setItem(row, 0, name)
            self.layer_table.setItem(row, 1, _check_item(c.get("editable", False), is_pg))
            att = QTableWidgetItem(checks.attachment_summary(lyr))
            att.setFlags(Qt.ItemFlag.ItemIsEnabled)
            att.setToolTip("Wykryte z projektu: pola z widżetem Załącznik i tabele w relacji")
            self.layer_table.setItem(row, 2, att)
            self.layer_table.setItem(row, 3, _check_item(c.get("popup", True), isinstance(lyr, QgsVectorLayer)))
            self.layer_table.setItem(row, 4, _check_item(c.get("hidden", False)))
            slider = _check_item(c.get("opacity_slider", False), isinstance(lyr, QgsVectorLayer))
            slider.setToolTip("Suwak przezroczystości przy warstwie w portalu — warstwa rysowana osobnym obrazem "
                              "(jedno zapytanie do serwera więcej przy każdym przesunięciu mapy)")
            self.layer_table.setItem(row, 5, slider)
            self._update_layer_status(row)
        self.layer_table.blockSignals(False)

    def _update_layer_status(self, row: int):
        lid = self.layer_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        lyr = self.prj.mapLayer(lid)
        want_edit = self.layer_table.item(row, 1).checkState() == Qt.CheckState.Checked
        issues = checks.layer_issues(lyr, want_edit)
        worst = next((lvl for lvl in ("error", "warning", "info") if any(i[0] == lvl for i in issues)), None)
        item = QTableWidgetItem("; ".join(m for _, m in issues) or "OK")
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setToolTip("\n".join(f"[{lvl}] {m}" for lvl, m in issues))
        if worst:
            item.setForeground(LEVEL_COLORS[worst])
        self.layer_table.blockSignals(True)
        self.layer_table.setItem(row, 6, item)
        self.layer_table.blockSignals(False)

    def _on_layer_item_changed(self, item: QTableWidgetItem):
        if item.column() == 1:
            self._update_layer_status(item.row())

    # ------------------------------------------------------------------ Rastry
    def _build_rasters_tab(self) -> QWidget:
        w = QWidget()
        self.raster_table = QTableWidget(0, 2)
        self.raster_table.setHorizontalHeaderLabels(["Grupa w drzewie warstw", "Mozaika (jedna warstwa w portalu)"])
        self.raster_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._fill_raster_groups()

        btn_group = QPushButton("Dodaj katalog GeoTIFF jako grupę…")
        btn_group.clicked.connect(self.on_add_tiff_group)
        btn_vrt = QPushButton("Zbuduj VRT + piramidy z katalogu GeoTIFF… (zalecane)")
        btn_vrt.clicked.connect(self.on_build_vrt)
        row = QHBoxLayout()
        row.addWidget(btn_group)
        row.addWidget(btn_vrt)
        row.addStretch()

        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(
            "Grupa oznaczona jako mozaika jest w portalu jednym przełącznikiem — "
            "wszystkie arkusze włączają się razem.\n"
            "Przy dużej liczbie arkuszy użyj VRT: jeden plik, piramidy i szybkie renderowanie przez QGIS Server."))
        lay.addLayout(row)
        lay.addWidget(self.raster_table)
        return w

    def _fill_raster_groups(self):
        marked = set(self.cfg.get("raster_groups", []))
        groups: list[QgsLayerTreeGroup] = []

        def walk(g: QgsLayerTreeGroup):
            for ch in g.children():
                if isinstance(ch, QgsLayerTreeGroup):
                    groups.append(ch)
                    walk(ch)
        walk(self.prj.layerTreeRoot())
        self.raster_table.setRowCount(len(groups))
        for row, g in enumerate(groups):
            name = QTableWidgetItem(g.name())
            name.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.raster_table.setItem(row, 0, name)
            only_rasters = bool(g.findLayers()) and all(isinstance(n.layer(), QgsRasterLayer)
                                                       for n in g.findLayers())
            self.raster_table.setItem(row, 1, _check_item(g.name() in marked, only_rasters))

    def _mark_group(self, name: str):
        self.cfg.setdefault("raster_groups", [])
        if name not in self.cfg["raster_groups"]:
            self.cfg["raster_groups"].append(name)
        self._fill_raster_groups()

    def on_add_tiff_group(self):
        folder = QFileDialog.getExistingDirectory(self, "Katalog z plikami GeoTIFF")
        if not folder:
            return
        name, ok = QInputDialog.getText(self, "Nazwa grupy", "Nazwa grupy w drzewie:", text=os.path.basename(folder))
        if ok and name:
            rasters.add_as_group(folder, name)
            self._mark_group(name)

    def on_build_vrt(self):
        folder = QFileDialog.getExistingDirectory(self, "Katalog z plikami GeoTIFF")
        if not folder:
            return
        name, ok = QInputDialog.getText(self, "Nazwa warstwy", "Nazwa mozaiki:", text=os.path.basename(folder))
        if not (ok and name):
            return
        vrt_path = os.path.join(folder, f"{slugify(name)}.vrt")
        try:
            self.setCursor(Qt.CursorShape.WaitCursor)
            rasters.build_vrt(folder, vrt_path, name)
            self._mark_group(name)
            self.upload_tab.refresh()
            QMessageBox.information(self, "Fia", f"Utworzono {vrt_path}.\n"
                                    "Na serwer wyślesz go w zakładce „Wysyłka rastrów” (GeoTIFF + VRT + .ovr).")
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Fia", str(e))
        finally:
            self.unsetCursor()

    # ------------------------------------------------------------------ Raporty
    def _build_reports_tab(self) -> QWidget:
        w = QWidget()
        self.report_table = QTableWidget(0, 4)
        self.report_table.setHorizontalHeaderLabels(["Wydruk (layout)", "Tytuł w portalu", "Włączony", "Rodzaj"])
        self.report_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        rep_cfg = {r["layout"]: r for r in self.cfg.get("reports", [])}
        layouts = self.prj.layoutManager().printLayouts()
        self.report_table.setRowCount(len(layouts))
        for row, layout in enumerate(layouts):
            rc = rep_cfg.get(layout.name(), {})
            name = QTableWidgetItem(layout.name())
            name.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.report_table.setItem(row, 0, name)
            self.report_table.setItem(row, 1, QTableWidgetItem(rc.get("title", layout.name())))
            self.report_table.setItem(row, 2, _check_item(rc.get("enabled", True)))
            atlas = layout.atlas()
            kind = (f"Dla obiektu (atlas: {atlas.coverageLayer().name()})"
                    if atlas.enabled() and atlas.coverageLayer() else "Wydruk widoku mapy")
            k = QTableWidgetItem(kind)
            k.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.report_table.setItem(row, 3, k)
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("Raporty to wydruki z projektu. Wydruk z włączonym atlasem staje się raportem "
                             "dla wskazanego obiektu (np. karta działki z tabelą właścicieli)."))
        lay.addWidget(self.report_table)
        bm = QPushButton("Dodaj podkłady Sophii do projektu…")
        bm.clicked.connect(self.on_add_basemaps)
        note = QLabel("QGIS Server drukuje tylko warstwy projektu. Żeby podkład albo nakładka z katalogu Sophii "
                      "była na wydruku z szablonu, projekt musi mieć warstwę z tej samej usługi — przycisk dodaje "
                      "wybrane podkłady jako warstwy „Tylko w QGIS” (adres portalu z zakładki Publikacja).")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addWidget(bm)
        return w

    def on_add_basemaps(self):
        """Podkłady z katalogu Sophii → warstwy projektu „Tylko w QGIS” (grupa „Podkłady Sophii”, wyłączone)."""
        url = self.url.text().strip().rstrip("/")
        try:
            catalog = publish.get_json(f"{url}/api/basemaps", self.verify.isChecked())
        except publish.ApiError as exc:
            QMessageBox.warning(self, "Fia", f"Nie udało się pobrać katalogu podkładów z {url}:\n{exc}")
            return
        existing = [lyr for lyr in self.prj.mapLayers().values() if isinstance(lyr, QgsRasterLayer)]
        crs = self.prj.crs().authid() or "EPSG:2180"
        dlg = QDialog(self)
        dlg.setWindowTitle("Podkłady Sophii")
        lst = QListWidget()
        for b in catalog:
            src = basemap_sources.layer_source(b["kind"], b.get("config") or {}, crs)
            have = next((lyr for lyr in existing if basemap_sources.matches(b["kind"], b.get("config") or {}, lyr.source())), None)
            label = f"{b['name']}{' (nakładka)' if b.get('is_overlay') else ''}"
            it = QListWidgetItem(label)
            if src is None:
                it.setText(f"{label} — warstwa projektu Sophii, nie wymaga dodawania")
                it.setFlags(Qt.ItemFlag.NoItemFlags)
            elif have is not None:
                it.setText(f"{label} — już w projekcie („{have.name()}”)")
                it.setFlags(Qt.ItemFlag.NoItemFlags)
            else:
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked)
                it.setData(Qt.ItemDataRole.UserRole, (b["name"], *src))
            lst.addItem(it)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("Zaznaczone podkłady trafią do grupy „Podkłady Sophii” (wyłączone w QGIS, ukryte w Sophii)."))
        v.addWidget(lst)
        v.addWidget(buttons)
        if not catalog or dlg.exec() != QDialog.DialogCode.Accepted:
            if not catalog:
                QMessageBox.information(self, "Fia", "Katalog podkładów Sophii jest pusty.")
            return
        chosen = [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                  if lst.item(i).flags() & Qt.ItemFlag.ItemIsUserCheckable and lst.item(i).checkState() == Qt.CheckState.Checked]
        if not chosen:
            return
        self.cfg = self._collect()
        root = self.prj.layerTreeRoot()
        # na dole drzewa — pod warstwami projektu, jak podkład
        group = root.findGroup("Podkłady Sophii") or root.insertGroup(len(root.children()), "Podkłady Sophii")
        added, failed = [], []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for name, provider, source in chosen:
                lyr = QgsRasterLayer(source, name, provider)
                if not lyr.isValid():
                    failed.append(name)
                    continue
                props = lyr.serverProperties() if hasattr(lyr, "serverProperties") else lyr
                props.setShortName(f"podklad-{slugify(name)}")
                self.prj.addMapLayer(lyr, False)
                group.addLayer(lyr).setItemVisibilityChecked(False)
                self.cfg.setdefault("layers", {})[lyr.id()] = {"editable": False, "popup": False, "hidden": True}
                added.append(name)
        finally:
            QApplication.restoreOverrideCursor()
        save_config(self.cfg)
        self._fill_layers()
        msg = f"Dodano: {', '.join(added) or '—'}."
        if failed:
            msg += f"\nNie udało się wczytać (usługa niedostępna?): {', '.join(failed)}."
        QMessageBox.information(self, "Fia", msg + "\nZapisz projekt i opublikuj go ponownie.")

    # ------------------------------------------------------------------ Pliki (limity wielkości)
    def _build_files_tab(self) -> QWidget:
        """Pola „Załącznik” warstw PostGIS z limitem wielkości pliku (MB). 0 = limit globalny serwera.
        Przy publikacji limity trafiają na serwer (panel → Projekty → Przechowywanie plików)."""
        w = QWidget()
        self.files_table = QTableWidget(0, 4)
        self.files_table.setHorizontalHeaderLabels(["Warstwa", "Pole", "Rodzaj", "Limit pliku (MB)"])
        self.files_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        limits = self.cfg.get("upload_limits", {})
        rows = []
        for lyr in sorted(self.prj.mapLayers().values(), key=lambda x: x.name().lower()):
            if not isinstance(lyr, QgsVectorLayer) or lyr.providerType() != "postgres":
                continue
            for idx, fld in enumerate(lyr.fields()):
                setup = lyr.editorWidgetSetup(idx)
                if setup.type() == "ExternalResource" and not checks.holds_urls(lyr, idx):
                    rows.append((lyr, fld.name(), "zdjęcia" if checks.is_photo_config(setup.config() or {}) else "dokumenty"))
        self.files_table.setRowCount(len(rows))
        for row, (lyr, field, kind) in enumerate(rows):
            for col, text in enumerate((lyr.name(), field, kind)):
                it = QTableWidgetItem(text)
                it.setFlags(Qt.ItemFlag.ItemIsEnabled)
                if col == 0:
                    it.setData(Qt.ItemDataRole.UserRole, f"{lyr.id()}:{field}")
                self.files_table.setItem(row, col, it)
            spin = QDoubleSpinBox()
            spin.setRange(0, 10000)
            spin.setDecimals(1)
            spin.setSingleStep(1)
            spin.setSpecialValueText("domyślny (serwer)")
            spin.setValue(float(limits.get(f"{lyr.id()}:{field}") or 0))
            self.files_table.setCellWidget(row, 3, spin)
        lay = QVBoxLayout(w)
        note = QLabel("Limit wielkości jednego pliku wgrywanego w Sophii do pola „Załącznik” (zdjęcia, dokumenty). "
                      "„Domyślny” = limit globalny serwera; limit można tylko obniżyć — wyższy serwer pominie. "
                      "Przy publikacji limity trafiają na serwer i zastępują ustawienia z panelu administratora "
                      "(Projekty → Przechowywanie plików) dla tych pól.")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addWidget(self.files_table)
        if not rows:
            lay.addWidget(QLabel("Projekt nie ma pól z widżetem „Załącznik” w warstwach PostGIS."))
        return w

    def _upload_limits(self) -> dict:
        out = {}
        for row in range(self.files_table.rowCount()):
            mb = self.files_table.cellWidget(row, 3).value()
            if mb > 0:
                out[self.files_table.item(row, 0).data(Qt.ItemDataRole.UserRole)] = round(mb, 1)
        return out

    # ------------------------------------------------------------------ Diagnostyka
    def _build_diag_tab(self) -> QWidget:
        w = QWidget()
        self.diag_tree = QTreeWidget()
        self.diag_tree.setHeaderLabels(["Obiekt", "Poziom", "Komunikat"])
        self.diag_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        btn = QPushButton("Sprawdź projekt")
        btn.clicked.connect(self.run_diagnostics)
        self.pk_btn = QPushButton()
        self.pk_btn.setToolTip("Widoki PostgreSQL: QGIS Server sprawdza unikalność klucza przy każdej zmianie filtra — "
                               "w Sophii przy każdym żądaniu mapy z zakresem danych. Wyłącz, gdy klucz widoku jest unikalny.")
        self.pk_btn.clicked.connect(self.on_disable_pk_unicity)
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(btn)
        row.addWidget(self.pk_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self.diag_tree)
        self.run_diagnostics()
        return w

    def _pk_views(self) -> list:
        return [lyr for lyr in self.prj.mapLayers().values() if checks.pk_unicity_checked(lyr)]

    def on_disable_pk_unicity(self):
        views = self._pk_views()
        if not views:
            return
        names = "\n".join(f"• {v.name()}" for v in views)
        if QMessageBox.question(self, "Fia", "Wyłączyć sprawdzanie unikalności klucza w widokach?\n\n" + names +
                                "\n\nKlucz każdego widoku musi być unikalny (inaczej obiekty mogą się mylić w formularzach). "
                                "Zapisz potem projekt i opublikuj go.") != QMessageBox.StandardButton.Yes:
            return
        for v in views:
            checks.disable_pk_unicity(v)
        self.prj.setDirty(True)
        self.run_diagnostics()

    def run_diagnostics(self) -> int:
        self.diag_tree.clear()
        n = len(self._pk_views())
        self.pk_btn.setText(f"Wyłącz sprawdzanie unikalności klucza w widokach ({n})")
        self.pk_btn.setEnabled(n > 0)
        layer_cfg = self._collect()["layers"]
        rows = list(checks.project_issues())
        for lyr in self.prj.mapLayers().values():
            want_edit = layer_cfg.get(lyr.id(), {}).get("editable", False)
            rows += [(lyr.name(), lvl, msg) for lvl, msg in checks.layer_issues(lyr, want_edit)]
        errors = 0
        for obj, lvl, msg in sorted(rows, key=lambda r: ("error", "warning", "info").index(r[1])):
            it = QTreeWidgetItem([obj, lvl, msg])
            it.setForeground(1, LEVEL_COLORS[lvl])
            self.diag_tree.addTopLevelItem(it)
            errors += lvl == "error"
        if not rows:
            self.diag_tree.addTopLevelItem(QTreeWidgetItem(["Projekt", "ok", "Nie znaleziono problemów"]))
        return errors

    # ------------------------------------------------------------------ Publikacja
    def _build_publish_tab(self) -> QWidget:
        w = QWidget()
        s = QgsSettings()
        self.url = QLineEdit(s.value("fia/url", "https://localhost"))
        self.login = QLineEdit(s.value("fia/login", "admin"))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.remember = QCheckBox("Zapamiętaj w menedżerze uwierzytelniania QGIS")
        self.remember.setChecked(bool(credentials.saved_id()))
        if credentials.saved_id():
            self.password.setPlaceholderText("zapisane w menedżerze uwierzytelniania QGIS")
        self.verify = QCheckBox("Weryfikuj certyfikat SSL")
        self.verify.setChecked(s.value("fia/verify_ssl", True, type=bool))
        title = self.cfg.get("title") or self.prj.title() or self.prj.baseName()
        self.title = QLineEdit(title)
        self.slug = QLineEdit(self.cfg.get("slug") or slugify(title))
        btn = QPushButton("Zapisz projekt i opublikuj")
        btn.clicked.connect(self.on_publish)
        self.send_rasters = QCheckBox("Po publikacji wyślij zmienione rastry (zakładka „Wysyłka rastrów”)")
        self.send_rasters.setChecked(s.value("fia/send_rasters", False, type=bool))
        sync_btn = QPushButton("Pobierz zdjęcia z serwera do folderu projektu")
        sync_btn.clicked.connect(self.on_sync_photos)

        form = QFormLayout(w)
        form.addRow("Adres portalu", self.url)
        form.addRow("Login", self.login)
        form.addRow("Hasło", self.password)
        form.addRow("", self.remember)
        form.addRow("", self.verify)
        form.addRow("Tytuł projektu (menu)", self.title)
        form.addRow("Identyfikator (URL)", self.slug)
        form.addRow("", self.send_rasters)
        form.addRow("", btn)
        note = QLabel("Publikacja (administrator albo autor projektów) wysyła plik projektu i konfigurację; "
                      "rastry z plików — z zaznaczoną opcją powyżej albo w zakładce „Wysyłka rastrów” "
                      "(biblioteka data/rasters — tylko administrator).")
        note.setWordWrap(True)
        form.addRow(note)
        form.addRow("", sync_btn)
        note2 = QLabel("Zdjęcia dodane w WebUI trafiają do podkatalogu „zdjecia” folderu projektu — QGIS pokazuje je "
                       "w formularzu (widżet Załącznik, ścieżka względna). Pobierane są tylko zdjęcia obiektów, "
                       "które Twoje konto może oglądać, i tylko nowe lub zmienione pliki.")
        note2.setWordWrap(True)
        form.addRow(note2)
        return w

    # ------------------------------------------------------------------ zapis / publikacja
    def _collect(self) -> dict:
        cfg = dict(self.cfg)
        layers = {}
        for row in range(self.layer_table.rowCount()):
            lid = self.layer_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            layers[lid] = {
                "editable": self.layer_table.item(row, 1).checkState() == Qt.CheckState.Checked,
                "popup": self.layer_table.item(row, 3).checkState() == Qt.CheckState.Checked,
                "hidden": self.layer_table.item(row, 4).checkState() == Qt.CheckState.Checked,
                "opacity_slider": self.layer_table.item(row, 5).checkState() == Qt.CheckState.Checked,
            }
        rules = self.scope_tab.layer_rules()
        for lid, rule in rules.items():
            if lid in layers:
                layers[lid]["scope"] = rule
        cfg["layers"] = layers
        scope = self.scope_tab.scope_value()
        if scope:
            cfg["scope"] = scope
        else:
            cfg.pop("scope", None)
        cfg["raster_groups"] = [
            self.raster_table.item(r, 0).text() for r in range(self.raster_table.rowCount())
            if self.raster_table.item(r, 1).checkState() == Qt.CheckState.Checked
        ]
        cfg["tools"] = self.tools_tab.value()
        cfg["upload_limits"] = self._upload_limits()
        cfg["reports"] = [
            {"layout": self.report_table.item(r, 0).text(), "title": self.report_table.item(r, 1).text(),
             "enabled": self.report_table.item(r, 2).checkState() == Qt.CheckState.Checked}
            for r in range(self.report_table.rowCount())
        ]
        if hasattr(self, "title"):
            cfg["title"] = self.title.text().strip()
            cfg["slug"] = self.slug.text().strip()
        cfg["version"] = 1
        return cfg

    def _portal_json(self, cfg: dict) -> dict:
        return {k: cfg[k] for k in ("version", "layers", "raster_groups", "reports", "tools", "scope", "map", "upload_limits")
                if k in cfg}

    def on_save(self):
        self.cfg = self._collect()
        save_config(self.cfg)
        if self.prj.fileName():
            path = os.path.splitext(self.prj.fileName())[0] + ".portal.json"
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._portal_json(self.cfg), f, ensure_ascii=False, indent=2)
        self.iface.messageBar().pushSuccess("Fia", "Konfiguracja zapisana (zapisz też projekt).")

    # ------------------------------------------------------------------ logowanie / zdjęcia
    def _token(self) -> str | None:
        """Loguje do Sophii: hasło z pola albo z menedżera uwierzytelniania QGIS. Rzuca publish.ApiError."""
        url, login, password = self.url.text().strip(), self.login.text().strip(), self.password.text()
        c = self._token_cache                  # token na czas pracy okna (publikacja + rastry bez ponownego hasła)
        if c and not password and c[0] == url and c[1] == login and time.monotonic() - c[3] < 30 * 60:
            return c[2]
        typed = bool(password)
        if not typed:
            saved = credentials.load()
            if saved and (not login or saved[0] == login):
                login, password = saved
        if not password:
            QMessageBox.warning(self, "Fia", "Podaj hasło (albo zapisz je w menedżerze uwierzytelniania QGIS).")
            return None
        s = QgsSettings()
        s.setValue("fia/url", url)
        s.setValue("fia/login", login)
        s.setValue("fia/verify_ssl", self.verify.isChecked())
        token = publish.login(url, login, password, self.verify.isChecked())
        if self.remember.isChecked() and (typed or not credentials.saved_id()):
            if not credentials.save(url, login, password):
                self.iface.messageBar().pushWarning("Fia", "Nie udało się zapisać hasła w menedżerze uwierzytelniania.")
        elif not self.remember.isChecked() and credentials.saved_id():
            credentials.forget()
        self.password.clear()
        if credentials.saved_id():
            self.password.setPlaceholderText("zapisane w menedżerze uwierzytelniania QGIS")
        self._token_cache = (url, self.login.text().strip(), token, time.monotonic())
        return token

    def on_sync_photos(self):
        home = self.prj.homePath()
        slug = (self.cfg.get("slug") or self.slug.text()).strip()
        if not self.prj.fileName() or not home:
            QMessageBox.warning(self, "Fia", "Najpierw zapisz projekt — zdjęcia trafią do jego folderu.")
            return
        if not slug:
            QMessageBox.warning(self, "Fia", "Projekt nie był publikowany — brak identyfikatora (URL).")
            return
        prog = QProgressDialog("Pobieranie listy zdjęć…", "Przerwij", 0, 0, self)
        prog.setWindowTitle("Fia – zdjęcia")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(300)

        def progress(i: int, n: int, path: str) -> bool:
            prog.setMaximum(n)
            prog.setValue(i)
            prog.setLabelText(f"{i + 1} / {n}\n{path}")
            QApplication.processEvents()
            return not prog.wasCanceled()

        try:
            token = self._token()
            if token is None:
                return
            res = photosync.sync(self.url.text().strip(), token, slug, home, self.verify.isChecked(), progress)
        except publish.ApiError as e:
            QMessageBox.critical(self, "Fia", f"Pobieranie zdjęć nie powiodło się:\n{e}")
            return
        finally:
            prog.close()
        msg = f"Pobrano: {res.downloaded}, aktualne: {res.up_to_date}."
        if res.cancelled:
            msg += " Przerwano."
        if res.errors:
            QMessageBox.warning(self, "Fia", msg + f"\n\nBłędy ({len(res.errors)}):\n" + "\n".join(res.errors[:15]))
        else:
            self.iface.messageBar().pushSuccess("Fia", f"Zdjęcia z Sophii → {home}. {msg}")

    def on_publish(self):
        if self.run_diagnostics():
            self.tabs.setCurrentIndex(self.tabs.indexOf(self.diag_tree.parentWidget()))
            if QMessageBox.question(self, "Fia", "Projekt zawiera błędy. Opublikować mimo to?") \
                    != QMessageBox.StandardButton.Yes:
                return
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", self.slug.text().strip()):
            QMessageBox.warning(self, "Fia", "Identyfikator: tylko małe litery, cyfry, '-' i '_'.")
            return
        self.cfg = self._collect()
        save_config(self.cfg)
        if not self.prj.fileName().lower().endswith(".qgz"):
            QMessageBox.warning(self, "Fia", "Najpierw zapisz projekt jako plik .qgz.")
            return
        self.prj.write()

        try:
            self.setCursor(Qt.CursorShape.WaitCursor)
            token = self._token()
            if token is None:
                return
            res = publish.publish(self.url.text().strip(), token, self.cfg["slug"], self.cfg["title"],
                                  self.prj.fileName(), self._portal_json(self.cfg), self.verify.isChecked())
        except publish.ApiError as e:
            QMessageBox.critical(self, "Fia", f"Publikacja nie powiodła się:\n{e}")
            return
        finally:
            self.unsetCursor()
        QgsSettings().setValue("fia/send_rasters", self.send_rasters.isChecked())
        if self.send_rasters.isChecked():
            # po .qgz: dotychczasowe rastry działają do podmiany, a zatwierdzenie wysyłki odświeża projekt
            self.upload_tab.on_send(quiet_when_nothing=True)
        QMessageBox.information(
            self, "Fia",
            f"Opublikowano jako {res.get('file_name')}.\n"
            + "".join(f"Uwaga: {w}\n" for w in res.get("warnings") or [])
            + "Pamiętaj o nadaniu grupom dostępu do projektu w panelu administracyjnym.\n\n"
            f"{self.url.text().rstrip('/')}/?p={self.cfg['slug']}")
