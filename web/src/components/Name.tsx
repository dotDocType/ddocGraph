import { Fragment } from "react";
import type { MapData } from "../api";
import { useTexts } from "../language";

/** Text that may break after a slash and before a capital, where it is allowed to break at all. */
export function breakable(text: string) {
  return text.split(/(?<=\/)|(?<=[a-z0-9.])(?=\p{Lu})/u).map((part, i) => (
    <Fragment key={i}>
      {i > 0 && <wbr />}
      {part}
    </Fragment>
  ));
}

/** A module name or path; when it does not fit, the middle is shortened and the last part stays. */
export function Name({ children: text }: { children: string }) {
  const slash = text.lastIndexOf("/");
  const cut = slash > 0 ? slash : Math.max(text.lastIndexOf("."), 0);
  return (
    <span className="name" title={text}>
      <span className="name-head">{breakable(cut ? text.slice(0, cut) : text)}</span>
      {cut > 0 && <span className="name-tail">{breakable(text.slice(cut))}</span>}
    </span>
  );
}

/** A file with its folder, on as many lines as it needs; the whole path is the title. */
export function FileName({ children: path }: { children: string }) {
  return (
    <span className="file-name" title={path}>
      {breakable(path.split("/").slice(-2).join("/"))}
    </span>
  );
}

/** A group of the map: a file by its name and folder, the others by their full name. */
export function GroupName({ map, index }: { map: MapData; index: number }) {
  const { label, kind } = map.groups[index]!;
  return map.grain === "file" && kind === "code" ? <FileName>{label}</FileName> : <Name>{label}</Name>;
}

/** The bent arrow between a user and what it uses. */
export function UsesIcon() {
  const t = useTexts();
  return (
    <svg className="uses-icon" viewBox="0 0 12 12" width="12" height="12" aria-label={t.uses} role="img">
      <path d="M2 2v5h7M6.5 4.5 9 7 6.5 9.5" />
    </svg>
  );
}
