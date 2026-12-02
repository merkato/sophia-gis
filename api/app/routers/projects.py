"""Lista projektów (menu w głównym oknie) i konfiguracja mapy dla WebUI."""
from dataclasses import asdict

from fastapi import APIRouter, Depends

from ..columns import column_info
from ..db import portal_conn
from ..fetchers import SOURCES
from ..permissions import load_project_context
from ..qgsproject import TreeNode
from ..security import CurrentUser, optional_user

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("")
async def list_projects(user: CurrentUser | None = Depends(optional_user)):
    async with portal_conn() as conn:
        if user and user.is_admin:
            rows = await (await conn.execute(
                "SELECT slug, title, description FROM portal.projects ORDER BY sort_order, title"
            )).fetchall()
        else:
            rows = await (await conn.execute(
                """SELECT DISTINCT p.slug, p.title, p.description, p.sort_order
                   FROM portal.projects p
                   LEFT JOIN portal.project_access pa ON pa.project_id = p.id AND pa.group_id = ANY(%s)
                   WHERE p.is_public OR pa.group_id IS NOT NULL OR p.owner_id = %s
                   ORDER BY p.sort_order, p.title""",
                (user.group_ids if user else [], user.id if user else None),
            )).fetchall()
    return [{"slug": r["slug"], "title": r["title"], "description": r["description"]} for r in rows]


def _filter_tree(node: TreeNode, visible_ids: set[str]) -> dict | None:
    if node.kind == "layer":
        return asdict(node) if node.layer_id in visible_ids else None
    children = [c for c in (_filter_tree(ch, visible_ids) for ch in node.children) if c]
    if node.kind == "raster_group":
        # Grupa rastrowa jest jednym węzłem — dzieci (pojedyncze GeoTIFF) nie trafiają do UI.
        d = asdict(node)
        d["children"] = []
        return d if children else None
    if not children and node.name:
        return None
    d = asdict(node)
    d["children"] = children
    return d


@router.get("/{slug}")
async def project_config(slug: str, user: CurrentUser | None = Depends(optional_user)):
    ctx = await load_project_context(slug, user)
    p = ctx.project
    layers = {}
    visible_defs = [lyr for lid, lyr in p.layers.items() if ctx.perms(lid).view]
    columns = await column_info(visible_defs)
    for lid, lyr in p.layers.items():
        perms = ctx.perms(lid)
        if not perms.view:
            continue
        cols = columns.get((lyr.pg.conninfo, lyr.pg.schema, lyr.pg.table), {}) if lyr.pg else {}
        layers[lid] = {
            "id": lid,
            "name": lyr.name,
            "wms_name": lyr.wms_name,
            "type": lyr.type,
            "tile_format": lyr.tile_format,
            "blend_mode": lyr.blend_mode,
            "opacity_slider": lyr.opacity_slider,
            "attribution": lyr.attribution,
            "attribution_url": lyr.attribution_url,
            "geometry_type": lyr.geometry_type,
            "multi": bool(lyr.pg and (lyr.pg.geometry_type or "").upper().startswith("MULTI")),
            "crs": lyr.crs,
            "popup": lyr.popup,
            "display_expression": lyr.display_expression,
            "primary_key": lyr.pg.key if lyr.pg else None,
            # „schemat.tabela” źródła PostGIS — linki do obiektów (?p=…&obiekt=schemat.tabela:klucz, wtyczki)
            "source_table": f"{lyr.pg.schema}.{lyr.pg.table}" if lyr.pg else None,
            # typ kolumny z bazy i typowa szerokość wartości — układ formularza (krótkie pola obok siebie)
            "fields": [{**asdict(f), "type": f.type or cols.get(f.name, {}).get("type"),
                        "avg_width": cols.get(f.name, {}).get("avg_width")} for f in lyr.fields],
            "perms": asdict(perms),
        }
    visible = set(layers)
    return {
        "slug": ctx.slug,
        "title": ctx.title,
        "role": ctx.role,
        "crs": p.crs,
        # zmienia się przy każdej publikacji -> nowe adresy kafli (cache serwera i przeglądarki)
        "version": int(p.mtime),
        # obiekty chronione (app/protection.py): stan bezpiecznika i czy ten użytkownik może je teraz zmieniać
        "protection": {"unlocked_until": ctx.unlock_until.isoformat() if ctx.unlocked else None,
                       "unlocked_by": ctx.unlock_by if ctx.unlocked else None,
                       "reason": ctx.unlock_reason if ctx.unlocked else None,
                       "can_edit": ctx.can_edit_protected},
        "extent": p.extent,
        "options": p.options,
        "tree": _filter_tree(p.tree, visible),
        "layers": layers,
        "relations": [
            asdict(r) for r in p.relations if r.parent_layer in visible and r.child_layer in visible
        ],
        "reports": [
            asdict(r) for r in p.reports if r.layer_id is None or r.layer_id in visible
        ],
        # zakres danych i prawa użytkownika w projekcie (WebUI: przyciski zdjęć/plików, informacja o zakresie)
        "scope": ({"label": p.scope.label, "codes": ctx.scope_codes} if p.scope else None),
        "rights": {"photos": ctx.can_photos, "files": ctx.can_files},
        # narzędzia pobierania (ULDK…) — tylko z warstwą docelową, do której użytkownik może dodawać
        "tools": [
            {"id": t.id, "label": t.label, "source": t.source, "layer_id": t.layer_id, "open_form": t.open_form,
             "source_name": SOURCES[t.source].name}
            for t in p.tools if t.source in SOURCES and t.layer_id in layers and layers[t.layer_id]["perms"]["insert"]
        ],
        # przyciąganie z projektu QGIS: warstwy odniesienia tylko widoczne dla użytkownika i wektorowe PostGIS
        # (obiekty pobierane z API dla bieżącego widoku); „unikaj nakładania” — kontrola przy zapisie
        "snapping": {
            "enabled": p.snapping.enabled, "tolerance_px": p.snapping.tolerance_px,
            "vertex": p.snapping.vertex, "segment": p.snapping.segment, "all_layers": p.snapping.all_layers,
            "layers": [lid for lid in p.snapping.layers if lid in layers and layers[lid].get("geometry_type")
                       and p.layers[lid].pg is not None],
            "avoid_overlap": [lid for lid in p.snapping.avoid_overlap if lid in layers],
        },
    }
