import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { en, type Texts } from "./texts/en";
import { es } from "./texts/es";
import { pt } from "./texts/pt";

const TEXTS = { pt, en, es };
export type Language = keyof typeof TEXTS;
export const LANGUAGES: [Language, string][] = [
  ["pt", "Português"],
  ["en", "English"],
  ["es", "Español"],
];

// A cookie, because the port can change at every start and local storage belongs to one port.
const COOKIE = "ddocgraph_language";
const YEAR = 31_536_000; // s

function firstLanguage(): Language {
  const chosen = document.cookie.split("; ").find((pair) => pair.startsWith(`${COOKIE}=`))?.slice(COOKIE.length + 1);
  const wanted = [chosen, ...navigator.languages.map((tag) => tag.split("-")[0])];
  for (const name of wanted) {
    const known = LANGUAGES.find(([language]) => language === name);
    if (known) return known[0];
  }
  return "en";
}

const Context = createContext<{ language: Language; texts: Texts; choose(language: Language): void }>({
  language: "en",
  texts: en,
  choose: () => undefined,
});

/** The language of the screen: the one that was chosen, else the first one of the browser that exists here. */
export function LanguageProvider({ children }: { children: ReactNode }) {
  const [language, setLanguage] = useState(firstLanguage);
  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);
  const value = useMemo(
    () => ({
      language,
      texts: TEXTS[language],
      choose(next: Language) {
        document.cookie = `${COOKIE}=${next}; max-age=${YEAR}; path=/; samesite=strict`;
        setLanguage(next);
      },
    }),
    [language],
  );
  return <Context value={value}>{children}</Context>;
}

export const useLanguage = () => useContext(Context);
export const useTexts = (): Texts => useContext(Context).texts;
