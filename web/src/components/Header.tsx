import type { ReactNode } from "react";
import type { Freshness, Status } from "../api";
import logo from "../assets/logo.png";
import { useTexts } from "../language";
import { staleText } from "../model";
import { CopyButton } from "./CopyButton";
import { LanguageSwitch } from "./LanguageSwitch";

interface Props {
  status: Status | undefined;
  freshness: Freshness | "pending" | "failed" | undefined;
  onCheck(): void;
  children?: ReactNode; // the search
}

export function Header({ status, freshness, onCheck, children }: Props) {
  const t = useTexts();
  const built = status && t.built(new Date(status.built_at));
  return (
    <header className="header">
      <img src={logo} alt="" width="25" height="24" />
      <strong>ddocGraph</strong>
      {status && (
        <span className="header-project" title={status.project}>
          {status.project}
        </span>
      )}
      {children}
      {freshness && (
        <div className="freshness" title={built}>
          {freshness === "pending" ? (
            <span role="status">{t.checking}</span>
          ) : (
            <>
              <span role="status" className={typeof freshness === "object" && freshness.is_stale ? "is-stale" : undefined}>
                {freshness === "failed"
                  ? t.checkFailed
                  : freshness.is_stale
                    ? staleText(freshness, t)
                    : t.upToDate}
              </span>
              {typeof freshness === "object" && freshness.is_stale && status && (
                <CopyButton text={status.build_command} label={t.copyBuildCommand} />
              )}
              <button type="button" className="button" onClick={onCheck}>
                {t.checkAgain}
              </button>
            </>
          )}
        </div>
      )}
      <LanguageSwitch />
    </header>
  );
}
