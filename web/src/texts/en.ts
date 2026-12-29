import type { Family, Grain, Tier } from "../api";

const count = (n: number) => n.toLocaleString("en");
const some = (n: number, noun: string) => `${count(n)} ${noun}${n === 1 ? "" : "s"}`;
const list = new Intl.ListFormat("en");
const date = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" });
const are = (names: string[]) => `${list.format(names)} ${names.length === 1 ? "is" : "are"}`;

const grain: Record<Grain, string> = { module: "Module", folder: "Folder", file: "File" };
const grainTitle: Record<Grain, string> = { module: "Modules", folder: "Folders", file: "Files" };
const family: Record<Family, string> = {
  references: "References",
  inheritance: "Inheritance",
  injection: "Injection",
  messages: "Messages",
  routes: "Routes",
  tables: "Tables",
};
const tier: Record<Tier, string> = { EXTRACTED: "Extracted", INFERRED: "Inferred", AMBIGUOUS: "Ambiguous" };
const tierMeaning: Record<Tier, string> = {
  EXTRACTED: "Extracted: resolved by the compiler, or read from a project file or a table mapping.",
  INFERRED: "Inferred: matched from the text of the code, so it can be wrong.",
  AMBIGUOUS: "Ambiguous: a weak sign of a dependency.",
};

/** Every text of the screen in English; the other languages have the same shape. */
export const en = {
  count,
  and: (names: string[]) => list.format(names),
  grain,
  grainTitle,
  family,
  tier,
  tierMeaning,
  groups: (n: number, grain: Grain) => some(n, grain),
  files: (n: number) => some(n, "file"),
  tables: (n: number) => some(n, "table"),
  edges: (n: number) => some(n, "edge"),
  layer: (n: number) => `Layer ${n}`,
  uses: "uses",

  // names of groups that are not a module, a folder or a file
  allTables: "Tables",
  noModule: "(no module)",
  rootFiles: "(root files)",
  otherFiles: "(other files)",
  filesHere: "(files here)",

  // the finding
  noLinks: (grain: Grain) => ({ lead: "No dependencies", rest: `between these ${grain}s` }),
  allHidden: (n: number) => ({ lead: `All ${count(n)} links`, rest: "are hidden by the filters" }),
  noCycles: (n: number) => ({
    lead: "No cycles.",
    rest: `${n === 1 ? "The only link follows" : `All ${count(n)} links follow`} the computed order`,
  }),
  linksAgainst: (against: number, n: number) => ({
    lead: `${count(against)} of ${count(n)} links`,
    rest: `${against === 1 ? "runs" : "run"} against the computed order`,
  }),
  filesOf: (group: string) => `Files of ${group}.`,
  filesLinking: (a: string, b: string) => `Files that link ${a} and ${b}.`,
  order: (grain: Grain) => `The computed order puts each ${grain} before what it uses.`,
  largestCycle: (n: number, grain: Grain) => `The largest cycle holds ${some(n, grain)}.`,
  howToRead: "Each row uses the columns it marks.",
  howToReadStars: (grain: Grain, hasAgainst: boolean) =>
    `A larger dot has more ${grain === "file" ? "links" : "files"}.${hasAgainst ? " Red lines run against the order." : ""}`,
  hiddenEdges: (n: number) => `${some(n, "edge")} hidden by the filters.`,
  mostAgainst: (links: number, all: number) => `is part of ${count(links)} of the ${count(all)} links against the order.`,

  // notices and states
  rebuilt: "The graph was rebuilt",
  reload: "Reload",
  dismiss: "Dismiss",
  noLongerUses: (user: string, used: string) => `${user} no longer uses ${used}`,
  doesNotUse: (user: string, used: string) => `${user} does not use ${used} on this map`,
  noLongerInGraph: (names: string[]) => `${are(names)} no longer in the graph`,
  notOnMap: (names: string[]) => `${are(names)} not on this map`,
  readingGraph: "Reading the graph",
  runCommand: "Run this command in a terminal, then try again:",
  tryAgain: "Try again",
  backTo: (grain: "module" | "folder") => `Back to ${grain}s`,
  showAll: "Show all",
  copy: "Copy",
  copied: "Copied",
  copyRefused: "The browser did not allow it",

  // errors; `detail` is the message of the server, which is always in English
  noGraph: (project: string) => `No graph has been built for ${project} yet.`,
  tooManyFiles: (files: number, limit: number) =>
    `The selection has ${count(files)} files and the map shows at most ${count(limit)}. Select a smaller group.`,
  notFound: (detail: string) => detail,
  badRequest: (detail: string) => detail,
  unreadable: (detail: string) => detail,
  offline: "ddocGraph does not answer. Start `ddocgraph view` again and reload this page.",
  failed: (status: number) => `ddocGraph failed to answer (${status}). The terminal that runs it shows why.`,

  // header
  language: "Language",
  built: (at: Date) => `Built ${date.format(at)}`,
  checking: "Checking for changes",
  checkFailed: "Could not check for changes",
  upToDate: "Up to date",
  configChanged: "configuration changed",
  filesAdded: (n: number) => `${some(n, "file")} added`,
  filesRemoved: (n: number) => `${some(n, "file")} removed`,
  filesChanged: (n: number) => `${some(n, "file")} changed`,
  needsBuild: "The graph needs a new build",
  copyBuildCommand: "Copy build command",
  checkAgain: "Check again",
  find: (grain: Grain) => (grain === "file" ? "Find a file" : `Find a ${grain} or file`),
  results: "Results",
  nothingMatches: (text: string) => `Nothing matches "${text}"`,
  firstFiles: (shown: number, all: number) => `${count(shown)} of ${count(all)} files`,

  // filters
  listAndFilters: (grain: Grain) => `${grainTitle[grain]} and filters`,
  filters: "Filters",
  filtersChanged: (n: number) => `${count(n)} changed`,
  whatIsShown: "What the map shows",
  groupBy: "Group by",
  singleModule: "This repository has a single module",
  selectFirst: (grain: Grain) => `Select a ${grain} first`,
  edgesShown: "Edges shown",
  evidence: "Evidence",
  filesTitle: "Files",
  includeTests: "Include tests",

  // the list of groups and the path
  filterList: (grain: Grain) => `Filter ${grain}s`,
  sort: "Sort",
  byName: "By name",
  byLayer: "By layer",
  linksAgainstOrder: (n: number) => `${some(n, "link")} against the order`,
  whereYouAre: "Where you are",

  // matrix and table
  showAs: "Show as",
  matrix: "Matrix",
  constellation: "Constellation",
  table: "Table",
  zoom: "Zoom",
  zoomIn: "Zoom in",
  zoomOut: "Zoom out",
  matrixHelp:
    "Dependency matrix. Arrows move between links, Enter opens one, Escape clears the selection. The link table has the same data.",
  constellationHelp: (grain: Grain) =>
    `Constellation of dependencies. The list of ${grain}s and the link table have the same data for the keyboard.`,
  cycleOf: (n: number, grain: Grain) => `Cycle of ${count(n)} ${grain}s`,
  linkSentence: (user: string, used: string, edges: number, against: boolean) =>
    `${user} uses ${used}, ${some(edges, "edge")}, ${against ? "against" : "following"} the computed order`,
  linksBetweenGroups: "Links between groups",
  columns: { source: "Uses", target: "Used", count: "Edges", order: "Order" },
  against: "Against",
  follows: "Follows",

  // details
  details: "Details",
  clearSelection: "Clear selection",
  close: "Close",
  heaviestAgainst: "Heaviest links against the order",
  heaviest: "Heaviest links",
  whatToSelect: (grain: Grain) =>
    grain === "file"
      ? "Select a link to see its lines, or a file to see what a change affects."
      : `Select a link or a ${grain} to see its files.`,

  // a link
  againstTheOrder: "Against the order",
  edgesBetweenFiles: (n: number) => `${some(n, "edge")} between files`,
  allOf: (tier: Tier, _n: number) => `all ${tier.toLowerCase()}`,
  someOf: (tier: Tier, n: number) => `${count(n)} ${tier.toLowerCase()}`,
  linkHidden: "The filters hide this link.",
  seeFiles: "See these files",
  filesAndLines: "Files and lines",
  readingEvidence: "Reading the evidence",
  lines: (lines: number[]) => `line${lines.length === 1 ? "" : "s"} ${lines.join(", ")}`,
  noLine: "line not recorded",
  showMore: "Show more",

  // a group
  inLayer: (size: string, layer: number) => `${size} in layer ${layer}`,
  notInCycle: "not in a cycle",
  insideCycle: (n: number, grain: Grain) => `inside a cycle of ${some(n, grain)}`,
  openFiles: "Open files",
  around: "Around it",
  usedBy: "Used by",
  usesTitle: "Uses",
  nothing: "Nothing",
  nothingLinked: "Nothing on this map is linked to it.",
  edgesAgainst: (n: number) => `${some(n, "edge")}, against the order`,
  showAllLinks: (n: number) => `Show all ${count(n)} links`,
  showAllFiles: (n: number) => `Show all ${count(n)} files`,
  showFewer: "Show fewer",
  mostUsedFirst: "Most used first",
  readingFiles: "Reading the files",
  usage: (usedBy: number, uses: number) => `used by ${count(usedBy)}, uses ${count(uses)}`,

  // impact
  impact: "Impact",
  showImpact: "Show what a change here affects",
  followingLinks: "Following the links",
  noImpact: "Nothing else is linked to this file within two steps",
  mustChange: "Must change with it",
  shouldCheck: "Should be checked",
  mayBeAffected: "May be affected",
  outsideMap: "Outside this map",
};

export type Texts = typeof en;
