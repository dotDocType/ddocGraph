import { LANGUAGES, useLanguage } from "../language";

export function LanguageSwitch() {
  const { language, texts, choose } = useLanguage();
  return (
    <div className="segments languages" role="group" aria-label={texts.language}>
      {LANGUAGES.map(([code, name]) => (
        <button
          key={code}
          type="button"
          lang={code}
          title={name}
          aria-label={`${name} (${code.toUpperCase()})`}
          aria-pressed={code === language}
          onClick={() => choose(code)}
        >
          {code.toUpperCase()}
        </button>
      ))}
    </div>
  );
}
