import { useEffect, useId, useState, type KeyboardEvent } from "react";
import { type ApiError, get, type MapData, type SearchData } from "../api";
import { useTexts } from "../language";
import { errorText } from "../model";
import type { Params } from "../useAnswer";
import { Name } from "./Name";

const WAIT = 200; // ms without typing before the server is asked
const MOST_GROUPS = 5;

interface Props {
  map: MapData;
  view: Params;
  onPick(group: string, file: string | undefined): void;
}

/** Finds groups of this map by their name, and files by name or path. */
export function Search({ map, view, onPick }: Props) {
  const t = useTexts();
  const list = useId();
  const [text, setText] = useState("");
  const [found, setFound] = useState<SearchData & { text: string; failure?: ApiError }>();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const query = text.trim();
  const params = JSON.stringify(view);

  useEffect(() => {
    if (!query) return;
    const request = new AbortController();
    const timer = setTimeout(() => {
      get<SearchData>("/api/search", { ...(JSON.parse(params) as Params), q: query }, request.signal).then(
        (data) => setFound({ ...data, text: query }),
        (error: ApiError) =>
          !request.signal.aborted && setFound({ total: 0, files: [], text: query, failure: error }),
      );
    }, WAIT);
    return () => {
      clearTimeout(timer);
      request.abort();
    };
  }, [query, params]);

  const answer = open && query && found?.text === query ? found : undefined;
  const groups = answer
    ? map.groups.filter((group) => group.label.toLowerCase().includes(query.toLowerCase())).slice(0, MOST_GROUPS)
    : [];
  const options = answer
    ? [
        ...(map.grain === "file" ? [] : groups).map((group) => ({
          group: group.id,
          file: undefined,
          name: group.label,
          detail: group.kind === "tables" ? t.tables(group.files) : t.files(group.files),
        })),
        ...answer.files.map((file) => ({
          group: file.group,
          file: file.path,
          name: file.name,
          detail:
            map.grain === "file" ? file.path : (map.groups.find((g) => g.id === file.group)?.label ?? file.group),
        })),
      ]
    : [];

  function pick(index: number) {
    const option = options[index];
    if (!option) return;
    onPick(option.group, option.file);
    setOpen(false);
    setText("");
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape") setOpen(false);
    if (options.length === 0) return;
    if (event.key === "ArrowDown") setActive((at) => (at + 1) % options.length);
    else if (event.key === "ArrowUp") setActive((at) => (at <= 0 ? options.length : at) - 1);
    else if (event.key === "Enter") pick(Math.max(active, 0));
    else return;
    event.preventDefault();
  }

  const activeId = options[active] && `${list}-${active}`;
  useEffect(() => {
    if (activeId) document.getElementById(activeId)?.scrollIntoView?.({ block: "nearest" });
  }, [activeId]);

  return (
    <div className="search" onBlur={(event) => !event.currentTarget.contains(event.relatedTarget) && setOpen(false)}>
      <input
        type="search"
        role="combobox"
        aria-label={t.find(map.grain)}
        placeholder={t.find(map.grain)}
        aria-expanded={options.length > 0}
        aria-controls={list}
        aria-activedescendant={activeId}
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          setActive(-1);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={onKeyDown}
      />
      {answer && (
        <div className="results">
          {options.length > 0 && (
            <ul role="listbox" id={list} aria-label={t.results}>
              {options.map((option, i) => (
                <li
                  key={`${option.group}\n${option.file ?? ""}`}
                  id={`${list}-${i}`}
                  role="option"
                  aria-selected={i === active}
                  onPointerDown={(event) => event.preventDefault()} // keeps the focus in the field
                  onClick={() => pick(i)}
                >
                  <Name>{option.name}</Name>
                  <span className="result-detail">
                    <Name>{option.detail}</Name>
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p role="status">
            {answer.failure
              ? errorText(answer.failure, t)
              : options.length === 0
                ? t.nothingMatches(query)
                : answer.total > answer.files.length
                  ? t.firstFiles(answer.files.length, answer.total)
                  : t.files(answer.total)}
          </p>
        </div>
      )}
    </div>
  );
}
