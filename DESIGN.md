---
name: ddocGraph
description: The architecture of a repository as one ordered matrix.
colors:
  action: "#4f46e5"
  action-hover: "#4338ca"
  action-pressed: "#3730a3"
  mark: "#6366f1"
  mark-selected: "#3730a3"
  layer-a: "#3730a3"
  layer-b: "#818cf8"
  band: "#c7d2fe"
  row-selected: "#eef2ff"
  against: "#b91c1c"
  against-surface: "#fef2f2"
  header: "#0f0f12"
  header-field: "#141418"
  header-border: "#2a2a33"
  header-text: "#fafafa"
  header-muted: "#a1a1aa"
  header-stale: "#fbbf24"
  page: "#f5f5f7"
  surface: "#ffffff"
  sunken: "#f0f1f3"
  text: "#1a1a2e"
  muted: "#5f6b77"
  border: "#e2e4e9"
  divider: "#eff0f3"
  input-border: "#c9ccd1"
typography:
  headline:
    fontFamily: "Inter, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.02em"
  title:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.5
  title-code:
    fontFamily: "JetBrains Mono, ui-monospace, monospace"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.5
  body:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 600
    lineHeight: 1.55
  small:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.55
  caption:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 400
  code:
    fontFamily: "JetBrains Mono, ui-monospace, monospace"
    fontSize: "12.5px"
    fontWeight: 400
    lineHeight: 1.4
rounded:
  radius: "6px"
  radius-inner: "4px"
  pill: "99px"
spacing:
  s1: "4px"
  s2: "8px"
  s3: "12px"
  s4: "16px"
  s5: "20px"
  s6: "24px"
components:
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "{colors.surface}"
    rounded: "{rounded.radius}"
    padding: "0 16px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.action-hover}"
  button-primary-active:
    backgroundColor: "{colors.action-pressed}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.radius}"
    padding: "0 12px"
    height: "34px"
  button-secondary-hover:
    textColor: "{colors.action-hover}"
  button-header:
    backgroundColor: "{colors.header-field}"
    textColor: "{colors.header-text}"
    rounded: "{rounded.radius}"
    padding: "0 12px"
    height: "34px"
  segments:
    backgroundColor: "{colors.sunken}"
    textColor: "{colors.muted}"
    rounded: "{rounded.radius}"
    padding: "2px"
    height: "34px"
  segment-selected:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.action-hover}"
    rounded: "{rounded.radius-inner}"
    height: "30px"
  search-field:
    backgroundColor: "{colors.header-field}"
    textColor: "{colors.header-text}"
    rounded: "{rounded.radius}"
    padding: "0 12px"
    height: "34px"
  tag-against:
    backgroundColor: "{colors.against-surface}"
    textColor: "{colors.against}"
    rounded: "{rounded.pill}"
    padding: "2px 8px"
  table-row:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    padding: "0 12px"
    height: "36px"
  table-row-hover:
    backgroundColor: "{colors.page}"
  table-row-selected:
    backgroundColor: "{colors.row-selected}"
  notice:
    backgroundColor: "{colors.row-selected}"
    textColor: "{colors.text}"
    rounded: "{rounded.radius}"
    padding: "8px 8px 8px 12px"
  tooltip:
    backgroundColor: "{colors.header}"
    textColor: "{colors.header-muted}"
    typography: "{typography.caption}"
    rounded: "{rounded.radius}"
    padding: "8px 12px"
  details-panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    padding: "20px 24px"
    width: "clamp(340px, 26vw, 520px)"
---

# Design System: ddocGraph

## Overview

**Creative North Star: "The Weaving Draft"**

A weaving draft is a grid of small filled squares that shows how threads cross. ddocGraph draws a repository the same way. Rows use columns, each mark is a link, and the order of the grid carries the meaning. The matrix is the picture. The rest of the screen is quiet support for it.

The look belongs to dotDocType: a near-black header over light surfaces, indigo for the interface, and three typefaces with fixed jobs. The screen is dense and calm. Panels are flat, borders are thin, and text is small but readable. Strong color appears only where it carries data or an action.

The heading states a finding about the repository, not the name of the page. A selection changes light and shade and keeps the order, so the reader never loses their position.

**Key Characteristics:**
- One ordered matrix in the center, with a rail that lists every group by name and a panel for evidence.
- Indigo for dependencies and actions. Red for a link against the computed order.
- A dark header and tooltip. Every other surface is light.
- Flat surfaces with thin borders. A shadow marks what floats, or the chosen segment.
- Names of code in a monospaced face, always.

## Colors

Cool light neutrals and one indigo family, with a single red kept for a single meaning. Text and marks use their full color at rest.

### Primary
- **Action Indigo** (#4f46e5): the main button, checked boxes, the focus ring and the border of a secondary button under the pointer. It has a hover step (#4338ca) and a pressed step (#3730a3). The hover step is also the text color of a chosen segment and of a name under the pointer.
- **Thread Indigo** (#6366f1): a mark that follows the computed order, the dots of the constellation, and the small dots of the neighborhood drawing.
- **Lit Indigo** (#3730a3): a mark in the selected row or column, and the center dot of the neighborhood drawing.
- **Layer Pair** (#3730a3 and #818cf8): two indigos that alternate along the layer strips. They separate neighboring layers. They do not rank them. The lighter one is also the focus ring on the dark header.
- **Selection Band** (#c7d2fe): the lit row and column of the matrix and selected text. It also draws the neighborhood curves and the border of a notice.
- **Selection Wash** (#eef2ff): a selected table row, the active search result and the background of a notice.

### Secondary
- **Against Red** (#b91c1c): a link against the computed order. It colors the mark, its tag, its curve, its count and the opening words of the finding. It also labels a cycle, because a cycle is where these links live.
- **Cycle Wash** (#fef2f2): the box of a cycle in the matrix, and the background of the "Against" tag.

### Neutral
- **Header Black** (#0f0f12): the header and the tooltip. The field and buttons inside the header use a slightly lighter black (#141418) with a dark border (#2a2a33).
- **Header Text** (#fafafa) and **Header Gray** (#a1a1aa): main and quiet text on the dark surfaces.
- **Stale Amber** (#fbbf24): one status text in the header, shown when the graph is older than the code.
- **Page Gray** (#f5f5f7): the page behind the matrix, and rows under the pointer.
- **Surface White** (#ffffff): the rail, the details panel, the table, the paper of the matrix and fields.
- **Sunken Gray** (#f0f1f3): the track of a segmented control and half of the loading shape.
- **Ink** (#1a1a2e): main text and the cursor of the matrix.
- **Slate** (#5f6b77): labels, counts and explanations.
- **Lines** (#e2e4e9, #eff0f3 and #c9ccd1): panel borders, row dividers, and the stronger border of controls. The diagonal of the matrix uses the strongest one.

### Named Rules
**The One Red Rule.** Red means one thing: a link against the computed order. Errors, warnings and delete actions never use it. An error is plain text with a clear next step.

**The Logo Violet Rule.** Violet exists only inside the logo. The interface is indigo.

**The Told Twice Rule.** Red never stands alone. The same fact is also given by a word such as "Against", or by the place of the mark below the diagonal.

## Typography

**Display Font:** Inter (with system-ui)
**Body Font:** DM Sans (with system-ui)
**Label/Mono Font:** JetBrains Mono (with ui-monospace)

**Character:** DM Sans keeps the controls friendly and plain. Inter gives the finding a tight, firm voice. JetBrains Mono marks everything that comes from the code. All three are bundled with the screen, and no font comes from another origin.

### Hierarchy
- **Headline** (Inter 700, 20px, 1.3, -0.02em): the finding above the matrix, or the message of a problem. One per screen. Its lines are balanced.
- **Title** (DM Sans 600, 15px, 1.5): the heading of the details panel. When the subject is a name such as Orders.Web, the title is JetBrains Mono at the same size and weight.
- **Body** (DM Sans 400, 14px, 1.55): controls, filters and sentences.
- **Label** (DM Sans 600, 13px, 1.55, sentence case): rail headings, panel section headings and column headings. They are Slate.
- **Small** (DM Sans 400, 13px, 1.55): notes, facts and explanations.
- **Caption** (DM Sans 400, 12px): layer labels, tooltips and counts beside a name. This is the smallest interface text.
- **Code** (JetBrains Mono 400, 12.5px, 1.4): names of modules, folders and files, and commands. Weight 600 marks the name a list is about. Matrix row names shrink with the cell and never exceed this size.

The word "ddocGraph" beside the logo is Inter 700 at 16px. Numbers use tabular figures everywhere, so columns of counts line up.

### Named Rules
**The Source Voice Rule.** Text that comes from the repository is JetBrains Mono. Text that the product writes is DM Sans. Only the finding and the product name use Inter.

**The Last Part Rule.** When a name does not fit on one line, shorten its middle and keep its last part. The full name stays in the title of the element. Where there is room to wrap, break after a slash or before a capital.

## Layout

The screen fills the window. The header is 52px high, the rail is 280px wide (240px below 1300px), and the matrix takes what remains. The details stand in a column at the right that grows with the window, between 340px and 520px. From 1000px the page does not scroll. Each panel scrolls by itself.

Spacing follows a 4px grid with six steps from 4px to 24px. The rail has 20px of padding and 24px between groups. The main area has 16px above and 24px at the sides and below. Controls are 34px high, and table rows are 36px.

There are three layouts:
- **From 1300px:** rail, matrix and details stand side by side at all times. With no selection, the details show an overview of what to look at first.
- **From 1000px to 1299px:** rail and matrix, and the matrix has the whole width until something is selected. Then the details stand beside it as a column. Clearing the selection gives the width back.
- **Below 1000px:** one column that scrolls as a page. The list of groups and the filters fold under one line, and the table comes first. The matrix and the constellation are one press away. A table row shows the user above and what it uses below. The details open as a modal dialog that fills the window.

Below 1300px the overview has no place of its own. A sentence under the finding then names the group with the most links against the order, when there are at least two such links.

### Named Rules
**The Nothing Moves Rule.** Selecting a link never reorders the matrix or moves a dot of the constellation, and neither does a filter. Its row and column light up, and the other marks dim in place. Between 1000px and 1299px the matrix may get smaller to make room for the details, but every mark keeps its row and column.

**The Side by Side Rule.** The details never cover the matrix. They stand beside it, or on a narrow window they take the whole screen.

**The Same Data Rule.** Every link in the matrix is also a line in the constellation and a row in the table. A selection stays when the view changes.

## Elevation & Depth

The system is flat. Panels are told apart by tone and by a 1px border: white panels on a gray page, and a sunken track under a segmented control. Shadows are for things that float over the page, plus one soft lift for the chosen segment.

A soft 20px shade at the right or bottom edge means that the matrix goes on past the window.

### Shadow Vocabulary
- **Float** (`box-shadow: 0 4px 16px rgb(15 15 18 / 0.16)`): search results and tooltips.
- **Lift** (`box-shadow: 0 1px 2px rgb(0 0 0 / 0.08)`): the chosen segment of a segmented control.

### Named Rules
**The Flat Panel Rule.** The rail, the details, the table and the notices never carry a shadow. Use a border.

## Shapes

The matrix is square and controls are slightly rounded. Matrix marks, the matrix frame, layer strips and lit bands have sharp corners. The dots of the constellation and of the neighborhood are round. Buttons, fields, notices, tooltips and the table frame have gently curved corners (6px). A part inside another control or list uses the smaller curve (4px). Only the "Against" tag is a full pill (99px).

Borders are 1px. Drawn icons use thin strokes (1.25px to 1.5px) with round ends, in the color of the text around them. The bent arrow means "uses", and it stands between a user and what it uses.

## Components

Controls are compact and plain. State is shown by color and weight, never by movement. Color, background and opacity change in 150ms. With reduced motion, every transition and animation is off.

The focus ring is 2px of Action Indigo, 2px outside the element. In the header it is the lighter layer indigo. In table rows and in the matrix it sits inside the edge.

### Buttons
- **Shape:** gently curved (6px).
- **Primary:** Action Indigo with white text at weight 600, 36px high, 16px at the sides. It is the single next step of a panel or a problem.
- **Hover / Active:** a darker indigo, then the darkest.
- **Secondary:** white with a 1px border, 34px high, 12px at the sides. Under the pointer the border and the text turn indigo.
- **In the header:** the secondary button on the dark field color. Under the pointer only its border gets lighter.
- **Name button:** a code name with a thin gray underline, inside a heading or sentence. The underline and the name turn indigo under the pointer.

### Segmented Control
- **Style:** a sunken track with 2px of padding. Its segments are equal, except in the choice of view above the map, where each one is as wide as its word.
- **State:** the chosen segment is white, lifted, indigo and weight 600. A disabled segment is faded, and a note below the control says why.
- **Use:** a choice between two or three views of the same data.

### Tags
- **Style:** Against Red on Cycle Wash, weight 600, full pill.
- **State:** there is only one tag. The normal case, "Follows", is quiet Slate text with no background.

### Cards / Containers
- **Use:** the system has panels, not cards. The rail and the details touch the edges of the window and have one border on the inner side.
- **Lists inside a panel:** rows separated by a 1px divider, with 8px above and below.
- **Notice:** a line above the matrix on Selection Wash with a Selection Band border. It holds one sentence and one button.

### Inputs / Fields
- **Search:** a dark field in the header, 34px high, up to 360px wide. Results open below it on a white floating surface, with the total on the last line.
- **Focus:** the light indigo ring of the header.
- **Checkbox:** 15px, native, in Action Indigo. Its label is Slate when it is off. A count stands at the right end.

### Navigation
- **Header:** logo, product name, project name in code type, then search, the freshness status and the language at the right.
- **Language:** a small segmented control, PT, EN and ES. On the header the track uses the dark field color with the header border, and the chosen language is header text on that border color.
- **Logo:** 24px high, on the dark header. Only its size may change. It is not covered by the MIT license, so a version published under another name must replace it.
- **Path:** one line above the finding, such as "Modules / Orders.Web / Files". It is always there, so nothing moves when a selection adds a step. Every step but the last leads back.
- **History:** every new selection is a step, and the Back button retraces it. A filter is not a step.
- **Rail:** grouping first, then the list of groups, then the filters folded under one line that says how many are changed. The list scrolls by itself.
- **List of groups:** every group of the map, under what its name starts with or under its layer. The heading holds the shared part of the name, so a row needs only the last part. A red number counts the links against the order, under the word "Against". The field above filters by any part of the full name. The list is one stop for the keyboard, and the arrows walk it.
- **Filters:** checkboxes with their counts, then an explanation of the evidence words. "Extracted" means resolved by the compiler, or read from a project file or a table mapping.

### Dependency Matrix
The signature component. Rows use columns, and both follow the same computed order. A thin diagonal divides them: links that follow the order are above it, and links against it are below.

- **Marks:** one square per link. A heavier link has a larger square. The cell grows from 4px to 96px to fit the window, and two buttons zoom in and out.
- **Layers:** strips 8px thick at the top and left alternate the two layer indigos.
- **Names:** rows show their names from 12px per cell. Below that size, the rows show layer labels, a tooltip gives the name, and the selected row carries its name on a Selection Band label.
- **Cycles:** a pale red box on the diagonal, with its size in words outside the marks.
- **Selection:** a light indigo row and column cross under the marks. Lit marks darken and stay full. The others drop to 35% opacity. A dark 2px frame marks the chosen cell.
- **Pointer and keyboard:** a 1px frame follows the pointer, and small marks are easy to hit because the nearest one is found. Arrows move between marks, Enter opens one, and Escape clears.
- **Loading:** a square cut by its diagonal, white and gray, that slowly fades in and out.

### Constellation
The usual drawing of a graph: a dot per group and a line per link. The matrix stays the first view, because it carries the order. The constellation shows what stands together.

- **Places:** linked groups pull each other, and small families of names stay together. The same map always gets the same places, and nothing is animated.
- **Dots:** Thread Indigo. The size gives the number of files, or the number of links on a map of files.
- **Lines:** Thread Indigo at 20% opacity, and Against Red at 60%. The sentence under the finding says what red means.
- **Names:** Code type at 12px with a white outline. The most linked groups come first, and a name is left out when it would touch another. A module shows its last two parts, a folder or file its last one.
- **Selection:** the links of the chosen dot become full lines with an arrow at what is used. Only its neighbors keep their names, and the rest fades in place. A lit line opens the link. A click on nothing clears.
- **Zoom:** the buttons, or the wheel at the pointer, up to eight times. Dragging moves the view. On a page that scrolls, the wheel scrolls the page.
- **Keyboard:** the list of groups and the link table give the same data.

### Link Table
The matrix as text. It has four columns: who uses, what is used, edges, and order. Headings stay at the top and sort the rows. Links against the order come first. A selected row is Selection Wash.

### Neighborhood
A small drawing in the details of a group. Users stand on the left and what it uses on the right, five at most on each side. A name leads to that group, and the underlined count leads to the link between them. A button replaces the drawing with the whole list. A file or folder shows only its last part here. Curves run from each name to the group below, in a strip only 40px wide, so the names keep most of the room. A thicker curve means more edges. A curve against the order is red, and its count says so in words.

## Do's and Don'ts

### Do:
- **Do** keep red for a link against the computed order, and add a word or a place that says the same.
- **Do** set every name, path and command from the repository in JetBrains Mono.
- **Do** use one indigo button for the next step, and bordered buttons for the rest.
- **Do** show selection with light indigo and dimming, with every mark in its row and column.
- **Do** keep text and controls readable at rest: Slate (#5f6b77) is the lightest text color on light surfaces.
- **Do** say in words why a control is disabled, or what a filter hides.
- **Do** write each text in Portuguese, English and Spanish as a whole sentence, and leave room: the first and the last are longer.
- **Do** give any new view of the matrix a text version that works with the keyboard.

### Don't:
- **Don't** use red for errors, warnings or delete actions.
- **Don't** use violet outside the logo.
- **Don't** recolor, redraw or crop the logo. Only its size may change.
- **Don't** open the details over the matrix.
- **Don't** put shadows on panels, tables or notices.
- **Don't** round the marks or the frame of the matrix.
- **Don't** load a font, image or script from another origin.
- **Don't** shorten a name at its end. The last part tells names apart.
