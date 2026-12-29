import type { Grain, Tier } from "../api";
import type { Texts } from "./en";

const NOUNS = {
  module: ["módulo", "módulos"],
  folder: ["carpeta", "carpetas"],
  file: ["archivo", "archivos"],
  table: ["tabla", "tablas"],
  edge: ["arista", "aristas"],
  link: ["enlace", "enlaces"],
} as const;
const TIERS: Record<Tier, [string, string]> = {
  EXTRACTED: ["extraída", "extraídas"],
  INFERRED: ["inferida", "inferidas"],
  AMBIGUOUS: ["ambigua", "ambiguas"],
};
const count = (n: number) => n.toLocaleString("es");
const some = (n: number, noun: keyof typeof NOUNS) => `${count(n)} ${NOUNS[noun][n === 1 ? 0 : 1]}`;
const list = new Intl.ListFormat("es");
const date = new Intl.DateTimeFormat("es", { dateStyle: "medium", timeStyle: "short" });
const a = (grain: Grain) => `${grain === "folder" ? "una" : "un"} ${NOUNS[grain][0]}`;

export const es: Texts = {
  count,
  and: (names) => list.format(names),
  grain: { module: "Módulo", folder: "Carpeta", file: "Archivo" },
  grainTitle: { module: "Módulos", folder: "Carpetas", file: "Archivos" },
  family: {
    references: "Referencias",
    inheritance: "Herencia",
    injection: "Inyección",
    messages: "Mensajes",
    routes: "Rutas",
    tables: "Tablas",
  },
  tier: { EXTRACTED: "Extraídas", INFERRED: "Inferidas", AMBIGUOUS: "Ambiguas" },
  tierMeaning: {
    EXTRACTED: "Extraídas: resueltas por el compilador, o leídas de un archivo de proyecto o de un mapeo de tabla.",
    INFERRED: "Inferidas: deducidas del texto del código, así que pueden estar equivocadas.",
    AMBIGUOUS: "Ambiguas: una señal débil de dependencia.",
  },
  groups: some,
  files: (n) => some(n, "file"),
  tables: (n) => some(n, "table"),
  edges: (n) => some(n, "edge"),
  layer: (n) => `Capa ${n}`,
  uses: "usa",

  allTables: "Tablas",
  noModule: "(sin módulo)",
  rootFiles: "(archivos de la raíz)",
  otherFiles: "(otros archivos)",
  filesHere: "(archivos de aquí)",

  noLinks: (grain) => ({
    lead: "Ninguna dependencia",
    rest: `entre ${grain === "folder" ? "estas" : "estos"} ${NOUNS[grain][1]}`,
  }),
  allHidden: (n) =>
    n === 1
      ? { lead: "El único enlace", rest: "está oculto por los filtros" }
      : { lead: `Los ${count(n)} enlaces`, rest: "están ocultos por los filtros" },
  noCycles: (n) => ({
    lead: "Ningún ciclo.",
    rest: `${n === 1 ? "El único enlace sigue" : `Los ${count(n)} enlaces siguen`} el orden calculado`,
  }),
  linksAgainst: (against, n) => ({
    lead: `${count(against)} de ${count(n)} ${n === 1 ? "enlace" : "enlaces"}`,
    rest: `${against === 1 ? "va" : "van"} contra el orden calculado`,
  }),
  filesOf: (group) => `Archivos de ${group}.`,
  filesLinking: (a, b) => `Archivos que enlazan ${list.format([a, b])}.`,
  order: (grain) => `El orden calculado pone cada ${NOUNS[grain][0]} antes de lo que usa.`,
  largestCycle: (n, grain) => `El ciclo más grande tiene ${some(n, grain)}.`,
  howToRead: "Cada fila usa las columnas que marca.",
  howToReadStars: (grain, hasAgainst) =>
    `Un punto más grande tiene más ${grain === "file" ? "enlaces" : "archivos"}.${hasAgainst ? " Las líneas rojas van contra el orden." : ""}`,
  hiddenEdges: (n) => `${some(n, "edge")} ${n === 1 ? "oculta" : "ocultas"} por los filtros.`,
  mostAgainst: (links, all) => `participa en ${count(links)} de los ${count(all)} enlaces contra el orden.`,

  rebuilt: "El grafo se reconstruyó",
  reload: "Recargar",
  dismiss: "Descartar",
  noLongerUses: (user, used) => `${user} ya no usa ${used}`,
  doesNotUse: (user, used) => `${user} no usa ${used} en este mapa`,
  noLongerInGraph: (names) => `${list.format(names)} ya no ${names.length === 1 ? "está" : "están"} en el grafo`,
  notOnMap: (names) => `${list.format(names)} no ${names.length === 1 ? "está" : "están"} en este mapa`,
  readingGraph: "Leyendo el grafo",
  runCommand: "Ejecuta este comando en una terminal y vuelve a intentarlo:",
  tryAgain: "Reintentar",
  backTo: (grain) => `Volver a ${grain === "folder" ? "las" : "los"} ${NOUNS[grain][1]}`,
  showAll: "Mostrar todos",
  copy: "Copiar",
  copied: "Copiado",
  copyRefused: "El navegador no lo permitió",

  noGraph: (project) => `Todavía no se construyó ningún grafo para ${project}.`,
  tooManyFiles: (files, limit) =>
    `La selección tiene ${count(files)} archivos y el mapa muestra como máximo ${count(limit)}. Selecciona un grupo más pequeño.`,
  notFound: (detail) => `No se encontró en el grafo: ${detail}`,
  badRequest: (detail) => `No se puede mostrar esta selección: ${detail}`,
  unreadable: (detail) => `No se pudo leer el grafo: ${detail}`,
  offline: "ddocGraph no responde. Inicia `ddocgraph view` de nuevo y recarga esta página.",
  failed: (status) => `ddocGraph no pudo responder (${status}). La terminal en la que se ejecuta muestra el motivo.`,

  language: "Idioma",
  built: (at) => `Construido el ${date.format(at)}`,
  checking: "Buscando cambios",
  checkFailed: "No se pudieron buscar cambios",
  upToDate: "Actualizado",
  configChanged: "configuración modificada",
  filesAdded: (n) => `${some(n, "file")} ${n === 1 ? "añadido" : "añadidos"}`,
  filesRemoved: (n) => `${some(n, "file")} ${n === 1 ? "eliminado" : "eliminados"}`,
  filesChanged: (n) => `${some(n, "file")} ${n === 1 ? "modificado" : "modificados"}`,
  needsBuild: "Hay que reconstruir el grafo",
  copyBuildCommand: "Copiar comando",
  checkAgain: "Comprobar",
  find: (grain) => (grain === "file" ? "Buscar archivo" : `Buscar ${NOUNS[grain][0]} o archivo`),
  results: "Resultados",
  nothingMatches: (text) => `Nada coincide con "${text}"`,
  firstFiles: (shown, all) => `${count(shown)} de ${count(all)} archivos`,

  listAndFilters: (grain) => `${{ module: "Módulos", folder: "Carpetas", file: "Archivos" }[grain]} y filtros`,
  filters: "Filtros",
  filtersChanged: (n) => `${count(n)} ${n === 1 ? "cambiado" : "cambiados"}`,
  whatIsShown: "Qué muestra el mapa",
  groupBy: "Agrupar por",
  singleModule: "Este repositorio tiene un solo módulo",
  selectFirst: (grain) => `Selecciona ${a(grain)} primero`,
  edgesShown: "Aristas mostradas",
  evidence: "Evidencia",
  filesTitle: "Archivos",
  includeTests: "Incluir pruebas",

  filterList: (grain) => `Filtrar ${NOUNS[grain][1]}`,
  sort: "Ordenar",
  byName: "Por nombre",
  byLayer: "Por capa",
  linksAgainstOrder: (n) => `${some(n, "link")} contra el orden`,
  whereYouAre: "Dónde estás",

  showAs: "Mostrar como",
  matrix: "Matriz",
  constellation: "Constelación",
  table: "Tabla",
  zoom: "Zoom",
  zoomIn: "Acercar",
  zoomOut: "Alejar",
  matrixHelp:
    "Matriz de dependencias. Las flechas mueven entre los enlaces, Enter abre uno, Escape limpia la selección. La tabla de enlaces tiene los mismos datos.",
  constellationHelp: (grain) =>
    `Constelación de dependencias. La lista de ${NOUNS[grain][1]} y la tabla de enlaces tienen los mismos datos para el teclado.`,
  cycleOf: (n, grain) => `Ciclo de ${some(n, grain)}`,
  linkSentence: (user, used, edges, against) =>
    `${user} usa ${used}, ${some(edges, "edge")}, ${against ? "contra" : "siguiendo"} el orden calculado`,
  linksBetweenGroups: "Enlaces entre grupos",
  columns: { source: "Quién usa", target: "Qué usa", count: "Aristas", order: "Orden" },
  against: "Contra",
  follows: "Sigue",

  details: "Detalles",
  clearSelection: "Limpiar selección",
  close: "Cerrar",
  heaviestAgainst: "Enlaces más pesados contra el orden",
  heaviest: "Enlaces más pesados",
  whatToSelect: (grain) =>
    grain === "file"
      ? "Selecciona un enlace para ver sus líneas, o un archivo para ver a qué afecta un cambio."
      : `Selecciona un enlace o ${a(grain)} para ver sus archivos.`,

  againstTheOrder: "Contra el orden",
  edgesBetweenFiles: (n) => `${some(n, "edge")} entre archivos`,
  allOf: (tier, n) => (n === 1 ? TIERS[tier][0] : `todas ${TIERS[tier][1]}`),
  someOf: (tier, n) => `${count(n)} ${TIERS[tier][n === 1 ? 0 : 1]}`,
  linkHidden: "Los filtros ocultan este enlace.",
  seeFiles: "Ver estos archivos",
  filesAndLines: "Archivos y líneas",
  readingEvidence: "Leyendo la evidencia",
  lines: (lines) => `${lines.length === 1 ? "línea" : "líneas"} ${lines.join(", ")}`,
  noLine: "línea no registrada",
  showMore: "Mostrar más",

  inLayer: (size, layer) => `${size} en la capa ${layer}`,
  notInCycle: "fuera de ciclos",
  insideCycle: (n, grain) => `dentro de un ciclo de ${some(n, grain)}`,
  openFiles: "Abrir archivos",
  around: "Alrededor",
  usedBy: "Usado por",
  usesTitle: "Usa",
  nothing: "Nada",
  nothingLinked: "Nada en este mapa está enlazado con este elemento.",
  edgesAgainst: (n) => `${some(n, "edge")}, contra el orden`,
  showAllLinks: (n) => `Mostrar los ${count(n)} enlaces`,
  showAllFiles: (n) => `Mostrar los ${count(n)} archivos`,
  showFewer: "Mostrar menos",
  mostUsedFirst: "Más usados primero",
  readingFiles: "Leyendo los archivos",
  usage: (usedBy, uses) => `usado por ${count(usedBy)}, usa ${count(uses)}`,

  impact: "Impacto",
  showImpact: "Mostrar a qué afecta un cambio aquí",
  followingLinks: "Siguiendo los enlaces",
  noImpact: "Nada más está enlazado con este archivo en hasta dos pasos",
  mustChange: "Deben cambiar también",
  shouldCheck: "Conviene revisar",
  mayBeAffected: "Pueden verse afectados",
  outsideMap: "Fuera de este mapa",
};
