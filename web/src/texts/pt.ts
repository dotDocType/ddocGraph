import type { Grain, Tier } from "../api";
import type { Texts } from "./en";

const NOUNS = {
  module: ["módulo", "módulos"],
  folder: ["pasta", "pastas"],
  file: ["arquivo", "arquivos"],
  table: ["tabela", "tabelas"],
  edge: ["aresta", "arestas"],
  link: ["ligação", "ligações"],
} as const;
const TIERS: Record<Tier, [string, string]> = {
  EXTRACTED: ["extraída", "extraídas"],
  INFERRED: ["inferida", "inferidas"],
  AMBIGUOUS: ["ambígua", "ambíguas"],
};
const count = (n: number) => n.toLocaleString("pt-BR");
const some = (n: number, noun: keyof typeof NOUNS) => `${count(n)} ${NOUNS[noun][n === 1 ? 0 : 1]}`;
const list = new Intl.ListFormat("pt-BR");
const date = new Intl.DateTimeFormat("pt-BR", { dateStyle: "medium", timeStyle: "short" });
const a = (grain: Grain) => `${grain === "folder" ? "uma" : "um"} ${NOUNS[grain][0]}`;

export const pt: Texts = {
  count,
  and: (names) => list.format(names),
  grain: { module: "Módulo", folder: "Pasta", file: "Arquivo" },
  grainTitle: { module: "Módulos", folder: "Pastas", file: "Arquivos" },
  family: {
    references: "Referências",
    inheritance: "Herança",
    injection: "Injeção",
    messages: "Mensagens",
    routes: "Rotas",
    tables: "Tabelas",
  },
  tier: { EXTRACTED: "Extraídas", INFERRED: "Inferidas", AMBIGUOUS: "Ambíguas" },
  tierMeaning: {
    EXTRACTED: "Extraídas: resolvidas pelo compilador, ou lidas de um arquivo de projeto ou de um mapeamento de tabela.",
    INFERRED: "Inferidas: deduzidas do texto do código, então podem estar erradas.",
    AMBIGUOUS: "Ambíguas: um sinal fraco de dependência.",
  },
  groups: some,
  files: (n) => some(n, "file"),
  tables: (n) => some(n, "table"),
  edges: (n) => some(n, "edge"),
  layer: (n) => `Camada ${n}`,
  uses: "usa",

  allTables: "Tabelas",
  noModule: "(sem módulo)",
  rootFiles: "(arquivos da raiz)",
  otherFiles: "(outros arquivos)",
  filesHere: "(arquivos daqui)",

  noLinks: (grain) => ({
    lead: "Nenhuma dependência",
    rest: `entre ${grain === "folder" ? "estas" : "estes"} ${NOUNS[grain][1]}`,
  }),
  allHidden: (n) =>
    n === 1
      ? { lead: "A única ligação", rest: "está oculta pelos filtros" }
      : { lead: `Todas as ${count(n)} ligações`, rest: "estão ocultas pelos filtros" },
  noCycles: (n) => ({
    lead: "Nenhum ciclo.",
    rest: `${n === 1 ? "A única ligação segue" : `Todas as ${count(n)} ligações seguem`} a ordem calculada`,
  }),
  linksAgainst: (against, n) => ({
    lead: `${count(against)} de ${count(n)} ${n === 1 ? "ligação" : "ligações"}`,
    rest: `${against === 1 ? "vai" : "vão"} contra a ordem calculada`,
  }),
  filesOf: (group) => `Arquivos de ${group}.`,
  filesLinking: (a, b) => `Arquivos que ligam ${a} e ${b}.`,
  order: (grain) =>
    `A ordem calculada põe cada ${NOUNS[grain][0]} antes do que ${grain === "folder" ? "ela" : "ele"} usa.`,
  largestCycle: (n, grain) => `O maior ciclo tem ${some(n, grain)}.`,
  howToRead: "Cada linha usa as colunas que marca.",
  howToReadStars: (grain, hasAgainst) =>
    `Um ponto maior tem mais ${grain === "file" ? "ligações" : "arquivos"}.${hasAgainst ? " Linhas vermelhas vão contra a ordem." : ""}`,
  hiddenEdges: (n) => `${some(n, "edge")} ${n === 1 ? "oculta" : "ocultas"} pelos filtros.`,
  mostAgainst: (links, all) => `participa de ${count(links)} das ${count(all)} ligações contra a ordem.`,

  rebuilt: "O grafo foi reconstruído",
  reload: "Recarregar",
  dismiss: "Dispensar",
  noLongerUses: (user, used) => `${user} não usa mais ${used}`,
  doesNotUse: (user, used) => `${user} não usa ${used} neste mapa`,
  noLongerInGraph: (names) => `${list.format(names)} não ${names.length === 1 ? "está" : "estão"} mais no grafo`,
  notOnMap: (names) => `${list.format(names)} não ${names.length === 1 ? "está" : "estão"} neste mapa`,
  readingGraph: "Lendo o grafo",
  runCommand: "Execute este comando em um terminal e tente de novo:",
  tryAgain: "Tentar de novo",
  backTo: (grain) => `Voltar ${grain === "folder" ? "às" : "aos"} ${NOUNS[grain][1]}`,
  showAll: "Mostrar todas",
  copy: "Copiar",
  copied: "Copiado",
  copyRefused: "O navegador não permitiu",

  noGraph: (project) => `Nenhum grafo foi construído para ${project} ainda.`,
  tooManyFiles: (files, limit) =>
    `A seleção tem ${count(files)} arquivos e o mapa mostra no máximo ${count(limit)}. Selecione um grupo menor.`,
  notFound: (detail) => `Não encontrado no grafo: ${detail}`,
  badRequest: (detail) => `Não é possível mostrar esta seleção: ${detail}`,
  unreadable: (detail) => `Não foi possível ler o grafo: ${detail}`,
  offline: "O ddocGraph não responde. Inicie `ddocgraph view` de novo e recarregue esta página.",
  failed: (status) => `O ddocGraph não conseguiu responder (${status}). O terminal em que ele roda mostra o motivo.`,

  language: "Idioma",
  built: (at) => `Construído em ${date.format(at)}`,
  checking: "Verificando mudanças",
  checkFailed: "Não foi possível verificar mudanças",
  upToDate: "Atualizado",
  configChanged: "configuração alterada",
  filesAdded: (n) => `${some(n, "file")} ${n === 1 ? "adicionado" : "adicionados"}`,
  filesRemoved: (n) => `${some(n, "file")} ${n === 1 ? "removido" : "removidos"}`,
  filesChanged: (n) => `${some(n, "file")} ${n === 1 ? "alterado" : "alterados"}`,
  needsBuild: "O grafo precisa ser reconstruído",
  copyBuildCommand: "Copiar comando",
  checkAgain: "Verificar",
  find: (grain) => (grain === "file" ? "Buscar arquivo" : `Buscar ${NOUNS[grain][0]} ou arquivo`),
  results: "Resultados",
  nothingMatches: (text) => `Nada corresponde a "${text}"`,
  firstFiles: (shown, all) => `${count(shown)} de ${count(all)} arquivos`,

  listAndFilters: (grain) => `${{ module: "Módulos", folder: "Pastas", file: "Arquivos" }[grain]} e filtros`,
  filters: "Filtros",
  filtersChanged: (n) => `${count(n)} ${n === 1 ? "alterado" : "alterados"}`,
  whatIsShown: "O que o mapa mostra",
  groupBy: "Agrupar por",
  singleModule: "Este repositório tem um único módulo",
  selectFirst: (grain) => `Selecione ${a(grain)} primeiro`,
  edgesShown: "Arestas exibidas",
  evidence: "Evidência",
  filesTitle: "Arquivos",
  includeTests: "Incluir testes",

  filterList: (grain) => `Filtrar ${NOUNS[grain][1]}`,
  sort: "Ordenar",
  byName: "Por nome",
  byLayer: "Por camada",
  linksAgainstOrder: (n) => `${some(n, "link")} contra a ordem`,
  whereYouAre: "Onde você está",

  showAs: "Mostrar como",
  matrix: "Matriz",
  constellation: "Constelação",
  table: "Tabela",
  zoom: "Zoom",
  zoomIn: "Aumentar zoom",
  zoomOut: "Diminuir zoom",
  matrixHelp:
    "Matriz de dependências. As setas movem entre as ligações, Enter abre uma, Escape limpa a seleção. A tabela de ligações tem os mesmos dados.",
  constellationHelp: (grain) =>
    `Constelação de dependências. A lista de ${NOUNS[grain][1]} e a tabela de ligações têm os mesmos dados para o teclado.`,
  cycleOf: (n, grain) => `Ciclo de ${some(n, grain)}`,
  linkSentence: (user, used, edges, against) =>
    `${user} usa ${used}, ${some(edges, "edge")}, ${against ? "contra" : "seguindo"} a ordem calculada`,
  linksBetweenGroups: "Ligações entre grupos",
  columns: { source: "Quem usa", target: "O que usa", count: "Arestas", order: "Ordem" },
  against: "Contra",
  follows: "Segue",

  details: "Detalhes",
  clearSelection: "Limpar seleção",
  close: "Fechar",
  heaviestAgainst: "Ligações mais pesadas contra a ordem",
  heaviest: "Ligações mais pesadas",
  whatToSelect: (grain) =>
    grain === "file"
      ? "Selecione uma ligação para ver as linhas, ou um arquivo para ver o que uma mudança afeta."
      : `Selecione uma ligação ou ${a(grain)} para ver os arquivos.`,

  againstTheOrder: "Contra a ordem",
  edgesBetweenFiles: (n) => `${some(n, "edge")} entre arquivos`,
  allOf: (tier, n) => (n === 1 ? TIERS[tier][0] : `todas ${TIERS[tier][1]}`),
  someOf: (tier, n) => `${count(n)} ${TIERS[tier][n === 1 ? 0 : 1]}`,
  linkHidden: "Os filtros ocultam esta ligação.",
  seeFiles: "Ver estes arquivos",
  filesAndLines: "Arquivos e linhas",
  readingEvidence: "Lendo a evidência",
  lines: (lines) => `${lines.length === 1 ? "linha" : "linhas"} ${lines.join(", ")}`,
  noLine: "linha não registrada",
  showMore: "Mostrar mais",

  inLayer: (size, layer) => `${size} na camada ${layer}`,
  notInCycle: "fora de ciclos",
  insideCycle: (n, grain) => `dentro de um ciclo de ${some(n, grain)}`,
  openFiles: "Abrir arquivos",
  around: "Ao redor",
  usedBy: "Usado por",
  usesTitle: "Usa",
  nothing: "Nada",
  nothingLinked: "Nada neste mapa está ligado a este item.",
  edgesAgainst: (n) => `${some(n, "edge")}, contra a ordem`,
  showAllLinks: (n) => `Mostrar todas as ${count(n)} ligações`,
  showAllFiles: (n) => `Mostrar todos os ${count(n)} arquivos`,
  showFewer: "Mostrar menos",
  mostUsedFirst: "Mais usados primeiro",
  readingFiles: "Lendo os arquivos",
  usage: (usedBy, uses) => `usado por ${count(usedBy)}, usa ${count(uses)}`,

  impact: "Impacto",
  showImpact: "Mostrar o que uma mudança aqui afeta",
  followingLinks: "Seguindo as ligações",
  noImpact: "Nada mais está ligado a este arquivo em até dois passos",
  mustChange: "Precisam mudar junto",
  shouldCheck: "Convém verificar",
  mayBeAffected: "Podem ser afetados",
  outsideMap: "Fora deste mapa",
};
