import type { ProjectConfig } from "./types";

/**
 * Obraz WMS z wektorami. Wektory idą zwykle jednym obrazem (jedno zapytanie do QGIS Server na widok),
 * ale warstwa z trybem mieszania (np. Mnożenie ze stylu w QGIS) albo z suwakiem krycia (Fia) dostaje
 * własny obraz: w obrazie wspólnym QGIS Server mieszałby ją z przezroczystym tłem, a krycie objęłoby
 * wszystkie wektory. Mieszanie z rastrami i podkładem robi przeglądarka (CSS mix-blend-mode / na wydruku
 * globalCompositeOperation). Kolejność rysowania (od spodu) zostaje zachowana.
 */
export interface VectorImage {
  key: string;                // stały klucz warstwy OpenLayers (ponowne użycie przy zmianie widoczności)
  layers: string[];           // nazwy WMS od spodu
  blend: string | null;       // CSS mix-blend-mode; null = normalny
  opacityKey: string | null;  // klucz suwaka krycia (`slug/wms`), null = bez suwaka
}

export function vectorImages(config: ProjectConfig, vectors: string[]): VectorImage[] {
  const byName = new Map(Object.values(config.layers).map((l) => [l.wms_name, l]));
  const out: VectorImage[] = [];
  let run: string[] = [];
  const flush = () => {
    if (run.length) out.push({ key: `run:${out.length}`, layers: run, blend: null, opacityKey: null });
    run = [];
  };
  for (const name of vectors) {
    const l = byName.get(name);
    if (l && (l.blend_mode || l.opacity_slider)) {
      flush();
      out.push({
        key: `own:${name}`, layers: [name], blend: l.blend_mode ?? null,
        opacityKey: l.opacity_slider ? `${config.slug}/${name}` : null,
      });
    } else {
      run.push(name);
    }
  }
  flush();
  return out;
}

/** Klasa kontenera warstwy OpenLayers: osobny element DOM (nie wspólna kanwa) z mix-blend-mode ze styles.css. */
export const blendClass = (blend: string | null) => (blend ? `ol-layer blend-${blend}` : "ol-layer");

/** CSS mix-blend-mode → Canvas globalCompositeOperation (złożenie wydruku). */
export function compositeOperation(blend: string | null | undefined): GlobalCompositeOperation {
  if (!blend || blend === "normal") return "source-over";
  return (blend === "plus-lighter" ? "lighter" : blend) as GlobalCompositeOperation;
}
