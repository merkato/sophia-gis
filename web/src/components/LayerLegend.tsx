import { useEffect, useState } from "react";

export interface LegendItem {
  title: string;
  icon: string | null;      // data: URL z JSON (16×16) — zapasowa ikona
  image: string | null;     // obraz symbolu klasy w 2× (GetLegendGraphic RULE) — ostry, z widocznym wzorem
}

/** Legenda warstwy: `icon` — jeden symbol (obok nazwy warstwy), `items` — klasy / reguły (pod warstwą). */
export interface Legend {
  icon: string | null;
  items: LegendItem[];
}

interface JsonSymbol { title?: string; icon?: string }
interface JsonNode { type?: string; title?: string; icon?: string; symbols?: JsonSymbol[]; nodes?: JsonNode[] }

const cache = new Map<string, Promise<Legend | null>>();
const png = (b64?: string) => (b64 ? `data:image/png;base64,${b64}` : null);

const legendUrl = (project: string, wmsName: string, extra: Record<string, string>) =>
  `/ows?${new URLSearchParams({
    PROJECT: project, SERVICE: "WMS", VERSION: "1.3.0", REQUEST: "GetLegendGraphic", LAYER: wmsName, ...extra,
  })}`;

/**
 * Symbol jednej klasy: 7×4 mm (rozmiar symbolu legendy w QGIS) przy 192 dpi = 54×31 px,
 * pokazywany w połowie — ostry na ekranach HiDPI. JSON daje ikony tylko 16×16 px (wzory się zlewają).
 */
const ruleImage = (project: string, wmsName: string, rule: string) =>
  legendUrl(project, wmsName, {
    FORMAT: "image/png", TRANSPARENT: "TRUE", RULE: rule,
    DPI: "192", SYMBOLWIDTH: "7", SYMBOLHEIGHT: "4", WIDTH: "54", HEIGHT: "31",
  });

export function parseLegend(json: JsonNode | null, rule?: (title: string) => string): Legend | null {
  const node = json?.nodes?.find((n) => n.type === "layer") ?? json?.nodes?.[0];
  if (!node) return null;
  let icon = png(node.icon);
  let items: LegendItem[] = (node.symbols ?? []).map((s) => ({
    title: s.title ?? "", icon: png(s.icon), image: s.title && rule ? rule(s.title) : null,
  }));
  // pojedynczy symbol bez opisu: ikona przy nazwie warstwy, jak w QGIS
  if (!icon && items.length === 1 && !items[0].title) {
    icon = items[0].icon;
    items = [];
  }
  return icon || items.length ? { icon, items } : null;
}

/**
 * Legenda warstwy z QGIS Server (GetLegendGraphic, JSON): lista klas z opisami jako tekst, więc kolory
 * napisów idą za motywem. Wynik trzymany do przeładowania strony; nieudane pobranie nie zostaje w pamięci.
 */
export function fetchLegend(project: string, wmsName: string): Promise<Legend | null> {
  const url = legendUrl(project, wmsName, { FORMAT: "application/json" });
  let p = cache.get(url);
  if (!p) {
    p = fetch(url, { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(r.statusText))))
      .then((j: JsonNode) => parseLegend(j, (t) => ruleImage(project, wmsName, t)))
      .catch(() => {
        cache.delete(url);
        return null;
      });
    cache.set(url, p);
  }
  return p;
}

export function useLegend(project: string | null, wmsName: string | null): Legend | null {
  const [legend, setLegend] = useState<Legend | null>(null);
  useEffect(() => {
    setLegend(null);
    if (!project || !wmsName) return;
    let alive = true;
    fetchLegend(project, wmsName).then((l) => { if (alive) setLegend(l); });
    return () => { alive = false; };
  }, [project, wmsName]);
  return legend;
}

function LegendSymbol({ item }: { item: LegendItem }) {
  const [failed, setFailed] = useState(false);
  const src = item.image && !failed ? item.image : item.icon;
  return src
    ? <img src={src} alt="" loading="lazy" className={src === item.image ? "sym" : "sym small"}
        onError={() => setFailed(true)} />
    : <span className="sym" />;
}

export function LegendList({ items, off, indent }: { items: LegendItem[]; off: boolean; indent: number }) {
  return (
    <ul className={`legend${off ? " off" : ""}`} style={{ paddingLeft: indent }}>
      {items.map((it, i) => (
        <li key={i}><LegendSymbol item={it} /><span>{it.title}</span></li>
      ))}
    </ul>
  );
}
